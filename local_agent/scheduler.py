"""Lightweight persistent recurring task scheduler running inside LocalAgent server."""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

WEEKDAY_MAP = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


class ScheduledTask(BaseModel):
    """Persisted recurring agent task."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    schedule_type: Literal["interval", "daily", "weekly"] = "daily"
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str | None = Field(default="09:00")  # HH:MM
    weekday: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] | None = None
    enabled: bool = True
    last_run_iso: str | None = None
    last_status: str | None = None
    next_run_iso: str | None = None


def compute_next_run(task: ScheduledTask, *, now: datetime | None = None) -> datetime:
    """Compute the next scheduled execution timestamp."""
    base = now or datetime.now()
    if task.schedule_type == "interval":
        mins = max(1, int(task.interval_minutes or 60))
        return base + timedelta(minutes=mins)

    hh, mm = 9, 0
    if task.time_of_day and ":" in task.time_of_day:
        try:
            h_str, m_str = task.time_of_day.strip().split(":", 1)
            hh = max(0, min(23, int(h_str)))
            mm = max(0, min(59, int(m_str)))
        except ValueError:
            pass

    candidate = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if task.schedule_type == "daily":
        if candidate <= base:
            candidate += timedelta(days=1)
        return candidate

    # Weekly
    target_wd = WEEKDAY_MAP.get((task.weekday or "mon").lower(), 0)
    days_ahead = (target_wd - base.weekday()) % 7
    candidate = candidate + timedelta(days=days_ahead)
    if candidate <= base:
        candidate += timedelta(days=7)
    return candidate


class ScheduleStore:
    """JSON-backed storage for recurring scheduled tasks."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def load(self) -> list[ScheduledTask]:
        with self._lock:
            if not self.path.exists():
                return []
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, list):
                    return []
                return [ScheduledTask.model_validate(item) for item in raw]
            except Exception:
                return []

    def save(self, tasks: list[ScheduledTask]) -> None:
        with self._lock:
            self.path.write_text(
                json.dumps([t.model_dump(mode="json") for t in tasks], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

    def add(self, task: ScheduledTask) -> ScheduledTask:
        if not task.next_run_iso:
            task.next_run_iso = compute_next_run(task).isoformat(timespec="seconds")
        tasks = self.load()
        tasks.append(task)
        self.save(tasks)
        return task

    def remove(self, identifier: str) -> ScheduledTask | None:
        needle = identifier.strip().lower()
        tasks = self.load()
        for idx, t in enumerate(tasks):
            if t.id.lower() == needle or t.name.lower() == needle:
                removed = tasks.pop(idx)
                self.save(tasks)
                return removed
        return None

    def toggle(self, identifier: str) -> ScheduledTask | None:
        needle = identifier.strip().lower()
        tasks = self.load()
        for t in tasks:
            if t.id.lower() == needle or t.name.lower() == needle:
                t.enabled = not t.enabled
                if t.enabled:
                    t.next_run_iso = compute_next_run(t).isoformat(timespec="seconds")
                self.save(tasks)
                return t
        return None

    def mark_executed(self, task_id: str, status: str) -> None:
        now = datetime.now()
        tasks = self.load()
        for t in tasks:
            if t.id == task_id:
                t.last_run_iso = now.isoformat(timespec="seconds")
                t.last_status = status
                t.next_run_iso = compute_next_run(t, now=now).isoformat(timespec="seconds")
                break
        self.save(tasks)


class TaskScheduler:
    """Background daemon loop checking due scheduled tasks every 30 seconds."""

    def __init__(self, store: ScheduleStore, runner: Callable[[str], str], *, poll_sec: float = 30.0) -> None:
        self.store = store
        self.runner = runner
        self.poll_sec = poll_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def run_due_once(self, *, now: datetime | None = None) -> int:
        ref = now or datetime.now()
        ran = 0
        for task in self.store.load():
            if not task.enabled or not task.next_run_iso:
                continue
            try:
                due_at = datetime.fromisoformat(task.next_run_iso)
            except ValueError:
                continue
            if due_at <= ref:
                try:
                    status = self.runner(task.prompt)
                except Exception as exc:
                    status = f"error: {exc}"
                self.store.mark_executed(task.id, status)
                ran += 1
        return ran

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_sec):
            try:
                self.run_due_once()
            except Exception:
                pass
