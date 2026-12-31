from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adapters.base import AgentAdapter, ChunkCallback
from app.adapters.claude_adapter import _extract_claude_stream_delta
from app.adapters.gemini_adapter import DEFAULT_GEMINI_MODEL, GeminiAdapter
from app.adapters.opencode_adapter import _extract_opencode_text
from app.adapters.registry import AdapterRegistry
from app.models import (
    AgentKind,
    AgentProfile,
    AgentTurnResult,
    AppSettings,
    CollaborationMode,
    RunRequest,
)
from app.orchestrator import CollaborationOrchestrator
from app.server import create_app
from app.store import SessionStore


class FakeAdapter(AgentAdapter):
    def __init__(self) -> None:
        self.prompts: list[tuple[str, int, str]] = []

    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        return {"available": True, "mode": "fake", "binary": "fake", "hint": ""}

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
    ) -> AgentTurnResult:
        self.prompts.append((profile.id, round_index, prompt))
        text = f"[{profile.id}:r{round_index}] response"
        if on_chunk:
            await on_chunk(text)
        return AgentTurnResult(
            agent_id=profile.id,
            agent_name=profile.name,
            kind=profile.kind,
            model=model_override or profile.model or "mock-model",
            role=profile.role,
            round_index=round_index,
            status="ok",
            content=text,
            duration_ms=5,
        )


def _make_fake_registry(fake: FakeAdapter) -> AdapterRegistry:
    reg = AdapterRegistry()
    for kind in AgentKind:
        reg._map[kind] = fake
    return reg


def _sample_agents() -> list[AgentProfile]:
    return [
        AgentProfile(id="opencode", name="OpenCode", kind=AgentKind.OPENCODE, model="gpt-4o", role="Builder"),
        AgentProfile(id="claude", name="Claude", kind=AgentKind.CLAUDE, model="sonnet", role="Reviewer"),
        AgentProfile(id="gemini", name="Gemini", kind=AgentKind.GEMINI, model="gemini-3.8-flash", role="Synthesizer"),
    ]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_council_runs_parallel_and_synthesizes() -> None:
    fake = FakeAdapter()
    orch = CollaborationOrchestrator(_make_fake_registry(fake))
    events: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        events.append(ev)

    req = RunRequest(
        prompt="Compare SQLite vs DuckDB",
        mode=CollaborationMode.COUNCIL,
        agent_ids=["opencode", "claude", "gemini"],
        synthesizer_id="gemini",
    )
    entry = await orch.run(req, _sample_agents(), AppSettings(), None, emit)
    assert len(entry["turns"]) == 3
    assert entry["synthesis"] is not None
    assert entry["synthesis"]["agent_id"] == "gemini"
    synth_prompts = [p for aid, r, p in fake.prompts if aid == "gemini" and r == 99]
    assert len(synth_prompts) == 1
    assert "[opencode:r1]" in synth_prompts[0]
    assert "[claude:r1]" in synth_prompts[0]


@pytest.mark.anyio
async def test_pipeline_passes_handoff_sequentially() -> None:
    fake = FakeAdapter()
    orch = CollaborationOrchestrator(_make_fake_registry(fake))

    async def emit(ev: dict[str, Any]) -> None:
        pass

    req = RunRequest(
        prompt="Build CLI tool",
        mode=CollaborationMode.PIPELINE,
        agent_ids=["gemini", "opencode", "claude"],
    )
    entry = await orch.run(req, _sample_agents(), AppSettings(), None, emit)
    assert [t["agent_id"] for t in entry["turns"]] == ["gemini", "opencode", "claude"]
    assert entry["synthesis"] is None
    # Stage 2 (opencode) received Stage 1 (gemini) output
    assert "[gemini:r1]" in fake.prompts[1][2]
    # Stage 3 (claude) received both Stage 1 and Stage 2 outputs
    assert "[gemini:r1]" in fake.prompts[2][2]
    assert "[opencode:r2]" in fake.prompts[2][2]


@pytest.mark.anyio
async def test_debate_multi_round_peer_critique() -> None:
    fake = FakeAdapter()
    orch = CollaborationOrchestrator(_make_fake_registry(fake))

    async def emit(ev: dict[str, Any]) -> None:
        pass

    req = RunRequest(
        prompt="Monolith vs microservices",
        mode=CollaborationMode.DEBATE,
        agent_ids=["opencode", "claude"],
        synthesizer_id="gemini",
        rounds=2,
    )
    entry = await orch.run(req, _sample_agents(), AppSettings(), None, emit)
    assert len(entry["turns"]) == 4  # 2 agents x 2 rounds
    assert entry["synthesis"] is not None
    round2_claude = [p for aid, r, p in fake.prompts if aid == "claude" and r == 2][0]
    assert "[opencode:r1]" in round2_claude


