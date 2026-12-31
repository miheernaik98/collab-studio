from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.adapters.registry import AdapterRegistry
from app.models import AgentKind, AgentProfile, AppSettings, DiagnosticFixRequest, TestProviderRequest

CURATED_MODELS: dict[str, list[str]] = {
    "gemini": [
        "gemini-3.8-flash",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
    ],
    "claude": [
        "sonnet",
        "opus",
        "haiku",
        "claude-sonnet-4-20250514",
        "claude-3-7-sonnet-latest",
    ],
    "openai_compat": [
        "gpt-4o",
        "gpt-4o-mini",
        "o3-mini",
        "deepseek/deepseek-r1",
        "deepseek/deepseek-chat-v3-0324:free",
        "qwen/qwen-2.5-coder-32b-instruct",
        "anthropic/claude-3.7-sonnet",
        "meta-llama/llama-3.3-70b-instruct",
        "llama-3.3-70b-versatile",
    ],
}


def detect_api_key_provider(raw_key: str) -> dict[str, Any]:
    """Identify provider, target settings field, and defaults from an API key prefix."""
    key = (raw_key or "").strip()
    if not key:
        return {"provider": "unknown", "label": "", "field": "", "kind": "", "base_url": "", "recommended_model": "", "hint": ""}

    if key.startswith("sk-or-"):
        return {
            "provider": "openrouter",
            "label": "OpenRouter (100+ Cloud Models)",
            "field": "openrouter_api_key",
            "kind": "openai_compat",
            "base_url": "https://openrouter.ai/api/v1",
            "recommended_model": "deepseek/deepseek-r1",
            "hint": "Detected OpenRouter key! Works with DeepSeek R1, GPT-4o, Claude & free `:free` models.",
        }
    if key.startswith("sk-ant-"):
        return {
            "provider": "anthropic",
            "label": "Anthropic Claude",
            "field": "anthropic_api_key",
            "kind": "claude",
            "base_url": "",
            "recommended_model": "sonnet",
            "hint": "Detected Anthropic Claude key.",
        }
    if key.startswith("AIza"):
        return {
            "provider": "gemini",
            "label": "Google Gemini (AI Studio)",
            "field": "gemini_api_key",
            "kind": "gemini",
            "base_url": "",
            "recommended_model": "gemini-2.5-flash",
            "hint": "Detected Google AI Studio Gemini key.",
        }
    if key.startswith("gsk_"):
        return {
            "provider": "groq",
            "label": "Groq (Ultra-Fast OpenAI-Compatible)",
            "field": "openai_api_key",
            "kind": "openai_compat",
            "base_url": "https://api.groq.com/openai/v1",
            "recommended_model": "llama-3.3-70b-versatile",
            "hint": "Detected Groq API key! Base URL set to Groq OpenAI-compatible endpoint.",
        }
    if key.startswith("xai-"):
        return {
            "provider": "xai",
            "label": "xAI (Grok)",
            "field": "openai_api_key",
            "kind": "openai_compat",
            "base_url": "https://api.x.ai/v1",
            "recommended_model": "grok-2-latest",
            "hint": "Detected xAI Grok key.",
        }
    if key.startswith("sk-"):
        return {
            "provider": "openai",
            "label": "OpenAI",
            "field": "openai_api_key",
            "kind": "openai_compat",
            "base_url": "https://api.openai.com/v1",
            "recommended_model": "gpt-4o",
            "hint": "Detected OpenAI API key.",
        }
    if key.startswith("AQ."):
        return {
            "provider": "google_oauth_or_vertex",
            "label": "Google OAuth / Vertex Token",
            "field": "gemini_api_key",
            "kind": "gemini",
            "base_url": "",
            "recommended_model": "gemini-2.5-flash",
            "hint": "This starts with `AQ.` (Google OAuth/Vertex). If Test fails, grab an `AIza...` key from aistudio.google.com/apikey.",
        }
    return {
        "provider": "unknown",
        "label": "Custom / Unknown Key",
        "field": "",
        "kind": "",
        "base_url": "",
        "recommended_model": "",
        "hint": "Could not auto-detect provider prefix — paste directly into the provider card you want.",
    }


