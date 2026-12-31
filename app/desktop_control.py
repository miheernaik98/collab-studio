from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import os
import subprocess
import time
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol

from PIL import Image, ImageGrab

# Win32 Constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_LWIN = 0x5B

SW_RESTORE = 9
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

KEY_NAME_TO_VK: dict[str, int] = {
    "ctrl": VK_CONTROL,
    "control": VK_CONTROL,
    "shift": VK_SHIFT,
    "alt": VK_MENU,
    "win": VK_LWIN,
    "super": VK_LWIN,
    "meta": VK_LWIN,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
}
for _i in range(1, 13):
    KEY_NAME_TO_VK[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    KEY_NAME_TO_VK[_ch] = ord(_ch.upper())
for _d in "0123456789":
    KEY_NAME_TO_VK[_d] = ord(_d)

APP_ALIASES: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe"],
    "wt": ["wt.exe"],
    "mspaint": ["mspaint.exe"],
    "paint": ["mspaint.exe"],
    "edge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "msedge.exe"],
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "chrome.exe"],
    "vscode": ["code.cmd", "code"],
    "code": ["code.cmd", "code"],
}


@dataclass
class ScreenCapture:
    png_bytes: bytes           # Resized PNG sent to vision model (<= max_width)
    thumb_bytes: bytes         # Compact JPEG thumbnail for UI preview
    physical_width: int
    physical_height: int
    vision_width: int
    vision_height: int
    origin_x: int = 0
    origin_y: int = 0
    scale_x: float = 1.0       # Multiply vision x by scale_x + origin_x -> physical x
    scale_y: float = 1.0       # Multiply vision y by scale_y + origin_y -> physical y

    def to_physical(self, vx: float, vy: float) -> tuple[int, int]:
        px = int(round(self.origin_x + vx * self.scale_x))
        py = int(round(self.origin_y + vy * self.scale_y))
        px = max(self.origin_x, min(self.origin_x + self.physical_width - 1, px))
        py = max(self.origin_y, min(self.origin_y + self.physical_height - 1, py))
        return px, py


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int
    is_active: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "rect": [self.left, self.top, self.right, self.bottom],
            "is_active": self.is_active,
        }


class DesktopDriver(Protocol):
    available: bool

    def screen_size(self) -> tuple[int, int]: ...
    def capture_screen(self, max_width: int = 1280, all_screens: bool = False) -> ScreenCapture: ...
    def get_cursor_pos(self) -> tuple[int, int]: ...
    def is_stop_hotkey_pressed(self) -> bool: ...
    def move_mouse(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...
    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 250) -> None: ...
    def scroll(self, delta: int, x: int | None = None, y: int | None = None) -> None: ...
    def type_text(self, text: str) -> None: ...
    def hotkey(self, keys: list[str]) -> None: ...
    def release_modifiers(self) -> None: ...
    def list_windows(self) -> list[WindowInfo]: ...
    def focus_window(self, title_query: str) -> str: ...
    def launch_app(self, target: str) -> str: ...
    def open_path(self, path: str) -> str: ...
    def clipboard_get(self) -> str: ...
    def clipboard_set(self, text: str) -> None: ...
    def run_shell(self, command: str, cwd: str = "", timeout_seconds: int = 20) -> str: ...


# Win32 SendInput structs (only used on Windows)
if os.name == "nt":
    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.wintypes.LONG),
            ("dy", ctypes.wintypes.LONG),
            ("mouseData", ctypes.wintypes.DWORD),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("time", ctypes.wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.wintypes.WORD),
            ("wScan", ctypes.wintypes.WORD),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("time", ctypes.wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", ctypes.wintypes.DWORD),
            ("wParamL", ctypes.wintypes.WORD),
            ("wParamH", ctypes.wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.wintypes.DWORD), ("union", _INPUT_UNION)]


_dpi_initialized = False


def _ensure_dpi_aware() -> None:
    global _dpi_initialized
    if _dpi_initialized or os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _dpi_initialized = True


def _make_thumb_jpeg(img: Image.Image, max_width: int = 960) -> bytes:
    copy = img.convert("RGB")
    if copy.width > max_width:
        ratio = max_width / copy.width
        copy = copy.resize((max_width, max(1, int(round(copy.height * ratio)))), Image.Resampling.LANCZOS)
    buf = BytesIO()
    copy.save(buf, format="JPEG", quality=72, optimize=True)
    return buf.getvalue()


