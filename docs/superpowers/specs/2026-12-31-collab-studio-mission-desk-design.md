# Collab Studio — "Mission Desk" Redesign, Agent Builder, File Bridge & Jarvis Desktop Automation Design

**Date:** 2026-12-31
**Project:** `collab-studio` (repo root)
**Desktop Shortcut:** `Collab Studio.lnk` → `dist\desktop\CollabStudio\CollabStudio.exe`
**Chosen Approach:** Approach A — Upgraded Native Stack (FastAPI + PyWebView + Vanilla ES2022) + Built-in Vision Jarvis Loop

---

## 1. Intent & Why

Collab Studio currently wraps a working multi-agent backend (OpenCode, Claude Code, Gemini/Antigravity, OpenAI-compatible/OpenRouter, Ollama) inside a UI that closely mirrors Google Antigravity's marketing landing page (magnetic particle canvas, "Collaborate without gravity" hero, looping background video, floating dock). It also lacks file uploads, has no desktop app-control layer, tucks agent creation behind a secondary modal, and allows misconfigured API keys (such as `export ...` shell lines or OpenRouter keys inside Gemini/Ollama slots) to fail silently at runtime.

The user wants to:
1. Replace the UI with a **simple, unique, and attractive** layout that explicitly improves on the flaws of competing multi-model and multi-agent tools.
2. Make it easy to **add custom AI agents** to the app.
3. Add **Jarvis-style full desktop automation** (screen capture + mouse/keyboard + window/app control).
4. Work seamlessly in collaboration with **OpenCode** and **Antigravity** for **easy file upload and handoff**.
5. Have a **terminal one-liner** to install/download Collab Studio on a laptop.

---

## 2. Competitor Flaws → Design Improvements

| Competitor Category | Real-World Flaws | Collab Studio "Mission Desk" Fix |
| :--- | :--- | :--- |
| **Open WebUI / LibreChat / LangGraph Studio** | Heavy Docker/database setup, complex YAML/env configuration, cluttered settings menus | Zero-Docker single-window native `.exe` using existing JSON persistence and guided UI validation |
| **Cherry Studio / Msty / TypingMind** | Feature-dense menus, paywalls/closed ecosystems (TypingMind/Msty), focused on side-by-side chat instead of orchestrated teams | Free/local-first, calm 3-zone workspace with visual **Council / Pipeline / Debate / Direct / Jarvis** orchestration and inline Diff/Compare |
| **ChatHub** | Cramped browser popup/sidebar real estate, weak local file & workspace handling | Dedicated full-window canvas with a persistent drag-and-drop **File Tray** and workspace path bridge |
| **AutoGen Studio / CrewAI UI** | Opaque "black box" loops, runaway token/step burn, fragile plain-text secret handling, weak cancel controls | Visual **Stage Flow Ribbon**, live per-agent timer + word/char count, **Stop / Esc** kill-switch, step-approval gate, and **Key Hygiene Auto-Repair** (redacted diagnostics, never echoes secrets) |

---

## 3. Goals, Non-Goals & Anti-Goals

### Goals
- Replace the landing-page-style UI with a calm, distinctive, dual-polarity (Warm Paper / Deep Graphite + Teal/Amber signal accents) **3-zone Mission Desk** layout.
- Provide a prominent **+ New Agent** wizard with templates, custom persona/role, provider/model selection (with vision indicator), optional reference files, and a **Desktop Control (Jarvis)** permission toggle.
- Implement a **native Windows Vision Jarvis engine** (`app/desktop_control.py` + `app/jarvis_runner.py`) supporting screen capture, DPI-aware mouse/keyboard input, window listing/focus, app launching, clipboard, file opening, and risk-gated shell actions—backed by Step-Confirm default mode, high-risk pauses, `max_steps`, **Stop**, **global Esc/hotkey**, and **top-left corner fail-safe**.
- Implement a persistent **File Tray** (drag-and-drop anywhere, attach button, `Ctrl+V` clipboard image paste, native PyWebView file picker) that stages files per session, sends real attachments to **OpenCode** (`-f`), **Gemini/Antigravity** (multimodal bytes + bounded text extract + paths), **Claude**, and **OpenAI-compatible** models, and adds 1-click **Send to OpenCode / Antigravity** handoff actions.
- Add **Config Hygiene Diagnostics** detecting malformed/mismatched keys in `settings.json` and `agents.json` without exposing secret values, offering 1-click Clear or Move-to-Provider fixes.
- Ship a self-contained **`install.ps1`** (working locally today + parameterized for GitHub Releases once hosted) and **`scripts/publish_release.ps1`**, and rebuild `dist\desktop\CollabStudio\CollabStudio.exe` + update Desktop shortcut.

