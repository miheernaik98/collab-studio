from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

from app.adapters.base import AgentAdapter, ChunkCallback, run_streaming_subprocess
from app.models import AgentProfile, AgentTurnResult, AppSettings, AttachedFile
from app.uploads import MAX_BINARY_INLINE_BYTES, format_attachments_prompt_section


def _extract_claude_stream_delta(event: dict[str, Any]) -> tuple[str, bool]:
    """Return (text, is_full_snapshot) from a Claude Code stream-json line."""
    etype = event.get("type")
    if etype == "stream_event":
        inner = event.get("event") or {}
        if inner.get("type") == "content_block_delta":
            delta = inner.get("delta") or {}
            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                return delta["text"], False
    elif etype == "assistant":
        msg = event.get("message") or {}
        blocks = msg.get("content") or []
        texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        if texts:
            return "".join(texts), True
    elif etype == "result":
        res = event.get("result")
        if isinstance(res, str) and res:
            return res, True
    return "", False


class ClaudeAdapter(AgentAdapter):
    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        exe = settings.claude_bin
        cli_ok = bool(exe and Path(exe).exists())
        api_ok = bool((profile.extra.get("api_key") or "").strip() or settings.anthropic_api_key)
        return {
            "available": cli_ok or api_ok,
            "mode": "cli" if cli_ok else ("api" if api_ok else "unavailable"),
            "binary": exe or "not found",
            "hint": "" if (cli_ok or api_ok) else "Install Claude CLI or set Anthropic API Key in Settings",
        }

    async def run(
        self,
        profile: AgentProfile,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int = 1,
        auto_approve_tools: bool = False,
        model_override: str | None = None,
        on_chunk: ChunkCallback | None = None,
        attachments: list[AttachedFile] | None = None,
    ) -> AgentTurnResult:
        start_ns = time.perf_counter_ns()
        model = model_override or profile.model or "sonnet"
        exe = settings.claude_bin
        api_key = (profile.extra.get("api_key") or "").strip() or settings.anthropic_api_key

        if exe and Path(exe).exists():
            att_section = format_attachments_prompt_section(attachments, include_text_extracts=False)
            cli_prompt = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
            return await self._run_cli(
                exe=exe,
                profile=profile,
                model=model,
                prompt=cli_prompt,
                workspace_dir=workspace_dir or settings.workspace_dir,
                settings=settings,
                round_index=round_index,
                auto_approve_tools=auto_approve_tools,
                on_chunk=on_chunk,
                start_ns=start_ns,
            )

        if api_key:
            return await self._run_api(
                profile=profile,
                model=model,
                prompt=prompt,
                settings=settings,
                round_index=round_index,
                on_chunk=on_chunk,
                start_ns=start_ns,
                api_key=api_key,
                attachments=attachments,
            )

        return AgentTurnResult(
            agent_id=profile.id,
            agent_name=profile.name,
            kind=profile.kind,
            model=model,
            role=profile.role,
            round_index=round_index,
            status="error",
            error="Neither Claude Code CLI nor Anthropic API key is configured.",
            duration_ms=self._elapsed_ms(start_ns),
        )

    async def _run_cli(
        self,
        exe: str,
        profile: AgentProfile,
        model: str,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int,
        auto_approve_tools: bool,
        on_chunk: ChunkCallback | None,
        start_ns: int,
    ) -> AgentTurnResult:
        cmd = [
            exe,
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--no-session-persistence",
        ]
        if model:
            cmd.extend(["--model", model])
        if profile.system_prompt:
            cmd.extend(["--append-system-prompt", profile.system_prompt])
        if auto_approve_tools:
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd.extend(["--permission-mode", "dontAsk", "--permission-prompts", "none"])

        streamed_deltas: list[str] = []
        final_snapshot = ""
        meta: dict[str, Any] = {}

        async def _handle_line(line: str) -> None:
            nonlocal final_snapshot
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                return
            if not isinstance(ev, dict):
                return
            if ev.get("type") == "result":
                if ev.get("total_cost_usd") is not None:
                    meta["cost_usd"] = ev["total_cost_usd"]
                if ev.get("session_id"):
                    meta["session_id"] = ev["session_id"]
            text, is_snapshot = _extract_claude_stream_delta(ev)
            if not text:
                return
            if not is_snapshot:
                streamed_deltas.append(text)
                if on_chunk:
                    await on_chunk(text)
            else:
                if not streamed_deltas and on_chunk:
                    await on_chunk(text)
                final_snapshot = text

        try:
            code, _, stderr_text = await run_streaming_subprocess(
                cmd,
                cwd=workspace_dir,
                timeout_seconds=settings.timeout_seconds,
                env=os.environ.copy(),
                on_line=_handle_line,
            )
            content = ("".join(streamed_deltas) or final_snapshot).strip()
            if code != 0 and not content:
                return AgentTurnResult(
                    agent_id=profile.id,
                    agent_name=profile.name,
                    kind=profile.kind,
                    model=model,
                    role=profile.role,
                    round_index=round_index,
                    status="error",
                    error=stderr_text or f"Claude CLI exited with code {code}",
                    duration_ms=self._elapsed_ms(start_ns),
                    metadata=meta,
                )
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model,
                role=profile.role,
                round_index=round_index,
                status="ok",
                content=content,
                duration_ms=self._elapsed_ms(start_ns),
                metadata=meta,
            )
        except Exception as exc:
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model,
                role=profile.role,
                round_index=round_index,
                status="error",
                error=str(exc),
                duration_ms=self._elapsed_ms(start_ns),
                metadata=meta,
            )

    async def _run_api(
        self,
        profile: AgentProfile,
        model: str,
        prompt: str,
        settings: AppSettings,
        round_index: int,
        on_chunk: ChunkCallback | None,
        start_ns: int,
        api_key: str = "",
        attachments: list[AttachedFile] | None = None,
    ) -> AgentTurnResult:
        model_map = {
            "sonnet": "claude-sonnet-4-20250514",
            "opus": "claude-opus-4-20250514",
            "haiku": "claude-3-5-haiku-latest",
        }
        resolved_model = model_map.get(model, model)
        headers = {
            "x-api-key": api_key or settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        att_section = format_attachments_prompt_section(attachments, include_text_extracts=True)
        full_text = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
        content_blocks: list[dict[str, Any]] = []
        for att in (attachments or []):
            if att.is_image and att.size_bytes <= MAX_BINARY_INLINE_BYTES:
                p = Path(att.path)
                if p.is_file():
                    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                    content_blocks.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": att.mime_type, "data": b64},
                    })
        content_payload: Any = (
            [*content_blocks, {"type": "text", "text": full_text}]
            if content_blocks
            else full_text
        )
        body: dict[str, Any] = {
            "model": resolved_model,
            "max_tokens": 4096,
            "stream": True,
            "messages": [{"role": "user", "content": content_payload}],
        }
        if profile.system_prompt:
            body["system"] = profile.system_prompt
        if profile.temperature is not None:
            body["temperature"] = profile.temperature

        chunks: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    "https://api.anthropic.com/v1/messages",
                    headers=headers,
                    json=body,
                ) as resp:
                    if resp.status_code >= 400:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        return AgentTurnResult(
                            agent_id=profile.id,
                            agent_name=profile.name,
                            kind=profile.kind,
                            model=resolved_model,
                            role=profile.role,
                            round_index=round_index,
                            status="error",
                            error=f"Anthropic API {resp.status_code}: {err_body}",
                            duration_ms=self._elapsed_ms(start_ns),
                        )
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        payload = line[6:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            ev = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        if ev.get("type") == "content_block_delta":
                            delta = ev.get("delta") or {}
                            text = delta.get("text", "")
                            if text:
                                chunks.append(text)
                                if on_chunk:
                                    await on_chunk(text)
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=resolved_model,
                role=profile.role,
                round_index=round_index,
                status="ok",
                content="".join(chunks).strip(),
                duration_ms=self._elapsed_ms(start_ns),
            )
        except Exception as exc:
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=resolved_model,
                role=profile.role,
                round_index=round_index,
                status="error",
                error=str(exc),
                duration_ms=self._elapsed_ms(start_ns),
            )
