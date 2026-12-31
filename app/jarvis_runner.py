from __future__ import annotations

import asyncio
import base64
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.config import DATA_DIR
from app.desktop_control import DesktopDriver, ScreenCapture, WindowsDesktopDriver
from app.models import (
    AgentKind,
    AgentProfile,
    AppSettings,
    AttachedFile,
    JarvisAction,
    JarvisRunRequest,
)

EventEmit = Callable[[dict[str, Any]], Awaitable[None]]

JARVIS_SYSTEM_PROMPT = """You are Jarvis, a careful Windows desktop automation operator inside Collab Studio.
You receive:
- The user's goal
- A screenshot of the screen (exact width x height provided)
- A list of visible windows
- Recent action history and any attached workspace files

Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON):
{
  "thought": "brief reasoning of what you see",
  "type": "click|double_click|right_click|move_mouse|drag|scroll|type_text|hotkey|focus_window|launch_app|open_path|clipboard_get|clipboard_set|run_shell|wait|done|ask_user",
  "reason": "short human-readable description of this step",
  "risk": "low|medium|high",
  "params": { ... },
  "message": "summary text when type is done or ask_user"
}

Params by action type:
- click / double_click / right_click / move_mouse: {"x": <int in screenshot px>, "y": <int in screenshot px>}
- drag: {"x1": <int>, "y1": <int>, "x2": <int>, "y2": <int>}
- scroll: {"delta": <int, positive=up, negative=down>, "x": <optional int>, "y": <optional int>}
- type_text: {"text": "<string>"}
- hotkey: {"keys": ["ctrl", "s"]}
- focus_window: {"title": "<partial title>"}
- launch_app: {"target": "<notepad|calc|explorer|vscode|chrome|edge|path>"}
- open_path: {"path": "<file path or https:// URL>"}
- clipboard_set: {"text": "<string>"}
- clipboard_get: {}
- run_shell: {"command": "<powershell command>"}  (ALWAYS high risk!)
- wait: {"seconds": <0.5 to 5>}
- done: {}  (put summary in "message")
- ask_user: {}  (put question in "message")

Rules:
1. Coordinates (x, y) MUST be inside the screenshot dimensions given.
2. Prefer focus_window / launch_app / open_path over fragile blind clicking.
3. Never click destructive buttons (Delete, Format, Send payment, Sign out) without using ask_user first.
4. Keep each step small and verify the result on the next screenshot.
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def enforce_risk_floor(action: JarvisAction) -> JarvisAction:
    """Server-side risk floor so the model can never downgrade dangerous actions."""
    risk = action.risk
    order = {"low": 0, "medium": 1, "high": 2}
    floor = "low"

    if action.type == "run_shell":
        floor = "high"
    elif action.type == "open_path":
        target = str(action.params.get("path", "")).lower().strip()
        if target.endswith((".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi")):
            floor = "high"
        else:
            floor = "medium"
    elif action.type == "hotkey":
        keys = {str(k).strip().lower() for k in action.params.get("keys", [])}
        if ("alt" in keys and "f4" in keys) or ("win" in keys and "r" in keys) or "del" in keys or "delete" in keys:
            floor = "high"
        else:
            floor = "medium"
    elif action.type in {"click", "double_click", "right_click", "drag", "type_text", "launch_app", "clipboard_set"}:
        floor = "medium"
    elif action.type in {"move_mouse", "scroll", "focus_window", "clipboard_get", "wait", "done", "ask_user"}:
        floor = "low"

    if order.get(risk, 1) < order[floor]:
        return action.model_copy(update={"risk": floor})
    return action


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from model output even if wrapped in code fences or brief prose."""
    cleaned = (raw_text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        data = json.loads(cleaned[start:end + 1])
        if isinstance(data, dict):
            return data
    raise ValueError(f"Vision model did not return valid JSON action: {cleaned[:240]}")


class VisionPlanner(Protocol):
    async def plan_next_action(
        self,
        profile: AgentProfile,
        settings: AppSettings,
        capture: ScreenCapture,
        prompt: str,
    ) -> tuple[JarvisAction, str]: ...


class DefaultVisionPlanner:
    """Calls Gemini API, OpenAI/OpenRouter API, Claude API, or Ollama vision directly."""

    async def plan_next_action(
        self,
        profile: AgentProfile,
        settings: AppSettings,
        capture: ScreenCapture,
        prompt: str,
    ) -> tuple[JarvisAction, str]:
        raw = await self._call_provider(profile, settings, capture.png_bytes, prompt)
        parsed = extract_json_object(raw)
        thought = str(parsed.pop("thought", "") or "")
        action = JarvisAction(**parsed)
        return enforce_risk_floor(action), thought

    async def _call_provider(
        self,
        profile: AgentProfile,
        settings: AppSettings,
        png_bytes: bytes,
        prompt: str,
    ) -> str:
        if profile.kind == AgentKind.GEMINI:
            api_key = (profile.extra.get("api_key") or "").strip() or settings.gemini_api_key
            if not api_key:
                raise RuntimeError("Gemini API key is required for Jarvis vision.")
            from google import genai
            from google.genai import types

            model = profile.model or "gemini-2.5-flash"

            def _sync() -> str:
                client = genai.Client(api_key=api_key)
                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        prompt,
                        types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=JARVIS_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        temperature=0.1,
                    ),
                )
                return resp.text or ""

            return await asyncio.wait_for(asyncio.to_thread(_sync), timeout=settings.timeout_seconds)

        if profile.kind == AgentKind.OPENAI_COMPAT:
            base = (profile.extra.get("base_url") or settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
            api_key = (profile.extra.get("api_key") or "").strip()
            if not api_key:
                api_key = settings.openrouter_api_key if "openrouter.ai" in base else (settings.openai_api_key or settings.openrouter_api_key)
            if not api_key and "localhost" not in base and "127.0.0.1" not in base:
                raise RuntimeError("OpenAI / OpenRouter API key is required for Jarvis vision.")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            body = {
                "model": profile.model or "gpt-4o-mini",
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": JARVIS_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        ],
                    },
                ],
            }
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                resp = await client.post(f"{base}/chat/completions", headers=headers, json=body)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Vision API HTTP {resp.status_code}: {resp.text[:300]}")
                choices = resp.json().get("choices") or []
                return ((choices[0].get("message") or {}).get("content") or "") if choices else ""

        if profile.kind == AgentKind.CLAUDE:
            api_key = (profile.extra.get("api_key") or "").strip() or settings.anthropic_api_key
            if not api_key:
                raise RuntimeError("Anthropic API key is required for Jarvis vision (CLI-only Claude has no direct vision API loop).")
            model_map = {
                "sonnet": "claude-sonnet-4-20250514",
                "opus": "claude-opus-4-20250514",
                "haiku": "claude-3-5-haiku-latest",
            }
            model = model_map.get(profile.model or "sonnet", profile.model or "claude-sonnet-4-20250514")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            body = {
                "model": model,
                "max_tokens": 1024,
                "system": JARVIS_SYSTEM_PROMPT,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
            }
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Anthropic vision HTTP {resp.status_code}: {resp.text[:300]}")
                blocks = resp.json().get("content") or []
                return "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")

        if profile.kind == AgentKind.OLLAMA:
            base = (profile.extra.get("base_url") or settings.ollama_url or "http://localhost:11434").rstrip("/")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            body = {
                "model": profile.model or "llama3.2-vision",
                "stream": False,
                "format": "json",
                "messages": [
                    {"role": "system", "content": JARVIS_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt, "images": [b64]},
                ],
            }
            async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
                resp = await client.post(f"{base}/api/chat", json=body)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Ollama vision HTTP {resp.status_code}: {resp.text[:300]}")
                return (resp.json().get("message") or {}).get("content", "")

        raise RuntimeError(
            f"Agent '{profile.name}' ({profile.kind.value}) does not support direct Jarvis vision control. "
            "Select a Gemini API, OpenRouter/OpenAI API, Claude API, or Ollama vision agent."
        )