### Non-Goals
- No Windows UI Automation accessibility tree (`pywinauto`/`comtypes`) integration or `OpenJarvis` runtime coupling (Approach B was not selected).
- No Electron/React rewrite (Approach C was not selected).
- No cloud backend, user accounts, or cross-device sync server.
- No automatic pushing to GitHub (no repo URL or `gh` CLI exists on this laptop).
- No modification of the user's real API keys silently without explicit user click in the UI.

### Anti-Goals
- Never mimic Google Antigravity's landing-page marketing layout, particle ring canvas, or looping ambient background video.
- Never allow unguarded autonomous desktop clicks/shell commands with no kill-switch or approval gate.
- Never print, log, export, or return full API key strings in health checks, diagnostics, toasts, or docs.
- Never use browser `alert()`, `confirm()`, `prompt()`, or `window.open(..., "_blank")` inside PyWebView.
- Never break loading of existing `data/sessions/*.json`, `data/agents.json`, or `data/settings.json`.

---

## 4. Constraints

- **Platform & Runtime:** Windows 11, Python `3.14.7` in `.venv`, `fastapi 0.165.2`, `uvicorn 0.56.0`, `pydantic 2.14.4`, `httpx 0.29.0`, `google-genai 3.7.0`, `pillow 11.3.0`, `pywebview 6.2.1` (Edge WebView2), `pyinstaller 6.22.3`, `pytest 9.2.0`.
- **Zero Extra Native C-Wheels:** Implement Windows automation using Python stdlib `ctypes` (`user32`, `gdi32`, `shcore`, `kernel32`) + already-installed `Pillow` (`ImageGrab`), avoiding fragile native installs on Python 3.14.
- **Verified Local CLIs:**
  - `opencode-cli.exe` (`settings.opencode_bin`) supports `run --standalone --format json --file <path> --model <id> [--auto] <prompt>`.
  - `claude.exe` is on `PATH` (auto-detected from `%USERPROFILE%\.local\bin\claude.exe` or `PATH`).
  - `agy` CLI is not currently installed (`settings.agy_bin` is empty); Antigravity collaboration works via Gemini API multimodal input + copyable brief / staged uploads folder handoff, and auto-activates `agy` CLI if the user configures a binary path later.
- **Packaging:** `build_desktop.ps1` uses PyInstaller `--onedir --windowed` and writes `dist\desktop\CollabStudio\CollabStudio.exe`. Bundled static assets must resolve via `get_bundle_root()`; writable data must stay in `get_data_dir()`.
- **No Git Repository:** `collab-studio` is not currently a Git repo; do not claim a public download URL exists until the user publishes a repo/release.

---

## 5. Approaches Considered

- **Approach A (Selected): Upgraded Native Stack + Built-in Vision Jarvis Loop.** Keeps the working FastAPI + PyWebView + PyInstaller pipeline, replaces the UI with a clean 3-zone Mission Desk, adds `ctypes`+`Pillow` Windows vision automation with strict safety gates, adds per-session File Tray + `-f` OpenCode/multimodal Antigravity bridge, upgrades the Agent Builder, and ships `install.ps1`. *Why picked:* Fastest, lightest, zero extra C-wheel risk on Python 3.14, directly solves competitor bloat complaints.
- **Approach B: Approach A + `pywinauto` UI Automation Tree & `OpenJarvis` Bridge.** Adds accessibility-tree targeting and connects local `OpenJarvis`. *Trade-off rejected:* Heavier dependency/PyInstaller risk on Python 3.14 and extra Ollama/OpenJarvis setup burden.
- **Approach C: Full Electron + React Rewrite.** *Trade-off rejected:* Discards working backend/packaging/tests and inflates RAM usage (a major flaw users complain about in desktop AI apps).

