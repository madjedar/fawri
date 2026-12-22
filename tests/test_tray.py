"""Tests for tray icon generation and shortcut helpers."""

from __future__ import annotations

from pathlib import Path

from local_agent.tray import (
    ICON_PATH,
    _desktop_shortcut_path,
    _pythonw_executable,
    _startup_shortcut_path,
    ensure_icon_file,
    generate_icon_image,
)


def test_icon_generation_and_paths():
    img = generate_icon_image(128)
    assert img.size == (128, 128)
    assert img.mode == "RGBA"

    ico = ensure_icon_file()
    assert ico == ICON_PATH
    assert ico.exists() and ico.stat().st_size > 1000

    assert _pythonw_executable().exists()
    assert _desktop_shortcut_path().name == "Fawri.lnk"
    assert _startup_shortcut_path().name == "Fawri.lnk"


def test_win32_pin_hwnd_topmost():
    import ctypes
    import os

    if os.name != "nt":
        return

    from ctypes import wintypes

    from local_agent.hotkey import _configure_win32_apis, pin_hwnd_topmost

    _configure_win32_apis()
    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = wintypes.HWND
    hwnd = user32.CreateWindowExW(0, "STATIC", "LA_TOPMOST_TEST", 0x80000000, 0, 0, 10, 10, None, None, None, None)
    assert hwnd
    try:
        assert pin_hwnd_topmost(int(hwnd), show=True) is True
        ex_style = user32.GetWindowLongW(wintypes.HWND(hwnd), -20)
        assert bool(ex_style & 0x00000008) is True
    finally:
        user32.DestroyWindow(wintypes.HWND(hwnd))
