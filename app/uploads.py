from __future__ import annotations

import base64
import hashlib
import mimetypes
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.config import DATA_DIR
from app.models import AttachedFile

MAX_FILE_BYTES = 25 * 1024 * 1024       # 25 MB per file
MAX_SESSION_BYTES = 100 * 1024 * 1024   # 100 MB per session
MAX_TEXT_EXTRACT_BYTES = 24 * 1024      # 24 KB inline extract per file
MAX_TOTAL_EXTRACT_BYTES = 64 * 1024     # 64 KB total inline extract per prompt
MAX_BINARY_INLINE_BYTES = 15 * 1024 * 1024

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss",
    ".xml", ".svg", ".csv", ".tsv", ".sql", ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".log",
    ".env", ".gitignore", ".dockerfile",
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_filename(raw_name: str) -> str:
    name = (raw_name or "file").replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip().strip(".")
    if not name or name in {".", ".."}:
        name = "file"
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 12:
            name = f"{stem[:120 - len(ext) - 1]}.{ext}"
        else:
            name = name[:120]
    return name


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _guess_mime(name: str, explicit_mime: str = "") -> str:
    mime = (explicit_mime or "").split(";")[0].strip().lower()
    if mime and mime != "application/octet-stream":
        return mime
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        return guessed
    ext = Path(name).suffix.lower()
    if ext in TEXT_EXTENSIONS:
        return "text/plain"
    return "application/octet-stream"


def _classify(name: str, mime: str) -> tuple[bool, bool]:
    ext = Path(name).suffix.lower()
    is_image = mime.startswith("image/") or ext in IMAGE_EXTENSIONS
    is_text = (
        mime.startswith("text/")
        or mime in {"application/json", "application/xml", "application/javascript", "application/x-yaml"}
        or ext in TEXT_EXTENSIONS
    )
    return is_image, is_text


def _ensure_unique_dest(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 2
    while True:
        alt = directory / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def resolve_session_upload_dir(session_id: str, workspace_dir: str = "") -> tuple[Path, bool]:
    """Return (staging_dir, is_inside_workspace)."""
    safe_sid = "".join(ch for ch in session_id if ch.isalnum() or ch in ("-", "_")) or "default"
    if workspace_dir:
        ws = Path(workspace_dir)
        if ws.is_dir():
            target = ws / ".collab_uploads" / safe_sid
            try:
                target.mkdir(parents=True, exist_ok=True)
                return target, True
            except OSError:
                pass
    fallback = DATA_DIR / "uploads" / safe_sid
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback, False


def resolve_agent_files_dir(agent_id: str) -> Path:
    safe_aid = "".join(ch for ch in agent_id if ch.isalnum() or ch in ("-", "_")) or "agent"
    target = DATA_DIR / "agent_files" / safe_aid
    target.mkdir(parents=True, exist_ok=True)
    return target


def _allowed_roots_for_session(session_id: str, workspace_dir: str = "") -> list[Path]:
    safe_sid = "".join(ch for ch in session_id if ch.isalnum() or ch in ("-", "_")) or "default"
    roots = [DATA_DIR / "uploads" / safe_sid]
    if workspace_dir:
        roots.insert(0, Path(workspace_dir) / ".collab_uploads" / safe_sid)
    return roots


def is_safe_session_file(path: Path, session_id: str, workspace_dir: str = "") -> bool:
    return any(_is_within(path, root) for root in _allowed_roots_for_session(session_id, workspace_dir))


def is_safe_agent_file(path: Path, agent_id: str) -> bool:
    safe_aid = "".join(ch for ch in agent_id if ch.isalnum() or ch in ("-", "_")) or "agent"
    return _is_within(path, DATA_DIR / "agent_files" / safe_aid)


def _build_attached_record(
    dest: Path,
    mime: str,
    size_bytes: int,
    sha_hex: str,
    source: Literal["upload", "paste", "picker", "screenshot"],
    workspace_dir: str = "",
) -> AttachedFile:
    is_image, is_text = _classify(dest.name, mime)
    rel_path = ""
    if workspace_dir:
        try:
            rel_path = str(dest.resolve().relative_to(Path(workspace_dir).resolve())).replace("\\", "/")
        except ValueError:
            rel_path = ""
    return AttachedFile(
        id=uuid.uuid4().hex[:10],
        name=dest.name,
        path=str(dest.resolve()),
        rel_path=rel_path,
        mime_type=mime,
        size_bytes=size_bytes,
        sha256_short=sha_hex[:10],
        created_at=_now_iso(),
        source=source,
        is_image=is_image,
        is_text=is_text,
    )


def save_bytes_to_dir(
    target_dir: Path,
    raw_name: str,
    data: bytes,
    explicit_mime: str = "",
    source: Literal["upload", "paste", "picker", "screenshot"] = "upload",
    workspace_dir: str = "",
    existing_session_bytes: int = 0,
) -> AttachedFile:
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"File exceeds {MAX_FILE_BYTES // (1024 * 1024)} MB per-file limit.")
    if existing_session_bytes + len(data) > MAX_SESSION_BYTES:
        raise ValueError(f"Session attachments exceed {MAX_SESSION_BYTES // (1024 * 1024)} MB total limit.")
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_name = sanitize_filename(raw_name)
    dest = _ensure_unique_dest(target_dir, clean_name)
    dest.write_bytes(data)
    mime = _guess_mime(dest.name, explicit_mime)
    sha = hashlib.sha256(data).hexdigest()
    return _build_attached_record(dest, mime, len(data), sha, source, workspace_dir=workspace_dir)