async def probe_ollama_models(ollama_url: str) -> list[str]:
    base = (ollama_url or "http://localhost:11434").rstrip("/").replace("://localhost", "://127.0.0.1")
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{base}/api/tags")
            if resp.status_code == 200:
                return [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
    except Exception:
        pass
    return []


async def build_model_catalog(registry: AdapterRegistry, settings: AppSettings) -> dict[str, list[str]]:
    opencode_models, ollama_models = await asyncio.gather(
        registry.opencode.list_models(settings),
        probe_ollama_models(settings.ollama_url),
    )
    return {
        "opencode": opencode_models,
        "ollama": ollama_models,
        "gemini": CURATED_MODELS["gemini"],
        "claude": CURATED_MODELS["claude"],
        "openai_compat": CURATED_MODELS["openai_compat"],
    }


async def test_provider_connection(
    req: TestProviderRequest,
    registry: AdapterRegistry,
    settings: AppSettings,
) -> dict[str, Any]:
    """Run a fast non-destructive connectivity check for a provider."""
    merged = settings.model_copy(deep=True)
    if req.binary_path:
        if req.kind == AgentKind.OPENCODE:
            merged.opencode_bin = req.binary_path
        elif req.kind == AgentKind.CLAUDE:
            merged.claude_bin = req.binary_path
        elif req.kind == AgentKind.GEMINI:
            merged.agy_bin = req.binary_path

    if req.kind == AgentKind.OLLAMA:
        base = req.base_url or merged.ollama_url
        models = await probe_ollama_models(base)
        if models:
            return {"ok": True, "mode": "ollama-http", "message": f"Connected! {len(models)} local model(s) ready.", "models": models}
        # Still check if Ollama responds without pulled models
        probe = (base or "http://localhost:11434").rstrip("/").replace("://localhost", "://127.0.0.1")
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"{probe}/api/version")
                if r.status_code == 200:
                    return {"ok": True, "mode": "ollama-http", "message": "Ollama running, but no models pulled yet (run `ollama pull llama3.2`).", "models": []}
        except Exception:
            pass
        return {"ok": False, "mode": "ollama-offline", "message": f"Cannot reach Ollama at {base}. Start Ollama first."}

    if req.kind == AgentKind.OPENAI_COMPAT:
        base = (req.base_url or merged.openai_base_url or "https://api.openai.com/v1").rstrip("/")
        api_key = req.api_key or (merged.openrouter_api_key if "openrouter.ai" in base else (merged.openai_api_key or merged.openrouter_api_key))
        if not api_key and "localhost" not in base and "127.0.0.1" not in base:
            return {"ok": False, "mode": "missing-key", "message": "Paste an OpenAI or OpenRouter API key first."}
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{base}/models", headers=headers)
                if r.status_code == 200:
                    data = r.json().get("data", [])
                    names = [m.get("id", "") for m in data[:25] if isinstance(m, dict) and m.get("id")]
                    return {"ok": True, "mode": "api-live", "message": f"Verified! Endpoint responded with {len(data)} models.", "models": names}
                return {"ok": False, "mode": f"http-{r.status_code}", "message": f"Endpoint returned HTTP {r.status_code}: {r.text[:160]}"}
        except Exception as exc:
            return {"ok": False, "mode": "network-error", "message": f"Connection failed: {exc}"}

    if req.kind == AgentKind.GEMINI:
        api_key = req.api_key or merged.gemini_api_key
        if api_key:
            try:
                from google import genai

                def _list_gemini() -> list[str]:
                    client = genai.Client(api_key=api_key)
                    return [m.name.replace("models/", "") for m in client.models.list() if getattr(m, "name", "")][:25]

                models = await asyncio.to_thread(_list_gemini)
                return {"ok": True, "mode": "gemini-api", "message": f"Gemini API key verified! ({len(models)}+ models available)", "models": models}
            except Exception as exc:
                return {"ok": False, "mode": "gemini-api-error", "message": f"Gemini API key check failed: {exc}"}
        dummy = AgentProfile(id="gemini", name="Gemini", kind=AgentKind.GEMINI, model=req.model or "")
        health = await registry.get(AgentKind.GEMINI).check_health(dummy, merged)
        return {
            "ok": bool(health.get("available")),
            "mode": str(health.get("mode", "unavailable")),
            "message": f"Using {health.get('mode')} ({health.get('binary')})" if health.get("available") else str(health.get("hint", "Not configured")),
        }

    if req.kind == AgentKind.CLAUDE:
        if req.api_key:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r = await client.get(
                        "https://api.anthropic.com/v1/models",
                        headers={"x-api-key": req.api_key, "anthropic-version": "2023-06-01"},
                    )
                    if r.status_code == 200:
                        data = r.json().get("data", [])
                        names = [m.get("id", "") for m in data[:20] if isinstance(m, dict) and m.get("id")]
                        return {"ok": True, "mode": "anthropic-api", "message": f"Anthropic key verified! ({len(data)} models)", "models": names}
                    return {"ok": False, "mode": f"http-{r.status_code}", "message": f"Anthropic returned HTTP {r.status_code}: {r.text[:160]}"}
            except Exception as exc:
                return {"ok": False, "mode": "network-error", "message": f"Connection failed: {exc}"}
        dummy = AgentProfile(id="claude", name="Claude", kind=AgentKind.CLAUDE, model=req.model or "sonnet")
        health = await registry.get(AgentKind.CLAUDE).check_health(dummy, merged)
        return {
            "ok": bool(health.get("available")),
            "mode": str(health.get("mode", "unavailable")),
            "message": f"Claude {health.get('mode')} ready ({health.get('binary')})" if health.get("available") else str(health.get("hint", "Not configured")),
        }

    # OpenCode CLI
    dummy = AgentProfile(id="opencode", name="OpenCode", kind=AgentKind.OPENCODE, model=req.model or "")
    health = await registry.get(AgentKind.OPENCODE).check_health(dummy, merged)
    if health.get("available"):
        models = await registry.opencode.list_models(merged)
        return {"ok": True, "mode": "cli", "message": f"OpenCode CLI ready ({len(models)} models detected)", "models": models}
    return {"ok": False, "mode": "unavailable", "message": str(health.get("hint", "OpenCode CLI not found"))}