def _save_thumb(run_id: str, step_idx: int, label: str, thumb_bytes: bytes) -> str:
    folder = DATA_DIR / "jarvis_runs" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"step_{step_idx:02d}_{label}.jpg"
    dest.write_bytes(thumb_bytes)
    return f"/api/jarvis/runs/{run_id}/thumbs/{dest.name}"


def _build_step_prompt(
    goal: str,
    step_idx: int,
    max_steps: int,
    capture: ScreenCapture,
    windows: list[dict[str, Any]],
    history: list[dict[str, Any]],
    attachments: list[AttachedFile],
) -> str:
    win_lines = "\n".join(
        f"- {'[ACTIVE] ' if w.get('is_active') else ''}{w.get('title')}"
        for w in windows[:20]
    ) or "- (none)"
    hist_lines = "\n".join(
        f"- Step {h['step']}: {h['action'].get('type')} ({h['status']}) -> {str(h.get('result', ''))[:160]}"
        for h in history[-8:]
    ) or "- (none yet)"
    file_lines = "\n".join(f"- {f.name}: {f.path}" for f in attachments) or "- (none)"
    return (
        f"Goal: {goal}\n"
        f"Step: {step_idx}/{max_steps}\n"
        f"Screenshot dimensions: {capture.vision_width} x {capture.vision_height} px "
        f"(return click/drag x,y inside this exact range).\n\n"
        f"Visible Windows:\n{win_lines}\n\n"
        f"Attached Files:\n{file_lines}\n\n"
        f"Recent History:\n{hist_lines}\n\n"
        f"Choose the single best next action as JSON."
    )