def _resolve_shortcut_target(name: str) -> str | None:
    """Search Windows Start Menu .lnk shortcuts safely for an app name."""
    target_lower = name.strip().lower()
    if not target_lower:
        return None
    roots = [
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
        Path.home() / "Desktop",
        Path.home() / "OneDrive" / "Desktop",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            if target_lower in lnk.stem.lower():
                return str(lnk)
    return None


class WindowsDesktopDriver:
    """Zero-extra-dependency Windows desktop automation driver built on Win32 ctypes + Pillow."""

    def __init__(self) -> None:
        self.available = os.name == "nt"
        if self.available:
            _ensure_dpi_aware()
            self._user32 = ctypes.windll.user32
            self._kernel32 = ctypes.windll.kernel32
            self._kernel32.GlobalAlloc.restype = ctypes.wintypes.HGLOBAL
            self._kernel32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]
            self._kernel32.GlobalLock.restype = ctypes.c_void_p
            self._kernel32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
            self._kernel32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
            self._user32.GetClipboardData.restype = ctypes.wintypes.HANDLE
            self._user32.GetClipboardData.argtypes = [ctypes.wintypes.UINT]
            self._user32.SetClipboardData.restype = ctypes.wintypes.HANDLE
            self._user32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.HANDLE]

    def _require_windows(self) -> None:
        if not self.available:
            raise RuntimeError("Windows desktop automation is only available on Windows.")

    def screen_size(self) -> tuple[int, int]:
        if not self.available:
            return (0, 0)
        return (int(self._user32.GetSystemMetrics(0)), int(self._user32.GetSystemMetrics(1)))

    def capture_screen(self, max_width: int = 1280, all_screens: bool = False) -> ScreenCapture:
        self._require_windows()
        raw = ImageGrab.grab(all_screens=all_screens)
        phys_w, phys_h = raw.size
        origin_x = int(self._user32.GetSystemMetrics(76)) if all_screens else 0  # SM_XVIRTUALSCREEN
        origin_y = int(self._user32.GetSystemMetrics(77)) if all_screens else 0  # SM_YVIRTUALSCREEN

        vision_img = raw.convert("RGB")
        if vision_img.width > max_width:
            ratio = max_width / vision_img.width
            vision_img = vision_img.resize(
                (max_width, max(1, int(round(vision_img.height * ratio)))),
                Image.Resampling.LANCZOS,
            )
        png_buf = BytesIO()
        vision_img.save(png_buf, format="PNG")
        thumb_bytes = _make_thumb_jpeg(vision_img, max_width=960)
        return ScreenCapture(
            png_bytes=png_buf.getvalue(),
            thumb_bytes=thumb_bytes,
            physical_width=phys_w,
            physical_height=phys_h,
            vision_width=vision_img.width,
            vision_height=vision_img.height,
            origin_x=origin_x,
            origin_y=origin_y,
            scale_x=phys_w / max(1, vision_img.width),
            scale_y=phys_h / max(1, vision_img.height),
        )

    def get_cursor_pos(self) -> tuple[int, int]:
        if not self.available:
            return (0, 0)
        pt = ctypes.wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))

    def is_stop_hotkey_pressed(self) -> bool:
        if not self.available:
            return False
        # Global Escape OR Ctrl+Alt+Shift+S
        if self._user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
            return True
        ctrl = bool(self._user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        alt = bool(self._user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        shift = bool(self._user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
        s_key = bool(self._user32.GetAsyncKeyState(ord("S")) & 0x8000)
        return ctrl and alt and shift and s_key

    def _send_inputs(self, items: list[Any]) -> None:
        arr = (_INPUT * len(items))(*items)
        self._user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))

    def move_mouse(self, x: int, y: int) -> None:
        self._require_windows()
        self._user32.SetCursorPos(int(x), int(y))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self._require_windows()
        self.move_mouse(x, y)
        time.sleep(0.04)
        down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        if button == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif button == "middle":
            down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP

        for _ in range(max(1, min(3, clicks))):
            down = _INPUT(type=INPUT_MOUSE)
            down.union.mi = _MOUSEINPUT(dwFlags=down_flag)
            up = _INPUT(type=INPUT_MOUSE)
            up.union.mi = _MOUSEINPUT(dwFlags=up_flag)
            self._send_inputs([down, up])
            time.sleep(0.05)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 250) -> None:
        self._require_windows()
        self.move_mouse(x1, y1)
        time.sleep(0.04)
        down = _INPUT(type=INPUT_MOUSE)
        down.union.mi = _MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTDOWN)
        self._send_inputs([down])
        try:
            steps = max(5, min(30, duration_ms // 15))
            for i in range(1, steps + 1):
                t = i / steps
                self.move_mouse(int(x1 + (x2 - x1) * t), int(y1 + (y2 - y1) * t))
                time.sleep(max(0.005, duration_ms / 1000.0 / steps))
        finally:
            up = _INPUT(type=INPUT_MOUSE)
            up.union.mi = _MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTUP)
            self._send_inputs([up])

    def scroll(self, delta: int, x: int | None = None, y: int | None = None) -> None:
        self._require_windows()
        if x is not None and y is not None:
            self.move_mouse(x, y)
            time.sleep(0.03)
        ev = _INPUT(type=INPUT_MOUSE)
        ev.union.mi = _MOUSEINPUT(dwFlags=MOUSEEVENTF_WHEEL, mouseData=ctypes.wintypes.DWORD(int(delta) & 0xFFFFFFFF))
        self._send_inputs([ev])

    def type_text(self, text: str) -> None:
        self._require_windows()
        for ch in text:
            if ch == "\n":
                self.hotkey(["enter"])
                continue
            if ch == "\t":
                self.hotkey(["tab"])
                continue
            code = ord(ch)
            down = _INPUT(type=INPUT_KEYBOARD)
            down.union.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE)
            up = _INPUT(type=INPUT_KEYBOARD)
            up.union.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
            self._send_inputs([down, up])
            time.sleep(0.006)

    def _vk_event(self, vk: int, key_up: bool = False) -> Any:
        ev = _INPUT(type=INPUT_KEYBOARD)
        ev.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if key_up else 0)
        return ev

    def hotkey(self, keys: list[str]) -> None:
        self._require_windows()
        vks: list[int] = []
        for raw in keys:
            k = raw.strip().lower()
            if k not in KEY_NAME_TO_VK:
                raise ValueError(f"Unsupported key name: {raw}")
            vks.append(KEY_NAME_TO_VK[k])
        if not vks:
            return
        try:
            self._send_inputs([self._vk_event(vk, False) for vk in vks])
            time.sleep(0.05)
        finally:
            self._send_inputs([self._vk_event(vk, True) for vk in reversed(vks)])

    def release_modifiers(self) -> None:
        if not self.available:
            return
        self._send_inputs([self._vk_event(vk, True) for vk in (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN)])

    def list_windows(self) -> list[WindowInfo]:
        if not self.available:
            return []
        windows: list[WindowInfo] = []
        fg = self._user32.GetForegroundWindow()
        EnumProc = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _callback(hwnd: int, _lparam: int) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            length = self._user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            self._user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            rect = ctypes.wintypes.RECT()
            self._user32.GetWindowRect(hwnd, ctypes.byref(rect))
            if rect.right - rect.left < 60 or rect.bottom - rect.top < 40:
                return True
            windows.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    title=title,
                    left=int(rect.left),
                    top=int(rect.top),
                    right=int(rect.right),
                    bottom=int(rect.bottom),
                    is_active=(int(hwnd) == int(fg)),
                )
            )
            return True

        self._user32.EnumWindows(EnumProc(_callback), 0)
        return windows[:40]

    def focus_window(self, title_query: str) -> str:
        self._require_windows()
        q = (title_query or "").strip().lower()
        if not q:
            raise ValueError("Window title query is empty.")
        matches = [w for w in self.list_windows() if q in w.title.lower()]
        if not matches:
            return f"No visible window matching '{title_query}'."
        target = matches[0]
        self._user32.ShowWindow(target.hwnd, SW_RESTORE)
        self._user32.SetForegroundWindow(target.hwnd)
        return f"Focused window: {target.title}"

    def launch_app(self, target: str) -> str:
        self._require_windows()
        raw = (target or "").strip()
        if not raw:
            raise ValueError("App target is empty.")
        lower = raw.lower()
        if Path(raw).exists():
            os.startfile(raw)  # type: ignore[attr-defined]
            return f"Launched path: {raw}"
        for cand in APP_ALIASES.get(lower, []):
            if Path(cand).is_file():
                subprocess.Popen([cand])
                return f"Launched {raw} ({cand})"
            try:
                subprocess.Popen([cand])
                return f"Launched {raw} ({cand})"
            except FileNotFoundError:
                continue
        lnk = _resolve_shortcut_target(raw)
        if lnk:
            os.startfile(lnk)  # type: ignore[attr-defined]
            return f"Launched shortcut: {lnk}"
        raise ValueError(f"Could not resolve app '{raw}'. Provide an alias or exact file path.")

    def open_path(self, path: str) -> str:
        self._require_windows()
        raw = (path or "").strip()
        if raw.startswith(("http://", "https://")):
            import webbrowser
            webbrowser.open(raw)
            return f"Opened URL: {raw}"
        p = Path(raw)
        if not p.exists():
            raise FileNotFoundError(f"Path does not exist: {raw}")
        os.startfile(str(p))  # type: ignore[attr-defined]
        return f"Opened: {p}"

    def clipboard_get(self) -> str:
        self._require_windows()
        if not self._user32.OpenClipboard(None):
            return ""
        try:
            handle = self._user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._kernel32.GlobalUnlock(handle)
        finally:
            self._user32.CloseClipboard()

    def clipboard_set(self, text: str) -> None:
        self._require_windows()
        encoded = (text or "").encode("utf-16-le") + b"\x00\x00"
        if not self._user32.OpenClipboard(None):
            raise RuntimeError("Could not open Windows clipboard.")
        try:
            self._user32.EmptyClipboard()
            handle = self._kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            ptr = self._kernel32.GlobalLock(handle)
            ctypes.memmove(ptr, encoded, len(encoded))
            self._kernel32.GlobalUnlock(handle)
            self._user32.SetClipboardData(CF_UNICODETEXT, handle)
        finally:
            self._user32.CloseClipboard()

    def run_shell(self, command: str, cwd: str = "", timeout_seconds: int = 20) -> str:
        self._require_windows()
        work_dir = cwd if cwd and Path(cwd).is_dir() else str(Path.home())
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = ((res.stdout or "") + ("\n" + res.stderr if res.stderr else "")).strip()
        if len(out) > 4000:
            out = out[:4000] + "\n...(truncated)"
        return f"exit={res.returncode}\n{out}".strip()


