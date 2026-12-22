"""Tests for smart learned-commands memory cache (instant replay, fuzzy match, self-heal)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from local_agent.agent import LocalAgent
from local_agent.cloud_client import ChatResponse, ParsedToolCall
from local_agent.config import AppConfig
from local_agent.memory import LearnedMemoryStore, normalize_prompt
from local_agent.safety import UndoStore
from local_agent.server import create_app
from local_agent.tools import build_default_registry


def test_normalize_prompt():
    assert normalize_prompt("Please Open YouTube!!") == "open youtube"
    assert normalize_prompt("من فضلك، افتح يوتيوب؟") == "افتح يوتيوب"


def test_learn_replay_fuzzy_and_self_heal(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"), fast_path_enabled=False, memory_enabled=True)
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    calls_seen = {"count": 0}
    target_dir = tmp_path / "new_folder"

    class OneShotCloud:
        def chat(self, **_kwargs):
            calls_seen["count"] += 1
            return ChatResponse(
                content="",
                tool_calls=[ParsedToolCall(name="make_directory", arguments={"path": str(target_dir)})],
                model="gemini-3.5-flash-lite",
            )

    # Run #1: learns from Gemini (1 API call)
    agent = LocalAgent(cfg, client=OneShotCloud(), store=store, registry=reg)
    r1 = agent.run_prompt("make project folder xyz")
    assert r1.error is None
    assert calls_seen["count"] == 1
    assert target_dir.exists()
    assert agent.memory.count() == 1

    # Run #2: exact replay (0 API calls!) + hit counter increments
    class ExplodingCloud:
        def chat(self, **_kwargs):
            raise AssertionError("Memory replay should NOT hit cloud API!")

    agent2 = LocalAgent(cfg, client=ExplodingCloud(), store=store, registry=reg)
    r2 = agent2.run_prompt("please make project folder xyz!")
    assert r2.error is None
    assert r2.engine == "learned-memory"
    assert r2.elapsed_sec < 2.0
    assert agent2.memory.load_all()[0].hit_count == 1

    # Run #3: high-confidence fuzzy typo replay (0 API calls!)
    r3 = agent2.run_prompt("make projct folder xyz")
    assert r3.engine == "learned-memory"
    assert agent2.memory.load_all()[0].hit_count == 2


def test_memory_refuses_vision_and_read_tools(tmp_path: Path):
    mem = LearnedMemoryStore(tmp_path / "mem.json")
    assert not mem.is_cacheable("look at capcut", [{"tool": "look_at_screen", "args": {}}])
    assert not mem.is_cacheable("read notes", [{"tool": "read_file", "args": {"path": "a.txt"}}])
    assert not mem.is_cacheable("yes", [{"tool": "open_app_or_path", "args": {"target": "powershell.exe"}}])
    assert not mem.is_cacheable("you do this", [{"tool": "open_app_or_path", "args": {"target": "taskmgr"}}])
    assert not mem.is_cacheable("i give you permission", [{"tool": "open_app_or_path", "args": {"target": "taskkill", "args": "/F"}}])
    assert not mem.is_cacheable("open powershell", [{"tool": "open_app_or_path", "args": {"target": "powershell.exe", "args": "-Command ls"}}])
    assert not mem.is_cacheable("no nothing changed", [{"tool": "close_app", "args": {"process_name": "chrome"}}])
    assert mem.is_cacheable("open youtube", [{"tool": "open_app_or_path", "args": {"target": "https://youtube.com"}}])


def test_memory_self_heals_on_failure(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"), fast_path_enabled=False, memory_enabled=True)
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    mem = LearnedMemoryStore(cfg.storage_dir() / "learned_commands.json")
    mem.record("do broken thing", [{"tool": "open_app_or_path", "args": {"target": "nonexistent_app_zzz_999"}}])
    assert mem.count() == 1

    class FallbackCloud:
        def chat(self, **_kwargs):
            return ChatResponse(content="Recovered via cloud.", tool_calls=[], model="gemini-3.5-flash-lite")

    agent = LocalAgent(cfg, client=FallbackCloud(), store=store, registry=reg)
    res = agent.run_prompt("do broken thing")
    assert res.final_text == "Recovered via cloud."
    assert res.engine == "gemini"
    assert mem.count() == 0  # broken entry pruned automatically


def test_memory_api_routes(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "srv"))
    app = create_app(config=cfg)
    client = TestClient(app)

    assert client.get("/api/memory").json()["items"] == []
    app.state.local_agent.agent.memory.record(
        "open yt",
        [{"tool": "open_app_or_path", "args": {"target": "https://youtube.com"}}],
    )
    items = client.get("/api/memory").json()["items"]
    assert len(items) == 1
    assert client.get("/api/status").json()["memory_count"] == 1

    del_res = client.delete(f"/api/memory/{items[0]['id']}")
    assert del_res.status_code == 200
    assert client.get("/api/memory").json()["items"] == []
