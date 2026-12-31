from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from app.adapters.base import AgentAdapter, ChunkCallback, run_streaming_subprocess
from app.models import AgentProfile, AgentTurnResult, AppSettings, AttachedFile
from app.uploads import format_attachments_prompt_section


def _extract_opencode_text(payload: dict[str, Any]) -> str:
    """Extract displayable text from an OpenCode JSON event line."""
    event_type = str(payload.get("type", ""))
    part = payload.get("part") if isinstance(payload.get("part"), dict) else {}

    if event_type in {"text", "text-delta", "message.part.updated"}:
        if isinstance(part.get("text"), str):
            return part["text"]
        if isinstance(payload.get("text"), str):
            return payload["text"]
    if event_type == "delta" and isinstance(payload.get("delta"), str):
        return payload["delta"]
    if isinstance(payload.get("content"), str):
        return payload["content"]
    if isinstance(part.get("delta"), str):
        return part["delta"]
    return ""


class OpenCodeAdapter(AgentAdapter):
    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        exe = settings.opencode_bin
        available = bool(exe and Path(exe).exists())
        return {
            "available": available,
            "mode": "cli" if available else "unavailable",
            "binary": exe or "not found",
            "hint": "" if available else "Set OpenCode CLI path in Settings",
        }

    async def list_models(self, settings: AppSettings) -> list[str]:
        exe = settings.opencode_bin
        if not exe or not Path(exe).exists():
            return []
        try:
            code, lines, _ = await run_streaming_subprocess(
                [exe, "models"],
                cwd=settings.workspace_dir,
                timeout_seconds=15,
            )
            if code != 0:
                return []
            return [line.strip() for line in lines if line.strip() and not line.startswith("No ")]
        except Exception:
            return []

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
        model = model_override or profile.model or ""
        exe = settings.opencode_bin
        if not exe or not Path(exe).exists():
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model or "default",
                role=profile.role,
                round_index=round_index,
                status="error",
                error="OpenCode CLI binary not found. Configure opencode_bin in Settings.",
                duration_ms=self._elapsed_ms(start_ns),
            )

        att_section = format_attachments_prompt_section(attachments, include_text_extracts=False)
        body_prompt = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
        full_prompt = f"{profile.system_prompt}\n\n{body_prompt}".strip() if profile.system_prompt else body_prompt
        cmd = [exe, "run", "--standalone", "--format", "json"]
        if auto_approve_tools:
            cmd.append("--auto")
        if model:
            cmd.extend(["--model", model])
        for att in (attachments or []):
            if Path(att.path).is_file():
                cmd.extend(["--file", att.path])
        cmd.append(full_prompt)

        chunks: list[str] = []
        raw_errors: list[str] = []

        async def _handle_line(line: str) -> None:
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                chunks.append(line + "\n")
                if on_chunk:
                    await on_chunk(line + "\n")
                return

            if isinstance(data, dict):
                if data.get("type") == "error" or data.get("error"):
                    err_val = data.get("error") or data.get("message") or str(data)
                    raw_errors.append(str(err_val))
                    return
                text = _extract_opencode_text(data)
                if text:
                    chunks.append(text)
                    if on_chunk:
                        await on_chunk(text)

        try:
            code, _, stderr_text = await run_streaming_subprocess(
                cmd,
                cwd=workspace_dir or settings.workspace_dir,
                timeout_seconds=settings.timeout_seconds,
                env=os.environ.copy(),
                on_line=_handle_line,
            )
            content = "".join(chunks).strip()
            if code != 0 and not content:
                err_msg = "; ".join(raw_errors) or stderr_text or f"OpenCode exited with code {code}"
                return AgentTurnResult(
                    agent_id=profile.id,
                    agent_name=profile.name,
                    kind=profile.kind,
                    model=model or "opencode-default",
                    role=profile.role,
                    round_index=round_index,
                    status="error",
                    error=err_msg,
                    duration_ms=self._elapsed_ms(start_ns),
                )
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model or "opencode-default",
                role=profile.role,
                round_index=round_index,
                status="ok",
                content=content,
                error="; ".join(raw_errors) if raw_errors else None,
                duration_ms=self._elapsed_ms(start_ns),
            )
        except Exception as exc:
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model or "opencode-default",
                role=profile.role,
                round_index=round_index,
                status="error",
                error=str(exc),
                duration_ms=self._elapsed_ms(start_ns),
            )
