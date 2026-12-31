from __future__ import annotations

import asyncio
import importlib.util
import os
import time
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from app.adapters.base import AgentAdapter, ChunkCallback, run_streaming_subprocess
from app.models import AgentProfile, AgentTurnResult, AppSettings, AttachedFile
from app.uploads import MAX_BINARY_INLINE_BYTES, format_attachments_prompt_section


DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class GeminiAdapter(AgentAdapter):
    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        api_key = (profile.extra.get("api_key") or "").strip() or settings.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
        agy_ok = bool(settings.agy_bin and Path(settings.agy_bin).exists())
        sdk_ok = importlib.util.find_spec("google.antigravity") is not None
        if api_key:
            mode = "gemini-api"
        elif agy_ok:
            mode = "agy-cli"
        elif sdk_ok:
            mode = "antigravity-sdk"
        else:
            mode = "unavailable"
        return {
            "available": mode != "unavailable",
            "mode": mode,
            "binary": settings.agy_bin or "google-genai",
            "hint": "" if mode != "unavailable" else "Set Gemini API Key in Settings or configure agy CLI",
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
        model = model_override or profile.model or DEFAULT_GEMINI_MODEL
        api_key = (profile.extra.get("api_key") or "").strip() or settings.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")

        if api_key:
            return await self._run_genai_api(
                api_key=api_key,
                profile=profile,
                model=model,
                prompt=prompt,
                settings=settings,
                round_index=round_index,
                on_chunk=on_chunk,
                start_ns=start_ns,
                attachments=attachments,
            )

        if settings.agy_bin and Path(settings.agy_bin).exists():
            att_section = format_attachments_prompt_section(attachments, include_text_extracts=False)
            cli_prompt = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
            return await self._run_agy_cli(
                exe=settings.agy_bin,
                profile=profile,
                model=model,
                prompt=cli_prompt,
                workspace_dir=workspace_dir or settings.workspace_dir,
                settings=settings,
                round_index=round_index,
                on_chunk=on_chunk,
                start_ns=start_ns,
            )

        if importlib.util.find_spec("google.antigravity") is not None:
            return await self._run_antigravity_sdk(
                profile=profile,
                model=model,
                prompt=prompt,
                round_index=round_index,
                on_chunk=on_chunk,
                start_ns=start_ns,
            )

        return AgentTurnResult(
            agent_id=profile.id,
            agent_name=profile.name,
            kind=profile.kind,
            model=model,
            role=profile.role,
            round_index=round_index,
            status="error",
            error="Gemini API key not configured and agy CLI / google-antigravity SDK not found.",
            duration_ms=self._elapsed_ms(start_ns),
        )

    async def _run_genai_api(
        self,
        api_key: str,
        profile: AgentProfile,
        model: str,
        prompt: str,
        settings: AppSettings,
        round_index: int,
        on_chunk: ChunkCallback | None,
        start_ns: int,
        attachments: list[AttachedFile] | None = None,
    ) -> AgentTurnResult:
        try:
            client = genai.Client(api_key=api_key)
            cfg_kwargs: dict[str, Any] = {"system_instruction": profile.system_prompt or None}
            if profile.temperature is not None:
                cfg_kwargs["temperature"] = profile.temperature
            cfg = types.GenerateContentConfig(**cfg_kwargs)
            att_section = format_attachments_prompt_section(attachments, include_text_extracts=True)
            full_text = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
            contents: Any = full_text
            binary_parts: list[Any] = []
            for att in (attachments or []):
                if (att.is_image or att.mime_type == "application/pdf") and att.size_bytes <= MAX_BINARY_INLINE_BYTES:
                    p = Path(att.path)
                    if p.is_file():
                        binary_parts.append(types.Part.from_bytes(data=p.read_bytes(), mime_type=att.mime_type))
            if binary_parts:
                contents = [full_text, *binary_parts]
            loop = asyncio.get_running_loop()
            chunks: list[str] = []

            def _stream_sync() -> list[str]:
                collected: list[str] = []
                for part in client.models.generate_content_stream(
                    model=model,
                    contents=contents,
                    config=cfg,
                ):
                    text = getattr(part, "text", None) or ""
                    if text:
                        collected.append(text)
                        if on_chunk:
                            asyncio.run_coroutine_threadsafe(on_chunk(text), loop).result(timeout=10)
                return collected

            chunks = await asyncio.wait_for(
                asyncio.to_thread(_stream_sync),
                timeout=settings.timeout_seconds,
            )
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model,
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
                model=model,
                role=profile.role,
                round_index=round_index,
                status="error",
                error=str(exc),
                duration_ms=self._elapsed_ms(start_ns),
            )

    async def _run_agy_cli(
        self,
        exe: str,
        profile: AgentProfile,
        model: str,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int,
        on_chunk: ChunkCallback | None,
        start_ns: int,
    ) -> AgentTurnResult:
        full_prompt = f"{profile.system_prompt}\n\n{prompt}".strip() if profile.system_prompt else prompt
        chunks: list[str] = []

        async def _handle_line(line: str) -> None:
            chunks.append(line + "\n")
            if on_chunk:
                await on_chunk(line + "\n")

        try:
            code, _, stderr_text = await run_streaming_subprocess(
                [exe, "-p", full_prompt],
                cwd=workspace_dir,
                timeout_seconds=settings.timeout_seconds,
                env=os.environ.copy(),
                on_line=_handle_line,
            )
            content = "".join(chunks).strip()
            if code != 0 and not content:
                return AgentTurnResult(
                    agent_id=profile.id,
                    agent_name=profile.name,
                    kind=profile.kind,
                    model=model,
                    role=profile.role,
                    round_index=round_index,
                    status="error",
                    error=stderr_text or f"agy exited with code {code}",
                    duration_ms=self._elapsed_ms(start_ns),
                )
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model="agy-cli",
                role=profile.role,
                round_index=round_index,
                status="ok",
                content=content,
                duration_ms=self._elapsed_ms(start_ns),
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
            )

    async def _run_antigravity_sdk(
        self,
        profile: AgentProfile,
        model: str,
        prompt: str,
        round_index: int,
        on_chunk: ChunkCallback | None,
        start_ns: int,
    ) -> AgentTurnResult:
        try:
            from google.antigravity import Agent, LocalAgentConfig  # type: ignore

            cfg = LocalAgentConfig(system_instructions=profile.system_prompt or "")
            chunks: list[str] = []
            async with Agent(cfg) as agent:
                response = await agent.chat(prompt)
                async for token in response:
                    chunks.append(token)
                    if on_chunk:
                        await on_chunk(token)
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model="antigravity-sdk",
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
                model=model,
                role=profile.role,
                round_index=round_index,
                status="error",
                error=str(exc),
                duration_ms=self._elapsed_ms(start_ns),
            )
