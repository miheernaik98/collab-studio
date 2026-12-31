from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from app.adapters.registry import AdapterRegistry
from app.models import (
    AgentProfile,
    AgentTurnResult,
    AppSettings,
    AttachedFile,
    CollaborationMode,
    RunRequest,
    SessionRecord,
)
from app.uploads import list_agent_files

EventEmit = Callable[[dict[str, Any]], Awaitable[None]]


def _format_history_context(session: SessionRecord | None, max_turns: int = 3) -> str:
    if not session or not session.messages:
        return ""
    recent = session.messages[-max_turns:]
    parts: list[str] = ["### Previous Collaboration Context"]
    for item in recent:
        parts.append(f"**User**: {item.get('prompt', '')}")
        syn = item.get("synthesis")
        if syn and syn.get("content"):
            parts.append(f"**Consensus ({syn.get('agent_name', 'Lead')})**: {syn['content'][:1500]}")
        else:
            for t in item.get("turns", [])[:3]:
                if t.get("status") == "ok" and t.get("content"):
                    parts.append(f"**{t.get('agent_name', t.get('agent_id'))}**: {t['content'][:800]}")
    return "\n\n".join(parts)


def _build_pipeline_prompt(
    base_prompt: str,
    stage_idx: int,
    total_stages: int,
    role: str,
    accumulated: list[str],
) -> str:
    handoff = "\n\n".join(accumulated)
    return (
        f"{base_prompt}\n\n"
        f"### Pipeline Stage {stage_idx}/{total_stages} — Your Role: {role}\n"
        + (
            f"Build on, verify, or refine the prior stages below:\n\n{handoff}"
            if handoff
            else "You are the first stage. Produce a strong foundation for the next agents."
        )
    )


def _build_debate_prompt(
    base_prompt: str,
    round_idx: int,
    total_rounds: int,
    agent_id: str,
    previous_round: list[AgentTurnResult],
) -> str:
    peer_notes = "\n\n".join(
        f"**{t.agent_name} ({t.role})**:\n{t.content}"
        for t in previous_round
        if t.agent_id != agent_id and t.status == "ok" and t.content
    )
    if not peer_notes:
        return base_prompt
    return (
        f"{base_prompt}\n\n"
        f"### Debate Round {round_idx}/{total_rounds}\n"
        f"Review your peers' arguments from the previous round, point out any flaws or gaps, "
        f"and refine your proposed solution:\n\n{peer_notes}"
    )