def decode_base64_payload(data_base64: str) -> tuple[bytes, str]:
    raw = (data_base64 or "").strip()
    detected_mime = ""
    if raw.startswith("data:") and ";base64," in raw:
        header, raw = raw.split(";base64,", 1)
        detected_mime = header[5:].strip()
    try:
        return base64.b64decode(raw, validate=False), detected_mime
    except Exception as exc:
        raise ValueError(f"Invalid base64 file data: {exc}") from exc


def copy_local_file_to_dir(
    target_dir: Path,
    src_path: str,
    source: Literal["upload", "paste", "picker", "screenshot"] = "picker",
    workspace_dir: str = "",
    existing_session_bytes: int = 0,
) -> AttachedFile:
    src = Path(src_path)
    if not src.is_file():
        raise ValueError(f"File not found: {src_path}")
    size = src.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"'{src.name}' exceeds {MAX_FILE_BYTES // (1024 * 1024)} MB per-file limit.")
    if existing_session_bytes + size > MAX_SESSION_BYTES:
        raise ValueError(f"Session attachments exceed {MAX_SESSION_BYTES // (1024 * 1024)} MB total limit.")
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = _ensure_unique_dest(target_dir, sanitize_filename(src.name))
    shutil.copy2(src, dest)
    h = hashlib.sha256()
    with dest.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    mime = _guess_mime(dest.name)
    return _build_attached_record(dest, mime, size, h.hexdigest(), source, workspace_dir=workspace_dir)


def delete_staged_file(file_rec: AttachedFile, session_id: str, workspace_dir: str = "") -> bool:
    p = Path(file_rec.path)
    if not is_safe_session_file(p, session_id, workspace_dir):
        raise ValueError("Refused to delete file outside staging directory.")
    if p.exists():
        p.unlink()
        return True
    return False


def list_agent_files(agent_id: str) -> list[AttachedFile]:
    folder = resolve_agent_files_dir(agent_id)
    out: list[AttachedFile] = []
    for p in sorted(folder.iterdir()):
        if not p.is_file():
            continue
        stat = p.stat()
        mime = _guess_mime(p.name)
        is_image, is_text = _classify(p.name, mime)
        h = hashlib.sha256(p.name.encode("utf-8") + str(stat.st_size).encode("utf-8")).hexdigest()[:10]
        out.append(
            AttachedFile(
                id=p.name,
                name=p.name,
                path=str(p.resolve()),
                rel_path=p.name,
                mime_type=mime,
                size_bytes=stat.st_size,
                sha256_short=h,
                created_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                source="upload",
                is_image=is_image,
                is_text=is_text,
            )
        )
    return out


def read_text_preview(file_rec: AttachedFile, max_bytes: int = 16384) -> dict[str, Any]:
    p = Path(file_rec.path)
    if not p.is_file():
        raise FileNotFoundError("File missing on disk")
    raw = p.read_bytes()
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    return {
        "id": file_rec.id,
        "name": file_rec.name,
        "mime_type": file_rec.mime_type,
        "size_bytes": len(raw),
        "truncated": truncated,
        "preview": text,
    }