---

## 6. Architecture & Detailed Design

### 6.1 Visual System & Layout ("Mission Desk")

- **Aesthetic:** Crisp, editorial workspace inspired by precision instruments—NO glowing particle rings, NO marketing hero, NO looping backdrop video.
  - **Light polarity ("Warm Paper", default or toggleable):** warm stone background (`#f5f3ef`), elevated pure paper cards (`#ffffff`), crisp hairline borders (`#e4dfd7`), charcoal ink (`#19191b`), deep teal primary signal (`#0f766e`), amber warning/review accent (`#d97706`).
  - **Dark polarity ("Deep Graphite"):** matte slate-graphite canvas (`#111317`), layered cards (`#181b21`), hairline borders (`rgba(255,255,255,0.09)`), off-white ink (`#eceef2`), crisp cyan-teal accent (`#2dd4bf`), warm amber accent (`#f59e0b`).
  - Preserves user preference in `settings.ui_polarity` (`"light"` / `"dark"`). Existing `light_theme`/`light_intensity`/`bg_video_*` fields remain accepted in `AppSettings` for backward compatibility without breaking old `settings.json` files.
- **3-Zone Shell (Desktop `1420×900`, gracefully responsive down to `960×640`):**
  1. **Left Navigation Rail (68px icons+labels):** `Studio`, `Agents`, `Jarvis`, `Files`, `Keys`, plus bottom `+ New`, `Guide`, and `Theme` toggle. Active state uses a clean left teal indicator bar.
  2. **Top Context Bar (52px):** Session title (click to rename inline), Mode selector (`Council`, `Pipeline`, `Debate`, `Direct`, plus a quick `Jarvis` launcher button that switches to the Jarvis view without altering `CollaborationMode`), Workspace folder chip (status dot + click to browse), `Export MD`, live Run/Stop pill, and Context Drawer toggle.
  3. **Center Stage (`flex: 1`):**
     - *Empty Studio State:* Clean **Workspace Readiness Strip** (live provider pills + **Fix** banner if any malformed key/agent entry is found), 3 compact **Starter Workflow Cards** (Research Council, File Audit Pipeline, Jarvis App Task), and a quick **Drop Files Here** hint.
     - *Active Collaboration View:* Sticky **Stage Flow Ribbon** showing live visual node order (`[Stage 1 ●] → [Stage 2 ◐] → [Synth ○]`, or parallel fan-out / debate round pills / Jarvis step counter), followed by turn cards featuring elapsed timer, word/char count, streaming Markdown with copyable code blocks, retry, collapse, and Side-by-Side / Line-Diff comparison workbench.
     - *Dedicated Jarvis View (when Rail = `Jarvis` or Mode = `Jarvis`):* Split focus view showing **Latest Screen Capture** (with click-point crosshair marker overlaid on the exact target coordinates before approval!), **Action Approval Card** (`Approve`, `Skip`, `Stop`, reason + risk badge + coordinates/params), **Execution Mode** (`Step-by-step` vs `Auto low/medium` + `Max steps` + `Allow high-risk`), and live chronological **Action Timeline** with thumbnails.
     - *Dedicated Agents View (when Rail = `Agents`):* Visual cards for all configured agents (status dot, provider/model, vision/desktop/file badges, enable toggle, stage reorder ↑/↓, Edit, Duplicate, Delete) + prominent **`+ Create AI Agent`** CTA + preset template strip.
     - *Dedicated Keys & Diagnostics View (when Rail = `Keys`):* Redacted **Config Hygiene Audit** banner (flags shell commands like `export ...`, wrong key prefix for provider, empty required model), Smart Key Paste auto-detector, clean provider cards with Test Connection + Get Key ↗, and `.env` snippet copy.
  4. **Collapsible Right Context Drawer (320px on wide screens, slide-over on narrow):** Tabs for **Files** (current session File Tray + quick handoff buttons), **Sessions** (search, rename, delete, reopen), and **Quick Agents** (checkbox roster + drag/reorder).
  5. **Docked Bottom Composer:** Full-window drag-and-drop overlay when dragging files; top strip of staged **Attachment Chips** (thumbnail for images, icon + size for docs/code, `×` remove); compact controls row (`Attach`, `Paste Img`, `Synth`, `Rounds`, `Auto-tools`, `Roles`, inline agent chips, `+ New Agent`); prompt textarea (`Ctrl+Enter` to run) with contextual CTA (`Run Council` / `Run Pipeline` / `Run Debate` / `Send Direct` / `Launch Jarvis`) and prominent **Stop** button while active.
