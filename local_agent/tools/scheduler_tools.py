"""Agent tools for creating, listing, and removing recurring scheduled tasks."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from local_agent.scheduler import ScheduledTask, ScheduleStore
from local_agent.tools import ToolRegistry, ToolResult


class AddScheduleArgs(BaseModel):
    name: str = Field(description="Short task name, e.g. 'Weekly Downloads Cleanup'.")
    prompt: str = Field(description="The exact order LocalAgent will execute on schedule.")
    schedule_type: Literal["interval", "daily", "weekly"] = Field(default="weekly")
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str = Field(default="09:00", description="24-hour HH:MM time for daily/weekly tasks.")
    weekday: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] | None = Field(default="sun")


class EmptyScheduleArgs(BaseModel):
    pass


class RemoveScheduleArgs(BaseModel):
    task_id_or_name: str = Field(description="ID or exact name of the scheduled task.")


def register_scheduler_tools(registry: ToolRegistry, store: ScheduleStore) -> None:
    """Register recurring scheduled task tools."""

    def add_scheduled_task(args: AddScheduleArgs) -> ToolResult:
        task = ScheduledTask(
            name=args.name,
            prompt=args.prompt,
            schedule_type=args.schedule_type,
            interval_minutes=args.interval_minutes,
            time_of_day=args.time_of_day,
            weekday=args.weekday if args.schedule_type == "weekly" else None,
        )
        saved = store.add(task)
        return ToolResult(
            ok=True,
            summary=f"تمت جدولة المهمة '{saved.name}' (التشغيل القادم: {saved.next_run_iso}).",
            data=saved.model_dump(mode="json"),
        )

    def list_scheduled_tasks(_args: EmptyScheduleArgs) -> ToolResult:
        tasks = store.load()
        if not tasks:
            return ToolResult(ok=True, summary="لا توجد مهام مجدولة حالياً.", data={"tasks": []})
        return ToolResult(
            ok=True,
            summary=f"توجد {len(tasks)} مهمة مجدولة.",
            data={"tasks": [t.model_dump(mode="json") for t in tasks]},
        )

    def remove_scheduled_task(args: RemoveScheduleArgs) -> ToolResult:
        removed = store.remove(args.task_id_or_name)
        if removed is None:
            return ToolResult(
                ok=False,
                summary=f"لم يتم العثور على مهمة مجدولة باسم/معرّف '{args.task_id_or_name}'.",
                error="Task not found",
            )
        return ToolResult(ok=True, summary=f"تم حذف المهمة المجدولة: {removed.name}", data={"id": removed.id})

    registry.register(
        name="add_scheduled_task",
        description="Schedule a recurring LocalAgent task (interval, daily, or weekly).",
        args_model=AddScheduleArgs,
        handler=add_scheduled_task,
    )
    registry.register(
        name="list_scheduled_tasks",
        description="List all saved recurring scheduled tasks.",
        args_model=EmptyScheduleArgs,
        handler=list_scheduled_tasks,
    )
    registry.register(
        name="remove_scheduled_task",
        description="Delete a scheduled task by ID or exact name.",
        args_model=RemoveScheduleArgs,
        handler=remove_scheduled_task,
    )