@dataclass
class FakeDesktopDriver:
    """In-memory test double so Jarvis tests never touch real mouse, keyboard, or windows."""

    available: bool = True
    actions_log: list[tuple[str, Any]] = field(default_factory=list)
    windows: list[WindowInfo] = field(default_factory=lambda: [WindowInfo(1, "Notepad", 0, 0, 800, 600, True)])
    cursor: tuple[int, int] = (400, 300)
    esc_pressed: bool = False
    clipboard: str = ""

    def screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def capture_screen(self, max_width: int = 1280, all_screens: bool = False) -> ScreenCapture:
        img = Image.new("RGB", (640, 360), color=(24, 30, 40))
        png_buf = BytesIO()
        img.save(png_buf, format="PNG")
        jpg_buf = BytesIO()
        img.save(jpg_buf, format="JPEG", quality=70)
        return ScreenCapture(
            png_bytes=png_buf.getvalue(),
            thumb_bytes=jpg_buf.getvalue(),
            physical_width=1920,
            physical_height=1080,
            vision_width=640,
            vision_height=360,
            scale_x=3.0,
            scale_y=3.0,
        )

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def is_stop_hotkey_pressed(self) -> bool:
        return self.esc_pressed

    def move_mouse(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.actions_log.append(("move_mouse", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.cursor = (x, y)
        self.actions_log.append(("click", (x, y, button, clicks)))

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 250) -> None:
        self.cursor = (x2, y2)
        self.actions_log.append(("drag", (x1, y1, x2, y2)))

    def scroll(self, delta: int, x: int | None = None, y: int | None = None) -> None:
        self.actions_log.append(("scroll", (delta, x, y)))

    def type_text(self, text: str) -> None:
        self.actions_log.append(("type_text", text))

    def hotkey(self, keys: list[str]) -> None:
        self.actions_log.append(("hotkey", list(keys)))

    def release_modifiers(self) -> None:
        self.actions_log.append(("release_modifiers", None))

    def list_windows(self) -> list[WindowInfo]:
        return list(self.windows)

    def focus_window(self, title_query: str) -> str:
        self.actions_log.append(("focus_window", title_query))
        return f"Focused {title_query}"

    def launch_app(self, target: str) -> str:
        self.actions_log.append(("launch_app", target))
        return f"Launched {target}"

    def open_path(self, path: str) -> str:
        self.actions_log.append(("open_path", path))
        return f"Opened {path}"

    def clipboard_get(self) -> str:
        return self.clipboard

    def clipboard_set(self, text: str) -> None:
        self.clipboard = text
        self.actions_log.append(("clipboard_set", text))

    def run_shell(self, command: str, cwd: str = "", timeout_seconds: int = 20) -> str:
        self.actions_log.append(("run_shell", command))
        return "exit=0\nok"