def _execute_action(driver: DesktopDriver, action: JarvisAction, capture: ScreenCapture, workspace_dir: str) -> str:
    p = action.params
    t = action.type

    def _xy() -> tuple[int, int]:
        return capture.to_physical(float(p.get("x", 0)), float(p.get("y", 0)))

    if t == "move_mouse":
        px, py = _xy()
        driver.move_mouse(px, py)
        return f"Moved mouse to ({px}, {py})"
    if t == "click":
        px, py = _xy()
        btn = str(p.get("button", "left"))
        driver.click(px, py, button=btn, clicks=1)
        return f"Clicked {btn} at ({px}, {py})"
    if t == "double_click":
        px, py = _xy()
        driver.click(px, py, button="left", clicks=2)
        return f"Double-clicked at ({px}, {py})"
    if t == "right_click":
        px, py = _xy()
        driver.click(px, py, button="right", clicks=1)
        return f"Right-clicked at ({px}, {py})"
    if t == "drag":
        x1, y1 = capture.to_physical(float(p.get("x1", 0)), float(p.get("y1", 0)))
        x2, y2 = capture.to_physical(float(p.get("x2", 0)), float(p.get("y2", 0)))
        driver.drag(x1, y1, x2, y2, duration_ms=int(p.get("duration_ms", 250)))
        return f"Dragged ({x1},{y1}) -> ({x2},{y2})"
    if t == "scroll":
        delta = int(p.get("delta", -240))
        if p.get("x") is not None and p.get("y") is not None:
            px, py = _xy()
            driver.scroll(delta, px, py)
            return f"Scrolled {delta} at ({px}, {py})"
        driver.scroll(delta)
        return f"Scrolled {delta}"
    if t == "type_text":
        text = str(p.get("text", ""))
        driver.type_text(text)
        return f"Typed {len(text)} chars"
    if t == "hotkey":
        keys = [str(k) for k in p.get("keys", [])]
        driver.hotkey(keys)
        return f"Pressed {'+'.join(keys)}"
    if t == "focus_window":
        return driver.focus_window(str(p.get("title", "")))
    if t == "launch_app":
        return driver.launch_app(str(p.get("target", "")))
    if t == "open_path":
        return driver.open_path(str(p.get("path", "")))
    if t == "clipboard_get":
        val = driver.clipboard_get()
        return f"Clipboard ({len(val)} chars): {val[:300]}"
    if t == "clipboard_set":
        driver.clipboard_set(str(p.get("text", "")))
        return f"Copied {len(str(p.get('text', '')))} chars to clipboard"
    if t == "run_shell":
        return driver.run_shell(str(p.get("command", "")), cwd=workspace_dir)
    if t == "wait":
        secs = max(0.2, min(5.0, float(p.get("seconds", 1.0))))
        import time
        time.sleep(secs)
        return f"Waited {secs:.1f}s"
    return action.message or t


def _marker_from_action(action: JarvisAction, capture: ScreenCapture) -> dict[str, Any] | None:
    if action.type in {"click", "double_click", "right_click", "move_mouse"}:
        x = float(action.params.get("x", 0))
        y = float(action.params.get("y", 0))
        return {
            "x_pct": max(0.0, min(100.0, (x / max(1, capture.vision_width)) * 100.0)),
            "y_pct": max(0.0, min(100.0, (y / max(1, capture.vision_height)) * 100.0)),
            "label": action.type,
        }
    return None


