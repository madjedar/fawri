"""Tests for Computer Use (Vision + mouse + drag + scroll + Arabic typing + hotkeys + Stop)."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from local_agent.agent import LocalAgent, _prune_old_screenshots
from local_agent.cloud_client import ChatResponse, ParsedToolCall, _to_openai_messages
from local_agent.config import AppConfig
from local_agent.router import select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.server import create_app
from local_agent.tools import build_default_registry
from local_agent.tools.computer_use import norm_to_px


def test_norm_to_px_and_clamping():
    assert norm_to_px(0, 0, 1920, 1080) == (0, 0)
    assert norm_to_px(1000, 1000, 1920, 1080) == (1919, 1079)
    assert norm_to_px(500, 500, 1920, 1080) == (960, 540)
    assert norm_to_px(-50, 1500, 1920, 1080) == (0, 1079)


def test_router_routes_capcut_and_arabic_gui_orders(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    names = reg.names()
    assert len(names) == 39

    cu_en = select_tools_for_prompt("In CapCut split the clip on the timeline and add text", names)
    assert "look_at_screen" in cu_en
    assert "mouse_click" in cu_en
    assert "mouse_drag" in cu_en
    assert "keyboard_hotkey" in cu_en

    cu_ar = select_tools_for_prompt("داخل كاب كات قص الفيديو واسحب المقطع على التايملاين", names)
    assert "look_at_screen" in cu_ar
    assert "keyboard_type" in cu_ar


def test_screenshot_attachment_and_pruning(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    fake_data_url = "data:image/jpeg;base64,/9j/4AAQSkZJRg=="

    class FakeVisionClient:
        def __init__(self):
            self.calls = 0

        def chat(self, *, messages, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return ChatResponse(
                    content="",
                    tool_calls=[ParsedToolCall(name="look_at_screen", arguments={"focus_window": "CapCut"})],
                    model="gemini-3.5-flash-lite",
                )
            # Verify multimodal image block is translated cleanly without stringifying it
            oa = _to_openai_messages(messages)
            assert any(isinstance(m.get("content"), list) for m in oa)
            return ChatResponse(content="I see the CapCut window.", tool_calls=[], model="gemini-3.5-flash-lite")

    with patch(
        "local_agent.tools.computer_use._capture_jpeg_data_url",
        return_value=(fake_data_url, 1920, 1080, 1280, 720),
    ), patch("local_agent.tools.computer_use.focus_window_by_title", return_value="CapCut"):
        agent = LocalAgent(cfg, client=FakeVisionClient(), store=store, registry=reg)
        res = agent.run_prompt("Look at CapCut screen")
        assert res.error is None
        assert res.final_text == "I see the CapCut window."

    # Verify pruning keeps only latest 2 screenshots
    msgs = [
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "1"}}]},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "2"}}]},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "3"}}]},
    ]
    _prune_old_screenshots(msgs, keep=2)
    assert isinstance(msgs[0]["content"], str)
    assert isinstance(msgs[1]["content"], list)
    assert isinstance(msgs[2]["content"], list)


def test_mouse_keyboard_hotkey_mocked(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    fake_pg = MagicMock()

    with patch("local_agent.tools.computer_use._load_pyautogui", return_value=fake_pg), patch(
        "local_agent.tools.computer_use.get_screen_size", return_value=(1920, 1080)
    ), patch("pyperclip.paste", return_value="old"), patch("pyperclip.copy") as mock_copy:
        r_click = reg.execute("mouse_click", {"x": 500, "y": 500, "button": "left", "clicks": 1})
        assert r_click.ok
        fake_pg.click.assert_called_once_with(960, 540, clicks=1, button="left")

        r_drag = reg.execute("mouse_drag", {"start_x": 200, "start_y": 800, "end_x": 600, "end_y": 800})
        assert r_drag.ok
        fake_pg.dragTo.assert_called_once()

        r_hk = reg.execute("keyboard_hotkey", {"keys": ["control", "b"]})
        assert r_hk.ok
        fake_pg.hotkey.assert_any_call("ctrl", "b")

        r_type = reg.execute("keyboard_type", {"text": "مقدمة الفيديو", "press_enter": True})
        assert r_type.ok
        assert any(call.args[0] == "مقدمة الفيديو" for call in mock_copy.call_args_list)
        fake_pg.press.assert_called_with("enter")


def test_stop_event_aborts_immediately_and_api_stop(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    ev = threading.Event()
    ev.set()

    class NeverCalled:
        def chat(self, **_kwargs):
            raise AssertionError("Should not run after stop_event is set!")

    agent = LocalAgent(cfg, client=NeverCalled(), store=store, registry=reg)
    res = agent.run_prompt("In CapCut do something complex", stop_event=ev)
    assert res.engine == "stopped"

    client = TestClient(create_app(config=cfg))
    r = client.post("/api/stop")
    assert r.status_code == 200 and r.json()["ok"] is True
