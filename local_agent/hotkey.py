"""Lightweight Windows frameless app-window launcher & global Alt+Space hotkey listener."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Callable

# Windows RegisterHotKey constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
WM_HOTKEY = 0x0312
HOTKEY_ID = 1042


def find_app_browser() -> str | None:
    """Locate Edge or Chrome for zero-bloat native frameless `--app=` windows."""
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return str(path)
    return None


def _work_area() -> tuple[int, int, int, int]:
    """Return usable Windows desktop rectangle (left, top, right, bottom) excluding taskbar."""
    if os.name == "nt":
        rect = wintypes.RECT()
        SPI_GETWORKAREA = 0x0030
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        user32 = ctypes.windll.user32
        return 0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)) - 48
    return 0, 0, 1280, 720


def open_app_window(
    url: str,
    *,
    width: int = 1120,
    height: int = 760,
    pos_x: int | None = None,
    pos_y: int | None = None,
    profile_name: str = "desktop",
) -> bool:
    """Open URL in a clean frameless native desktop window using Edge/Chrome --app mode."""
    browser = find_app_browser()
    if browser:
        user_data = Path.home() / ".local-agent" / f"win-{profile_name}"
        user_data.mkdir(parents=True, exist_ok=True)
        cmd = [
            browser,
            f"--app={url}",
            f"--window-size={width},{height}",
            f"--user-data-dir={user_data}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
        ]
        if pos_x is not None and pos_y is not None:
            cmd.append(f"--window-position={pos_x},{pos_y}")
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    webbrowser.open(url)
    return False


_WATCHDOG_LOCK = threading.Lock()
_WATCHDOG_STARTED = False
_USER32_TYPED = False


def _configure_win32_apis() -> None:
    """Declare exact 64-bit Win32 argtypes/restypes so HWND_TOPMOST (-1) never fails silently."""
    global _USER32_TYPED
    if os.name != "nt" or _USER32_TYPED:
        return
    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    _USER32_TYPED = True


def pin_hwnd_topmost(hwnd: int, *, show: bool = False) -> bool:
    """Apply WS_EX_TOPMOST cleanly on 64-bit Windows without stealing focus."""
    if os.name != "nt" or not hwnd:
        return False
    _configure_win32_apis()
    user32 = ctypes.windll.user32
    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    if show:
        flags |= SWP_SHOWWINDOW
    return bool(user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0, flags))


def _is_slim_bar_rect(hwnd: int) -> bool:
    """Return True if window's normal (un-minimized) height is <= 180px (slim prompt bar)."""
    if os.name != "nt":
        return False

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.UINT),
            ("flags", wintypes.UINT),
            ("showCmd", wintypes.UINT),
            ("ptMinPosition", wintypes.POINT),
            ("ptMaxPosition", wintypes.POINT),
            ("rcNormalPosition", wintypes.RECT),
        ]

    wp = WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(WINDOWPLACEMENT)
    if ctypes.windll.user32.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(wp)):
        rc = wp.rcNormalPosition
        return (rc.bottom - rc.top) <= 180
    return False


def _find_all_bottom_bar_hwnds(title_exact: str = "Fawri Bar") -> list[int]:
    """Locate ALL slim bottom prompt bar windows (strictly excluding the full desktop window)."""
    if os.name != "nt":
        return []
    _configure_win32_apis()
    user32 = ctypes.windll.user32
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    matched: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        cls_buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls_buf, 64)
        if cls_buf.value != "Chrome_WidgetWin_1":
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title not in {title_exact, "Fawri Bar", "Fawri", "LocalAgent", "127.0.0.1"}:
            return True
        # Distinguish cleanly even when minimized using rcNormalPosition height!
        if title == "Fawri Bar" or _is_slim_bar_rect(int(hwnd)):
            matched.append(int(hwnd))
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    return matched


def _find_bottom_bar_hwnd(title_exact: str = "Fawri Bar") -> int | None:
    found = _find_all_bottom_bar_hwnds(title_exact)
    return found[0] if found else None


def _keep_window_topmost_loop(title_exact: str = "Fawri Bar", interval_sec: float = 0.5) -> None:
    """Keep the slim prompt bar permanently pinned above newly opened apps until closed."""
    if os.name != "nt":
        return
    _configure_win32_apis()
    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOPMOST = 0x00000008
    while True:
        try:
            hwnd = _find_bottom_bar_hwnd(title_exact)
            if hwnd and not user32.IsIconic(wintypes.HWND(hwnd)):
                ex_style = user32.GetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE)
                if not (ex_style & WS_EX_TOPMOST):
                    pin_hwnd_topmost(hwnd)
                else:
                    pin_hwnd_topmost(hwnd)
        except Exception:
            pass
        time.sleep(interval_sec)


def ensure_topmost_watchdog(title_exact: str = "Fawri Bar") -> None:
    """Start the singleton topmost watchdog daemon thread once per process."""
    global _WATCHDOG_STARTED
    if os.name != "nt":
        return
    with _WATCHDOG_LOCK:
        if _WATCHDOG_STARTED:
            return
        _WATCHDOG_STARTED = True
        threading.Thread(
            target=_keep_window_topmost_loop,
            kwargs={"title_exact": title_exact},
            daemon=True,
        ).start()