def pick_folder_dialog_sync(initial_dir: str = "") -> str:
    """Open native Windows folder selection dialog via isolated PowerShell STA process."""
    start = initial_dir if initial_dir and Path(initial_dir).is_dir() else str(Path.home())
    escaped = start.replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$f.Description = 'Select Collaboration Workspace Folder'; "
        f"$f.SelectedPath = '{escaped}'; "
        "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def _redact_key_summary(raw: str) -> str:
    """Return a non-secret diagnostic hint describing a key shape without revealing the secret."""
    k = (raw or "").strip()
    if not k:
        return ""
    lower = k.lower()
    if lower.startswith(("export ", "set ", "$env:")) or "\n" in k or " " in k:
        return "shell snippet / whitespace"
    for prefix in ("sk-or-", "sk-ant-", "AIza", "gsk_", "xai-", "sk-", "AQ."):
        if k.startswith(prefix):
            return f"{prefix}… ({len(k)} chars)"
    return f"unrecognized format ({len(k)} chars)"


def _is_shell_snippet_key(raw: str) -> bool:
    k = (raw or "").strip()
    if not k:
        return False
    return k.lower().startswith(("export ", "set ", "$env:")) or any(ch.isspace() for ch in k)


def check_agent_vision_eligibility(agent: AgentProfile, settings: AppSettings) -> dict[str, Any]:
    """Return whether an agent can drive the Jarvis vision automation loop."""
    extra_key = (agent.extra.get("api_key") or "").strip()
    if agent.kind == AgentKind.GEMINI:
        ok = bool(extra_key or settings.gemini_api_key)
        return {
            "eligible": ok,
            "provider_mode": "gemini-api" if ok else "missing-key",
            "reason": "" if ok else "Add a Gemini API key in Keys (or on this agent) to enable Jarvis vision.",
        }
    if agent.kind == AgentKind.OPENAI_COMPAT:
        base = (agent.extra.get("base_url") or settings.openai_base_url or "https://api.openai.com/v1").lower()
        if "openrouter.ai" in base:
            ok = bool(extra_key or settings.openrouter_api_key)
        elif "localhost" in base or "127.0.0.1" in base:
            ok = True
        else:
            ok = bool(extra_key or settings.openai_api_key or settings.openrouter_api_key)
        return {
            "eligible": ok,
            "provider_mode": "openai-compat-api" if ok else "missing-key",
            "reason": "" if ok else "Add an OpenRouter or OpenAI API key in Keys to enable Jarvis vision.",
        }
    if agent.kind == AgentKind.CLAUDE:
        ok = bool(extra_key or settings.anthropic_api_key)
        return {
            "eligible": ok,
            "provider_mode": "anthropic-api" if ok else "cli-only",
            "reason": "" if ok else "CLI-only Claude has no direct vision API loop. Add an Anthropic API key or pick Gemini/OpenRouter.",
        }
    if agent.kind == AgentKind.OLLAMA:
        return {
            "eligible": True,
            "provider_mode": "ollama-vision",
            "reason": "Requires a local vision model (e.g. llama3.2-vision, llava, qwen2.5vl).",
        }
    return {
        "eligible": False,
        "provider_mode": "cli-only",
        "reason": "OpenCode CLI agents cannot drive the live screenshot loop. Choose Gemini, OpenRouter/OpenAI, Claude API, or Ollama vision.",
    }


