# Collab Studio Desktop Upgrade & Packaging Plan

> **For agentic workers:** Implementing inline task-by-task with TDD verification and full Windows Desktop packaging (`CollabStudio.exe` + Desktop shortcut).

**Goal:** Complete every upgrade from the 7 user screenshots (live phase banners & clean aborts, full agent/model add-remove-reorder UX, live autocomplete & quick-pick, improved Markdown & card actions, context-aware retries, session/workspace tools, team/role presets, Diff/Comparison view, smart API key auto-detection, background tutorial video integration, elevated UI vibe) and ship a standalone Windows Desktop application via PyWebView + PyInstaller.

**Architecture:** Python FastAPI backend (`app/server.py`, `app/orchestrator.py`, `app/provider_utils.py`, `app/config.py`) serving a single-page glassmorphic HTML/CSS/JS frontend (`app/static/`) wrapped inside a native Windows `pywebview` (Edge WebView2) window (`main.py`), compiled into a standalone Windows executable (`dist/CollabStudio/CollabStudio.exe` or `CollabStudio.exe`) with a Desktop `.lnk` shortcut.

**Tech Stack:** Python 3.14, FastAPI, Uvicorn, Pydantic v2, httpx, google-genai, pywebview 6.2.1, PyInstaller, vanilla ES2022 JS/CSS.

## Global Constraints
- Preserve all existing API routes and JSON formats under `data/` (`settings.json`, `agents.json`, `sessions/*.json`).
- Never use browser `window.prompt()`, `window.confirm()`, `window.alert()`, or `window.open(..., "_blank")` inside WebView2 desktop mode; use in-app modals/toasts and backend native desktop bridges (`/api/open-external`, `/api/workspace/browse`, `/api/sessions/{id}/export-save`).
- Ensure frozen PyInstaller builds resolve bundled read-only static files via `sys._MEIPASS` while keeping `data/` writable and persistent.
- Follow TDD: write failing unit/API tests in `tests/test_orchestrator.py` before implementing backend fixes.

## Review Focus
1. Retrying a Pipeline stage >1 or Debate round >1 must include prior stage/round peer context rather than only the initial user prompt.
2. Aborting an active run, retry, or re-synthesis must cancel streaming cleanly and update unfinished UI cards from `running...` to `stopped`.
3. Pasting a mismatched API key prefix (e.g., `sk-or-v1-...` into Anthropic) must be detected and offer one-click auto-routing to the right provider.
4. `renderInlineMarkdown` must not apply `*`/`**` formatting inside backticked inline `` `code` `` spans.
5. In frozen PyInstaller desktop mode, `app/static/app.ico` must load, external `https://` links must open in the user's real browser, folder selection must not block/crash on a worker thread, and Markdown export must save cleanly to disk.

---

### Task 1: App Icon & PyInstaller-Safe Config/Paths
- **Files:** `app/static/app.ico`, `app/static/app.png`, `app/config.py`, `app/server.py`
- Generate crisp multi-resolution `app/static/app.ico` (16–256px) and `app/static/app.png`.
- Update `app/config.py` and `app/server.py` with `get_bundle_root()` (`sys._MEIPASS` when frozen) and `get_data_dir()` (persistent `data/` in workspace/executable neighbor or `%LOCALAPPDATA%\CollabStudio\data`).

### Task 2: Backend Orchestration, Context-Aware Retry, Provider Key Detection & Desktop Endpoints
- **Files:** `app/models.py`, `app/orchestrator.py`, `app/provider_utils.py`, `app/server.py`, `tests/test_orchestrator.py`
- Write failing tests for:
  - `agent_start` SSE events carrying `total` (`total_rounds` / `total_stages`) for phase banners.
  - `retry_agent_stream` reconstructing Debate round 2+ peer context and Pipeline stage 2+ handoff context.
  - `detect_api_key_provider()` identifying `sk-or-` (OpenRouter), `sk-ant-` (Anthropic), `AIza` (Gemini), `gsk_` (Groq), `sk-` (OpenAI) + `/api/detect-key` endpoint.
  - `/api/open-external` rejecting non-http(s) schemes and opening valid URLs cleanly.
  - `/api/sessions/{id}/export-save` (native Save dialog when WebView window attached, fallback path/payload otherwise).
  - Safe `pick_folder_dialog_sync` using non-thread-crashing PowerShell/subprocess fallback when not in WebView window.
- Implement and verify all tests pass.

### Task 3: Frontend UX Upgrades — Phase Banner, Clean Abort, Markdown Fix, Presets & Diff/Compare View
- **Files:** `app/static/index.html`, `app/static/styles.css`, `app/static/app.js`
- Add in-turn live **Phase Banner** (`Debate Round X/Y`, `Pipeline Stage X/Y`, `Council`, `Synthesizing...`).
- Wire `AbortController` into `retrySingleAgent` and `resynthesizeTurn`; mark aborted `running` cards as `stopped` cleanly.
- Fix `renderInlineMarkdown` backtick protection + add `---` horizontal rule & nested list support.
- Display both **word and character counters** (`12.4s · 340w · 2,140ch`) on completed cards.
- Add **Team / Role Workflow Presets** (*Security Audit*, *Code Review*, *Architecture RFC*, *Root Cause Debug*) with one-click prompt + optional role specialization.
- Add **Compare / Diff View** (`⇄ Compare / Diff` on every multi-agent turn): side-by-side & line-diff comparison between any two turns/rounds/synthesis in the turn.
- Replace all `prompt()`, `confirm()`, `alert()`, and `window.open(..., "_blank")` with in-app modals, inline rename, toast notifications, and `/api/open-external` + native Export Save.

### Task 4: API & Connect Hub + Easy Add/Remove Model Manager + Ambient Video Vibe
- **Files:** `app/static/index.html`, `app/static/styles.css`, `app/static/app.js`
- Add **Universal Smart Key Paste** bar + **Per-input key prefix mismatch detector** + **Provider setup checklist / Free-tier badges** + **.env / CLI snippet ("Give / Export Config")** inside API Hub.
- Enhance **Add / Remove Models Manager**: dedicated visual gallery tab showing added vs available models per provider with one-click `+ Add` and `Remove`, plus clickable quick-pick model selector next to every sidebar agent's model input and `#1 / #2 / #3` stage badges in Pipeline mode.
- Refine glassmorphic cosmic vibe and make the background tutorial video clearly previewable/adjustable (opacity/vibe mode + chapter indicator + full interactive modal).

### Task 5: Native Desktop Window (`main.py`) & PyInstaller Build + Desktop Shortcut
- **Files:** `main.py`, `CollabStudio.spec`, `Start-CollabStudio.bat`, `README.md`
- Wire `app.state.webview_window = window`, window icon, clean exit on close, and `--edge` / `--headless` fallback support.
- Install `pyinstaller` in `.venv`, build standalone Windows desktop app (`dist/CollabStudio/CollabStudio.exe` or `dist/CollabStudio.exe`), create Desktop shortcut (`Collab Studio.lnk`), and verify headless server + desktop binary launch + full pytest suite!
