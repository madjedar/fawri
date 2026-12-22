"""Tests for automatic per-prompt model selection (`cloud_model='auto'`)."""

from __future__ import annotations

from pathlib import Path

from local_agent.agent import LocalAgent
from local_agent.cloud_client import ChatResponse
from local_agent.config import AppConfig
from local_agent.router import select_best_model_for_prompt
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry


def test_auto_model_tiers_gemini_and_other_providers():
    # Simple short prompt -> ultra-fast lite
    assert select_best_model_for_prompt("create a quick note", "gemini") == "gemini-3.5-flash-lite"
    # Vision / GUI / CapCut / multi-step -> fast high-accuracy 3-flash
    assert select_best_model_for_prompt("split clip", "gemini", computer_use=True) == "gemini-3-flash-preview"
    assert select_best_model_for_prompt("open notepad and write hi", "gemini", multi_step=True) == "gemini-3-flash-preview"
    # Deep reasoning / detailed report / Arabic analysis -> stronger 3.5-flash
    assert select_best_model_for_prompt("حلل هذا الكود واكتب تقرير مفصل ومقارنة", "gemini") == "gemini-3.5-flash"
    assert select_best_model_for_prompt("Please architect and refactor this algorithm step-by-step", "gemini") == "gemini-3.5-flash"

    # Other providers also route cleanly
    assert select_best_model_for_prompt("hi", "groq") == "openai/gpt-oss-20b"
    assert select_best_model_for_prompt("analyze and compare two architectures", "groq") == "openai/gpt-oss-120b"
    assert select_best_model_for_prompt("hi", "openai") == "gpt-4o-mini"
    assert select_best_model_for_prompt("refactor this algorithm", "openai") == "gpt-4o"


def test_cross_provider_auto_routing():
    from local_agent.router import select_best_route_for_prompt

    both = {"gemini": True, "groq": True}
    # Vision -> Gemini 3 Flash (pixel-accurate grounding)
    assert select_best_route_for_prompt("look at CapCut", "gemini", available_providers=both, computer_use=True) == (
        "gemini",
        "gemini-3-flash-preview",
    )
    # Complex text/code -> Groq 120B (blazing 0.6s!)
    assert select_best_route_for_prompt("analyze and compare Python and Rust", "gemini", available_providers=both) == (
        "groq",
        "openai/gpt-oss-120b",
    )
    # Simple short text -> Groq 20B
    assert select_best_route_for_prompt("open youtube", "gemini", available_providers=both) == (
        "groq",
        "openai/gpt-oss-20b",
    )
    # OpenRouter-only fallback
    only_or = {"gemini": False, "groq": False, "openrouter": True}
    assert select_best_route_for_prompt("look at CapCut", "openrouter", available_providers=only_or, computer_use=True) == (
        "openrouter",
        "nvidia/nemotron-3.5-super-vl:free",
    )
    assert select_best_route_for_prompt("analyze python code", "openrouter", available_providers=only_or) == (
        "openrouter",
        "nvidia/nemotron-3.5-super-vl:free",
    )


def test_agent_resolves_auto_model_dynamically(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"), provider="gemini", cloud_model="auto", fast_path_enabled=False)
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    seen_models: list[str] = []

    class RecordingClient:
        def chat(self, *, model, **_kwargs):
            seen_models.append(model)
            return ChatResponse(content="OK", tool_calls=[], model=model)

    agent = LocalAgent(cfg, client=RecordingClient(), store=store, registry=reg)
    r_simple = agent.run_prompt("say hello")
    r_gui = agent.run_prompt("look at CapCut screen and click Export")
    r_deep = agent.run_prompt("analyze and write a comprehensive detailed report comparing Python and Rust")

    assert r_simple.model == "gemini-3.5-flash-lite"
    assert r_gui.model == "gemini-3-flash-preview"
    assert r_deep.model == "gemini-3.5-flash"
    assert seen_models == ["gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash"]