def _pin_window_topmost(title_exact: str = "Fawri Bar", *, timeout_sec: float = 8.0) -> None:
    """Pin the slim prompt bar as soon as it appears and ensure the watchdog keeps it on top."""
    if os.name != "nt":
        return
    _configure_win32_apis()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        hwnd = _find_bottom_bar_hwnd(title_exact)
        if hwnd:
            pin_hwnd_topmost(hwnd, show=True)
            break
        time.sleep(0.2)
    ensure_topmost_watchdog(title_exact)


def _find_full_app_hwnd(title_exact: str = "Fawri") -> int | None:
    """Locate an already-open full Fawri desktop window (strictly excluding slim bar even if minimized)."""
    if os.name != "nt":
        return None
    _configure_win32_apis()
    user32 = ctypes.windll.user32
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    valid_titles = {title_exact, "Fawri", "LocalAgent"}
    matched: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        cls_buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls_buf, 64)
        if cls_buf.value != "Chrome_WidgetWin_1":
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if buf.value.strip() not in valid_titles:
            return True
        if _is_slim_bar_rect(int(hwnd)):
            return True
        matched.append(int(hwnd))
        return False

    user32.EnumWindows(EnumProc(_cb), 0)
    return matched[0] if matched else None


def close_bottom_bar(title_exact: str = "Fawri Bar") -> bool:
    """Close ALL slim bottom prompt bar windows while keeping the tray & full app alive."""
    if os.name != "nt":
        return False
    _configure_win32_apis()
    WM_CLOSE = 0x0010
    hwnds = _find_all_bottom_bar_hwnds(title_exact)
    closed = False
    for h in hwnds:
        if ctypes.windll.user32.PostMessageW(wintypes.HWND(h), WM_CLOSE, 0, 0):
            closed = True
    return closed


def open_full_app_window(url: str, *, width: int = 1160, height: int = 780) -> bool:
    """Open (or raise if already open) the full centered Fawri desktop app window and close the slim bar."""
    existing = _find_full_app_hwnd("Fawri")
    if existing and os.name == "nt":
        _configure_win32_apis()
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(wintypes.HWND(existing)):
            user32.ShowWindow(wintypes.HWND(existing), SW_RESTORE)
        user32.SetForegroundWindow(wintypes.HWND(existing))
        close_bottom_bar("Fawri Bar")
        return True

    left, top, right, bottom = _work_area()
    area_w = max(width, right - left)
    area_h = max(height, bottom - top)
    pos_x = left + max(0, (area_w - width) // 2)
    pos_y = top + max(0, (area_h - height) // 2)
    ok = open_app_window(url, width=width, height=height, pos_x=pos_x, pos_y=pos_y, profile_name="desktop")
    time.sleep(0.25)
    close_bottom_bar("Fawri Bar")
    return ok


def open_bottom_bar(url: str, *, width: int = 780, height: int = 84) -> bool:
    """Open (or raise & re-pin) the fixed-size always-on-top prompt bar above the taskbar."""
    existing = _find_bottom_bar_hwnd("Fawri Bar")
    if existing and os.name == "nt":
        _configure_win32_apis()
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(wintypes.HWND(existing)):
            user32.ShowWindow(wintypes.HWND(existing), SW_RESTORE)
        pin_hwnd_topmost(existing, show=True)
        user32.SetForegroundWindow(wintypes.HWND(existing))
        ensure_topmost_watchdog("Fawri Bar")
        return True

    left, _top, right, bottom = _work_area()
    area_w = max(width, right - left)
    pos_x = left + (area_w - width) // 2
    pos_y = max(0, bottom - height - 10)
    ok = open_app_window(url, width=width, height=height, pos_x=pos_x, pos_y=pos_y, profile_name="overlay")
    threading.Thread(target=_pin_window_topmost, kwargs={"title_exact": "Fawri Bar"}, daemon=True).start()
    return ok


class GlobalHotkeyListener:
    """Registers a global Windows hotkey (Alt+Space, fallback Ctrl+Alt+Space) with zero extra deps."""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self.on_trigger = on_trigger
        self.label: str = "inactive"
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()

    def start(self) -> str:
        """Start listening on a daemon thread and return the active hotkey label."""
        if os.name != "nt":
            self.label = "unsupported"
            return self.label
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self.label

    def stop(self) -> None:
        if os.name == "nt" and self._thread_id is not None:
            WM_QUIT = 0x0012
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        if user32.RegisterHotKey(None, HOTKEY_ID, MOD_ALT | MOD_NOREPEAT, VK_SPACE):
            self.label = "Alt+Space"
        elif user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE):
            self.label = "Ctrl+Alt+Space"
        else:
            self.label = "unavailable"
            self._ready.set()
            return

        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        self.on_trigger()
                    except Exception:
                        pass
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)
