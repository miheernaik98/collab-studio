from __future__ import annotations

import asyncio
import json
import re
import shutil
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.registry import AdapterRegistry
from app.config import (
    DATA_DIR,
    default_agents,
    get_bundle_root,
    load_agents,
    load_settings,
    save_agents,
    save_settings,
)
from app.jarvis_runner import JarvisRunner
from app.models import (
    AgentProfile,
    AgentTurnResult,
    AppSettings,
    AttachedFile,
    DetectKeyRequest,
    DiagnosticFixRequest,
    HandoffRequest,
    JarvisDecisionRequest,
    JarvisRunRequest,
    OpenExternalRequest,
    RenameSessionRequest,
    ResynthesizeRequest,
    RetryAgentRequest,
    RunRequest,
    SessionRecord,
    TestProviderRequest,
    UploadBase64Request,
)
from app.orchestrator import CollaborationOrchestrator, _format_history_context
from app.provider_utils import (
    apply_diagnostic_fix,
    build_model_catalog,
    check_agent_vision_eligibility,
    detect_api_key_provider,
    diagnose_config,
    pick_folder_dialog_sync,
    test_provider_connection,
)
from app.store import SessionStore
from app.uploads import (
    build_handoff_payload,
    copy_local_file_to_dir,
    decode_base64_payload,
    delete_staged_file,
    is_safe_agent_file,
    is_safe_session_file,
    launch_opencode_terminal,
    list_agent_files,
    open_folder_in_explorer,
    pick_files_dialog_sync,
    read_text_preview,
    resolve_agent_files_dir,
    resolve_session_upload_dir,
    save_bytes_to_dir,
)

STATIC_DIR = get_bundle_root() / "app" / "static"


def _slugify_agent_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (raw or "agent").lower()).strip("-")
    return slug[:40] or "agent"


