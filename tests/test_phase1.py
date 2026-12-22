"""Phase 1 unit tests for LocalAgent (safety, tools, fallback parser, and agent loop)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from local_agent.agent import LocalAgent
from local_agent.bidi import has_arabic, shape_line, shape_text
from local_agent.cloud_client import (
    ChatResponse,
    ParsedToolCall,
    extract_fallback_tool_calls,
    strip_thinking_blocks,
)
from local_agent.config import AppConfig, load_config, save_config, update_config_key
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry


@pytest.fixture()
def temp_env(tmp_path: Path):
    data_dir = tmp_path / "agent_data"
    work_dir = tmp_path / "workspace"
    work_dir.mkdir(parents=True)
    cfg = AppConfig(data_dir=str(data_dir))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    registry = build_default_registry(store, cfg)
    return cfg, store, registry, work_dir


def test_config_roundtrip_and_update(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "cfg"))
    save_config(cfg)
    loaded = load_config(data_dir=str(tmp_path / "cfg"))
    assert loaded.provider == "gemini"
    assert loaded.active_model() == "gemini-3.5-flash-lite"

    updated = update_config_key(loaded, "provider", "groq")
    assert updated.active_model() == "openai/gpt-oss-120b"

    updated2 = update_config_key(updated, "fast_path_enabled", "false")
    assert updated2.fast_path_enabled is False

    with pytest.raises(ValueError):
        update_config_key(updated2, "nonexistent_key", "123")


def test_strip_thinking_and_fallback_tool_parser():
    raw = '<think>let me check the folder</think>\n<tool_call>{"name":"list_directory","arguments":{"path":"C:/"}}</tool_call>'
    stripped = strip_thinking_blocks(raw)
    cleaned, calls = extract_fallback_tool_calls(stripped, {"list_directory"})
    assert cleaned == ""
    assert len(calls) == 1
    assert calls[0].name == "list_directory"
    assert calls[0].arguments == {"path": "C:/"}

    # Fenced JSON fallback
    fenced = 'Sure!\n```json\n{"tool": "system_info", "args": {}}\n```'
    cleaned2, calls2 = extract_fallback_tool_calls(fenced, {"system_info"})
    assert len(calls2) == 1
    assert calls2[0].name == "system_info"
    assert "Sure!" in cleaned2


def test_file_tools_write_backup_read_arabic_and_undo(temp_env):
    cfg, store, registry, work_dir = temp_env
    target = work_dir / "ملاحظة.txt"

    # Write new Arabic file
    r1 = registry.execute("write_file", {"path": str(target), "content": "مرحباً يا صديقي\nالسطر الثاني"})
    assert r1.ok
    assert target.read_text(encoding="utf-8").startswith("مرحباً")

    # Overwrite triggers silent backup
    r2 = registry.execute("write_file", {"path": str(target), "content": "محتوى جديد"})
    assert r2.ok
    assert target.read_text(encoding="utf-8") == "محتوى جديد"

    # Read back verifies content & encoding
    r3 = registry.execute("read_file", {"path": str(target), "start_line": 1, "end_line": 5})
    assert r3.ok
    assert "محتوى جديد" in r3.data["content"]

    # Undo restores original Arabic text
    outcomes = store.undo_last(1)
    assert len(outcomes) == 1 and outcomes[0].ok
    assert "مرحباً يا صديقي" in target.read_text(encoding="utf-8")

    # Move + Undo moves back
    moved = work_dir / "moved.txt"
    rm = registry.execute("move_or_rename", {"source": str(target), "destination": str(moved)})
    assert rm.ok and moved.exists() and not target.exists()
    outcomes_move = store.undo_last(1)
    assert outcomes_move[0].ok and target.exists() and not moved.exists()


def test_organize_folder_and_single_undo(temp_env):
    _cfg, store, registry, work_dir = temp_env
    (work_dir / "photo.png").write_bytes(b"img")
    (work_dir / "report.pdf").write_bytes(b"pdf")
    (work_dir / "script.py").write_text("print(1)", encoding="utf-8")
    (work_dir / "unknown.xyz").write_text("?", encoding="utf-8")

    # Dry run does not move anything
    dry = registry.execute("organize_folder", {"directory": str(work_dir), "dry_run": True})
    assert dry.ok
    assert (work_dir / "photo.png").exists()

    # Real organize moves all 4 files into categories
    org = registry.execute("organize_folder", {"directory": str(work_dir), "dry_run": False})
    assert org.ok and org.data["moved"] == 4
    assert (work_dir / "Images" / "photo.png").exists()
    assert (work_dir / "Documents" / "report.pdf").exists()
    assert (work_dir / "Code" / "script.py").exists()
    assert (work_dir / "Other" / "unknown.xyz").exists()

    # One single undo restores all 4 files and removes empty category folders
    outcomes = store.undo_last(1)
    assert len(outcomes) == 1 and outcomes[0].ok
    assert (work_dir / "photo.png").exists()
    assert (work_dir / "report.pdf").exists()
    assert (work_dir / "script.py").exists()
    assert (work_dir / "unknown.xyz").exists()
    assert not (work_dir / "Images").exists()


def test_delete_to_trash_uses_send2trash(temp_env):
    _cfg, store, registry, work_dir = temp_env
    victim = work_dir / "delete_me.txt"
    victim.write_text("bye", encoding="utf-8")

    with patch("local_agent.tools.files.send2trash") as mock_trash:
        res = registry.execute("delete_to_trash", {"path": str(victim)})
        assert res.ok
        mock_trash.assert_called_once_with(str(victim.resolve()))

    # Undo explains safely it is in Recycle Bin
    outcomes = store.undo_last(1)
    assert outcomes[0].kind == "trash"
    assert "سلة مهملات" in outcomes[0].message


def test_system_tools_powershell_python_and_info(temp_env):
    _cfg, _store, registry, _work_dir = temp_env
    ps = registry.execute("run_powershell", {"command": "Write-Output 'مرحبا PowerShell'"})
    assert ps.ok
    assert "مرحبا PowerShell" in ps.data["stdout"]

    py = registry.execute("run_python_script", {"code": "print(21 * 2)"})
    assert py.ok
    assert py.data["stdout"].strip() == "42"

    info = registry.execute("system_info", {})
    assert info.ok
    assert info.data["ram"]["total_gb"] > 1


def test_agent_loop_with_mocked_ollama(temp_env):
    cfg, store, registry, work_dir = temp_env
    target = work_dir / "hello.txt"

    class FakeClient:
        def __init__(self):
            self.calls = 0

        def chat(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return ChatResponse(
                    content="",
                    tool_calls=[
                        ParsedToolCall(
                            name="write_file",
                            arguments={"path": str(target), "content": "أهلاً من الوكيل"},
                        )
                    ],
                    model="fake-qwen",
                )
            return ChatResponse(content="تم إنشاء الملف بنجاح.", tool_calls=[], model="fake-qwen")

    events = []
    agent = LocalAgent(cfg, client=FakeClient(), store=store, registry=registry)
    res = agent.run_prompt("أنشئ ملف hello.txt", on_event=events.append)

    assert res.error is None
    assert res.tool_calls_count == 1
    assert res.final_text == "تم إنشاء الملف بنجاح."
    assert target.read_text(encoding="utf-8") == "أهلاً من الوكيل"
    assert any(e.type == "tool_start" for e in events)
    assert any(e.type == "tool_result" and e.data["ok"] for e in events)
    assert any(e.type == "done" for e in events)
    assert len(store.read_history(10)) == 1


def test_arabic_bidi_shaping_and_wrapping():
    assert has_arabic("تشغيل الأداة")
    assert not has_arabic("open calculator")

    # Pure ASCII is untouched even when mode='on'
    assert shape_line("open calculator", mode="on") == "open calculator"

    # Arabic gets reshaped into presentation forms & reversed for LTR terminals
    shaped = shape_line("أنت", mode="on", base_dir="R")
    assert shaped != "أنت"
    assert any("\uFE70" <= ch <= "\uFEFF" for ch in shaped)

    # Off mode preserves logical order untouched
    assert shape_line("أنت", mode="off") == "أنت"

    # Wrapping splits logical lines before reordering
    long_ar = "تم إنشاء الملف بنجاح على سطح المكتب ويمكنك التراجع عن العملية في أي وقت بسهولة تامة"
    wrapped = shape_text(long_ar, mode="on", wrap_width=32, base_dir="R")
    assert "\n" in wrapped
    assert len(wrapped.splitlines()) >= 2