def diagnose_config(settings: AppSettings, agents: list[AgentProfile]) -> list[dict[str, Any]]:
    """Inspect settings and agents for common key/model mistakes without ever returning raw secrets."""
    issues: list[dict[str, Any]] = []

    settings_checks = [
        ("gemini_api_key", "gemini", "Gemini API Key"),
        ("anthropic_api_key", "anthropic", "Anthropic API Key"),
        ("openai_api_key", "openai", "OpenAI API Key"),
        ("openrouter_api_key", "openrouter", "OpenRouter API Key"),
    ]
    for field_name, expected_group, label in settings_checks:
        val = (getattr(settings, field_name, "") or "").strip()
        if not val:
            continue
        if _is_shell_snippet_key(val):
            issues.append({
                "id": f"settings:{field_name}:shell",
                "scope": "settings",
                "severity": "error",
                "code": "shell_snippet_in_key",
                "title": f"{label} looks like a shell command",
                "detail": f"Detected {_redact_key_summary(val)}. Paste only the raw key token.",
                "source_field": field_name,
                "target_field": "",
                "target_occupied": False,
                "allowed_actions": ["clear_settings_key"],
            })
            continue
        det = detect_api_key_provider(val)
        if expected_group == "openrouter" and det["provider"] not in {"openrouter", "unknown"}:
            issues.append({
                "id": f"settings:{field_name}:mismatch",
                "scope": "settings",
                "severity": "warn",
                "code": "key_provider_mismatch",
                "title": f"{label} looks like {det['label']}",
                "detail": f"Detected {_redact_key_summary(val)} inside OpenRouter slot.",
                "source_field": field_name,
                "target_field": det["field"],
                "target_occupied": bool(getattr(settings, det["field"], "")),
                "allowed_actions": ["clear_settings_key"],
            })
        elif expected_group == "gemini" and det["provider"] not in {"gemini", "google_oauth_or_vertex", "unknown"}:
            issues.append({
                "id": f"settings:{field_name}:mismatch",
                "scope": "settings",
                "severity": "warn",
                "code": "key_provider_mismatch",
                "title": f"{label} looks like {det['label']}",
                "detail": f"Detected {_redact_key_summary(val)} inside Gemini slot.",
                "source_field": field_name,
                "target_field": det["field"],
                "target_occupied": bool(getattr(settings, det["field"], "")),
                "allowed_actions": ["clear_settings_key"],
            })

    for agent in agents:
        extra_key = (agent.extra.get("api_key") or "").strip()
        if extra_key:
            redacted = _redact_key_summary(extra_key)
            if _is_shell_snippet_key(extra_key):
                issues.append({
                    "id": f"agent:{agent.id}:shell_key",
                    "scope": "agent",
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "severity": "error",
                    "code": "shell_snippet_in_key",
                    "title": f"'{agent.name}' has a shell command in its key field",
                    "detail": f"Detected {redacted}. Clear it or replace with a valid API key.",
                    "target_field": "",
                    "target_occupied": False,
                    "allowed_actions": ["clear_agent_key"],
                })
            elif agent.kind in {AgentKind.OLLAMA, AgentKind.OPENCODE}:
                det = detect_api_key_provider(extra_key)
                target_field = det["field"]
                can_move = bool(target_field)
                occupied = bool(getattr(settings, target_field, "")) if can_move else False
                issues.append({
                    "id": f"agent:{agent.id}:unused_key",
                    "scope": "agent",
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "severity": "warn",
                    "code": "unused_key_on_provider",
                    "title": f"'{agent.name}' ({agent.kind.value}) ignores per-agent API keys",
                    "detail": f"Found {redacted}. {det['label'] + ' key detected.' if can_move else 'Safe to clear.'}",
                    "target_field": target_field,
                    "target_occupied": occupied,
                    "allowed_actions": (["move_agent_key_to_settings", "clear_agent_key"] if can_move else ["clear_agent_key"]),
                })
            else:
                det = detect_api_key_provider(extra_key)
                mismatch = (
                    (agent.kind == AgentKind.GEMINI and det["provider"] not in {"gemini", "google_oauth_or_vertex", "unknown"})
                    or (agent.kind == AgentKind.CLAUDE and det["provider"] not in {"anthropic", "unknown"})
                    or (agent.kind == AgentKind.OPENAI_COMPAT and det["provider"] in {"gemini", "anthropic"})
                )
                if mismatch:
                    target_field = det["field"]
                    occupied = bool(getattr(settings, target_field, "")) if target_field else False
                    issues.append({
                        "id": f"agent:{agent.id}:mismatch_key",
                        "scope": "agent",
                        "agent_id": agent.id,
                        "agent_name": agent.name,
                        "severity": "error",
                        "code": "key_provider_mismatch",
                        "title": f"'{agent.name}' ({agent.kind.value}) has a {det['label']} key",
                        "detail": f"Detected {redacted}. This key won't authenticate with {agent.kind.value}.",
                        "target_field": target_field,
                        "target_occupied": occupied,
                        "allowed_actions": (["move_agent_key_to_settings", "clear_agent_key"] if target_field else ["clear_agent_key"]),
                    })

        if agent.kind == AgentKind.OPENCODE and agent.model.strip() and "/" not in agent.model.strip():
            issues.append({
                "id": f"agent:{agent.id}:model_format",
                "scope": "agent",
                "agent_id": agent.id,
                "agent_name": agent.name,
                "severity": "warn",
                "code": "suspicious_model_id",
                "title": f"'{agent.name}' uses non-standard OpenCode model '{agent.model}'",
                "detail": "OpenCode models typically use 'provider/model' format (or leave blank for default).",
                "target_field": "",
                "target_occupied": False,
                "allowed_actions": ["clear_model"],
            })

    return issues


