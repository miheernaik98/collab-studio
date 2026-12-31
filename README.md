# Collab Studio — Mission Desk

Native Windows desktop workspace uniting **OpenCode**, **Claude Code**, **Antigravity / Gemini**, **OpenRouter**, **OpenAI / Groq**, **Ollama**, and **Jarvis Desktop Automation** in a calm, zero-Docker 3-zone interface.

## What's New (Mission Desk)
- **Unique 3-Zone Mission Desk UI** (Warm Paper light & Deep Graphite dark polarity, teal/amber signals, left navigation rail, top context bar, right context drawer, docked composer) — no particle rings or looping video backdrop.
- **Create AI Agent Wizard** with 1-click templates (*Jarvis Operator*, *OpenCode Builder*, *DeepSeek R1*, *Claude Reviewer*, *Ollama Vision Local*, *Security Auditor*), custom personas, capability toggles, and persistent reference files.
- **Jarvis Full Desktop Automation** (native Win32 `ctypes` + `Pillow` vision loop — zero extra C-wheels): screen capture, DPI-aware mouse/keyboard/Unicode typing, window focus/list, app launching, clipboard, risk-gated shell actions, crosshair target overlay, single-monitor auto-hide, **Step-by-step** / **Auto** approval modes, **Stop / Esc / Ctrl+Alt+Shift+S / top-left corner fail-safe**.
- **File Tray & OpenCode / Antigravity Bridge**: drag-and-drop anywhere, `Ctrl+V` clipboard image paste, native Windows picker, workspace staging (`.collab_uploads/<session>/`), real `-f` file attachments to **OpenCode**, multimodal image/PDF/text context to **Gemini/Antigravity, Claude, OpenAI-compatible & Ollama**, and 1-click handoff (`Copy OpenCode -f Cmd`, `Open in OpenCode Terminal`, `Send to Antigravity`).
- **Config Hygiene & Redacted Diagnostics**: detects shell snippets, mismatched key prefixes, unused keys on CLI/local providers, and suspicious model IDs — without ever exposing secret values — with safe non-clobbering 1-click fixes.

## Run on This Laptop
Double-click **Collab Studio** on your Desktop, or run in PowerShell:
```powershell
Start-Process "$env:LOCALAPPDATA\Programs\CollabStudio\CollabStudio.exe"
```

## Laptop Terminal Install Line
Local install/update (copies binaries to `%LOCALAPPDATA%\Programs\CollabStudio`, keeps data separate in `%LOCALAPPDATA%\CollabStudio\data`):
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ".\install.ps1"
```
Optional: pass `-DataSource ".\data"` to migrate your existing local keys, agents, and sessions.

### Public GitHub Release Template (once you push this repo & release)
Run `.\scripts\publish_release.ps1` to generate `dist\release\CollabStudio-win64.zip` + `SHA256SUMS.txt`. After uploading those two files to a GitHub Release on `<owner>/<repo>`, any laptop can install with:
```powershell
iex "& { $(irm https://raw.githubusercontent.com/<owner>/<repo>/main/install.ps1) } -Repo <owner>/<repo>"
```

## Build & Tests
```powershell
.\build_desktop.ps1
.\.venv\Scripts\python.exe -m pytest -v
```
one line command to install the app
iex "& { $(irm https://raw.githubusercontent.com/miheernaik98/collab-studio/main/install.ps1) } -Repo miheernaik98/collab-studio"
