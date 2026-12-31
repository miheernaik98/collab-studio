from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from app.models import AgentKind, AgentProfile, AppSettings


def get_bundle_root() -> Path:
    """Return directory containing bundled read-only resources (PyInstaller-safe)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return persistent writable data directory for settings, agents, and sessions."""
    override = os.environ.get("COLLAB_STUDIO_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (
            exe_dir / "data",
            exe_dir.parent / "data",
            exe_dir.parent.parent / "data",
            exe_dir.parent.parent.parent / "data",
        ):
            if candidate.is_dir():
                return candidate
        local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return local_app / "CollabStudio" / "data"
    return Path(__file__).resolve().parent.parent / "data"


DATA_DIR = get_data_dir()
SETTINGS_FILE = DATA_DIR / "settings.json"
AGENTS_FILE = DATA_DIR / "agents.json"


def _first_existing(candidates: list[str]) -> str:
    for candidate in candidates:
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
        if Path(candidate).is_file():
            return candidate
    return ""


def detect_default_settings() -> AppSettings:
    home = Path.home()
    local_programs = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))) / "Programs"

    opencode_bin = _first_existing([
        "opencode",
        "opencode-cli",
        str(local_programs / "ai.opencode.desktop" / "resources" / "opencode-cli.exe"),
    ])
    claude_bin = _first_existing([
        "claude",
        str(home / ".local" / "bin" / "claude.exe"),
    ])
    agy_bin = _first_existing([
        "agy",
        str(home / ".gemini" / "antigravity" / "bin" / "agy.exe"),
    ])

    default_workspace = str(home / ".gemini" / "antigravity" / "scratch")
    if not Path(default_workspace).exists():
        default_workspace = str(Path.cwd())

    return AppSettings(
        workspace_dir=default_workspace,
        opencode_bin=opencode_bin,
        claude_bin=claude_bin,
        agy_bin=agy_bin,
        ollama_url=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", os.environ.get("GOOGLE_API_KEY", "")),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        openai_api_key=os.environ.get("OPENAI_API_KEY", ""),
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY", ""),
    )


def default_agents() -> list[AgentProfile]:
    return [
        AgentProfile(
            id="opencode",
            name="OpenCode",
            kind=AgentKind.OPENCODE,
            model="",
            role="Implementer & Tool Runner",
            system_prompt=(
                "You are OpenCode, an expert software engineering agent. "
                "Provide concrete, actionable technical analysis, code, and implementation steps."
            ),
            color="#38bdf8",
        ),
        AgentProfile(
            id="claude",
            name="Claude Code",
            kind=AgentKind.CLAUDE,
            model="sonnet",
            role="Architect & Code Reviewer",
            system_prompt=(
                "You are Claude, a careful systems architect and code reviewer. "
                "Spot edge cases, security/reliability pitfalls, and design trade-offs."
            ),
            color="#f97316",
        ),
        AgentProfile(
            id="gemini",
            name="Antigravity / Gemini",
            kind=AgentKind.GEMINI,
            model="gemini-3.8-flash",
            role="Researcher & Lead Synthesizer",
            system_prompt=(
                "You are Antigravity (Gemini), a thorough researcher and lead technical synthesizer. "
                "Cross-check claims, compare alternatives, and unify insights clearly."
            ),
            color="#a855f7",
        ),
        AgentProfile(
            id="ollama",
            name="Ollama Local",
            kind=AgentKind.OLLAMA,
            model="llama3.2",
            role="Local Private Model",
            system_prompt=(
                "You are a fast local model running via Ollama. Give concise, practical feedback."
            ),
            enabled=False,
            color="#22c55e",
        ),
    ]


def load_settings() -> AppSettings:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    detected = detect_default_settings()
    if not SETTINGS_FILE.exists():
        save_settings(detected)
        return detected
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        loaded = AppSettings(**raw)
        # Fill in any newly detected binaries if empty in saved file
        if not loaded.opencode_bin and detected.opencode_bin:
            loaded.opencode_bin = detected.opencode_bin
        if not loaded.claude_bin and detected.claude_bin:
            loaded.claude_bin = detected.claude_bin
        if not loaded.agy_bin and detected.agy_bin:
            loaded.agy_bin = detected.agy_bin
        if not loaded.workspace_dir:
            loaded.workspace_dir = detected.workspace_dir
        return loaded
    except Exception:
        return detected


def save_settings(settings: AppSettings) -> AppSettings:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    return settings


def load_agents() -> list[AgentProfile]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not AGENTS_FILE.exists():
        agents = default_agents()
        save_agents(agents)
        return agents
    try:
        raw = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
        return [AgentProfile(**item) for item in raw]
    except Exception:
        return default_agents()


def save_agents(agents: list[AgentProfile]) -> list[AgentProfile]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = [agent.model_dump() for agent in agents]
    AGENTS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return agents