def test_stream_parsers() -> None:
    assert _extract_opencode_text({"type": "text", "part": {"text": "hello"}}) == "hello"
    assert _extract_opencode_text({"type": "delta", "delta": "world"}) == "world"

    chunk, is_snap = _extract_claude_stream_delta({
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "abc"}},
    })
    assert chunk == "abc" and not is_snap


def test_fastapi_endpoints_and_sse(tmp_path: Path) -> None:
    fake = FakeAdapter()
    store = SessionStore(tmp_path / "sessions")
    app = create_app(store=store, registry=_make_fake_registry(fake))
    client = TestClient(app)

    assert client.get("/").status_code == 200
    health = client.get("/api/health").json()
    assert health["ok"] is True

    with client.stream(
        "POST",
        "/api/collaborate",
        json={
            "prompt": "Test SSE collaboration",
            "mode": "council",
            "agent_ids": ["opencode", "claude"],
            "synthesizer_id": "gemini",
        },
    ) as resp:
        assert resp.status_code == 200
        events = [
            json.loads(line[6:])
            for line in resp.iter_lines()
            if line.startswith("data: ")
        ]

    types = [e["type"] for e in events]
    assert "session" in types
    assert "agent_start" in types
    assert "agent_chunk" in types
    assert "agent_done" in types
    assert "complete" in types

    complete_ev = [e for e in events if e["type"] == "complete"][0]
    sid = complete_ev["session_id"]
    md_resp = client.get(f"/api/sessions/{sid}/export")
    assert md_resp.status_code == 200
    assert "Test SSE collaboration" in md_resp.text


