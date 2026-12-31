from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import httpx

from app.adapters.base import AgentAdapter, ChunkCallback
from app.models import AgentKind, AgentProfile, AgentTurnResult, AppSettings, AttachedFile
from app.uploads import MAX_BINARY_INLINE_BYTES, format_attachments_prompt_section


class OpenAICompatAdapter(AgentAdapter):
    """Unified adapter for Ollama local models and OpenAI-compatible endpoints (OpenAI, OpenRouter, LM Studio)."""

    def _resolve_endpoint(self, profile: AgentProfile, settings: AppSettings) -> tuple[str, str, str]:
        if profile.kind == AgentKind.OLLAMA:
            base = (profile.extra.get("base_url") or settings.ollama_url or "http://localhost:11434").rstrip("/")
            return base, "", "ollama"

        base = (profile.extra.get("base_url") or settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
        api_key = profile.extra.get("api_key") or ""
        if not api_key:
            if "openrouter.ai" in base:
                api_key = settings.openrouter_api_key
            else:
                api_key = settings.openai_api_key or settings.openrouter_api_key
        return base, api_key, "openai_compat"

    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        base, api_key, mode = self._resolve_endpoint(profile, settings)
        if mode == "ollama":
            probe_base = base.replace("://localhost", "://127.0.0.1")
            try:
                async with httpx.AsyncClient(timeout=1.0) as client:
                    resp = await client.get(f"{probe_base}/api/tags")
                    if resp.status_code == 200:
                        models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
                        return {
                            "available": True,
                            "mode": "ollama-http",
                            "binary": base,
                            "models": models,
                            "hint": "" if models else "Ollama is running; pull a model e.g. `ollama pull llama3.2`",
                        }
            except Exception:
                pass
            return {
                "available": False,
                "mode": "ollama-offline",
                "binary": base,
                "models": [],
                "hint": "Start Ollama service to use local models",
            }

        available = bool(api_key or "localhost" in base or "127.0.0.1" in base)
        return {
            "available": available,
            "mode": "openai-compat" if available else "unavailable",
            "binary": base,
            "hint": "" if available else "Set OpenAI or OpenRouter API Key in Settings",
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
        base, api_key, mode = self._resolve_endpoint(profile, settings)
        model = model_override or profile.model or ("llama3.2" if mode == "ollama" else "gpt-4o-mini")

        if mode == "ollama":
            return await self._run_ollama(
                base, profile, model, prompt, settings, round_index, on_chunk, start_ns, attachments=attachments
            )
        return await self._run_openai_compat(
            base, api_key, profile, model, prompt, settings, round_index, on_chunk, start_ns, attachments=attachments
        )

    async def _run_ollama(
        self,
        base: str,
        profile: AgentProfile,
        model: str,
        prompt: str,
        settings: AppSettings,
        round_index: int,
        on_chunk: ChunkCallback | None,
        start_ns: int,
        attachments: list[AttachedFile] | None = None,
    ) -> AgentTurnResult:
        att_section = format_attachments_prompt_section(attachments, include_text_extracts=True)
        full_text = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
        images_b64: list[str] = []
        for att in (attachments or []):
            if att.is_image and att.size_bytes <= MAX_BINARY_INLINE_BYTES:
                p = Path(att.path)
                if p.is_file():
                    images_b64.append(base64.b64encode(p.read_bytes()).decode("ascii"))
        messages: list[dict[str, Any]] = []
        if profile.system_prompt:
            messages.append({"role": "system", "content": profile.system_prompt})
        user_msg: dict[str, Any] = {"role": "user", "content": full_text}
        if images_b64:
            user_msg["images"] = images_b64
        messages.append(user_msg)

        chunks: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{base}/api/chat",
                    json={"model": model, "messages": messages, "stream": True},
                ) as resp:
                    if resp.status_code >= 400:
                        err = (await resp.aread()).decode("utf-8", errors="replace")
                        return AgentTurnResult(
                            agent_id=profile.id,
                            agent_name=profile.name,
                            kind=profile.kind,
                            model=model,
                            role=profile.role,
                            round_index=round_index,
                            status="error",
                            error=f"Ollama {resp.status_code}: {err}",
                            duration_ms=self._elapsed_ms(start_ns),
                        )
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        text = (data.get("message") or {}).get("content", "")
                        if text:
                            chunks.append(text)
                            if on_chunk:
                                await on_chunk(text)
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
                error=f"Ollama error ({base}): {exc}",
                duration_ms=self._elapsed_ms(start_ns),
            )

    async def _run_openai_compat(
        self,
        base: str,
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
        if not api_key and "localhost" not in base and "127.0.0.1" not in base:
            return AgentTurnResult(
                agent_id=profile.id,
                agent_name=profile.name,
                kind=profile.kind,
                model=model,
                role=profile.role,
                round_index=round_index,
                status="error",
                error="API key not configured for OpenAI-compatible provider.",
                duration_ms=self._elapsed_ms(start_ns),
            )

        att_section = format_attachments_prompt_section(attachments, include_text_extracts=True)
        full_text = f"{prompt}\n\n{att_section}".strip() if att_section else prompt
        image_parts: list[dict[str, Any]] = []
        for att in (attachments or []):
            if att.is_image and att.size_bytes <= MAX_BINARY_INLINE_BYTES:
                p = Path(att.path)
                if p.is_file():
                    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                    image_parts.append({"type": "image_url", "image_url": {"url": f"data:{att.mime_type};base64,{b64}"}})

        messages: list[dict[str, Any]] = []
        if profile.system_prompt:
            messages.append({"role": "system", "content": profile.system_prompt})
        user_content: Any = (
            [{"type": "text", "text": full_text}, *image_parts] if image_parts else full_text
        )
        messages.append({"role": "user", "content": user_content})

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        req_body: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if profile.temperature is not None:
            req_body["temperature"] = profile.temperature

        chunks: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                async def _stream_once(body_payload: dict[str, Any]) -> tuple[int, str]:
                    async with client.stream(
                        "POST",
                        f"{base}/chat/completions",
                        headers=headers,
                        json=body_payload,
                    ) as resp:
                        if resp.status_code >= 400:
                            return resp.status_code, (await resp.aread()).decode("utf-8", errors="replace")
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
                            choices = ev.get("choices") or []
                            if choices:
                                text = (choices[0].get("delta") or {}).get("content") or ""
                                if text:
                                    chunks.append(text)
                                    if on_chunk:
                                        await on_chunk(text)
                        return resp.status_code, ""

                status_code, err = await _stream_once(req_body)
                if status_code == 400 and image_parts and not chunks:
                    fallback_msgs = list(messages[:-1]) + [{"role": "user", "content": full_text}]
                    req_body["messages"] = fallback_msgs
                    status_code, err = await _stream_once(req_body)
                if status_code >= 400:
                    return AgentTurnResult(
                        agent_id=profile.id,
                        agent_name=profile.name,
                        kind=profile.kind,
                        model=model,
                        role=profile.role,
                        round_index=round_index,
                        status="error",
                        error=f"API {status_code}: {err}",
                        duration_ms=self._elapsed_ms(start_ns),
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
