"""Phase 4 tests: SQLite FTS5 search index, Windows UI Automation, scheduler, and API routes."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from local_agent.config import AppConfig
from local_agent.router import select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.scheduler import ScheduledTask, ScheduleStore, TaskScheduler, compute_next_run
from local_agent.server import create_app
from local_agent.tools import build_default_registry


def test_fts5_search_index_arabic_and_english_incremental(tmp_path: Path):
    data_dir = tmp_path / "data"
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "notes.txt").write_text("خطة التسويق الرقمي لعام 2027 وميزانية المشروع", encoding="utf-8")
    (docs_dir / "code.py").write_text("def compute_invoice_total(items):\n    return sum(items)\n", encoding="utf-8")

    cfg = AppConfig(data_dir=str(data_dir))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    reg = build_default_registry(store, cfg)

    r_idx = reg.execute("index_folder", {"directory": str(docs_dir)})
    assert r_idx.ok and r_idx.data["indexed"] == 2

    # Second run skips unchanged files incrementally
    r_idx2 = reg.execute("index_folder", {"directory": str(docs_dir)})
    assert r_idx2.ok and r_idx2.data["indexed"] == 0 and r_idx2.data["skipped_unchanged"] == 2

    # Arabic query
    r_ar = reg.execute("search_index", {"query": "التسويق"})
    assert r_ar.ok and len(r_ar.data["matches"]) == 1
    assert r_ar.data["matches"][0]["name"] == "notes.txt"

    # English query with punctuation safety
    r_en = reg.execute("search_index", {"query": "compute_invoice_total() *"})
    assert r_en.ok and len(r_en.data["matches"]) == 1
    assert r_en.data["matches"][0]["name"] == "code.py"

    st = reg.execute("index_stats", {})
    assert st.ok and st.data["total_files"] == 2


def test_scheduler_persistence_and_due_execution(tmp_path: Path):
    s_store = ScheduleStore(tmp_path / "schedules.json")
    t = ScheduledTask(
        name="Disk check",
        prompt="system info",
        schedule_type="interval",
        interval_minutes=30,
        next_run_iso=(datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds"),
    )
    saved = s_store.add(t)
    assert len(s_store.load()) == 1

    # Verify daily next run math
    daily_next = compute_next_run(
        ScheduledTask(name="d", prompt="x", schedule_type="daily", time_of_day="23:59"),
        now=datetime(2026, 12, 21, 10, 0),
    )
    assert daily_next.day == 21 and daily_next.hour == 23 and daily_next.minute == 59

    executed_prompts: list[str] = []
    sched = TaskScheduler(s_store, lambda p: (executed_prompts.append(p), "ok")[1])
    ran = sched.run_due_once()
    assert ran == 1
    assert executed_prompts == ["system info"]

    toggled = s_store.toggle(saved.id)
    assert toggled is not None and toggled.enabled is False

    removed = s_store.remove(saved.id)
    assert removed is not None and s_store.load() == []


def test_router_matches_phase4_domains(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    names = reg.names()
    assert len(names) == 39

    assert "search_index" in select_tools_for_prompt("ابحث في الفهرس عن الفاتورة", names)
    assert "list_open_windows" in select_tools_for_prompt("inspect open windows and click button", names)
    assert "add_scheduled_task" in select_tools_for_prompt("جدول مهمة تنظيم التنزيلات كل أسبوع", names)


def test_windows_ui_automation_list_windows(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    res = reg.execute("list_open_windows", {})
    assert res.ok
    assert isinstance(res.data["windows"], list)


def test_phase4_server_endpoints(tmp_path: Path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "hello.md").write_text("Quarterly LocalAgent launch checklist", encoding="utf-8")

    cfg = AppConfig(data_dir=str(tmp_path / "srv"))
    app = create_app(config=cfg)
    with TestClient(app) as client:
        # Index via REST API
        r_idx = client.post("/api/index/folder", json={"directory": str(docs_dir)})
        assert r_idx.status_code == 200 and r_idx.json()["indexed"] == 1
        assert client.get("/api/index/stats").json()["total_files"] == 1

        # Schedules CRUD + Run Now via REST API
        r_add = client.post(
            "/api/schedules",
            json={"name": "RAM Check", "prompt": "حالة الرام", "schedule_type": "weekly", "time_of_day": "08:00"},
        )
        assert r_add.status_code == 200
        tid = r_add.json()["task"]["id"]
        assert len(client.get("/api/schedules").json()["tasks"]) == 1

        r_run = client.post(f"/api/schedules/{tid}/run")
        assert r_run.status_code == 200 and r_run.json()["ok"] is True

        r_tog = client.post(f"/api/schedules/{tid}/toggle")
        assert r_tog.status_code == 200 and r_tog.json()["task"]["enabled"] is False

        r_del = client.delete(f"/api/schedules/{tid}")
        assert r_del.status_code == 200
        assert client.get("/api/schedules").json()["tasks"] == []
