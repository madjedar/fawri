"""Tests for zero-cost native Windows utility tools, AR/EN fast-path matching, router, and voice noise gate."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from local_agent.config import AppConfig
from local_agent.fast_path import match_fast_path
from local_agent.router import select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry


def _registry(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    return build_default_registry(store, cfg)


def test_win_control_tools_registered(tmp_path: Path) -> None:
    names = _registry(tmp_path).names()
    assert len(names) == 61
    for tool_name in (
        "control_volume",
        "control_media",
        "set_brightness",
        "clipboard_tool",
        "take_screenshot",
        "system_quick_action",
    ):
        assert tool_name in names


def test_win_control_fast_path_ar_and_en() -> None:
    cases = [
        ("ارفع الصوت", "control_volume", {"action": "up", "steps": 5}),
        ("volume up", "control_volume", {"action": "up", "steps": 5}),
        ("خفض الصوت", "control_volume", {"action": "down", "steps": 5}),
        ("mute", "control_volume", {"action": "mute"}),
        ("اكتم الصوت", "control_volume", {"action": "mute"}),
        ("volume 60", "control_volume", {"action": "set", "level": 60}),
        ("الصوت 40", "control_volume", {"action": "set", "level": 40}),
        ("pause music", "control_media", {"action": "play_pause"}),
        ("اوقف الموسيقى", "control_media", {"action": "play_pause"}),
        ("next song", "control_media", {"action": "next"}),
        ("الاغنية التالية", "control_media", {"action": "next"}),
        ("previous track", "control_media", {"action": "prev"}),
        ("brightness 75", "set_brightness", {"level": 75}),
        ("السطوع 50", "set_brightness", {"level": 50}),
        ("dim screen", "set_brightness", {"delta": -15}),
        ("read clipboard", "clipboard_tool", {"action": "read"}),
        ("اقرأ الحافظة", "clipboard_tool", {"action": "read"}),
        ("clear clipboard", "clipboard_tool", {"action": "clear"}),
        ("take a screenshot", "take_screenshot", {}),
        ("لقطة شاشة", "take_screenshot", {}),
        ("lock screen", "system_quick_action", {"action": "lock"}),
        ("اقفل الشاشة", "system_quick_action", {"action": "lock"}),
        ("empty recycle bin", "system_quick_action", {"action": "empty_recycle_bin"}),
        ("فرغ السلة", "system_quick_action", {"action": "empty_recycle_bin"}),
        ("dark mode", "system_quick_action", {"action": "toggle_dark_mode"}),
        ("الوضع الليلي", "system_quick_action", {"action": "toggle_dark_mode"}),
        ("show desktop", "system_quick_action", {"action": "show_desktop"}),
        ("اظهر سطح المكتب", "system_quick_action", {"action": "show_desktop"}),
    ]
    for prompt, expected_tool, expected_args in cases:
        match = match_fast_path(prompt)
        assert match is not None, f"Expected fast-path match for: {prompt!r}"
        assert match.tool == expected_tool, f"Wrong tool for {prompt!r}: {match.tool}"
        assert match.args == expected_args, f"Wrong args for {prompt!r}: {match.args}"


def test_win_control_handlers_mocked(tmp_path: Path) -> None:
    reg = _registry(tmp_path)

    with patch("local_agent.tools.win_controls._tap_vk") as mock_tap:
        assert reg.execute("control_volume", {"action": "up", "steps": 3}).ok is True
        mock_tap.assert_called_once()
        mock_tap.reset_mock()
        assert reg.execute("control_volume", {"action": "set", "level": 40}).ok is True
        assert mock_tap.call_count == 2
        mock_tap.reset_mock()
        assert reg.execute("control_media", {"action": "next"}).ok is True
        mock_tap.assert_called_once()

    with patch("local_agent.tools.win_controls.pyperclip.copy") as mock_copy, patch(
        "local_agent.tools.win_controls.pyperclip.paste", return_value="مرحبا"
    ):
        assert reg.execute("clipboard_tool", {"action": "write", "text": "تجربة"}).ok is True
        mock_copy.assert_called_once_with("تجربة")
        r_read = reg.execute("clipboard_tool", {"action": "read"})
        assert r_read.ok is True and r_read.data["text"] == "مرحبا"

    shot_path = tmp_path / "shot.png"
    with patch("local_agent.tools.win_controls.ImageGrab.grab", return_value=Image.new("RGB", (64, 48), (10, 20, 30))):
        r_shot = reg.execute("take_screenshot", {"save_path": str(shot_path)})
        assert r_shot.ok is True
        assert shot_path.exists()

    with patch("local_agent.tools.win_controls.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="70", stderr="")
        assert reg.execute("set_brightness", {"level": 70}).ok is True
        assert mock_run.called

    with patch("local_agent.tools.win_controls.ctypes.windll.user32.LockWorkStation", return_value=1) as mock_lock, patch(
        "local_agent.tools.win_controls.ctypes.windll.shell32.SHEmptyRecycleBinW", return_value=0
    ) as mock_bin, patch("local_agent.tools.win_controls._toggle_windows_dark_mode", return_value="dark"):
        assert reg.execute("system_quick_action", {"action": "lock"}).ok is True
        mock_lock.assert_called_once()
        assert reg.execute("system_quick_action", {"action": "empty_recycle_bin"}).ok is True
        mock_bin.assert_called_once()
        r_dm = reg.execute("system_quick_action", {"action": "toggle_dark_mode"})
        assert r_dm.ok is True and r_dm.data["mode"] == "dark"


def test_router_and_voice_noise_gate(tmp_path: Path) -> None:
    names = _registry(tmp_path).names()
    routed = select_tools_for_prompt("turn up volume and dim screen", names)
    assert "control_volume" in routed
    assert "set_brightness" in routed

    voice_js = (Path(__file__).resolve().parent.parent / "local_agent" / "static" / "voice.js").read_text(encoding="utf-8")
    for token in ("voicedFrames", "peakRms", "likelyNoise", "تم بلوغ حد الطلبات"):
        assert token in voice_js