@pytest.mark.anyio
async def test_gemini_adapter_defaults_to_supported_model(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _FakeModels:
        def generate_content_stream(self, *, model: str, contents: str, config: Any) -> list[Any]:
            captured["model"] = model
            captured["contents"] = contents
            return [type("Part", (), {"text": "Hello from Gemini"})()]

    class _FakeClient:
        def __init__(self, api_key: str) -> None:
            captured["api_key"] = api_key
            self.models = _FakeModels()

    monkeypatch.setattr("app.adapters.gemini_adapter.genai.Client", _FakeClient)

    adapter = GeminiAdapter()
    profile = AgentProfile(id="gemini", name="Antigravity / Gemini", kind=AgentKind.GEMINI, model="")
    settings = AppSettings(gemini_api_key="test-key")
    chunks: list[str] = []

    async def on_chunk(text: str) -> None:
        chunks.append(text)

    res = await adapter.run(profile, "ping", ".", settings, on_chunk=on_chunk)
    assert res.status == "ok"
    assert res.model == DEFAULT_GEMINI_MODEL
    assert captured["model"] == "gemini-3.8-flash"
    assert res.content == "Hello from Gemini"
    assert chunks == ["Hello from Gemini"]


@pytest.mark.anyio
async def test_orchestrator_emits_total_for_phase_banner() -> None:
    fake = FakeAdapter()
    orch = CollaborationOrchestrator(_make_fake_registry(fake))
    events: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        events.append(ev)

    req_pipe = RunRequest(
        prompt="Stage test",
        mode=CollaborationMode.PIPELINE,
        agent_ids=["opencode", "claude", "gemini"],
    )
    await orch.run(req_pipe, _sample_agents(), AppSettings(), None, emit)
    pipe_starts = [e for e in events if e["type"] == "agent_start" and e["phase"] == "pipeline"]
    assert [e["total"] for e in pipe_starts] == [3, 3, 3]

    events.clear()
    req_deb = RunRequest(
        prompt="Debate test",
        mode=CollaborationMode.DEBATE,
        agent_ids=["opencode", "claude"],
        synthesizer_id="gemini",
        rounds=3,
    )
    await orch.run(req_deb, _sample_agents(), AppSettings(), None, emit)
    deb_starts = [e for e in events if e["type"] == "agent_start" and e["phase"] == "debate"]
    assert deb_starts and all(e["total"] == 3 for e in deb_starts)


@pytest.mark.anyio
async def test_retry_agent_reconstructs_debate_and_pipeline_context(tmp_path: Path) -> None:
    fake = FakeAdapter()
    store = SessionStore(tmp_path / "sessions")
    rec = store.create_session("Retry Test", str(tmp_path), CollaborationMode.DEBATE)
    rec.messages.append({
        "timestamp": "2026-12-15T00:00:00+00:00",
        "mode": "debate",
        "prompt": "SQLite vs DuckDB",
        "turns": [
            {
                "agent_id": "opencode",
                "agent_name": "OpenCode",
                "kind": "opencode",
                "model": "gpt-4o",
                "role": "Builder",
                "round_index": 1,
                "status": "ok",
                "content": "OpenCode round 1 argument",
                "error": None,
                "duration_ms": 10,
                "metadata": {},
            },
            {
                "agent_id": "claude",
                "agent_name": "Claude",
                "kind": "claude",
                "model": "sonnet",
                "role": "Reviewer",
                "round_index": 2,
                "status": "error",
                "content": "",
                "error": "timeout",
                "duration_ms": 10,
                "metadata": {},
            },
        ],
        "synthesis": None,
    })
    store.save_session(rec)

    app = create_app(store=store, registry=_make_fake_registry(fake))
    client = TestClient(app)
    with client.stream(
        "POST",
        f"/api/sessions/{rec.id}/retry-agent",
        json={"message_index": 0, "agent_id": "claude", "round_index": 2},
    ) as resp:
        assert resp.status_code == 200
        list(resp.iter_lines())

    retried_prompt = fake.prompts[-1][2]
    assert "OpenCode round 1 argument" in retried_prompt
    assert "Debate Round 2" in retried_prompt


def test_detect_key_and_desktop_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAdapter()
    store = SessionStore(tmp_path / "sessions")
    app = create_app(store=store, registry=_make_fake_registry(fake))
    client = TestClient(app)

    r1 = client.post("/api/detect-key", json={"api_key": "sk-or-v1-abc123"})
    assert r1.status_code == 200
    assert r1.json()["provider"] == "openrouter"
    assert r1.json()["field"] == "openrouter_api_key"

    r2 = client.post("/api/detect-key", json={"api_key": "sk-ant-api03-xyz"})
    assert r2.status_code == 200
    assert r2.json()["provider"] == "anthropic"

    r3 = client.post("/api/detect-key", json={"api_key": "AIzaSyDummy123"})
    assert r3.status_code == 200
    assert r3.json()["provider"] == "gemini"

    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    bad = client.post("/api/open-external", json={"url": "javascript:alert(1)"})
    assert bad.status_code == 400
    good = client.post("/api/open-external", json={"url": "https://aistudio.google.com/apikey"})
    assert good.status_code == 200
    assert opened == ["https://aistudio.google.com/apikey"]

    assert client.get("/static/app.ico").status_code == 200

    # Light theme & intensity settings round-trip
    s_get = client.get("/api/settings")
    assert s_get.status_code == 200
    cur_settings = s_get.json()
    assert "light_theme" in cur_settings
    assert "light_intensity" in cur_settings

    # Pipeline Stage 2 retry preserves Stage 1 handoff
    pipe_rec = store.create_session("Pipe Retry", str(tmp_path), CollaborationMode.PIPELINE)
    pipe_rec.messages.append({
        "timestamp": "2026-12-15T00:00:00+00:00",
        "mode": "pipeline",
        "prompt": "Build API",
        "turns": [
            {
                "agent_id": "opencode",
                "agent_name": "OpenCode",
                "kind": "opencode",
                "model": "gpt-4o",
                "role": "Architect",
                "round_index": 1,
                "status": "ok",
                "content": "Stage 1 spec output",
                "error": None,
                "duration_ms": 10,
                "metadata": {},
            },
            {
                "agent_id": "claude",
                "agent_name": "Claude",
                "kind": "claude",
                "model": "sonnet",
                "role": "Reviewer",
                "round_index": 2,
                "status": "error",
                "content": "",
                "error": "boom",
                "duration_ms": 10,
                "metadata": {},
            },
        ],
        "synthesis": None,
    })
    store.save_session(pipe_rec)
    with client.stream(
        "POST",
        f"/api/sessions/{pipe_rec.id}/retry-agent",
        json={"message_index": 0, "agent_id": "claude", "round_index": 2},
    ) as resp:
        assert resp.status_code == 200
        list(resp.iter_lines())
    assert "Stage 1 spec output" in fake.prompts[-1][2]
    assert "Pipeline Stage 2" in fake.prompts[-1][2]

    # Export-save fallback without webview window, then native save with fake window
    fb = client.post(f"/api/sessions/{pipe_rec.id}/export-save")
    assert fb.status_code == 200
    assert fb.json()["saved"] is False
    assert fb.json()["fallback_url"] == f"/api/sessions/{pipe_rec.id}/export"

    dest = tmp_path / "exported.md"

    class _FakeWindow:
        def create_file_dialog(self, *args: Any, **kwargs: Any) -> tuple[str, ...]:
            return (str(dest),)

    app.state.webview_window = _FakeWindow()
    saved = client.post(f"/api/sessions/{pipe_rec.id}/export-save")
    assert saved.status_code == 200
    assert saved.json() == {"saved": True, "path": str(dest)}
    assert "Stage 1 spec output" in dest.read_text(encoding="utf-8")