def format_attachments_prompt_section(
    attachments: list[AttachedFile] | None,
    include_text_extracts: bool = False,
) -> str:
    """Build a compact prompt section referencing attached files (and optional bounded text extracts)."""
    if not attachments:
        return ""
    lines = ["### Attached Files"]
    total_extract = 0
    extracts: list[str] = []
    for att in attachments:
        display_path = att.rel_path or att.path
        size_kb = max(0.1, round(att.size_bytes / 1024.0, 1))
        lines.append(f"- `{att.name}` (`{display_path}`, {att.mime_type}, {size_kb} KB)")
        if include_text_extracts and att.is_text and total_extract < MAX_TOTAL_EXTRACT_BYTES:
            p = Path(att.path)
            if p.is_file():
                try:
                    raw = p.read_bytes()[:MAX_TEXT_EXTRACT_BYTES]
                    allowed = MAX_TOTAL_EXTRACT_BYTES - total_extract
                    snippet = raw[:allowed].decode("utf-8", errors="replace")
                    total_extract += len(snippet.encode("utf-8"))
                    note = " (truncated)" if att.size_bytes > len(raw[:allowed]) else ""
                    ext = p.suffix.lstrip(".") or "text"
                    extracts.append(f"#### File: {att.name}{note}\n```{ext}\n{snippet}\n```")
                except OSError:
                    pass
    if extracts:
        lines.append("")
        lines.extend(extracts)
    return "\n".join(lines)


def pick_files_dialog_sync(initial_dir: str = "") -> list[str]:
    """Open native Windows multi-file picker via isolated PowerShell STA process."""
    start = initial_dir if initial_dir and Path(initial_dir).is_dir() else str(Path.home())
    escaped = start.replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.OpenFileDialog; "
        "$d.Title = 'Attach Files to Collab Studio'; "
        "$d.Multiselect = $true; "
        f"$d.InitialDirectory = '{escaped}'; "
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
        "$d.FileNames | ForEach-Object { Write-Output $_ } }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
    except Exception:
        return []


def build_handoff_payload(
    target: Literal["opencode", "antigravity", "folder", "clipboard"],
    files: list[AttachedFile],
    prompt: str,
    workspace_dir: str,
    opencode_bin: str = "",
    agy_bin: str = "",
) -> dict[str, Any]:
    """Prepare structured handoff text & CLI command for OpenCode or Antigravity."""
    file_lines = "\n".join(f"- {f.path}" for f in files) if files else "- (no files attached)"
    clean_prompt = (prompt or "Review and work with the attached files.").strip()

    if target == "opencode":
        exe = opencode_bin or "opencode"
        quoted_files = " ".join(f'-f "{f.path}"' for f in files)
        safe_msg = clean_prompt.replace('"', '\\"')
        cmd = f'& "{exe}" run --standalone {quoted_files} "{safe_msg}"'.strip()
        cmd = " ".join(cmd.split())
        brief = f"{clean_prompt}\n\nFiles:\n{file_lines}\n\nOpenCode command:\n{cmd}"
        return {"target": target, "command": cmd, "brief": brief, "files": [f.path for f in files]}

    if target == "antigravity":
        brief = (
            f"Collab Studio → Antigravity Handoff\n"
            f"Workspace: {workspace_dir or '(none)'}\n\n"
            f"Task:\n{clean_prompt}\n\n"
            f"Staged Files:\n{file_lines}"
        )
        cmd = f'& "{agy_bin}" -p "{clean_prompt.replace(chr(34), chr(92)+chr(34))}"' if agy_bin else ""
        return {"target": target, "command": cmd, "brief": brief, "files": [f.path for f in files]}

    brief = f"{clean_prompt}\n\nFiles:\n{file_lines}"
    return {"target": target, "command": "", "brief": brief, "files": [f.path for f in files]}


def open_folder_in_explorer(folder_path: str) -> bool:
    p = Path(folder_path)
    if not p.exists():
        return False
    try:
        if os.name == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]
            return True
        subprocess.Popen(["xdg-open", str(p)])
        return True
    except Exception:
        return False


def launch_opencode_terminal(workspace_dir: str, command: str) -> bool:
    """Open a visible PowerShell window in workspace_dir with the OpenCode command pre-printed (not auto-mutating)."""
    cwd = workspace_dir if workspace_dir and Path(workspace_dir).is_dir() else str(Path.home())
    if os.name != "nt":
        return False
    try:
        escaped_cwd = cwd.replace("'", "''")
        escaped_cmd = command.replace("'", "''")
        ps = f"Set-Location '{escaped_cwd}'; Write-Host 'Ready OpenCode command (press Enter to run):' -ForegroundColor Cyan; Write-Host '{escaped_cmd}' -ForegroundColor Yellow"
        subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", ps])
        return True
    except Exception:
        return False