- **Video Walkthrough Modal:** Retained only as an optional modal opened via Rail `Guide` button (no looping video behind the main workspace).

---

### 6.2 File Upload & OpenCode / Antigravity Bridge (`app/uploads.py`)

- **New Model (`app/models.py`):**
  ```python
  class AttachedFile(BaseModel):
      id: str
      name: str
      path: str
      rel_path: str = ""
      mime_type: str = "application/octet-stream"
      size_bytes: int = 0
      sha256_short: str = ""
      created_at: str
      source: Literal["upload", "paste", "picker", "screenshot"] = "upload"
      is_image: bool = False
      is_text: bool = False
  ```
  - Add `files: list[AttachedFile] = Field(default_factory=list)` and `jarvis_runs: list[dict[str, Any]] = Field(default_factory=list)` to `SessionRecord` (both backward-compatible defaults `[]`). **[Design call]** Keep `CollaborationMode` unchanged (`council`, `pipeline`, `debate`, `direct`) so `/api/collaborate`, `/retry-agent`, `/resynthesize`, and existing session JSON files never break; `SessionStore.export_markdown()` renders `jarvis_runs` cleanly in a dedicated section.
  - Add `attachment_ids: list[str] = Field(default_factory=list)` to `RunRequest` (when empty, defaults to `[]` or frontend sends all staged session file IDs explicitly).
  - Also support `reference_file_ids: list[str] = Field(default_factory=list)` on `AgentProfile` for persistent per-agent reference files stored under `DATA_DIR/agent_files/<agent_id>/`.
- **Storage Rules:**
  - Preferred staging root: `<session.workspace_dir>/.collab_uploads/<session_id>/` so OpenCode and Antigravity can access files via workspace-relative paths directly.
  - Fallback root if workspace is unset or unwritable: `DATA_DIR/uploads/<session_id>/`.
  - Filename sanitization strips path separators/traversal (`..`, drive letters, control chars); collisions append `_2`, `_3`, etc.
  - Size limits: default 25 MB per file, 100 MB per session; reject oversized uploads cleanly with HTTP 413 and readable toast.
- **Endpoints (`app/server.py`):**
  - `GET /api/sessions/{session_id}/files` → list `AttachedFile`
  - `POST /api/sessions/{session_id}/files` → multipart upload (`file`) OR JSON base64 paste (`{ name, mime_type, data_base64, source }`)
  - `POST /api/sessions/{session_id}/files/pick` → opens native PyWebView `FileDialog.OPEN` (multiple selection allowed) with PowerShell `OpenFileDialog` fallback when not inside PyWebView; stages selected files cleanly
  - `GET /api/sessions/{session_id}/files/{file_id}/preview` → serves image bytes directly (for thumbnails) or truncated UTF-8 text preview JSON (`{ preview, truncated, size_bytes }`)
  - `DELETE /api/sessions/{session_id}/files/{file_id}` → removes file on disk (safely constrained inside staging root!) and from `session.files`
  - `POST /api/sessions/{session_id}/files/handoff` → `{ target: "opencode" | "antigravity" | "folder" | "clipboard", prompt?: str, file_ids?: list[str] }`:
    - `folder`: opens the session's `.collab_uploads/<session_id>/` folder in Windows Explorer (`os.startfile` / `explorer`).
    - `clipboard`: puts a clean structured brief (prompt + exact staged paths + suggested OpenCode command) on clipboard.
    - `opencode`: builds exact command `opencode-cli.exe run -f <path1> -f <path2> ... "<brief>"`, copies it to clipboard, and (if requested via `launch: true`) opens a Windows Terminal / PowerShell window in `workspace_dir` with the command ready (never silently runs unconfirmed edits).
    - `antigravity`: prepares an Antigravity-ready brief with exact staged absolute paths + copies to clipboard + reveals folder (and invokes `agy_bin` only when explicitly configured and present).
