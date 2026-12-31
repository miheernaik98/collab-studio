from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.models import CollaborationMode, SessionRecord

SESSIONS_DIR = DATA_DIR / "sessions"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionStore:
    def __init__(self, sessions_dir: Path | None = None) -> None:
        self.sessions_dir = sessions_dir or SESSIONS_DIR
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, session_id: str) -> Path:
        safe_id = "".join(ch for ch in session_id if ch.isalnum() or ch in ("-", "_"))
        return self.sessions_dir / f"{safe_id}.json"

    def list_sessions(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in self.sessions_dir.glob("*.json"):
            try:
                rec = SessionRecord(**json.loads(path.read_text(encoding="utf-8")))
                items.append({
                    "id": rec.id,
                    "title": rec.title,
                    "created_at": rec.created_at,
                    "updated_at": rec.updated_at,
                    "workspace_dir": rec.workspace_dir,
                    "mode": rec.mode,
                    "message_count": len(rec.messages),
                })
            except Exception:
                continue
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items

    def get_session(self, session_id: str) -> SessionRecord | None:
        path = self._path(session_id)
        if not path.exists():
            return None
        return SessionRecord(**json.loads(path.read_text(encoding="utf-8")))

    def create_session(self, title: str, workspace_dir: str, mode: CollaborationMode) -> SessionRecord:
        now = _now_iso()
        rec = SessionRecord(
            id=uuid.uuid4().hex[:12],
            title=title[:80] or "New Collaboration",
            created_at=now,
            updated_at=now,
            workspace_dir=workspace_dir,
            mode=mode,
            messages=[],
        )
        self.save_session(rec)
        return rec

    def save_session(self, rec: SessionRecord) -> SessionRecord:
        rec.updated_at = _now_iso()
        self._path(rec.id).write_text(rec.model_dump_json(indent=2), encoding="utf-8")
        return rec

    def rename_session(self, session_id: str, title: str) -> SessionRecord | None:
        rec = self.get_session(session_id)
        if not rec:
            return None
        cleaned = title.strip()[:80]
        if cleaned:
            rec.title = cleaned
            self.save_session(rec)
        return rec

    def delete_session(self, session_id: str) -> bool:
        path = self._path(session_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def export_markdown(self, session_id: str) -> str | None:
        rec = self.get_session(session_id)
        if not rec:
            return None
        lines = [
            f"# {rec.title}",
            f"- **Session ID**: `{rec.id}`",
            f"- **Mode**: `{rec.mode.value}`",
            f"- **Workspace**: `{rec.workspace_dir}`",
            f"- **Updated**: `{rec.updated_at}`",
            "",
        ]
        if rec.files:
            lines.append("## Attached Files")
            for f in rec.files:
                kb = max(0.1, round(f.size_bytes / 1024.0, 1))
                lines.append(f"- `{f.name}` (`{f.rel_path or f.path}`, {f.mime_type}, {kb} KB)")
            lines.append("")
        for entry in rec.messages:
            lines.append(f"## Prompt ({entry.get('timestamp', '')})")
            lines.append(entry.get("prompt", ""))
            lines.append("")
            for turn in entry.get("turns", []):
                lines.append(
                    f"### {turn.get('agent_name', turn.get('agent_id'))} "
                    f"[{turn.get('role', '')}] — `{turn.get('model', '')}` "
                    f"({turn.get('status', '')}, {turn.get('duration_ms', 0)} ms)"
                )
                if turn.get("error"):
                    lines.append(f"> Error: {turn['error']}")
                lines.append(turn.get("content", ""))
                lines.append("")
            if entry.get("synthesis"):
                syn = entry["synthesis"]
                lines.append(f"### Final Synthesis ({syn.get('agent_name', '')})")
                lines.append(syn.get("content", ""))
                lines.append("")
        if rec.jarvis_runs:
            lines.append("## Jarvis Desktop Automation Runs")
            for jr in rec.jarvis_runs:
                lines.append(
                    f"### Goal: {jr.get('goal', '')} — `{jr.get('status', '')}` "
                    f"({jr.get('agent_name', jr.get('agent_id', ''))}, {len(jr.get('steps', []))} step(s))"
                )
                for idx, step in enumerate(jr.get("steps", []), start=1):
                    act = step.get("action") or {}
                    lines.append(
                        f"- Step {idx}: `{act.get('type', '?')}` [{act.get('risk', '?')}] "
                        f"({step.get('status', '?')}) — {act.get('reason', '')}"
                    )
                if jr.get("final_message"):
                    lines.append(f"\n> {jr['final_message']}")
                lines.append("")
        return "\n".join(lines)
