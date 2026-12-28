"""Tool registry, Pydantic schema export, and default Phase 1 toolset."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Type

from pydantic import BaseModel, ValidationError

from local_agent.config import AppConfig
from local_agent.safety import UndoStore


@dataclass
class ToolResult:
    """Structured outcome returned by every tool handler."""

    ok: bool
    summary: str
    data: Any = None
    error: str | None = None
    attachment_image_url: str | None = None

    def to_prompt_json(self, max_chars: int = 6000) -> str:
        payload: dict[str, Any] = {"ok": self.ok, "summary": self.summary}
        if self.data is not None:
            payload["data"] = self.data
        if self.error:
            payload["error"] = self.error
        rendered = json.dumps(payload, ensure_ascii=False)
        if len(rendered) <= max_chars:
            return rendered
        truncated = rendered[: max_chars - 80]
        return truncated + ' ... [TRUNCATED]"}'


def _compact_schema(node: Any, *, is_param: bool = False) -> Any:
    """Strip Pydantic metadata fluff so small CPU models parse far fewer prompt tokens."""
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    if "anyOf" in node and isinstance(node["anyOf"], list):
        non_null = [item for item in node["anyOf"] if isinstance(item, dict) and item.get("type") != "null"]
        if len(non_null) == 1:
            return _compact_schema(non_null[0], is_param=is_param)
    for key, val in node.items():
        if key in {"title", "default", "minimum", "maximum", "$defs"}:
            continue
        if is_param and key == "description":
            continue
        if key == "properties" and isinstance(val, dict):
            out["properties"] = {pk: _compact_schema(pv, is_param=True) for pk, pv in val.items()}
        elif key == "items":
            out["items"] = _compact_schema(val, is_param=True)
        else:
            out[key] = val
    return out


@dataclass
class ToolDef:
    """Registered tool metadata and callable."""

    name: str
    description: str
    args_model: Type[BaseModel]
    handler: Callable[[Any], ToolResult]

    def to_ollama_schema(self) -> dict[str, Any]:
        schema = _compact_schema(self.args_model.model_json_schema())
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }


class ToolRegistry:
    """Stores tools, exports Ollama schemas, validates inputs, and dispatches calls."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDef] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        args_model: Type[BaseModel],
        handler: Callable[[Any], ToolResult],
    ) -> None:
        self._tools[name] = ToolDef(
            name=name,
            description=description,
            args_model=args_model,
            handler=handler,
        )

    def names(self) -> set[str]:
        return set(self._tools.keys())

    def ollama_schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        if names is None:
            return [tool.to_ollama_schema() for tool in self._tools.values()]
        return [self._tools[n].to_ollama_schema() for n in names if n in self._tools]

    def execute(self, name: str, raw_args: dict[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False,
                summary=f"الأداة '{name}' غير معروفة.",
                error=f"Unknown tool '{name}'. Available: {sorted(self._tools.keys())}",
            )
        try:
            validated = tool.args_model.model_validate(raw_args or {})
        except ValidationError as exc:
            return ToolResult(
                ok=False,
                summary=f"معاملات غير صالحة للأداة '{name}'.",
                error=str(exc),
            )
        try:
            return tool.handler(validated)
        except Exception as exc:
            return ToolResult(
                ok=False,
                summary=f"حدث خطأ أثناء تنفيذ '{name}'.",
                error=f"{type(exc).__name__}: {exc}",
            )


def build_default_registry(store: UndoStore, config: AppConfig) -> ToolRegistry:
    """Register all 61 zero-cost local tools across 11 modular tool suites."""
    from local_agent.scheduler import ScheduleStore
    from local_agent.tools.computer_use import register_computer_use_tools
    from local_agent.tools.docs import register_doc_tools
    from local_agent.tools.files import register_file_tools
    from local_agent.tools.media_pdf_tools import register_media_pdf_tools
    from local_agent.tools.quick_utils import register_quick_util_tools
    from local_agent.tools.scheduler_tools import register_scheduler_tools
    from local_agent.tools.search_index import register_search_index_tools
    from local_agent.tools.system import register_system_tools
    from local_agent.tools.ui_auto import register_ui_auto_tools
    from local_agent.tools.win_controls import register_win_control_tools
    from local_agent.tools.win_power import register_win_power_tools

    registry = ToolRegistry()
    register_file_tools(registry, store)
    register_system_tools(registry, config)
    register_doc_tools(registry, store)
    register_search_index_tools(registry, config)
    register_ui_auto_tools(registry)
    schedule_store = ScheduleStore(config.storage_dir() / "schedules.json")
    register_scheduler_tools(registry, schedule_store)
    register_computer_use_tools(registry)
    register_win_control_tools(registry)
    register_win_power_tools(registry)
    register_media_pdf_tools(registry)
    register_quick_util_tools(registry)
    return registry