def apply_diagnostic_fix(
    fix: DiagnosticFixRequest,
    settings: AppSettings,
    agents: list[AgentProfile],
) -> tuple[AppSettings, list[AgentProfile], str]:
    """Apply a single confirmed hygiene fix without silently overwriting non-empty keys."""
    if fix.action == "clear_settings_key":
        valid_fields = {"gemini_api_key", "anthropic_api_key", "openai_api_key", "openrouter_api_key"}
        if fix.source_field not in valid_fields:
            raise ValueError("Invalid settings key field.")
        setattr(settings, fix.source_field, "")
        return settings, agents, f"Cleared {fix.source_field}."

    agent = next((a for a in agents if a.id == fix.agent_id), None)
    if not agent:
        raise ValueError("Agent not found.")

    if fix.action == "clear_agent_key":
        agent.extra.pop("api_key", None)
        return settings, agents, f"Cleared key override on '{agent.name}'."

    if fix.action == "clear_model":
        agent.model = ""
        return settings, agents, f"Reset model on '{agent.name}' to default."

    if fix.action == "move_agent_key_to_settings":
        valid_fields = {"gemini_api_key", "anthropic_api_key", "openai_api_key", "openrouter_api_key"}
        if fix.target_field not in valid_fields:
            raise ValueError("Invalid target settings field.")
        raw_key = (agent.extra.get("api_key") or "").strip()
        if not raw_key:
            raise ValueError("Agent has no key override to move.")
        existing = (getattr(settings, fix.target_field, "") or "").strip()
        if existing and not fix.overwrite:
            raise FileExistsError(
                f"{fix.target_field} is already set. Enable overwrite confirmation to replace it."
            )
        setattr(settings, fix.target_field, raw_key)
        agent.extra.pop("api_key", None)
        return settings, agents, f"Moved key from '{agent.name}' into {fix.target_field}."

    raise ValueError(f"Unsupported diagnostic action: {fix.action}")
