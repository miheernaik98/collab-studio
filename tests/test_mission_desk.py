from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import server as server_mod
from app.adapters.opencode_adapter import OpenCodeAdapter
from app.desktop_control import FakeDesktopDriver, ScreenCapture
from app.jarvis_runner import JarvisRunner, enforce_risk_floor
from app.models import (
    AgentKind,
    AgentProfile,
    AppSettings,
    AttachedFile,
    DiagnosticFixRequest,
    JarvisAction,
    JarvisRunRequest,
)
from app.provider_utils import apply_diagnostic_fix, diagnose_config
from app.server import create_app
from app.store import SessionStore
from app.uploads import build_handoff_payload, sanitize_filename


class FakeVisionPlanner:
    def __init__(self, actions: list[JarvisAction]) -> None:
        self._actions = list(actions)
        self.calls = 0

    async def plan_next_action(
        self,
        profile: AgentProfile,
        settings: AppSettings,
        capture: ScreenCapture,
        prompt: str,
    ) -> tuple[JarvisAction, str]:
        idx = min(self.calls, len(self._actions) - 1)
        self.calls += 1
        return enforce_risk_floor(self._actions[idx]), f"step {self.calls} thought"


class FakeWindow:
    def __init__(self) -> None:
        self.events: list[str] = []

    def minimize(self) -> None:
        self.events.append("minimize")

    def restore(self) -> None:
        self.events.append("restore")


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    ws_dir = tmp_path / "workspace"
    data_dir.mkdir()
    ws_dir.mkdir()
    settings_path = data_dir / "settings.json"
    agents_path = data_dir / "agents.json"

    settings = AppSettings(
        workspace_dir=str(ws_dir),
        gemini_api_key="AIzaFakeTestKey1234567890",
        openrouter_api_key="",
        opencode_bin="",
        claude_bin="",
    )
    agents = [
        AgentProfile(id="gem", name="Gemini Vision", kind=AgentKind.GEMINI, model="gemini-2.5-flash", role="Operator"),
        AgentProfile(id="oc", name="OpenCode", kind=AgentKind.OPENCODE, model="", role="Coder"),
    ]

    settings_path.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    agents_path.write_text(json.dumps([a.model_dump() for a in agents]), encoding="utf-8")

    monkeypatch.setattr(server_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr("app.uploads.DATA_DIR", data_dir)
    monkeypatch.setattr("app.jarvis_runner.DATA_DIR", data_dir)

    state = {"settings": settings, "agents": agents}

    monkeypatch.setattr(server_mod, "load_settings", lambda: state["settings"].model_copy(deep=True))
    monkeypatch.setattr(server_mod, "save_settings", lambda s: state.__setitem__("settings", s.model_copy(deep=True)) or state["settings"])
    monkeypatch.setattr(server_mod, "load_agents", lambda: [a.model_copy(deep=True) for a in state["agents"]])
    monkeypatch.setattr(server_mod, "save_agents", lambda lst: state.__setitem__("agents", [a.model_copy(deep=True) for a in lst]) or state["agents"])

    store = SessionStore(sessions_dir=data_dir / "sessions")
    return {"tmp": tmp_path, "ws": ws_dir, "data": data_dir, "store": store, "state": state}


def test_sanitize_filename_blocks_traversal() -> None:
    assert sanitize_filename("../../evil/secret.txt") == "secret.txt"
    assert sanitize_filename(r"C:\Windows\System32\bad:name?.py") == "bad_name_.py"
    assert sanitize_filename("..") == "file"


def test_session_file_upload_preview_handoff_and_delete(isolated_env) -> None:
    app = create_app(store=isolated_env["store"], jarvis_runner=JarvisRunner(driver=FakeDesktopDriver()))
    client = TestClient(app)

    sess = client.post("/api/sessions", json={"title": "Files Test"}).json()
    sid = sess["id"]

    content = b"print('hello collab')\n"
    b64 = base64.b64encode(content).decode("ascii")
    r1 = client.post(f"/api/sessions/{sid}/files", json={"name": "../notes.py", "data_base64": b64, "source": "upload"})
    assert r1.status_code == 200
    f1 = r1.json()
    assert f1["name"] == "notes.py"
    assert f1["is_text"] is True
    assert f1["rel_path"].startswith(".collab_uploads/")

    # Collision appends suffix
    r2 = client.post(f"/api/sessions/{sid}/files", json={"name": "notes.py", "data_base64": b64, "source": "upload"})
    assert r2.status_code == 200
    assert r2.json()["name"] == "notes_2.py"

    # Preview
    prev = client.get(f"/api/sessions/{sid}/files/{f1['id']}/preview")
    assert prev.status_code == 200
    assert "hello collab" in prev.json()["preview"]

    # Handoff payload for OpenCode includes -f flag
    hand = client.post(f"/api/sessions/{sid}/files/handoff", json={"target": "opencode", "prompt": "Fix bug", "file_ids": [f1["id"]]})
    assert hand.status_code == 200
    assert "-f " in hand.json()["command"]
    assert "notes.py" in hand.json()["command"]

    # Handoff payload for Antigravity lists staged file path
    ag = client.post(f"/api/sessions/{sid}/files/handoff", json={"target": "antigravity", "prompt": "Review this"})
    assert ag.status_code == 200
    assert "Antigravity Handoff" in ag.json()["brief"]
    assert f1["path"] in ag.json()["brief"]

    # Delete
    d = client.delete(f"/api/sessions/{sid}/files/{f1['id']}")
    assert d.status_code == 200
    assert not Path(f1["path"]).exists()


def test_agent_crud_and_reference_files(isolated_env) -> None:
    app = create_app(store=isolated_env["store"], jarvis_runner=JarvisRunner(driver=FakeDesktopDriver()))
    client = TestClient(app)

    created = client.post("/api/agents", json={
        "id": "",
        "name": "Jarvis Scout",
        "kind": "gemini",
        "model": "gemini-2.5-flash",
        "role": "Desktop Operator",
        "capabilities": ["desktop_control", "vision", "files"],
    })
    assert created.status_code == 200
    aid = created.json()["id"]
    assert aid == "jarvis-scout"

    # Attach persistent knowledge file
    b64 = base64.b64encode(b"style guide rules").decode("ascii")
    uf = client.post(f"/api/agents/{aid}/files", json={"name": "guide.md", "data_base64": b64})
    assert uf.status_code == 200
    assert len(client.get(f"/api/agents/{aid}/files").json()) == 1

    # Update & delete
    upd = client.put(f"/api/agents/{aid}", json={**created.json(), "role": "Lead Operator"})
    assert upd.status_code == 200
    assert upd.json()["role"] == "Lead Operator"

    rm = client.delete(f"/api/agents/{aid}")
    assert rm.status_code == 200
    assert all(a["id"] != aid for a in client.get("/api/agents").json())


def test_diagnostics_redacts_secrets_and_guards_overwrite(isolated_env) -> None:
    secret_or = "sk-or-v1-SUPERSECRETVALUE999999999"
    secret_gem = "AIzaEXISTING_DO_NOT_OVERWRITE_99"
    settings = AppSettings(gemini_api_key=secret_gem, openrouter_api_key="sk-or-v1-ALREADYSET_123456")
    agents = [
        AgentProfile(id="a1", name="Gem", kind=AgentKind.GEMINI, extra={"api_key": secret_or}),
        AgentProfile(id="a2", name="Local", kind=AgentKind.OLLAMA, extra={"api_key": "export OPENROUTER_API_KEY=sk-or-nope"}),
        AgentProfile(id="a3", name="OC", kind=AgentKind.OPENCODE, model="badmodel"),
    ]
    issues = diagnose_config(settings, agents)
    blob = json.dumps(issues)
    assert secret_or not in blob
    assert secret_gem not in blob
    assert "sk-or-nope" not in blob
    codes = {i["code"] for i in issues}
    assert "key_provider_mismatch" in codes
    assert "shell_snippet_in_key" in codes
    assert "suspicious_model_id" in codes

    # Overwrite guard refuses silent clobber
    with pytest.raises(FileExistsError):
        apply_diagnostic_fix(
            DiagnosticFixRequest(
                issue_id="agent:a1:mismatch_key",
                action="move_agent_key_to_settings",
                agent_id="a1",
                target_field="openrouter_api_key",
                overwrite=False,
            ),
            settings.model_copy(deep=True),
            [a.model_copy(deep=True) for a in agents],
        )

    # Clear works cleanly
    new_s, new_a, _ = apply_diagnostic_fix(
        DiagnosticFixRequest(issue_id="agent:a2:shell_key", action="clear_agent_key", agent_id="a2"),
        settings.model_copy(deep=True),
        [a.model_copy(deep=True) for a in agents],
    )
    assert "api_key" not in new_a[1].extra
    assert new_s.openrouter_api_key == "sk-or-v1-ALREADYSET_123456"


@pytest.mark.anyio
async def test_opencode_adapter_appends_file_flags(tmp_path: Path) -> None:
    fake_exe = tmp_path / "opencode-cli.exe"
    fake_exe.write_bytes(b"")
    staged = tmp_path / "sample.py"
    staged.write_text("x = 1\n", encoding="utf-8")

    settings = AppSettings(workspace_dir=str(tmp_path), opencode_bin=str(fake_exe))
    profile = AgentProfile(id="oc", name="OpenCode", kind=AgentKind.OPENCODE, model="opencode/test")
    att = AttachedFile(
        id="1", name="sample.py", path=str(staged), rel_path="sample.py",
        mime_type="text/x-python", size_bytes=6, created_at="now", is_text=True,
    )

    captured_cmd: list[str] = []

    async def _fake_sub(cmd, cwd, timeout_seconds, env=None, on_line=None):
        captured_cmd.extend(cmd)
        if on_line:
            await on_line(json.dumps({"type": "text", "text": "ok"}))
        return 0, [], ""

    with patch("app.adapters.opencode_adapter.run_streaming_subprocess", new=AsyncMock(side_effect=_fake_sub)):
        res = await OpenCodeAdapter().run(profile, "Inspect", str(tmp_path), settings, attachments=[att])

    assert res.status == "ok"
    assert "--file" in captured_cmd
    idx = captured_cmd.index("--file")
    assert captured_cmd[idx + 1] == str(staged)


def test_enforce_risk_floor() -> None:
    assert enforce_risk_floor(JarvisAction(type="run_shell", risk="low", params={"command": "dir"})).risk == "high"
    assert enforce_risk_floor(JarvisAction(type="hotkey", risk="low", params={"keys": ["alt", "f4"]})).risk == "high"
    assert enforce_risk_floor(JarvisAction(type="open_path", risk="low", params={"path": "C:/tool.exe"})).risk == "high"
    assert enforce_risk_floor(JarvisAction(type="click", risk="low", params={"x": 10, "y": 10})).risk == "medium"
    assert enforce_risk_floor(JarvisAction(type="focus_window", risk="low", params={"title": "Notepad"})).risk == "low"


@pytest.mark.anyio
async def test_jarvis_runner_auto_mode_and_high_risk_pause(isolated_env) -> None:
    driver = FakeDesktopDriver()
    win = FakeWindow()
    planner = FakeVisionPlanner([
        JarvisAction(type="focus_window", reason="Focus notepad", risk="low", params={"title": "Notepad"}),
        JarvisAction(type="run_shell", reason="Check dir", risk="low", params={"command": "Get-ChildItem"}),
        JarvisAction(type="done", reason="Finished", risk="low", message="All done."),
    ])
    runner = JarvisRunner(driver=driver, planner=planner, window_getter=lambda: win, hide_delay_seconds=0.0)
    events: list[dict[str, Any]] = []

    async def _emit(ev: dict[str, Any]) -> None:
        events.append(ev)
        if ev["type"] == "jarvis_action_pending" and ev["needs_approval"]:
            # High-risk pause must occur even in auto mode
            assert ev["action"]["type"] == "run_shell"
            assert ev["action"]["risk"] == "high"
            runner.submit_decision(ev["run_id"], "approve")

    req = JarvisRunRequest(agent_id="gem", goal="Test jarvis", execution_mode="auto", allow_high_risk=False, max_steps=5)
    summary = await runner.run(req, isolated_env["state"]["agents"][0], isolated_env["state"]["settings"], str(isolated_env["ws"]), [], _emit)

    assert summary["status"] == "completed"
    assert summary["final_message"] == "All done."
    assert any(a[0] == "focus_window" for a in driver.actions_log)
    assert any(a[0] == "run_shell" for a in driver.actions_log)
    assert "minimize" in win.events and "restore" in win.events


@pytest.mark.anyio
async def test_jarvis_failsafe_and_cli_rejection(isolated_env) -> None:
    driver = FakeDesktopDriver(esc_pressed=True)
    planner = FakeVisionPlanner([JarvisAction(type="click", params={"x": 100, "y": 100})])
    runner = JarvisRunner(driver=driver, planner=planner, hide_delay_seconds=0.0)
    events: list[dict[str, Any]] = []

    async def _emit(ev: dict[str, Any]) -> None:
        events.append(ev)

    req = JarvisRunRequest(agent_id="gem", goal="Click stuff", execution_mode="auto", max_steps=3)
    summary = await runner.run(req, isolated_env["state"]["agents"][0], isolated_env["state"]["settings"], str(isolated_env["ws"]), [], _emit)
    assert summary["status"] == "stopped"
    assert all(a[0] == "release_modifiers" for a in driver.actions_log)

    # CLI-only agent rejected via API
    app = create_app(store=isolated_env["store"], jarvis_runner=runner)
    client = TestClient(app)
    r = client.post("/api/jarvis/runs", json={"agent_id": "oc", "goal": "Open calc"})
    assert r.status_code == 400


def test_handoff_payload_no_files() -> None:
    info = build_handoff_payload("antigravity", [], "Analyze workspace", r"C:\proj")
    assert "(no files attached)" in info["brief"]
    assert "Analyze workspace" in info["brief"]