- **Adapter Contract Update (`app/adapters/base.py` & implementations):**
  - Add optional parameter `attachments: list[AttachedFile] | None = None` to `AgentAdapter.run(...)` across `base.py`, all concrete adapters, and `orchestrator.py`.
  - **OpenCodeAdapter:** adds `["--file", att.path]` for each existing staged file (verified against `opencode-cli.exe run --help`), plus adds a short `### Attached Files` list in the prompt referencing `rel_path` / `path`.
  - **GeminiAdapter (Antigravity):** in API mode, builds multimodal `contents` list combining text prompt, bounded UTF-8 text extracts (max 24 KB per file, total 64 KB cap) for code/text files, and `types.Part.from_bytes(data=..., mime_type=...)` for images/PDFs (`<= 15 MB`). In `agy` CLI mode, appends absolute paths to prompt.
  - **ClaudeAdapter:** in API mode, sends image/text content blocks; in CLI mode, appends absolute paths to prompt.
  - **OpenAICompatAdapter:** sends OpenAI-format `image_url` base64 data URLs for image attachments when calling `/chat/completions` (falls back gracefully to text path notice if the upstream endpoint rejects image parts with HTTP 400). For Ollama, sends `images: [<b64>]` if needed or text extracts for code/docs.

---

### 6.3 Enhanced AI Agent Creation & Config Hygiene

- **Model Updates (`app/models.py`):**
  - Add optional backward-compatible fields to `AgentProfile`:
    - `description: str = ""`
    - `capabilities: list[str] = Field(default_factory=list)` (`"files"`, `"vision"`, `"desktop_control"`)
    - `temperature: float | None = None`
    - `reference_file_ids: list[str] = Field(default_factory=list)`
    - `avatar: str = ""` (short emoji/glyph token, e.g. `"J"`, `"⚡"`, `"🔍"`)
  - Keep existing `AgentKind` enum values unchanged so old configs load without migration.
- **Agent CRUD Endpoints (`app/server.py`):**
  - `POST /api/agents` (create single agent with auto-slug ID collision handling & validation)
  - `PUT /api/agents/{agent_id}` (update single agent)
  - `DELETE /api/agents/{agent_id}` (delete agent + clean up its `agent_files/<agent_id>/` dir)
  - `POST /api/agents/{agent_id}/files` & `DELETE /api/agents/{agent_id}/files/{file_id}` (manage persistent reference knowledge files attached to that agent; included as `attachments` whenever that agent runs!)
  - Keep existing `GET /api/agents`, `PUT /api/agents`, and `POST /api/agents/reset` intact.
