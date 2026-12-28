"""Zero-cost native Windows desktop utility tools (volume, media, brightness, clipboard, screenshot, quick actions)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

import pyperclip
from PIL import ImageGrab
from pydantic import BaseModel, Field

from local_agent.tools import ToolRegistry, ToolResult

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# Win32 virtual key codes for media & volume keys
_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF
_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_STOP = 0xB2
_VK_MEDIA_PLAY_PAUSE = 0xB3
_VK_LWIN = 0x5B
_VK_D = 0x44
_KEYEVENTF_KEYUP = 0x0002


def _tap_vk(vk: int, count: int = 1, delay_sec: float = 0.01) -> None:
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    for _ in range(max(1, count)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        if delay_sec > 0 and count > 1:
            time.sleep(delay_sec)


class VolumeArgs(BaseModel):
    action: Literal["up", "down", "mute", "set"] = Field(description="up, down, mute, or set (0..100).")
    steps: int = Field(default=5, ge=1, le=50, description="Key steps for up/down (each step ~2% on Windows).")
    level: int | None = Field(default=None, ge=0, le=100, description="Target volume percent when action='set'.")


class MediaArgs(BaseModel):
    action: Literal["play_pause", "next", "prev", "stop"] = Field(description="Media playback command.")


class BrightnessArgs(BaseModel):
    level: int | None = Field(default=None, ge=0, le=100, description="Exact screen brightness percent (0..100).")
    delta: int | None = Field(default=None, ge=-100, le=100, description="Relative brightness change, e.g. +15 or -15.")


class ClipboardArgs(BaseModel):
    action: Literal["read", "write", "clear"] = Field(description="read, write, or clear clipboard.")
    text: str = Field(default="", description="Text to copy when action='write'.")


class ScreenshotArgs(BaseModel):
    save_path: str | None = Field(default=None, description="Optional target PNG path (defaults to ~/Pictures).")


class QuickActionArgs(BaseModel):
    action: Literal["lock", "sleep", "empty_recycle_bin", "toggle_dark_mode", "show_desktop"] = Field(
        description="Safe Windows quick action."
    )


def _handle_volume(args: VolumeArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="التحكم في الصوت متاح على Windows فقط.", error="Windows only")
    if args.action == "mute":
        _tap_vk(_VK_VOLUME_MUTE, 1)
        return ToolResult(ok=True, summary="تم تبديل كتم الصوت.", data={"action": "mute"})
    if args.action == "up":
        _tap_vk(_VK_VOLUME_UP, args.steps)
        return ToolResult(ok=True, summary=f"تم رفع الصوت ({args.steps * 2}% تقريباً).", data={"action": "up", "steps": args.steps})
    if args.action == "down":
        _tap_vk(_VK_VOLUME_DOWN, args.steps)
        return ToolResult(ok=True, summary=f"تم خفض الصوت ({args.steps * 2}% تقريباً).", data={"action": "down", "steps": args.steps})
    # action == "set": zero cleanly via 50 down taps then raise level // 2 steps (zero extra deps).
    target = 50 if args.level is None else max(0, min(100, int(args.level)))
    _tap_vk(_VK_VOLUME_DOWN, 50, delay_sec=0.002)
    up_steps = round(target / 2)
    if up_steps > 0:
        _tap_vk(_VK_VOLUME_UP, up_steps, delay_sec=0.002)
    return ToolResult(ok=True, summary=f"تم ضبط الصوت عند {target}% تقريباً.", data={"action": "set", "level": target})


def _handle_media(args: MediaArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="التحكم في الوسائط متاح على Windows فقط.", error="Windows only")
    mapping = {
        "play_pause": (_VK_MEDIA_PLAY_PAUSE, "تم تشغيل/إيقاف الوسائط."),
        "next": (_VK_MEDIA_NEXT_TRACK, "تم الانتقال للمقطع التالي."),
        "prev": (_VK_MEDIA_PREV_TRACK, "تم الرجوع للمقطع السابق."),
        "stop": (_VK_MEDIA_STOP, "تم إيقاف الوسائط."),
    }
    vk, msg = mapping[args.action]
    _tap_vk(vk, 1)
    return ToolResult(ok=True, summary=msg, data={"action": args.action})


def _handle_brightness(args: BrightnessArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="تعديل السطوع متاح على Windows فقط.", error="Windows only")
    from local_agent.tools.pc_diagnostics import get_brightness_pct

    if args.level is not None:
        target = max(0, min(100, int(args.level)))
    elif args.delta is not None:
        cur = get_brightness_pct()
        base = 50 if cur is None else cur
        target = max(0, min(100, base + int(args.delta)))
    else:
        cur = get_brightness_pct()
        if cur is None:
            return ToolResult(ok=False, summary="الشاشة الحالية لا تدعم قراءة/ضبط السطوع عبر WMI.", error="WMI brightness unsupported")
        return ToolResult(ok=True, summary=f"سطوع الشاشة الحالي: {cur}%.", data={"brightness_pct": cur})

    ps_cmd = (
        "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target}}} | Out-Null; "
        f"Write-Output {target}"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=6,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        return ToolResult(
            ok=False,
            summary="تعذّر تعديل سطوع الشاشة (قد تكون شاشة خارجية لا تدعم WMI).",
            error=(proc.stderr or proc.stdout).strip()[:200],
        )
    return ToolResult(ok=True, summary=f"تم ضبط سطوع الشاشة على {target}%.", data={"brightness_pct": target})


def _handle_clipboard(args: ClipboardArgs) -> ToolResult:
    if args.action == "read":
        content = pyperclip.paste() or ""
        preview = content if len(content) <= 2000 else content[:2000] + " ...[truncated]"
        summary = "الحافظة فارغة." if not content else f"محتوى الحافظة ({len(content)} حرف)."
        return ToolResult(ok=True, summary=summary, data={"text": preview, "length": len(content)})
    if args.action == "clear":
        pyperclip.copy("")
        return ToolResult(ok=True, summary="تم مسح الحافظة.", data={"length": 0})
    pyperclip.copy(args.text)
    return ToolResult(ok=True, summary=f"تم نسخ النص إلى الحافظة ({len(args.text)} حرف).", data={"length": len(args.text)})


def _handle_screenshot(args: ScreenshotArgs) -> ToolResult:
    if args.save_path:
        dest = Path(args.save_path).expanduser().resolve()
    else:
        pics = Path.home() / "Pictures"
        pics.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = pics / f"Fawri_{stamp}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    img = ImageGrab.grab()
    img.save(dest, format="PNG")
    return ToolResult(
        ok=True,
        summary=f"تم حفظ لقطة الشاشة: {dest}",
        data={"path": str(dest), "width": img.width, "height": img.height},
    )


def _toggle_windows_dark_mode() -> str:
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        try:
            cur_val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        except FileNotFoundError:
            cur_val = 1
        new_val = 0 if int(cur_val) == 1 else 1
        winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, new_val)
        winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, new_val)
    return "dark" if new_val == 0 else "light"


def _handle_quick_action(args: QuickActionArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="هذا الإجراء متاح على Windows فقط.", error="Windows only")
    if args.action == "lock":
        ctypes.windll.user32.LockWorkStation()
        return ToolResult(ok=True, summary="تم قفل الشاشة.", data={"action": "lock"})
    if args.action == "sleep":
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        return ToolResult(ok=True, summary="تم تفعيل وضع السكون.", data={"action": "sleep"})
    if args.action == "empty_recycle_bin":
        # SHERB_NOCONFIRMATION (1) | SHERB_NOPROGRESSUI (2) | SHERB_NOSOUND (4) = 7
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x00000007)
        return ToolResult(ok=True, summary="تم تفريغ سلة المحذوفات.", data={"action": "empty_recycle_bin"})
    if args.action == "toggle_dark_mode":
        mode = _toggle_windows_dark_mode()
        ar_mode = "الوضع الداكن" if mode == "dark" else "الوضع الفاتح"
        return ToolResult(ok=True, summary=f"تم التبديل إلى {ar_mode}.", data={"mode": mode})
    # show_desktop -> Win + D
    user32 = ctypes.windll.user32
    user32.keybd_event(_VK_LWIN, 0, 0, 0)
    user32.keybd_event(_VK_D, 0, 0, 0)
    user32.keybd_event(_VK_D, 0, _KEYEVENTF_KEYUP, 0)
    user32.keybd_event(_VK_LWIN, 0, _KEYEVENTF_KEYUP, 0)
    return ToolResult(ok=True, summary="تم إظهار سطح المكتب.", data={"action": "show_desktop"})


def register_win_control_tools(registry: ToolRegistry) -> None:
    """Register 6 zero-cost offline Windows utility tools."""
    registry.register(
        name="control_volume",
        description="Adjust Windows system volume (up, down, mute, or set 0..100).",
        args_model=VolumeArgs,
        handler=_handle_volume,
    )
    registry.register(
        name="control_media",
        description="Control active media playback (play_pause, next, prev, stop).",
        args_model=MediaArgs,
        handler=_handle_media,
    )
    registry.register(
        name="set_brightness",
        description="Set laptop screen brightness (0..100) or adjust by delta (+/-).",
        args_model=BrightnessArgs,
        handler=_handle_brightness,
    )
    registry.register(
        name="clipboard_tool",
        description="Read, write (UTF-8 Arabic-safe), or clear the Windows clipboard.",
        args_model=ClipboardArgs,
        handler=_handle_clipboard,
    )
    registry.register(
        name="take_screenshot",
        description="Capture and save a full-screen PNG screenshot locally (defaults to ~/Pictures).",
        args_model=ScreenshotArgs,
        handler=_handle_screenshot,
    )
    registry.register(
        name="system_quick_action",
        description="Run safe Windows quick actions: lock, sleep, empty_recycle_bin, toggle_dark_mode, show_desktop.",
        args_model=QuickActionArgs,
        handler=_handle_quick_action,
    )
