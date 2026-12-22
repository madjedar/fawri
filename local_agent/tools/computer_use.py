"""Real Computer Use tools: DPI-aware screenshots, mouse click/drag/scroll, Arabic-safe typing & hotkeys."""

from __future__ import annotations

import base64
import ctypes
import io
import os
import time
from typing import Any, Literal

from PIL import Image, ImageGrab
from pydantic import BaseModel, Field

from local_agent.tools import ToolRegistry, ToolResult


def _ensure_dpi_aware() -> None:
    if os.name == "nt":
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def get_screen_size() -> tuple[int, int]:
    """Return physical primary screen resolution (width, height)."""
    _ensure_dpi_aware()
    if os.name == "nt":
        user32 = ctypes.windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    import pyautogui

    sz = pyautogui.size()
    return int(sz.width), int(sz.height)


def norm_to_px(x: float, y: float, width: int, height: int) -> tuple[int, int]:
    """Convert normalized 0..1000 coordinates to clamped physical screen pixels."""
    nx = max(0.0, min(1000.0, float(x)))
    ny = max(0.0, min(1000.0, float(y)))
    px = int(round((nx / 1000.0) * max(1, width - 1)))
    py = int(round((ny / 1000.0) * max(1, height - 1)))
    return px, py


def get_active_window_title() -> str:
    """Return foreground Windows window title (empty if unavailable)."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def focus_window_by_title(title_substr: str) -> str | None:
    """Restore & bring a visible window whose title contains title_substr to the foreground."""
    if os.name != "nt" or not title_substr.strip():
        return None
    needle = title_substr.strip().lower()
    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []

    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and needle in title.lower():
            found.append((hwnd, title))
            return False
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    if not found:
        return None

    hwnd, title = found[0]
    SW_RESTORE = 9
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        return title
    except Exception:
        return title


def _capture_jpeg_data_url(*, max_width: int = 1024, quality: int = 65) -> tuple[str, int, int, int, int]:
    """Capture primary screen, return (data_url, orig_w, orig_h, sent_w, sent_h)."""
    _ensure_dpi_aware()
    img = ImageGrab.grab(all_screens=False)
    orig_w, orig_h = img.size
    if orig_w > max_width:
        ratio = max_width / float(orig_w)
        sent_w = max_width
        sent_h = max(1, int(round(orig_h * ratio)))
        img = img.resize((sent_w, sent_h), Image.Resampling.LANCZOS)
    else:
        sent_w, sent_h = orig_w, orig_h

    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}", orig_w, orig_h, sent_w, sent_h


def _load_pyautogui() -> Any:
    _ensure_dpi_aware()
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.08
    return pyautogui


_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "cmd": "win",
    "command": "win",
    "super": "win",
    "windows": "win",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "pgup": "pageup",
    "pgdn": "pagedown",
}


class LookAtScreenArgs(BaseModel):
    focus_window: str | None = Field(
        default=None,
        description="Optional app/window title to bring to front before capturing (e.g. 'CapCut', 'Chrome').",
    )


class MouseClickArgs(BaseModel):
    x: float = Field(ge=0, le=1000, description="Normalized horizontal position 0..1000 (0=left, 1000=right).")
    y: float = Field(ge=0, le=1000, description="Normalized vertical position 0..1000 (0=top, 1000=bottom).")
    button: Literal["left", "right", "middle"] = Field(default="left")
    clicks: int = Field(default=1, ge=1, le=3)


class MouseDragArgs(BaseModel):
    start_x: float = Field(ge=0, le=1000)
    start_y: float = Field(ge=0, le=1000)
    end_x: float = Field(ge=0, le=1000)
    end_y: float = Field(ge=0, le=1000)
    duration: float = Field(default=0.45, ge=0.05, le=3.0)


class MouseScrollArgs(BaseModel):
    x: float = Field(default=500, ge=0, le=1000)
    y: float = Field(default=500, ge=0, le=1000)
    amount: int = Field(description="Positive scrolls up, negative scrolls down (e.g. -5 or 5).")


class KeyboardTypeArgs(BaseModel):
    text: str = Field(description="Text to type into the currently focused field (Arabic & English supported).")
    press_enter: bool = Field(default=False)


class KeyboardHotkeyArgs(BaseModel):
    keys: list[str] = Field(description="Key names to press together, e.g. ['ctrl', 'b'], ['space'], ['ctrl', 'z'].")


class WaitSecondsArgs(BaseModel):
    seconds: float = Field(default=1.0, ge=0.1, le=10.0)


def register_computer_use_tools(registry: ToolRegistry) -> None:
    """Register Vision + mouse + keyboard Computer Use tools for controlling any Windows app."""

    def look_at_screen(args: LookAtScreenArgs) -> ToolResult:
        focused: str | None = None
        if args.focus_window:
            focused = focus_window_by_title(args.focus_window)
        data_url, orig_w, orig_h, sent_w, sent_h = _capture_jpeg_data_url()
        active = get_active_window_title()
        note = (
            f"التقطت لقطة للشاشة ({orig_w}x{orig_h}). "
            + (f"النافذة النشطة: {active}." if active else "")
        )
        if args.focus_window and not focused:
            note += f" (تنبيه: لم أجد نافذة باسم '{args.focus_window}')"
        return ToolResult(
            ok=True,
            summary=note,
            data={
                "screen_w": orig_w,
                "screen_h": orig_h,
                "sent_w": sent_w,
                "sent_h": sent_h,
                "active_window": active,
                "coord_system": "normalized 0..1000 (origin top-left)",
            },
            attachment_image_url=data_url,
        )

    def mouse_click(args: MouseClickArgs) -> ToolResult:
        pg = _load_pyautogui()
        w, h = get_screen_size()
        px, py = norm_to_px(args.x, args.y, w, h)
        pg.moveTo(px, py, duration=0.12)
        pg.click(px, py, clicks=args.clicks, button=args.button)
        return ToolResult(
            ok=True,
            summary=f"تم النقر ({args.button} x{args.clicks}) عند ({int(args.x)}, {int(args.y)}) -> ({px}, {py}).",
            data={"norm": [args.x, args.y], "px": [px, py], "active_window": get_active_window_title()},
        )

    def mouse_drag(args: MouseDragArgs) -> ToolResult:
        pg = _load_pyautogui()
        w, h = get_screen_size()
        sx, sy = norm_to_px(args.start_x, args.start_y, w, h)
        ex, ey = norm_to_px(args.end_x, args.end_y, w, h)
        pg.moveTo(sx, sy, duration=0.1)
        pg.dragTo(ex, ey, duration=args.duration, button="left")
        return ToolResult(
            ok=True,
            summary=f"تم السحب من ({int(args.start_x)}, {int(args.start_y)}) إلى ({int(args.end_x)}, {int(args.end_y)}).",
            data={"from_px": [sx, sy], "to_px": [ex, ey]},
        )

    def mouse_scroll(args: MouseScrollArgs) -> ToolResult:
        pg = _load_pyautogui()
        w, h = get_screen_size()
        px, py = norm_to_px(args.x, args.y, w, h)
        pg.moveTo(px, py, duration=0.08)
        pg.scroll(int(args.amount * 120), x=px, y=py)
        return ToolResult(
            ok=True,
            summary=f"تم التمرير بمقدار {args.amount} عند ({int(args.x)}, {int(args.y)}).",
            data={"px": [px, py], "amount": args.amount},
        )

    def keyboard_type(args: KeyboardTypeArgs) -> ToolResult:
        pg = _load_pyautogui()
        import pyperclip

        prev_clip: str | None = None
        try:
            prev_clip = pyperclip.paste()
        except Exception:
            prev_clip = None

        pyperclip.copy(args.text)
        time.sleep(0.05)
        pg.hotkey("ctrl", "v")
        time.sleep(0.08)
        if args.press_enter:
            pg.press("enter")

        if prev_clip is not None and len(prev_clip) < 50_000:
            try:
                time.sleep(0.05)
                pyperclip.copy(prev_clip)
            except Exception:
                pass

        preview = args.text if len(args.text) <= 40 else args.text[:37] + "..."
        return ToolResult(
            ok=True,
            summary=f"تمت كتابة النص: '{preview}'" + (" + Enter" if args.press_enter else ""),
            data={"chars": len(args.text), "enter": args.press_enter},
        )

    def keyboard_hotkey(args: KeyboardHotkeyArgs) -> ToolResult:
        if not args.keys:
            return ToolResult(ok=False, summary="قائمة المفاتيح فارغة.", error="Empty keys")
        pg = _load_pyautogui()
        normalized = [_KEY_ALIASES.get(k.strip().lower(), k.strip().lower()) for k in args.keys if k.strip()]
        if len(normalized) == 1:
            pg.press(normalized[0])
        else:
            pg.hotkey(*normalized)
        combo = "+".join(normalized)
        return ToolResult(ok=True, summary=f"تم الضغط على الاختصار: {combo}", data={"keys": normalized})

    def wait_seconds(args: WaitSecondsArgs) -> ToolResult:
        time.sleep(args.seconds)
        return ToolResult(ok=True, summary=f"تم الانتظار {args.seconds:.1f} ثانية.", data={"seconds": args.seconds})

    registry.register(
        name="look_at_screen",
        description="Capture a screenshot (optionally focusing a window like 'CapCut') so you can see the UI and locate coordinates (0..1000).",
        args_model=LookAtScreenArgs,
        handler=look_at_screen,
    )
    registry.register(
        name="mouse_click",
        description="Click the mouse at normalized 0..1000 coordinates (origin top-left).",
        args_model=MouseClickArgs,
        handler=mouse_click,
    )
    registry.register(
        name="mouse_drag",
        description="Drag from (start_x, start_y) to (end_x, end_y) in 0..1000 coords (timeline scrubbing, moving clips, sliders).",
        args_model=MouseDragArgs,
        handler=mouse_drag,
    )
    registry.register(
        name="mouse_scroll",
        description="Scroll up (+) or down (-) at normalized 0..1000 coordinates.",
        args_model=MouseScrollArgs,
        handler=mouse_scroll,
    )
    registry.register(
        name="keyboard_type",
        description="Type Arabic or English text into the currently focused field via clipboard paste.",
        args_model=KeyboardTypeArgs,
        handler=keyboard_type,
    )
    registry.register(
        name="keyboard_hotkey",
        description="Press a keyboard key or shortcut, e.g. ['ctrl', 'b'] to split clip in CapCut, ['space'] play/pause, ['ctrl', 'z'] undo.",
        args_model=KeyboardHotkeyArgs,
        handler=keyboard_hotkey,
    )
    registry.register(
        name="wait_seconds",
        description="Pause briefly (0.1..10s) for an app animation, dialog, or export step to settle.",
        args_model=WaitSecondsArgs,
        handler=wait_seconds,
    )