- **Adapter & Key-Override Update:** **[Design call]** Update `GeminiAdapter` and `ClaudeAdapter` (API path) to honor `profile.extra["api_key"]` when present (matching `OpenAICompatAdapter` and the existing UI's Per-Agent API Key Override input).
- **Config Hygiene Diagnostics (`app/provider_utils.py` + `GET /api/diagnostics`):**
  - Inspects `settings.json` and `agents.json` in memory and returns structured issues **with redacted labels only** (never returns raw key strings!):
    - Key contains whitespace, newlines, or starts with `export ` / `set ` / `$env:` → `"shell_snippet_in_key"`
    - Key prefix mismatches provider slot (e.g., `sk-or-` inside `gemini` or `anthropic` or `ollama`, `AIza` inside `openai`, `sk-ant-` inside `openrouter`) → `"key_provider_mismatch"` (includes recommended target field/kind for 1-click move!)
    - Agent `kind == "opencode"` with model string lacking `/` and not empty (suspicious typo) → `"suspicious_model_id"`
    - Agent `kind` in `("ollama", "opencode")` with non-empty `extra.api_key` → `"unused_key_on_provider"`
  - `POST /api/diagnostics/fix` applies a single user-confirmed fix atomically (e.g., `clear_agent_key`, `move_agent_key_to_settings`, `clear_model`). **[Design call]** `move_agent_key_to_settings` refuses to overwrite a non-empty `settings.json` key unless the request explicitly passes `overwrite: true` (UI defaults to offering **Clear** or an unchecked **"Replace existing key"** confirmation).

---

### 6.4 Jarvis Full Desktop Automation Engine (`app/desktop_control.py` & `app/jarvis_runner.py`)

- **Driver Protocol (`DesktopDriver`)** so tests inject a `FakeDesktopDriver` cleanly without touching mouse, keyboard, or windows.
- **Real Windows Implementation (`WindowsDesktopDriver`):**
  - Initializes process DPI awareness once (`shcore.SetProcessDpiAwareness(2)` fallback `user32.SetProcessDPIAware()`).
  - **Screen Capture:** `PIL.ImageGrab.grab(all_screens=False)` (primary monitor default, optional `all_screens=True` toggle) returning PNG/JPEG bytes, original `(width, height)`, capture origin `(left, top)`, and resized vision image (max width 1280px, preserving aspect ratio) plus `scale_x` / `scale_y` so model-predicted `(x, y)` maps accurately to physical coordinates!
  - **Mouse & Keyboard (`ctypes` `user32.SendInput`):**
    - `move_mouse(x, y)`
    - `click(x, y, button="left", clicks=1)`
    - `drag(x1, y1, x2, y2, duration_ms=250)`
    - `scroll(delta, x=None, y=None)`
    - `type_text(text)` using `KEYEVENTF_UNICODE` chunks so symbols/Unicode work independent of keyboard layout
    - `hotkey(keys)` parsing `ctrl+c`, `alt+tab`, `win+r`, `enter`, `esc`, etc. with `try/finally` key-up cleanup so modifiers never get stuck!
  - **Window & App Control:**
    - `list_windows()` via `EnumWindows` + `IsWindowVisible` + `GetWindowTextW` (returns `hwnd`, `title`, `rect`, `is_active`).
    - `focus_window(title_query)` matching case-insensitively and calling `ShowWindow(SW_RESTORE)` + `SetForegroundWindow`.
    - `launch_app(target)` resolving common aliases (`notepad`, `calc`, `explorer`, `cmd`, `powershell`, `wt`, `chrome`, `edge`, `vscode`/`code`, `opencode`, `antigravity`), Start Menu `.lnk` shortcuts, or explicit existing paths via `subprocess.Popen` (no shell injection).
    - `open_path(path)` using `os.startfile`.
    - `clipboard_get()` / `clipboard_set(text)` using Win32 clipboard APIs (`OpenClipboard`, `GetClipboardData(CF_UNICODETEXT)`, `SetClipboardData`).
    - `run_shell(command, cwd)` using PowerShell subprocess with timeout and bounded stdout/stderr (ALWAYS classified `risk: "high"`).
  - **Emergency Stop Polling:** `is_escape_pressed()` (`GetAsyncKeyState(VK_ESCAPE) & 0x8000` + `Ctrl+Alt+Shift+S` combo) and `get_cursor_pos()` top-left corner fail-safe (`x <= 4 and y <= 4` when the active action didn't target the corner).
- **Action Schema (`app/models.py`):**
  ```python
  JarvisActionType = Literal[
      "click", "double_click", "right_click", "move_mouse", "drag", "scroll",
      "type_text", "hotkey", "focus_window", "launch_app", "open_path",
      "clipboard_get", "clipboard_set", "run_shell", "wait", "done", "ask_user"
  ]

  class JarvisAction(BaseModel):
      type: JarvisActionType
      reason: str = ""
      risk: Literal["low", "medium", "high"] = "medium"
      params: dict[str, Any] = Field(default_factory=dict)
      message: str = ""  # used by done / ask_user
  ```
  - Server-side risk classifier enforces floor risk (model cannot downgrade `run_shell`, `alt+f4`, delete-like shell commands, or `open_path` executables below `"high"`!).
- **Vision Provider Eligibility:** **[Design call]** Jarvis supports direct vision-capable API backends: **Gemini API**, **OpenAI / OpenRouter API**, **Claude API** (honoring `profile.extra["api_key"]` or `settings.*_api_key`), and **Ollama local vision** (`images: [b64]` on `/api/chat`). CLI-only agents (`opencode`, `claude` CLI with no API key, `agy`) are clearly shown as ineligible in the Jarvis picker with a 1-line explanation instead of silently failing. Add a built-in **"Jarvis Operator"** agent template (and surface an easy enable/create pill in the Jarvis view if no vision-capable agent is currently enabled—e.g. pointing straight at the user's configured Gemini / OpenRouter keys).
- **Window Hide/Restore Lifecycle:** **[Design call]** Add `auto_hide_window: bool = True` on Jarvis run requests (default enabled for single-monitor laptop use). Before capturing a screenshot or executing a mouse/keyboard action, `JarvisRunner` minimizes `app.state.webview_window` (if present) and sleeps ~250ms so Jarvis sees and clicks the *target app*, not Collab Studio itself; in `step` mode (and on `ask_user` / `high` risk / `done` / `stop`), it restores the window cleanly for review.
- **Execution Loop (`JarvisRunner`):**
  - Only **1 active run** allowed at a time (`409 Conflict` if another run is active).
  - Each step (up to `max_steps`, default 15, hard cap 40):
    1. Check cancel flag, `Esc` kill-switch, and corner fail-safe.
    2. Optionally minimize Collab Studio window (`auto_hide_window`), then capture screenshot + active window list (+ optional staged session file metadata).
    3. Ask selected vision-capable agent (via provider vision helper supporting Gemini API, OpenAI/OpenRouter, Claude API, and Ollama vision) to return **strict JSON** matching `JarvisAction` (+ optional short `thought`).
    4. Emit `jarvis_action_pending` with screenshot thumbnail URL/data, target `(x, y)` normalized overlay marker, exact params, and enforced `risk`.
    5. Gate execution:
       - `execution_mode == "step"` → restore window and wait on `asyncio.Event` for user decision (`approve` / `skip` / `stop`), then re-minimize briefly before acting if `auto_hide_window`.
       - `execution_mode == "auto"` → auto-approve `"low"` and `"medium"` risk; restore window and wait for approval on `"high"` risk unless `allow_high_risk == True`.
    6. Execute action on `DesktopDriver` in a worker thread (`asyncio.to_thread`), recording result/error and capturing post-action screenshot.
    7. Emit `jarvis_action_result`, check if `type in ("done", "ask_user")`, or continue to next step (restoring window cleanly on exit inside `finally`).
  - Persists completed Jarvis run summary (goal, agent, steps, statuses, final message — **without bloating session JSON with raw megabyte PNGs**, storing thumbnails in `DATA_DIR/jarvis_runs/<run_id>/`) onto `session.jarvis_runs`.
- **Jarvis API Endpoints (`app/server.py`):**
  - `GET /api/jarvis/status` → `{ active_run_id, driver_available, screen_size, windows }`
  - `POST /api/jarvis/screenshot` → returns live preview thumbnail + window list (lets user confirm Jarvis "sees" their screen before running!)
  - `POST /api/jarvis/runs` (SSE stream) → `{ session_id?, agent_id, goal, execution_mode: "step"|"auto", allow_high_risk: bool, max_steps: int, attachment_ids: list[str] }`
  - `POST /api/jarvis/runs/{run_id}/decision` → `{ decision: "approve" | "skip" | "stop" }`
  - `POST /api/jarvis/runs/{run_id}/stop` → immediate abort

---

### 6.5 Laptop Download & Install One-Liner

- **`install.ps1`** (repo root):
  - **[Design call]** On *this* laptop, `build_desktop.ps1` keeps `Collab Studio.lnk` pointed at `dist\desktop\CollabStudio\CollabStudio.exe` so the existing `collab-studio\data` (keys, agents, 8 sessions) stays intact with zero unexpected migration or wipe.
  - For installing onto another laptop (or moving to a standalone install), `install.ps1` installs binaries into `%LOCALAPPDATA%\Programs\CollabStudio` while persistent user data stays in **`%LOCALAPPDATA%\CollabStudio\data`** (matching `app/config.py`'s existing fallback so future binary updates never overwrite `data/`). Supports optional `-DataSource <dir>` if someone explicitly wants to copy existing `data/` (excluding `webview_storage`).
  - Supports **Local Mode** (`-LocalSource <path>` or auto-detected sibling `dist\desktop\CollabStudio`) and **GitHub Release Mode** (`-Repo "owner/repo"` or configured release URL, downloading `CollabStudio-win64.zip`, verifying `SHA256SUMS.txt` when present, extracting, and creating Desktop + Start Menu `Collab Studio.lnk` shortcuts).
- **`scripts/publish_release.ps1`:**
  - Runs `build_desktop.ps1`, zips `dist\desktop\CollabStudio` → `dist\release\CollabStudio-win64.zip`, computes SHA256, writes `dist\release\SHA256SUMS.txt`, and prints the exact public `irm ... | iex` command template to use once uploaded to GitHub Releases.
- **Truthful User Delivery:** Document the working **local PowerShell one-liner** clearly now, plus the ready-to-use GitHub Releases command template labeled as pending repository hosting.

---

## 7. Security & PyInstaller Packaging Notes

- **Secret Redaction:** `/api/diagnostics` and `/api/health` never emit full keys or secret values. Keep `settings.json` / `agents.json` local to `DATA_DIR`.
- **Path Traversal Guard:** Upload staging, preview, delete, and agent reference file endpoints verify resolved target paths sit strictly inside the allowed staging directory (`resolve().is_relative_to(root.resolve())`).
- **Command Injection Guard:** `launch_app` uses `subprocess.Popen` argument lists without `shell=True`; `run_shell` is explicitly flagged `risk: "high"` and requires user approval by default.
- **PyInstaller Packaging:** Add `--collect-submodules "app"` (already present in `build_desktop.ps1`), verify `app/desktop_control.py`, `app/jarvis_runner.py`, `app/uploads.py`, and new `app/static/*` assets bundle cleanly and launch without console errors.
- **Multipart Upload Dependency Check:** Ensure `python-multipart` is installed in `.venv` before wiring FastAPI `UploadFile` (or parse raw/base64 JSON payloads cleanly with zero new dependencies!). *Decision left to builder:* prefer installing `python-multipart` cleanly OR using JSON base64 upload + native picker if offline; both work smoothly.

---

## 8. What's Left to the Builder

- Exact typography stack, CSS spacing tokens, micro-animations, and inline SVG icon paths within the Warm Paper / Deep Graphite + Teal/Amber visual system.
- Splitting frontend logic cleanly into ES modules or structured files inside `app/static/` (remember to keep relative `/static/...` URLs PyInstaller-safe and bump cache-bust query strings if needed).
- Exact `FakeDesktopDriver` / `FakeVisionClient` test doubles and unit test organization across `tests/`.
- Installing `python-multipart` (if using multipart `Form`/`UploadFile`) or sticking to JSON base64 upload + native file picker.
- Running full `pytest`, testing live backend endpoints, verifying no console/JS errors, rebuilding `CollabStudio.exe` via `build_desktop.ps1`, and verifying Desktop shortcut launches cleanly.

---

## 9. Verification Criteria

1. All existing tests in `tests/test_orchestrator.py` remain green alongside new unit & API tests for:
   - File upload staging, path traversal rejection, size limit rejection, preview, delete, handoff payload generation.
   - `OpenCodeAdapter` appending `-f <file>` flags when attachments exist.
   - `GeminiAdapter` building multimodal parts + bounded text extracts cleanly.
   - Agent CRUD (`POST`/`PUT`/`DELETE /api/agents`) + persistent reference files.
   - Config Hygiene diagnostics detecting shell snippets, mismatched prefixes, and suspicious model IDs **without leaking raw secret strings**.
   - `JarvisRunner` observe→plan→gate→execute→verify loop with `FakeDesktopDriver`: step approval wait, auto-mode low/medium execution, high-risk forced pause, server-side risk floor enforcement, `Esc`/corner fail-safe abort, and max-steps termination.
2. Live UI check confirms: new Mission Desk 3-zone layout renders cleanly in both Light and Dark polarity at `1420×900` and `960×640`, zero particle canvas/marketing hero on main screen, File Tray attach/drag-drop/preview/handoff work, `+ New Agent` wizard creates an agent, `Keys` shows redacted Config Hygiene fixes, and `Jarvis` preview captures the desktop thumbnail with crosshair overlay support.
3. `build_desktop.ps1` completes with exit code `0`, `dist\desktop\CollabStudio\CollabStudio.exe` exists and passes startup check, and `install.ps1` validates cleanly with PowerShell parser (`[System.Management.Automation.Language.Parser]::ParseFile`) and `-DryRun` / local mode check.