def create_app(
    store: SessionStore | None = None,
    registry: AdapterRegistry | None = None,
    jarvis_runner: JarvisRunner | None = None,
) -> FastAPI:
    app = FastAPI(title="Collab Studio", version="0.2.0")
    session_store = store or SessionStore()
    adapter_registry = registry or AdapterRegistry()
    orchestrator = CollaborationOrchestrator(adapter_registry)
    jarvis = jarvis_runner or JarvisRunner(window_getter=lambda: getattr(app.state, "webview_window", None))
    app.state.jarvis_runner = jarvis

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        settings = load_settings()
        agents = load_agents()
        checks = await asyncio.gather(*(
            adapter_registry.get(agent.kind).check_health(agent, settings)
            for agent in agents
        ))
        agent_statuses = {}
        for agent, status in zip(agents, checks):
            vision = check_agent_vision_eligibility(agent, settings)
            agent_statuses[agent.id] = {**status, "vision": vision}
        issues = diagnose_config(settings, agents)
        return {
            "ok": True,
            "agents": agent_statuses,
            "workspace_dir": settings.workspace_dir,
            "diagnostic_count": len(issues),
            "jarvis_available": bool(jarvis.driver.available),
            "jarvis_active_run_id": jarvis.active_run_id,
        }

    @app.get("/api/settings")
    async def get_settings() -> AppSettings:
        return load_settings()

    @app.put("/api/settings")
    async def update_settings(payload: AppSettings) -> AppSettings:
        return save_settings(payload)

    @app.get("/api/diagnostics")
    async def get_diagnostics() -> dict[str, Any]:
        settings = load_settings()
        agents = load_agents()
        issues = diagnose_config(settings, agents)
        return {"issues": issues, "count": len(issues)}

    @app.post("/api/diagnostics/fix")
    async def post_diagnostic_fix(payload: DiagnosticFixRequest) -> dict[str, Any]:
        settings = load_settings()
        agents = load_agents()
        try:
            new_settings, new_agents, msg = apply_diagnostic_fix(payload, settings, agents)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        save_settings(new_settings)
        save_agents(new_agents)
        issues = diagnose_config(new_settings, new_agents)
        return {"ok": True, "message": msg, "issues": issues, "count": len(issues)}

    @app.get("/api/agents")
    async def get_agents() -> list[AgentProfile]:
        return load_agents()

    @app.put("/api/agents")
    async def update_agents(payload: list[AgentProfile]) -> list[AgentProfile]:
        return save_agents(payload)

    @app.post("/api/agents")
    async def create_agent(payload: AgentProfile) -> AgentProfile:
        agents = load_agents()
        existing_ids = {a.id for a in agents}
        base_id = _slugify_agent_id(payload.id or payload.name)
        new_id = base_id
        suffix = 2
        while new_id in existing_ids:
            new_id = f"{base_id}-{suffix}"
            suffix += 1
        created = payload.model_copy(update={"id": new_id})
        agents.append(created)
        save_agents(agents)
        return created

    @app.put("/api/agents/{agent_id}")
    async def update_single_agent(agent_id: str, payload: AgentProfile) -> AgentProfile:
        agents = load_agents()
        idx = next((i for i, a in enumerate(agents) if a.id == agent_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        updated = payload.model_copy(update={"id": agent_id})
        agents[idx] = updated
        save_agents(agents)
        return updated

    @app.delete("/api/agents/{agent_id}")
    async def delete_single_agent(agent_id: str) -> dict[str, bool]:
        agents = load_agents()
        remaining = [a for a in agents if a.id != agent_id]
        if len(remaining) == len(agents):
            raise HTTPException(status_code=404, detail="Agent not found")
        save_agents(remaining)
        folder = DATA_DIR / "agent_files" / "".join(ch for ch in agent_id if ch.isalnum() or ch in ("-", "_"))
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        return {"deleted": True}

    @app.get("/api/agents/{agent_id}/files")
    async def get_agent_files(agent_id: str) -> list[AttachedFile]:
        return list_agent_files(agent_id)

    @app.post("/api/agents/{agent_id}/files")
    async def upload_agent_file(agent_id: str, payload: UploadBase64Request) -> AttachedFile:
        agents = load_agents()
        agent = next((a for a in agents if a.id == agent_id), None)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        try:
            data, detected_mime = decode_base64_payload(payload.data_base64)
            target_dir = resolve_agent_files_dir(agent_id)
            rec = save_bytes_to_dir(
                target_dir,
                payload.name,
                data,
                explicit_mime=payload.mime_type or detected_mime,
                source=payload.source,
            )
        except ValueError as exc:
            raise HTTPException(status_code=413 if "limit" in str(exc).lower() else 400, detail=str(exc)) from exc
        if rec.name not in agent.reference_file_ids:
            agent.reference_file_ids.append(rec.name)
            save_agents(agents)
        return rec

    @app.delete("/api/agents/{agent_id}/files/{file_id}")
    async def delete_agent_file(agent_id: str, file_id: str) -> dict[str, bool]:
        agents = load_agents()
        agent = next((a for a in agents if a.id == agent_id), None)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        folder = resolve_agent_files_dir(agent_id)
        candidate = folder / file_id
        if not is_safe_agent_file(candidate, agent_id):
            raise HTTPException(status_code=400, detail="Invalid file path")
        deleted = False
        if candidate.is_file():
            candidate.unlink()
            deleted = True
        agent.reference_file_ids = [rid for rid in agent.reference_file_ids if rid != file_id]
        save_agents(agents)
        return {"deleted": deleted}

    @app.post("/api/agents/reset")
    async def reset_agents() -> list[AgentProfile]:
        return save_agents(default_agents())

    @app.get("/api/opencode/models")
    async def list_opencode_models() -> dict[str, Any]:
        settings = load_settings()
        models = await adapter_registry.opencode.list_models(settings)
        return {"models": models}

    @app.get("/api/models/catalog")
    async def get_model_catalog() -> dict[str, list[str]]:
        settings = load_settings()
        return await build_model_catalog(adapter_registry, settings)

    @app.post("/api/test-provider")
    async def test_provider(payload: TestProviderRequest) -> dict[str, Any]:
        settings = load_settings()
        return await test_provider_connection(payload, adapter_registry, settings)

    @app.post("/api/detect-key")
    async def detect_key(payload: DetectKeyRequest) -> dict[str, Any]:
        return detect_api_key_provider(payload.api_key)

    @app.post("/api/open-external")
    async def open_external(payload: OpenExternalRequest) -> dict[str, Any]:
        url = (payload.url or "").strip()
        if not (url.startswith("https://") or url.startswith("http://")):
            raise HTTPException(status_code=400, detail="Only http/https URLs are allowed")
        ok = await asyncio.to_thread(webbrowser.open, url)
        return {"ok": bool(ok), "url": url}

    @app.get("/api/workspace/check")
    async def check_workspace(path: str = "") -> dict[str, Any]:
        candidate = path.strip()
        exists = bool(candidate and Path(candidate).is_dir())
        return {"path": candidate, "exists": exists}

    @app.post("/api/workspace/browse")
    async def browse_workspace() -> dict[str, str]:
        settings = load_settings()
        window = getattr(app.state, "webview_window", None)
        if window is not None:
            try:
                import webview  # type: ignore

                chosen = await asyncio.to_thread(
                    window.create_file_dialog,
                    webview.FileDialog.FOLDER,
                    directory=settings.workspace_dir or "",
                )
                if chosen:
                    return {"path": str(chosen[0])}
                return {"path": ""}
            except Exception:
                pass
        chosen_path = await asyncio.to_thread(pick_folder_dialog_sync, settings.workspace_dir)
        return {"path": chosen_path}

    @app.get("/api/sessions")
    async def list_sessions() -> list[dict[str, Any]]:
        return session_store.list_sessions()

    @app.post("/api/sessions")
    async def create_session(payload: dict[str, Any]) -> Any:
        settings = load_settings()
        title = str(payload.get("title") or "New Collaboration")
        workspace = str(payload.get("workspace_dir") or settings.workspace_dir)
        mode = payload.get("mode") or "council"
        return session_store.create_session(title=title, workspace_dir=workspace, mode=mode)

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> Any:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        return rec

    @app.patch("/api/sessions/{session_id}")
    async def rename_session(session_id: str, payload: RenameSessionRequest) -> Any:
        rec = session_store.rename_session(session_id, payload.title)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        return rec

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> dict[str, bool]:
        return {"deleted": session_store.delete_session(session_id)}

    # ── Session File Tray & OpenCode / Antigravity Handoff ──────────────────

    @app.get("/api/sessions/{session_id}/files")
    async def list_session_files(session_id: str) -> list[AttachedFile]:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        return rec.files

    @app.post("/api/sessions/{session_id}/files")
    async def upload_session_file(session_id: str, payload: UploadBase64Request) -> AttachedFile:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        settings = load_settings()
        ws = rec.workspace_dir or settings.workspace_dir
        target_dir, _ = resolve_session_upload_dir(session_id, ws)
        existing_bytes = sum(f.size_bytes for f in rec.files)
        try:
            data, detected_mime = decode_base64_payload(payload.data_base64)
            att = save_bytes_to_dir(
                target_dir,
                payload.name,
                data,
                explicit_mime=payload.mime_type or detected_mime,
                source=payload.source,
                workspace_dir=ws,
                existing_session_bytes=existing_bytes,
            )
        except ValueError as exc:
            msg = str(exc)
            raise HTTPException(status_code=413 if "limit" in msg.lower() else 400, detail=msg) from exc
        rec.files.append(att)
        session_store.save_session(rec)
        return att

    @app.post("/api/sessions/{session_id}/files/pick")
    async def pick_session_files(session_id: str) -> dict[str, Any]:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        settings = load_settings()
        ws = rec.workspace_dir or settings.workspace_dir

        picked: list[str] = []
        window = getattr(app.state, "webview_window", None)
        if window is not None:
            try:
                import webview  # type: ignore

                chosen = await asyncio.to_thread(
                    window.create_file_dialog,
                    webview.FileDialog.OPEN,
                    directory=ws or "",
                    allow_multiple=True,
                )
                if chosen:
                    picked = [str(p) for p in (chosen if isinstance(chosen, (list, tuple)) else [chosen])]
            except Exception:
                picked = []
        if not picked and window is None:
            picked = await asyncio.to_thread(pick_files_dialog_sync, ws)

        if not picked:
            return {"added": [], "files": [f.model_dump() for f in rec.files]}

        target_dir, _ = resolve_session_upload_dir(session_id, ws)
        added: list[AttachedFile] = []
        existing_bytes = sum(f.size_bytes for f in rec.files)
        for src in picked:
            try:
                att = await asyncio.to_thread(
                    copy_local_file_to_dir,
                    target_dir,
                    src,
                    "picker",
                    ws,
                    existing_bytes,
                )
                existing_bytes += att.size_bytes
                rec.files.append(att)
                added.append(att)
            except ValueError as exc:
                raise HTTPException(status_code=413 if "limit" in str(exc).lower() else 400, detail=str(exc)) from exc
        session_store.save_session(rec)
        return {"added": [a.model_dump() for a in added], "files": [f.model_dump() for f in rec.files]}

    @app.get("/api/sessions/{session_id}/files/{file_id}/preview")
    async def preview_session_file(session_id: str, file_id: str) -> Any:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        att = next((f for f in rec.files if f.id == file_id), None)
        if not att:
            raise HTTPException(status_code=404, detail="File not found")
        settings = load_settings()
        ws = rec.workspace_dir or settings.workspace_dir
        p = Path(att.path)
        if not is_safe_session_file(p, session_id, ws) or not p.is_file():
            raise HTTPException(status_code=404, detail="File unavailable")
        if att.is_image:
            return FileResponse(p, media_type=att.mime_type)
        try:
            return read_text_preview(att)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Preview unavailable: {exc}") from exc

    @app.delete("/api/sessions/{session_id}/files/{file_id}")
    async def remove_session_file(session_id: str, file_id: str) -> dict[str, Any]:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        att = next((f for f in rec.files if f.id == file_id), None)
        if not att:
            raise HTTPException(status_code=404, detail="File not found")
        settings = load_settings()
        ws = rec.workspace_dir or settings.workspace_dir
        try:
            delete_staged_file(att, session_id, ws)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        rec.files = [f for f in rec.files if f.id != file_id]
        session_store.save_session(rec)
        return {"deleted": True, "files": [f.model_dump() for f in rec.files]}

    @app.post("/api/sessions/{session_id}/files/handoff")
    async def handoff_session_files(session_id: str, payload: HandoffRequest) -> dict[str, Any]:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        settings = load_settings()
        ws = rec.workspace_dir or settings.workspace_dir
        selected = (
            [f for f in rec.files if f.id in set(payload.file_ids)]
            if payload.file_ids
            else list(rec.files)
        )
        folder, _ = resolve_session_upload_dir(session_id, ws)

        if payload.target == "folder":
            opened = await asyncio.to_thread(open_folder_in_explorer, str(folder))
            return {"ok": opened, "folder": str(folder), "files": [f.path for f in selected]}

        info = build_handoff_payload(
            target=payload.target,
            files=selected,
            prompt=payload.prompt,
            workspace_dir=ws,
            opencode_bin=settings.opencode_bin,
            agy_bin=settings.agy_bin,
        )
        text_for_clip = info["command"] if (payload.target == "opencode" and info["command"]) else info["brief"]
        try:
            if jarvis.driver.available and text_for_clip:
                await asyncio.to_thread(jarvis.driver.clipboard_set, text_for_clip)
                info["copied"] = True
            else:
                info["copied"] = False
        except Exception:
            info["copied"] = False

        if payload.target == "opencode" and payload.launch and info["command"]:
            info["launched"] = await asyncio.to_thread(launch_opencode_terminal, ws, info["command"])
        elif payload.target == "antigravity" and payload.launch:
            info["opened_folder"] = await asyncio.to_thread(open_folder_in_explorer, str(folder))
        return {"ok": True, "folder": str(folder), **info}

    # ── SSE Helper ──────────────────────────────────────────────────────────

    def _stream_sse(work_coro_factory) -> StreamingResponse:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _emit(event: dict[str, Any]) -> None:
            await queue.put(event)

        async def _runner() -> None:
            try:
                await work_coro_factory(_emit)
            except Exception as exc:
                await _emit({"type": "error", "error": str(exc)})
            finally:
                await queue.put(None)

        runner_task = asyncio.create_task(_runner())

        async def _sse_generator():
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield f"data: {json.dumps(item)}\n\n"
            finally:
                if not runner_task.done():
                    runner_task.cancel()

        return StreamingResponse(_sse_generator(), media_type="text/event-stream")

    @app.get("/api/sessions/{session_id}/export")
    async def export_session(session_id: str) -> PlainTextResponse:
        md = session_store.export_markdown(session_id)
        if md is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return PlainTextResponse(
            md,
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="collab-{session_id}.md"'},
        )

    @app.post("/api/sessions/{session_id}/export-save")
    async def export_session_save(session_id: str) -> dict[str, Any]:
        md = session_store.export_markdown(session_id)
        if md is None:
            raise HTTPException(status_code=404, detail="Session not found")
        window = getattr(app.state, "webview_window", None)
        if window is not None:
            try:
                import webview  # type: ignore

                chosen = await asyncio.to_thread(
                    window.create_file_dialog,
                    webview.FileDialog.SAVE,
                    save_filename=f"collab-{session_id}.md",
                    file_types=("Markdown Files (*.md)", "All Files (*.*)"),
                )
                if not chosen:
                    return {"saved": False, "cancelled": True}
                dest = Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
                dest.write_text(md, encoding="utf-8")
                return {"saved": True, "path": str(dest)}
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Save failed: {exc}") from exc
        return {"saved": False, "cancelled": False, "fallback_url": f"/api/sessions/{session_id}/export"}

    @app.post("/api/collaborate")
    async def collaborate_stream(req: RunRequest) -> StreamingResponse:
        settings = load_settings()
        agents = load_agents()
        session = session_store.get_session(req.session_id) if req.session_id else None
        if not session:
            session = session_store.create_session(
                title=req.prompt[:60].strip(),
                workspace_dir=req.workspace_dir or settings.workspace_dir,
                mode=req.mode,
            )

        async def _work(_emit) -> None:
            await _emit({"type": "session", "session_id": session.id, "title": session.title})
            entry = await orchestrator.run(req, agents, settings, session, _emit)
            session.mode = req.mode
            if req.workspace_dir:
                session.workspace_dir = req.workspace_dir
            session.messages.append(entry)
            session_store.save_session(session)
            await _emit({"type": "complete", "session_id": session.id, "entry": entry})

        return _stream_sse(_work)

    @app.post("/api/sessions/{session_id}/retry-agent")
    async def retry_agent_stream(session_id: str, payload: RetryAgentRequest) -> StreamingResponse:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        if payload.message_index < 0 or payload.message_index >= len(rec.messages):
            raise HTTPException(status_code=400, detail="Invalid message index")
        settings = load_settings()
        agents = load_agents()
        agent = next((a for a in agents if a.id == payload.agent_id), None)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")

        entry = rec.messages[payload.message_index]
        workspace_dir = rec.workspace_dir or settings.workspace_dir
        phase = entry.get("mode", "turn")
        prior_session = SessionRecord(
            id=rec.id,
            title=rec.title,
            created_at=rec.created_at,
            updated_at=rec.updated_at,
            workspace_dir=rec.workspace_dir,
            mode=rec.mode,
            messages=rec.messages[:payload.message_index],
        )
        history_ctx = _format_history_context(prior_session)

        async def _work(_emit) -> None:
            new_res = await orchestrator.retry_agent(
                agent=agent,
                prompt=entry.get("prompt", ""),
                workspace_dir=workspace_dir,
                settings=settings,
                round_index=payload.round_index,
                auto_approve_tools=payload.auto_approve_tools,
                model_override=payload.model_override,
                emit=_emit,
                phase=phase,
                mode=entry.get("mode", "council"),
                prior_turns=entry.get("turns", []),
                history_context=history_ctx,
            )
            turns = entry.get("turns", [])
            replaced = False
            for idx, existing in enumerate(turns):
                if existing.get("agent_id") == payload.agent_id and existing.get("round_index", 1) == payload.round_index:
                    turns[idx] = new_res.model_dump()
                    replaced = True
                    break
            if not replaced:
                turns.append(new_res.model_dump())
            session_store.save_session(rec)
            await _emit({"type": "complete", "session_id": rec.id, "entry": entry})

        return _stream_sse(_work)

    @app.post("/api/sessions/{session_id}/resynthesize")
    async def resynthesize_stream(session_id: str, payload: ResynthesizeRequest) -> StreamingResponse:
        rec = session_store.get_session(session_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Session not found")
        if payload.message_index < 0 or payload.message_index >= len(rec.messages):
            raise HTTPException(status_code=400, detail="Invalid message index")
        settings = load_settings()
        agents = load_agents()
        agent_map = {a.id: a for a in agents}
        if payload.synthesizer_id not in agent_map:
            raise HTTPException(status_code=404, detail="Synthesizer agent not found")

        entry = rec.messages[payload.message_index]
        turns_models = [AgentTurnResult(**t) for t in entry.get("turns", [])]
        if entry.get("mode") == "debate" and not payload.synthesize_all_rounds and turns_models:
            max_round = max(t.round_index for t in turns_models)
            turns_models = [t for t in turns_models if t.round_index == max_round]

        async def _work(_emit) -> None:
            syn = await orchestrator.resynthesize(
                original_prompt=entry.get("prompt", ""),
                turns=turns_models,
                synth_id=payload.synthesizer_id,
                agent_map=agent_map,
                workspace_dir=rec.workspace_dir or settings.workspace_dir,
                settings=settings,
                emit=_emit,
            )
            entry["synthesis"] = syn.model_dump() if syn else None
            session_store.save_session(rec)
            await _emit({"type": "complete", "session_id": rec.id, "entry": entry})

        return _stream_sse(_work)

    # ── Jarvis Full Desktop Automation Endpoints ────────────────────────────

    @app.get("/api/jarvis/status")
    async def jarvis_status() -> dict[str, Any]:
        settings = load_settings()
        agents = load_agents()
        eligibility = {
            a.id: check_agent_vision_eligibility(a, settings)
            for a in agents
        }
        windows = [w.to_dict() for w in jarvis.driver.list_windows()] if jarvis.driver.available else []
        sw, sh = jarvis.driver.screen_size()
        return {
            "driver_available": bool(jarvis.driver.available),
            "active_run_id": jarvis.active_run_id,
            "screen_size": [sw, sh],
            "windows": windows,
            "eligibility": eligibility,
        }

    @app.post("/api/jarvis/screenshot")
    async def jarvis_screenshot(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not jarvis.driver.available:
            raise HTTPException(status_code=503, detail="Desktop automation is only available on Windows.")
        all_screens = bool((payload or {}).get("all_screens", False))
        auto_hide = bool((payload or {}).get("auto_hide_window", False))
        window = getattr(app.state, "webview_window", None)
        if auto_hide and window is not None:
            try:
                window.minimize()
                await asyncio.sleep(0.28)
            except Exception:
                pass
        try:
            capture = await asyncio.to_thread(jarvis.driver.capture_screen, 1280, all_screens)
            windows = [w.to_dict() for w in jarvis.driver.list_windows()]
        finally:
            if auto_hide and window is not None:
                try:
                    window.restore()
                except Exception:
                    pass
        import base64
        b64 = base64.b64encode(capture.thumb_bytes).decode("ascii")
        return {
            "image_data_url": f"data:image/jpeg;base64,{b64}",
            "physical_width": capture.physical_width,
            "physical_height": capture.physical_height,
            "vision_width": capture.vision_width,
            "vision_height": capture.vision_height,
            "windows": windows,
        }

    @app.get("/api/jarvis/runs/{run_id}/thumbs/{filename}")
    async def jarvis_thumb(run_id: str, filename: str) -> FileResponse:
        safe_rid = "".join(ch for ch in run_id if ch.isalnum() or ch in ("-", "_"))
        safe_name = Path(filename).name
        root = DATA_DIR / "jarvis_runs" / safe_rid
        dest = (root / safe_name).resolve()
        try:
            dest.relative_to(root.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid thumbnail path") from exc
        if not dest.is_file():
            raise HTTPException(status_code=404, detail="Thumbnail not found")
        return FileResponse(dest, media_type="image/jpeg")

    @app.post("/api/jarvis/runs")
    async def start_jarvis_run(req: JarvisRunRequest) -> StreamingResponse:
        if jarvis.active_run_id is not None:
            raise HTTPException(status_code=409, detail="A Jarvis run is already active.")
        settings = load_settings()
        agents = load_agents()
        agent = next((a for a in agents if a.id == req.agent_id), None)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        elig = check_agent_vision_eligibility(agent, settings)
        if not elig["eligible"]:
            raise HTTPException(status_code=400, detail=elig["reason"])

        session = session_store.get_session(req.session_id) if req.session_id else None
        if not session:
            session = session_store.create_session(
                title=f"Jarvis: {req.goal[:50].strip()}",
                workspace_dir=settings.workspace_dir,
                mode="direct",
            )
        attachments = [
            f for f in session.files if (not req.attachment_ids or f.id in set(req.attachment_ids))
        ]
        ws = session.workspace_dir or settings.workspace_dir

        async def _work(_emit) -> None:
            await _emit({"type": "session", "session_id": session.id, "title": session.title})
            summary = await jarvis.run(
                req=req,
                agent=agent,
                settings=settings,
                workspace_dir=ws,
                attachments=attachments,
                emit=_emit,
            )
            session.jarvis_runs.append(summary)
            session_store.save_session(session)

        return _stream_sse(_work)

    @app.post("/api/jarvis/runs/{run_id}/decision")
    async def jarvis_decision(run_id: str, payload: JarvisDecisionRequest) -> dict[str, Any]:
        ok = jarvis.submit_decision(run_id, payload.decision)
        if not ok:
            raise HTTPException(status_code=404, detail="Active Jarvis run not found")
        return {"ok": True, "run_id": run_id, "decision": payload.decision}

    @app.post("/api/jarvis/runs/{run_id}/stop")
    async def jarvis_stop(run_id: str) -> dict[str, Any]:
        if jarvis.active_run_id != run_id:
            return {"ok": False, "active_run_id": jarvis.active_run_id}
        ok = jarvis.stop_active()
        return {"ok": ok, "run_id": run_id}

    return app


app = create_app()
