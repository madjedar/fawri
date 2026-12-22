"""Regression tests for multi-task chaining (open app + perform action inside it)."""

from __future__ import annotations

from pathlib import Path

from local_agent.agent import LocalAgent
from local_agent.cloud_client import ChatResponse, ParsedToolCall
from local_agent.config import AppConfig
from local_agent.fast_path import match_fast_path
from local_agent.router import is_multi_step_prompt, select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry


def test_fast_path_skips_multi_task_prompts_ar_and_en():
    # Single open still hits fast-path instantaneously
    assert match_fast_path("open notepad") is not None
    assert match_fast_path("افتح المفكرة") is not None

    # Open + task inside app MUST go to LLM multi-task planner, never fast-path!
    assert match_fast_path("open Gemini and ask it what is Python") is None
    assert match_fast_path("open CapCut then split the clip") is None
    assert match_fast_path("افتح جيميني واسأله ما هي لغة بايثون") is None
    assert match_fast_path("افتح المفكرة واكتب مرحبا") is None


def test_router_attaches_computer_use_tools_for_open_and_act(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    names = reg.names()

    en_tools = select_tools_for_prompt("open Gemini and ask it what is Python", names)
    assert "open_app_or_path" in en_tools
    assert "wait_seconds" in en_tools
    assert "look_at_screen" in en_tools
    assert "mouse_click" in en_tools
    assert "keyboard_type" in en_tools

    ar_tools = select_tools_for_prompt("افتح جيميني واسأله عن الطقس", names)
    assert "open_app_or_path" in ar_tools
    assert "look_at_screen" in ar_tools
    assert "keyboard_type" in ar_tools
    assert is_multi_step_prompt("افتح جيميني واسأله عن الطقس")


def test_agent_does_not_stop_early_after_open_on_multi_task(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"), fast_path_enabled=True, memory_enabled=False)
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    calls = {"n": 0}

    class MultiTaskMock:
        def chat(self, **_kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return ChatResponse(
                    content="",
                    tool_calls=[ParsedToolCall(name="make_directory", arguments={"path": str(tmp_path / "d1")})],
                    model="gemini-3-flash-preview",
                )
            if calls["n"] == 2:
                return ChatResponse(
                    content="",
                    tool_calls=[ParsedToolCall(name="make_directory", arguments={"path": str(tmp_path / "d2")})],
                    model="gemini-3-flash-preview",
                )
            return ChatResponse(content="Both tasks completed.", tool_calls=[], model="gemini-3-flash-preview")

    agent = LocalAgent(cfg, client=MultiTaskMock(), store=store, registry=reg)
    res = agent.run_prompt("create folder d1 and then create folder d2")
    assert res.error is None
    assert calls["n"] == 3
    assert (tmp_path / "d1").exists() and (tmp_path / "d2").exists()
    assert res.final_text == "Both tasks completed."