class CollaborationOrchestrator:
    def __init__(self, registry: AdapterRegistry | None = None) -> None:
        self.registry = registry or AdapterRegistry()

    def _resolve_attachments(
        self,
        profile: AgentProfile,
        req: RunRequest,
        session: SessionRecord | None,
    ) -> list[AttachedFile]:
        chosen: list[AttachedFile] = []
        seen: set[str] = set()
        if session and req.attachment_ids:
            allowed = set(req.attachment_ids)
            for f in session.files:
                if f.id in allowed and f.path not in seen:
                    chosen.append(f)
                    seen.add(f.path)
        if profile.reference_file_ids:
            ref_set = set(profile.reference_file_ids)
            for rf in list_agent_files(profile.id):
                if (rf.id in ref_set or rf.name in ref_set) and rf.path not in seen:
                    chosen.append(rf)
                    seen.add(rf.path)
        return chosen

    async def _invoke_agent(
        self,
        profile: AgentProfile,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int,
        req: RunRequest,
        emit: EventEmit,
        phase: str = "turn",
        total: int = 1,
        session: SessionRecord | None = None,
    ) -> AgentTurnResult:
        adapter = self.registry.get(profile.kind)
        model = req.model_overrides.get(profile.id) or profile.model
        attachments = self._resolve_attachments(profile, req, session)
        await emit({
            "type": "agent_start",
            "phase": phase,
            "round": round_index,
            "total": total,
            "agent_id": profile.id,
            "agent_name": profile.name,
            "role": profile.role,
            "model": model,
            "color": profile.color,
            "attachment_count": len(attachments),
        })

        async def _on_chunk(chunk: str) -> None:
            await emit({
                "type": "agent_chunk",
                "phase": phase,
                "round": round_index,
                "agent_id": profile.id,
                "chunk": chunk,
            })

        try:
            result = await adapter.run(
                profile=profile,
                prompt=prompt,
                workspace_dir=workspace_dir,
                settings=settings,
                round_index=round_index,
                auto_approve_tools=req.auto_approve_tools,
                model_override=model or None,
                on_chunk=_on_chunk,
                attachments=attachments or None,
            )
        except TypeError:
            # Backward compatibility for simple custom/test adapters without attachments param
            result = await adapter.run(
                profile=profile,
                prompt=prompt,
                workspace_dir=workspace_dir,
                settings=settings,
                round_index=round_index,
                auto_approve_tools=req.auto_approve_tools,
                model_override=model or None,
                on_chunk=_on_chunk,
            )
        await emit({
            "type": "agent_done",
            "phase": phase,
            "round": round_index,
            "result": result.model_dump(),
        })
        return result

    async def run(
        self,
        req: RunRequest,
        agents: list[AgentProfile],
        settings: AppSettings,
        session: SessionRecord | None,
        emit: EventEmit,
    ) -> dict[str, Any]:
        agent_map = {a.id: a for a in agents}
        selected = [agent_map[aid] for aid in req.agent_ids if aid in agent_map]
        if not selected:
            raise ValueError("No valid agents selected for collaboration.")

        workspace_dir = req.workspace_dir or (session.workspace_dir if session else "") or settings.workspace_dir
        history = _format_history_context(session)
        base_prompt = f"{history}\n\n### Current Task\n{req.prompt}".strip() if history else req.prompt

        turns: list[AgentTurnResult] = []
        synthesis: AgentTurnResult | None = None

        if req.mode == CollaborationMode.DIRECT:
            target = selected[0]
            res = await self._invoke_agent(
                target, base_prompt, workspace_dir, settings, 1, req, emit, phase="direct", total=1, session=session
            )
            turns.append(res)

        elif req.mode == CollaborationMode.COUNCIL:
            total_agents = len(selected)
            tasks = [
                self._invoke_agent(
                    agent, base_prompt, workspace_dir, settings, 1, req, emit, phase="council", total=total_agents, session=session
                )
                for agent in selected
            ]
            turns = list(await asyncio.gather(*tasks))
            synthesis = await self._run_synthesis(
                req=req,
                original_prompt=req.prompt,
                turns=turns,
                agent_map=agent_map,
                workspace_dir=workspace_dir,
                settings=settings,
                emit=emit,
                session=session,
            )

        elif req.mode == CollaborationMode.PIPELINE:
            accumulated: list[str] = []
            total = len(selected)
            for idx, agent in enumerate(selected, start=1):
                stage_prompt = _build_pipeline_prompt(base_prompt, idx, total, agent.role, accumulated)
                res = await self._invoke_agent(
                    agent, stage_prompt, workspace_dir, settings, idx, req, emit, phase="pipeline", total=total, session=session
                )
                turns.append(res)
                if res.status == "ok" and res.content:
                    accumulated.append(f"#### Stage {idx}: {res.agent_name} ({res.role})\n{res.content}")

        elif req.mode == CollaborationMode.DEBATE:
            num_rounds = max(1, min(req.rounds, 4))
            previous_round: list[AgentTurnResult] = []
            for r in range(1, num_rounds + 1):
                if r == 1:
                    round_tasks = [
                        self._invoke_agent(
                            agent, base_prompt, workspace_dir, settings, r, req, emit, phase="debate", total=num_rounds, session=session
                        )
                        for agent in selected
                    ]
                else:
                    round_tasks = [
                        self._invoke_agent(
                            agent,
                            _build_debate_prompt(base_prompt, r, num_rounds, agent.id, previous_round),
                            workspace_dir,
                            settings,
                            r,
                            req,
                            emit,
                            phase="debate",
                            total=num_rounds,
                            session=session,
                        )
                        for agent in selected
                    ]
                previous_round = list(await asyncio.gather(*round_tasks))
                turns.extend(previous_round)

            use_all = req.synthesize_all_rounds or settings.debate_synthesis_scope == "all"
            synth_turns = turns if use_all else previous_round
            synthesis = await self._run_synthesis(
                req=req,
                original_prompt=req.prompt,
                turns=synth_turns,
                agent_map=agent_map,
                workspace_dir=workspace_dir,
                settings=settings,
                emit=emit,
                session=session,
            )

        record_entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "mode": req.mode.value,
            "prompt": req.prompt,
            "attachment_ids": list(req.attachment_ids),
            "turns": [t.model_dump() for t in turns],
            "synthesis": synthesis.model_dump() if synthesis else None,
        }
        return record_entry

    async def _run_synthesis(
        self,
        req: RunRequest,
        original_prompt: str,
        turns: list[AgentTurnResult],
        agent_map: dict[str, AgentProfile],
        workspace_dir: str,
        settings: AppSettings,
        emit: EventEmit,
        session: SessionRecord | None = None,
    ) -> AgentTurnResult | None:
        synth_id = req.synthesizer_id or settings.synthesizer_agent_id
        if not synth_id or synth_id not in agent_map:
            return None
        successful = [t for t in turns if t.status == "ok" and t.content]
        if not successful:
            return None

        synth_agent = agent_map[synth_id]
        compiled = "\n\n---\n\n".join(
            f"### {t.agent_name} (Round {t.round_index}, Role: {t.role}, Model: {t.model})\n{t.content}"
            for t in successful
        )
        synth_prompt = (
            f"You are acting as the **Lead Synthesizer** for a multi-agent engineering council.\n"
            f"Original user task:\n{original_prompt}\n\n"
            f"Below are the responses from the participating agents:\n\n{compiled}\n\n"
            f"Produce a clear, unified final answer that:\n"
            f"1. Combines the strongest insights and concrete code/recommendations.\n"
            f"2. Highlights key agreements and resolves any contradictions.\n"
            f"3. Gives a concise, actionable final plan."
        )
        return await self._invoke_agent(
            synth_agent,
            synth_prompt,
            workspace_dir,
            settings,
            round_index=99,
            req=req,
            emit=emit,
            phase="synthesis",
            session=session,
        )

    async def retry_agent(
        self,
        agent: AgentProfile,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int,
        auto_approve_tools: bool,
        model_override: str | None,
        emit: EventEmit,
        phase: str = "turn",
        mode: str = "council",
        prior_turns: list[dict[str, Any]] | None = None,
        history_context: str = "",
    ) -> AgentTurnResult:
        req = RunRequest(
            prompt=prompt,
            agent_ids=[agent.id],
            auto_approve_tools=auto_approve_tools,
            model_overrides={agent.id: model_override} if model_override else {},
        )
        base_prompt = f"{history_context}\n\n### Current Task\n{prompt}".strip() if history_context else prompt
        parsed_turns = [AgentTurnResult(**t) for t in (prior_turns or []) if isinstance(t, dict)]
        effective_prompt = base_prompt
        total = 1

        if mode == CollaborationMode.PIPELINE.value and parsed_turns:
            total = max([round_index] + [t.round_index for t in parsed_turns])
            if round_index > 1:
                accumulated = [
                    f"#### Stage {t.round_index}: {t.agent_name} ({t.role})\n{t.content}"
                    for t in parsed_turns
                    if t.round_index < round_index and t.status == "ok" and t.content
                ]
                effective_prompt = _build_pipeline_prompt(base_prompt, round_index, total, agent.role, accumulated)
        elif mode == CollaborationMode.DEBATE.value and parsed_turns:
            total = max([round_index] + [t.round_index for t in parsed_turns])
            if round_index > 1:
                prev = [t for t in parsed_turns if t.round_index == round_index - 1]
                effective_prompt = _build_debate_prompt(base_prompt, round_index, total, agent.id, prev)

        return await self._invoke_agent(
            agent,
            effective_prompt,
            workspace_dir,
            settings,
            round_index=round_index,
            req=req,
            emit=emit,
            phase=phase,
            total=total,
        )

    async def resynthesize(
        self,
        original_prompt: str,
        turns: list[AgentTurnResult],
        synth_id: str,
        agent_map: dict[str, AgentProfile],
        workspace_dir: str,
        settings: AppSettings,
        emit: EventEmit,
    ) -> AgentTurnResult | None:
        req = RunRequest(prompt=original_prompt, synthesizer_id=synth_id)
        return await self._run_synthesis(
            req=req,
            original_prompt=original_prompt,
            turns=turns,
            agent_map=agent_map,
            workspace_dir=workspace_dir,
            settings=settings,
            emit=emit,
        )