@dataclass
class _ActiveRun:
    run_id: str
    stop_flag: bool = False
    decision_event: asyncio.Event = field(default_factory=asyncio.Event)
    decision: str = ""


class JarvisRunner:
    def __init__(
        self,
        driver: DesktopDriver | None = None,
        planner: VisionPlanner | None = None,
        window_getter: Callable[[], Any] | None = None,
        hide_delay_seconds: float = 0.28,
        corner_failsafe: bool = True,
    ) -> None:
        self.driver: DesktopDriver = driver or WindowsDesktopDriver()
        self.planner: VisionPlanner = planner or DefaultVisionPlanner()
        self._window_getter = window_getter
        self._hide_delay = hide_delay_seconds
        self._corner_failsafe = corner_failsafe
        self._active: _ActiveRun | None = None

    @property
    def active_run_id(self) -> str | None:
        return self._active.run_id if self._active else None

    def stop_active(self) -> bool:
        if not self._active:
            return False
        self._active.stop_flag = True
        self._active.decision = "stop"
        self._active.decision_event.set()
        self.driver.release_modifiers()
        return True

    def submit_decision(self, run_id: str, decision: str) -> bool:
        if not self._active or self._active.run_id != run_id:
            return False
        self._active.decision = decision
        if decision == "stop":
            self._active.stop_flag = True
        self._active.decision_event.set()
        return True

    def _window_minimize(self) -> None:
        if not self._window_getter:
            return
        win = self._window_getter()
        if win is not None:
            try:
                win.minimize()
            except Exception:
                pass

    def _window_restore(self) -> None:
        if not self._window_getter:
            return
        win = self._window_getter()
        if win is not None:
            try:
                win.restore()
            except Exception:
                pass

    def _check_failsafe(self, active: _ActiveRun, action: JarvisAction | None = None) -> str | None:
        if active.stop_flag:
            return "Stopped by user."
        if self.driver.is_stop_hotkey_pressed():
            return "Emergency stop hotkey (Esc / Ctrl+Alt+Shift+S) detected."
        if self._corner_failsafe:
            cx, cy = self.driver.get_cursor_pos()
            if cx <= 4 and cy <= 4:
                if action is None or (
                    float(action.params.get("x", 999)) > 10 or float(action.params.get("y", 999)) > 10
                ):
                    return "Top-left corner fail-safe triggered."
        return None

    async def run(
        self,
        req: JarvisRunRequest,
        agent: AgentProfile,
        settings: AppSettings,
        workspace_dir: str,
        attachments: list[AttachedFile],
        emit: EventEmit,
    ) -> dict[str, Any]:
        if self._active is not None:
            raise RuntimeError("A Jarvis desktop run is already active. Stop it before starting a new one.")

        run_id = uuid.uuid4().hex[:10]
        active = _ActiveRun(run_id=run_id)
        self._active = active
        steps: list[dict[str, Any]] = []
        status = "completed"
        final_message = ""
        minimized = False

        await emit({
            "type": "jarvis_started",
            "run_id": run_id,
            "goal": req.goal,
            "agent_id": agent.id,
            "agent_name": agent.name,
            "execution_mode": req.execution_mode,
            "max_steps": req.max_steps,
        })

        try:
            for step_idx in range(1, req.max_steps + 1):
                reason = self._check_failsafe(active)
                if reason:
                    status = "stopped"
                    final_message = reason
                    await emit({"type": "jarvis_stopped", "run_id": run_id, "reason": reason})
                    break

                if req.auto_hide_window and not minimized:
                    self._window_minimize()
                    minimized = True
                    await asyncio.sleep(self._hide_delay)

                capture = await asyncio.to_thread(
                    self.driver.capture_screen, 1280, req.all_screens
                )
                windows = [w.to_dict() for w in self.driver.list_windows()]
                before_thumb = _save_thumb(run_id, step_idx, "before", capture.thumb_bytes)

                await emit({
                    "type": "jarvis_screenshot",
                    "run_id": run_id,
                    "step": step_idx,
                    "thumb_url": before_thumb,
                    "vision_width": capture.vision_width,
                    "vision_height": capture.vision_height,
                    "windows": windows,
                })

                prompt = _build_step_prompt(
                    req.goal, step_idx, req.max_steps, capture, windows, steps, attachments
                )
                try:
                    action, thought = await self.planner.plan_next_action(agent, settings, capture, prompt)
                except Exception as exc:
                    status = "error"
                    final_message = str(exc)
                    await emit({"type": "jarvis_error", "run_id": run_id, "step": step_idx, "error": str(exc)})
                    break

                action = enforce_risk_floor(action)
                marker = _marker_from_action(action, capture)

                if action.type in {"done", "ask_user"}:
                    if minimized:
                        self._window_restore()
                        minimized = False
                    step_rec = {
                        "step": step_idx,
                        "thought": thought,
                        "action": action.model_dump(),
                        "status": "done" if action.type == "done" else "awaiting_user",
                        "result": action.message,
                        "thumb_url": before_thumb,
                        "marker": marker,
                    }
                    steps.append(step_rec)
                    status = "completed" if action.type == "done" else "needs_input"
                    final_message = action.message or action.reason
                    await emit({"type": "jarvis_action_result", "run_id": run_id, **step_rec})
                    break

                needs_approval = (
                    req.execution_mode == "step"
                    or (action.risk == "high" and not req.allow_high_risk)
                )

                if needs_approval:
                    if minimized:
                        self._window_restore()
                        minimized = False
                    active.decision = ""
                    active.decision_event.clear()

                await emit({
                    "type": "jarvis_action_pending",
                    "run_id": run_id,
                    "step": step_idx,
                    "thought": thought,
                    "action": action.model_dump(),
                    "needs_approval": needs_approval,
                    "thumb_url": before_thumb,
                    "marker": marker,
                })

                if needs_approval:
                    await active.decision_event.wait()
                    if active.decision == "stop" or active.stop_flag:
                        status = "stopped"
                        final_message = "Stopped by user before executing step."
                        steps.append({
                            "step": step_idx,
                            "thought": thought,
                            "action": action.model_dump(),
                            "status": "stopped",
                            "result": final_message,
                            "thumb_url": before_thumb,
                            "marker": marker,
                        })
                        await emit({"type": "jarvis_stopped", "run_id": run_id, "reason": final_message})
                        break
                    if active.decision == "skip":
                        skip_rec = {
                            "step": step_idx,
                            "thought": thought,
                            "action": action.model_dump(),
                            "status": "skipped",
                            "result": "Skipped by user.",
                            "thumb_url": before_thumb,
                            "marker": marker,
                        }
                        steps.append(skip_rec)
                        await emit({"type": "jarvis_action_result", "run_id": run_id, **skip_rec})
                        continue
                    if req.auto_hide_window:
                        self._window_minimize()
                        minimized = True
                        await asyncio.sleep(self._hide_delay)

                reason = self._check_failsafe(active, action)
                if reason:
                    status = "stopped"
                    final_message = reason
                    await emit({"type": "jarvis_stopped", "run_id": run_id, "reason": reason})
                    break

                try:
                    exec_msg = await asyncio.to_thread(
                        _execute_action, self.driver, action, capture, workspace_dir
                    )
                    step_status = "ok"
                except Exception as exc:
                    exec_msg = f"Action failed: {exc}"
                    step_status = "error"

                step_rec = {
                    "step": step_idx,
                    "thought": thought,
                    "action": action.model_dump(),
                    "status": step_status,
                    "result": exec_msg,
                    "thumb_url": before_thumb,
                    "marker": marker,
                }
                steps.append(step_rec)
                await emit({"type": "jarvis_action_result", "run_id": run_id, **step_rec})

                if step_idx == req.max_steps:
                    status = "max_steps"
                    final_message = f"Reached max steps limit ({req.max_steps})."
        except asyncio.CancelledError:
            status = "stopped"
            final_message = "Run cancelled."
            self.driver.release_modifiers()
            raise
        finally:
            self.driver.release_modifiers()
            if minimized:
                self._window_restore()
            self._active = None

        summary = {
            "run_id": run_id,
            "timestamp": _now_iso(),
            "goal": req.goal,
            "agent_id": agent.id,
            "agent_name": agent.name,
            "execution_mode": req.execution_mode,
            "status": status,
            "final_message": final_message,
            "steps": steps,
        }
        await emit({"type": "jarvis_done", **summary})
        return summary
