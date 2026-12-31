from __future__ import annotations

import argparse
import ctypes
import multiprocessing
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from app.config import get_bundle_root, get_data_dir
from app.server import app


def _ensure_stdio_for_windowed() -> None:
    """Redirect None stdout/stderr in PyInstaller --noconsole mode so Uvicorn/libraries never crash."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_dir = get_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "collab-studio.log"
        log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh
    except Exception:
        devnull = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = devnull
        if sys.stderr is None:
            sys.stderr = devnull


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CollabStudio.MultiAgent.Desktop")
    except Exception:
        pass


def _find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return sock.getsockname()[1]
            except OSError:
                continue
    return 8765


def _wait_for_server(url: str, thread: threading.Thread, errors: list[BaseException], timeout: float = 15.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if errors:
            raise RuntimeError(f"Collab Studio backend failed: {errors[0]}") from errors[0]
        if not thread.is_alive():
            return False
        try:
            with opener.open(f"{url}/api/ping", timeout=2.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def _launch_edge_app(url: str) -> bool:
    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for edge in edge_candidates:
        if os.path.isfile(edge):
            subprocess.Popen([edge, f"--app={url}", "--window-size=1420,900"])
            return True
    return False


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_stdio_for_windowed()
    _set_windows_app_id()

    parser = argparse.ArgumentParser(description="Launch Collab Studio Desktop App")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--headless", action="store_true", help="Run API/UI server without opening a window")
    parser.add_argument("--edge", action="store_true", help="Open using Microsoft Edge app window instead of PyWebView")
    args = parser.parse_args()

    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None,
    )
    server = uvicorn.Server(config)
    server_errors: list[BaseException] = []

    def _run_server() -> None:
        try:
            server.run()
        except BaseException as exc:  # pragma: no cover - surfaced in _wait_for_server
            server_errors.append(exc)

    thread = threading.Thread(target=_run_server, daemon=True)
    thread.start()

    if not _wait_for_server(url, thread, server_errors):
        raise RuntimeError("Collab Studio backend server failed to start.")

    if args.headless:
        print(f"Collab Studio running at {url}")
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    if not args.edge:
        try:
            import webview  # type: ignore

            icon_path = get_bundle_root() / "app" / "static" / "app.ico"
            storage_dir = get_data_dir() / "webview_storage"
            storage_dir.mkdir(parents=True, exist_ok=True)

            window = webview.create_window(
                "Collab Studio — Mission Desk",
                url,
                width=1420,
                height=900,
                min_size=(960, 640),
                background_color="#f4f2ee",
                text_select=True,
                zoomable=True,
            )
            app.state.webview_window = window

            def _on_closed() -> None:
                server.should_exit = True

            if window is not None:
                window.events.closed += _on_closed

            webview.start(
                icon=str(icon_path) if icon_path.is_file() else None,
                private_mode=False,
                storage_path=str(storage_dir),
            )
            server.should_exit = True
            return
        except Exception as exc:
            print(f"PyWebView unavailable ({exc}), falling back to Edge app window...")

    if _launch_edge_app(url):
        print(f"Collab Studio opened in app window at {url}. Press Ctrl+C here to stop backend.")
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
    else:
        print(f"Open {url} in your browser.")
        while thread.is_alive():
            time.sleep(0.5)


if __name__ == "__main__":
    main()
