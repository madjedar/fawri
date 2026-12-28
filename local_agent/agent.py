"""Core bilingual tool-calling agent loop (Online Cloud API + local PC tools)."""

from __future__ import annotations

import json
import platform
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from local_agent.bidi import has_arabic
from local_agent.cloud_client import (
    PROVIDER_PRESETS,
    CloudChatClient,
    LLMError,
    QuotaExceededError,
    configured_providers,
    get_provider_api_key,
    load_cloud_session,
)
from local_agent.config import AppConfig
from local_agent.fast_path import format_fast_result, match_fast_path
from local_agent.memory import LearnedCommand, LearnedMemoryStore
from local_agent.router import (
    is_multi_step_prompt,
    select_best_model_for_prompt,
    select_best_route_for_prompt,
    select_tools_for_prompt,
)
from local_agent.safety import UndoStore
from local_agent.tools import ToolRegistry, ToolResult, build_default_registry

EventType = Literal[
    "thinking",
    "tool_start",
    "tool_result",
    "stream_start",
    "stream_line",
    "stream_end",
    "assistant_message",
    "error",
    "done",
]

_SINGLE_STEP_DONE_TOOLS = {
    "open_app_or_path",
    "close_app",
    "organize_folder",
    "delete_to_trash",
    "create_pdf",
    "create_docx",
    "create_spreadsheet",
    "make_directory",
    "move_or_rename",
    "copy_path",
    "append_file",
    "control_volume",
    "control_media",
    "set_brightness",
    "clipboard_tool",
    "take_screenshot",
    "system_quick_action",
    "manage_window",
    "open_windows_setting",
    "local_timer",
    "send_notification",
    "calculate_math",
    "archive_tool",
    "pdf_utility",
    "convert_or_resize_image",
}
_FOLLOWUP_RE = re.compile(
    r"(\b(and|then|after|next|also|confirm|verify|summarize|explain)\b"
    r"|\b(?:open|launch|start)\s+.+\s+\b(?:ask|type|write|search|send|click|press|play|edit|cut|split|paste|enter|select|submit|fill)\b"
    r"|(?:\s|^)(ثم|وبعدها|وبعدين|بعد\s+ذلك|تأكد|لخص|لخّص|اشرح|تحقق|واكتب|واسأل|واسال|وابحث|وأرسل|وارسل|واضغط|وانقر|وقص|وأنشئ|وانشئ|وأضف|واضف|وعدّل|وعدل|وشغّل|وشغل|واقرأ|وافتح|ولخص|ودور|وحمل|وصدّر|وصدر)"
    r"|\?|؟|,|;)",
    re.IGNORECASE,
)


@dataclass
class AgentEvent:
    """Structured lifecycle event consumed by CLI, Desktop UI, or Hotkey Overlay."""

    type: EventType
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentRunResult:
    """Result returned by a single user prompt execution."""

    final_text: str
    model: str
    steps: int
    tool_calls_count: int
    elapsed_sec: float
    engine: str = "gemini"
    routed_tools: int = 0
    total_tools: int = 0
    error: str | None = None


EventCallback = Callable[[AgentEvent], None]


def build_system_prompt(
    *,
    multi_step: bool = False,
    computer_use: bool = False,
    voice_mode: bool = False,
) -> str:
    """Build a compact bilingual system prompt."""
    home = Path.home()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    voice_hint = (
        "\nLive execution mode: Execute the requested action(s) immediately via tools. "
        "Do NOT write conversational replies or explanations—once the action finishes, stop with a minimal confirmation (at most 3-5 words)."
        if voice_mode
        else ""
    )
    extra = (
        "\nMulti-task rule: Execute EVERY requested task in order—do NOT stop after the first step. "
        "Batch predictable tool calls together in one turn for speed: e.g. emit "
        "`open_app_or_path` + `wait_seconds(2)` + `look_at_screen` together, AND once you see an input box emit "
        "`mouse_click` + `keyboard_type(..., press_enter=True)` together in one single turn! Stop once the requested action is done."
        if multi_step
        else ""
    )
    cu_hint = (
        "\nGUI/Computer Use mode: ALWAYS call `look_at_screen` first (with `focus_window` like 'CapCut' or 'Gemini' when relevant) "
        "to inspect the actual UI. Coordinates are normalized 0..1000 (x left->right, y top->bottom). "
        "After clicking, dragging, or pressing a shortcut (e.g. ['ctrl','b'] split in CapCut), call `look_at_screen` again "
        "when needed to verify the result before claiming it succeeded. Never guess coordinates blindly."
        if computer_use
        else ""
    )
    return (
        "You are Fawri, a desktop Windows PC assistant with full local tool access.\n"
        f"OS: {platform.system()} {platform.release()} | Time: {now_str} | CWD: {Path.cwd()}\n"
        f"Desktop: {home / 'Desktop'} | Downloads: {home / 'Downloads'} | Documents: {home / 'Documents'}\n"
        "Rules: Reply in the user's language (Arabic/English). Execute directly via tools (no confirmation). "
        "When asked to open an app (e.g. NotebookLM, Canva, CapCut, Instagram), ALWAYS pass the app name directly to "
        "`open_app_or_path` (it searches Desktop shortcuts, Start Menu, and Windows apps automatically)—NEVER invent "
        "an https:// browser URL unless the user explicitly asked for a website, and NEVER run PowerShell Get-StartApps. "
        "To uninstall/delete an installed app or program (e.g. 'delete chrome', 'احذف كروم', 'uninstall capcut'), ALWAYS call `uninstall_app` "
        "(and `list_installed_apps` if unsure of the name)—NEVER use `delete_to_trash` on shortcuts or project files matching the app name, "
        "NEVER call `open_app_or_path` with `powershell.exe`/`msiexec.exe`/`taskkill`, and NEVER claim an app was deleted unless `uninstall_app` returns `verified: true`! "
        "When freeing RAM, NEVER close `explorer.exe`, system processes, or the user's active IDE unless explicitly named by the user. "
        "Deletions go to Recycle Bin; writes/moves are undoable. Never invent results; summarize concisely."
        f"{extra}{cu_hint}{voice_hint}"
    )


def _prune_old_screenshots(messages: list[dict[str, Any]], keep: int = 2) -> None:
    """Keep only the latest `keep` multimodal screenshot messages to stay fast & low-cost."""
    img_indices = [
        idx for idx, m in enumerate(messages) if isinstance(m.get("content"), list)
    ]
    for idx in img_indices[:-keep]:
        messages[idx]["content"] = "[Earlier screenshot omitted to save tokens]"


def _trim_messages(messages: list[dict[str, Any]], max_non_system: int = 24) -> list[dict[str, Any]]:
    """Keep system message plus a bounded suffix aligned to a user turn."""
    if len(messages) <= max_non_system + 1:
        return messages
    system_msg = messages[0]
    tail = messages[-max_non_system:]
    for idx, msg in enumerate(tail):
        if msg.get("role") == "user":
            return [system_msg, *tail[idx:]]
    return [system_msg, *tail]


class LocalAgent:
    """Orchestrates fast-path dispatch, tool routing, cloud API streaming, and safety logging."""

    def __init__(
        self,
        config: AppConfig,
        *,
        client: Any | None = None,
        store: UndoStore | None = None,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.config = config
        self.store = store or UndoStore(config.history_dir(), config.backups_dir())
        self.memory = LearnedMemoryStore(config.storage_dir() / "learned_commands.json")
        self._injected_client = client
        self._cached_cloud: tuple[str, str, str, CloudChatClient] | None = None
        self.registry = registry or build_default_registry(self.store, config)
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": build_system_prompt()}]

    def reset(self) -> None:
        """Clear conversation history while keeping the system prompt fresh."""
        self.messages = [{"role": "system", "content": build_system_prompt()}]

    def _resolve_active_client(self, provider_override: str | None = None) -> tuple[Any, str]:
        if self._injected_client is not None:
            return self._injected_client, provider_override or self.config.provider
        provider = provider_override or self.config.provider
        if provider == "fawri_cloud":
            sess = load_cloud_session()
            token = str(sess.get("token") or "").strip()
            base_url = str(sess.get("base_url") or self.config.cloud_proxy_url or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).rstrip("/")
            if not token:
                raise LLMError("فعّل نسختك التجريبية أولاً بإدخال كود الدعوة والإيميل.")
            cache_key = (provider, token, base_url)
            if self._cached_cloud is not None and self._cached_cloud[:3] == cache_key:
                return self._cached_cloud[3], provider
            cloud = CloudChatClient(
                provider=provider,
                api_key=token,
                base_url=base_url,
                timeout_sec=float(self.config.cloud_timeout_sec),
            )
            self._cached_cloud = (*cache_key, cloud)
            return cloud, provider
        api_key = get_provider_api_key(provider)
        if not api_key:
            env_name = PROVIDER_PRESETS.get(provider, {}).get("env_key", "API_KEY")
            raise LLMError(
                f"مفتاح {env_name} غير موجود في ملف .env. أضفه داخل .env ثم أعد المحاولة."
            )
        base_override = self.config.cloud_base_url if provider == self.config.provider else None
        cache_key = (provider, api_key, base_override or "")
        if self._cached_cloud is not None and self._cached_cloud[:3] == cache_key:
            return self._cached_cloud[3], provider
        cloud = CloudChatClient(
            provider=provider,
            api_key=api_key,
            base_url=base_override or None,
            timeout_sec=float(self.config.cloud_timeout_sec),
        )
        self._cached_cloud = (*cache_key, cloud)
        return cloud, provider

    def _finish_fast_path(
        self,
        user_prompt: str,
        match_tool: str,
        match_args: dict[str, Any],
        arabic: bool,
        started: float,
        emit: EventCallback,
    ) -> AgentRunResult:
        emit(AgentEvent(type="tool_start", data={"step": 1, "tool": match_tool, "args": match_args, "fast_path": True}))
        result = self.registry.execute(match_tool, match_args)
        self.store.log_action(
            tool=match_tool,
            args=match_args,
            ok=result.ok,
            summary=result.summary,
            error=result.error,
        )
        emit(
            AgentEvent(
                type="tool_result",
                data={
                    "step": 1,
                    "tool": match_tool,
                    "ok": result.ok,
                    "summary": result.summary,
                    "error": result.error,
                },
            )
        )
        reply = format_fast_result(match_tool, result.ok, result.summary, result.data, arabic=arabic)
        self.messages.append({"role": "user", "content": user_prompt})
        self.messages.append({"role": "assistant", "content": reply})
        self.messages = _trim_messages(self.messages)

        elapsed = round(time.perf_counter() - started, 2)
        emit(AgentEvent(type="assistant_message", data={"text": reply, "model": "fast-path", "streamed": False}))
        emit(
            AgentEvent(
                type="done",
                data={
                    "steps": 1,
                    "tool_calls": 1,
                    "elapsed_sec": elapsed,
                    "model": "fast-path",
                    "engine": "fast-path",
                    "routed_tools": 1,
                    "total_tools": len(self.registry.names()),
                },
            )
        )
        return AgentRunResult(
            final_text=reply,
            model="fast-path",
            steps=1,
            tool_calls_count=1,
            elapsed_sec=elapsed,
            engine="fast-path",
            routed_tools=1,
            total_tools=len(self.registry.names()),
        )

    def _try_learned_memory(
        self,
        user_prompt: str,
        entry: LearnedCommand,
        all_names: set[str],
        started: float,
        emit: EventCallback,
    ) -> AgentRunResult | None:
        """Replay a previously learned deterministic command instantly; self-heal on failure."""
        summaries: list[str] = []
        executed = 0
        for tc in entry.tool_calls:
            tool_name = str(tc.get("tool", ""))
            tool_args = tc.get("args") or {}
            if tool_name not in all_names:
                self.memory.remove(entry.id)
                return None
            executed += 1
            emit(AgentEvent(type="tool_start", data={"step": 1, "tool": tool_name, "args": tool_args, "fast_path": True}))
            result = self.registry.execute(tool_name, tool_args)
            self.store.log_action(
                tool=tool_name,
                args=tool_args,
                ok=result.ok,
                summary=result.summary,
                error=result.error,
            )
            emit(
                AgentEvent(
                    type="tool_result",
                    data={
                        "step": 1,
                        "tool": tool_name,
                        "ok": result.ok,
                        "summary": result.summary,
                        "error": result.error,
                    },
                )
            )
            if not result.ok:
                # Self-heal: forget broken learned sequence and fall back to cloud LLM.
                self.memory.remove(entry.id)
                return None
            summaries.append(result.summary)

        self.memory.mark_hit(entry.id)
        reply = entry.reply_template or "\n".join(summaries)
        self.messages.append({"role": "user", "content": user_prompt})
        self.messages.append({"role": "assistant", "content": reply})
        self.messages = _trim_messages(self.messages)

        elapsed = round(time.perf_counter() - started, 2)
        emit(AgentEvent(type="assistant_message", data={"text": reply, "model": "learned-memory", "streamed": False}))
        emit(
            AgentEvent(
                type="done",
                data={
                    "steps": 1,
                    "tool_calls": executed,
                    "elapsed_sec": elapsed,
                    "model": "learned-memory",
                    "engine": "learned-memory",
                    "routed_tools": executed,
                    "total_tools": len(all_names),
                },
            )
        )
        return AgentRunResult(
            final_text=reply,
            model="learned-memory",
            steps=1,
            tool_calls_count=executed,
            elapsed_sec=elapsed,
            engine="learned-memory",
            routed_tools=executed,
            total_tools=len(all_names),
        )

    def run_prompt(
        self,
        user_prompt: str,
        *,
        model_override: str | None = None,
        max_steps_override: int | None = None,
        voice_mode: bool = False,
        stop_event: threading.Event | None = None,
        on_event: EventCallback | None = None,
    ) -> AgentRunResult:
        """Execute a user order end-to-end with fast-path, routing, and live cloud streaming."""
        emit = on_event or (lambda _evt: None)
        started = time.perf_counter()
        all_names = self.registry.names()
        total_tools = len(all_names)

        # 1. Instant deterministic fast-path (<0.5s) for unambiguous everyday commands.
        if self.config.fast_path_enabled and model_override is None:
            fp = match_fast_path(user_prompt)
            if fp is not None and fp.tool in all_names:
                return self._finish_fast_path(user_prompt, fp.tool, fp.args, fp.arabic, started, emit)

        # 1b. Instant learned-memory replay (<0.05s) for previously solved repeatable commands.
        if self.config.memory_enabled and model_override is None:
            learned = self.memory.lookup(user_prompt)
            if learned is not None:
                replayed = self._try_learned_memory(user_prompt, learned, all_names, started, emit)
                if replayed is not None:
                    return replayed

        model = model_override or self.config.active_model()
        max_steps = max_steps_override or self.config.max_steps
        multi_step = is_multi_step_prompt(user_prompt) or bool(_FOLLOWUP_RE.search(user_prompt))

        # 2. Smart tool routing reduces latency & token usage (widens cleanly for multi-task prompts).
        if self.config.tool_routing_enabled:
            routed_names = select_tools_for_prompt(
                user_prompt,
                all_names,
                max_tools=12 if multi_step else self.config.max_routed_tools,
            )
            tool_schemas = self.registry.ollama_schemas(routed_names)
            known_tools = set(routed_names)
        else:
            routed_names = sorted(all_names)
            tool_schemas = self.registry.ollama_schemas()
            known_tools = all_names

        routed_count = len(routed_names)
        using_cu = "look_at_screen" in routed_names
        if (using_cu or multi_step) and max_steps_override is None and max_steps < 20:
            max_steps = 20

        # Resolve `auto` across configured providers (never leave fawri_cloud beta mode!).
        selected_provider = self.config.provider
        if selected_provider == "fawri_cloud":
            model = "fawri-beta"
        elif model.lower() == "auto":
            if self._injected_client is not None:
                model = select_best_model_for_prompt(
                    user_prompt, selected_provider, multi_step=multi_step, computer_use=using_cu
                )
            else:
                selected_provider, model = select_best_route_for_prompt(
                    user_prompt,
                    self.config.provider,
                    available_providers=configured_providers(),
                    multi_step=multi_step,
                    computer_use=using_cu,
                )
        elif using_cu and self._injected_client is None and (
            (selected_provider == "groq" and "gpt-oss" in model.lower())
            or (
                selected_provider == "openrouter"
                and any(tok in model.lower() for tok in ("nemotron-3.5-lightning", "glm-", "intellect-", "lfm-", "flint-"))
            )
        ):
            # Text-only model cannot inspect screenshots — auto-upgrade this turn to Vision!
            avail = configured_providers()
            if avail.get("gemini"):
                selected_provider, model = "gemini", "gemini-3-flash-preview"
            elif selected_provider == "openrouter":
                model = "nvidia/nemotron-3.5-super-vl:free"
            else:
                model = "qwen/qwen3.8-27b"

        try:
            active_client, active_provider = self._resolve_active_client(selected_provider)
        except LLMError as exc:
            elapsed = round(time.perf_counter() - started, 2)
            err_msg = str(exc)
            emit(AgentEvent(type="error", data={"message": err_msg}))
            return AgentRunResult(
                final_text="",
                model=model,
                steps=0,
                tool_calls_count=0,
                elapsed_sec=elapsed,
                engine=selected_provider,
                error=err_msg,
            )
        self.messages[0] = {
            "role": "system",
            "content": build_system_prompt(
                multi_step=multi_step,
                computer_use=using_cu,
                voice_mode=voice_mode,
            ),
        }
        self.messages.append({"role": "user", "content": user_prompt})
        self.messages = _trim_messages(self.messages)

        tool_calls_count = 0
        recorded_calls: list[dict[str, Any]] = []
        all_steps_ok = True
        steps = 0
        repeat_guard: dict[str, int] = {}
        expanded_all_tools = not self.config.tool_routing_enabled
        can_skip_followup = not multi_step and not using_cu and not _FOLLOWUP_RE.search(user_prompt)
        user_is_ar = has_arabic(user_prompt)

        while steps < max_steps:
            if stop_event is not None and stop_event.is_set():
                stop_msg = "تم إيقاف المهمة بناءً على طلبك." if user_is_ar else "Stopped by user."
                emit(AgentEvent(type="assistant_message", data={"text": stop_msg, "model": model, "streamed": False}))
                emit(
                    AgentEvent(
                        type="done",
                        data={
                            "steps": steps,
                            "tool_calls": tool_calls_count,
                            "elapsed_sec": round(time.perf_counter() - started, 2),
                            "model": model,
                            "engine": "stopped",
                            "routed_tools": routed_count,
                            "total_tools": total_tools,
                        },
                    )
                )
                return AgentRunResult(
                    final_text=stop_msg,
                    model=model,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    elapsed_sec=round(time.perf_counter() - started, 2),
                    engine="stopped",
                    routed_tools=routed_count,
                    total_tools=total_tools,
                )
            steps += 1
            emit(
                AgentEvent(
                    type="thinking",
                    data={"step": steps, "model": model, "routed_tools": routed_count, "total_tools": total_tools},
                )
            )

            streamed_any = False
            stream_buf = ""

            def _on_token(chunk: str) -> None:
                nonlocal streamed_any, stream_buf
                stream_buf += chunk
                if "\n" in stream_buf:
                    if not streamed_any:
                        streamed_any = True
                        emit(AgentEvent(type="stream_start", data={"model": model}))
                    parts = stream_buf.split("\n")
                    for completed in parts[:-1]:
                        emit(AgentEvent(type="stream_line", data={"text": completed, "model": model}))
                    stream_buf = parts[-1]

            try:
                response = active_client.chat(
                    model=model,
                    messages=self.messages,
                    tools=tool_schemas,
                    temperature=self.config.temperature,
                    num_predict=self.config.num_predict,
                    known_tools=known_tools,
                    on_token=_on_token if self.config.stream_output else None,
                )
            except QuotaExceededError as exc:
                if streamed_any:
                    emit(AgentEvent(type="stream_end", data={"model": model}))
                elapsed = round(time.perf_counter() - started, 2)
                msg = str(exc)
                emit(AgentEvent(type="quota_exceeded", data={"code": exc.code, "message": msg, "quota": exc.quota}))
                emit(AgentEvent(type="error", data={"message": msg, "code": exc.code}))
                return AgentRunResult(
                    final_text="",
                    model=model,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    elapsed_sec=elapsed,
                    engine=active_provider,
                    routed_tools=routed_count,
                    total_tools=total_tools,
                    error=msg,
                )
            except LLMError as exc:
                err_str = str(exc)
                transient = active_provider != "fawri_cloud" and any(
                    tok in err_str for tok in ("HTTP 503", "HTTP 429", "UNAVAILABLE", "انتهت مهلة")
                )
                fb_provider: str | None = None
                fb_model: str | None = None
                if transient:
                    same_default = PROVIDER_PRESETS.get(active_provider, {}).get("default_model")
                    if active_provider == "gemini" and same_default and model != same_default:
                        fb_provider, fb_model = "gemini", same_default
                    elif active_provider == "groq" and get_provider_api_key("gemini"):
                        fb_provider = "gemini"
                        fb_model = "gemini-3-flash-preview" if using_cu else "gemini-3.5-flash-lite"
                    elif active_provider == "gemini" and not using_cu and get_provider_api_key("groq"):
                        fb_provider, fb_model = "groq", "openai/gpt-oss-120b"
                    elif active_provider in {"gemini", "groq"} and get_provider_api_key("openrouter"):
                        fb_provider, fb_model = "openrouter", "nvidia/nemotron-3.5-super-vl:free"
                    elif active_provider == "openrouter" and not using_cu and get_provider_api_key("groq"):
                        fb_provider, fb_model = "groq", "openai/gpt-oss-120b"
                    elif active_provider == "openrouter" and get_provider_api_key("gemini"):
                        fb_provider = "gemini"
                        fb_model = "gemini-3-flash-preview" if using_cu else "gemini-3.5-flash-lite"

                if fb_provider and fb_model:
                    try:
                        active_client, active_provider = self._resolve_active_client(fb_provider)
                        model = fb_model
                        streamed_any = False
                        stream_buf = ""
                        response = active_client.chat(
                            model=model,
                            messages=self.messages,
                            tools=tool_schemas,
                            temperature=self.config.temperature,
                            num_predict=self.config.num_predict,
                            known_tools=known_tools,
                            on_token=_on_token if self.config.stream_output else None,
                        )
                    except LLMError as exc2:
                        if streamed_any:
                            emit(AgentEvent(type="stream_end", data={"model": model}))
                        elapsed = round(time.perf_counter() - started, 2)
                        emit(AgentEvent(type="error", data={"message": str(exc2)}))
                        return AgentRunResult(
                            final_text="",
                            model=model,
                            steps=steps,
                            tool_calls_count=tool_calls_count,
                            elapsed_sec=elapsed,
                            engine=active_provider,
                            routed_tools=routed_count,
                            total_tools=total_tools,
                            error=str(exc2),
                        )
                else:
                    if streamed_any:
                        emit(AgentEvent(type="stream_end", data={"model": model}))
                    elapsed = round(time.perf_counter() - started, 2)
                    emit(AgentEvent(type="error", data={"message": err_str}))
                    return AgentRunResult(
                        final_text="",
                        model=model,
                        steps=steps,
                        tool_calls_count=tool_calls_count,
                        elapsed_sec=elapsed,
                        engine=active_provider,
                        routed_tools=routed_count,
                        total_tools=total_tools,
                        error=err_str,
                    )

            if not response.tool_calls:
                final_text = response.content.strip() or ("تم تنفيذ المهمة." if user_is_ar else "Done.")
                if streamed_any:
                    if stream_buf.strip():
                        emit(AgentEvent(type="stream_line", data={"text": stream_buf, "model": model}))
                    emit(AgentEvent(type="stream_end", data={"model": model}))

                self.messages.append({"role": "assistant", "content": final_text})
                if self.config.memory_enabled and all_steps_ok and recorded_calls:
                    self.memory.record(user_prompt, recorded_calls, reply_template=final_text)
                elapsed = round(time.perf_counter() - started, 2)
                emit(
                    AgentEvent(
                        type="assistant_message",
                        data={"text": final_text, "model": model, "streamed": streamed_any},
                    )
                )
                emit(
                    AgentEvent(
                        type="done",
                        data={
                            "steps": steps,
                            "tool_calls": tool_calls_count,
                            "elapsed_sec": elapsed,
                            "model": model,
                            "engine": active_provider,
                            "routed_tools": routed_count,
                            "total_tools": total_tools,
                        },
                    )
                )
                return AgentRunResult(
                    final_text=final_text,
                    model=model,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    elapsed_sec=elapsed,
                    engine=active_provider,
                    routed_tools=routed_count,
                    total_tools=total_tools,
                )

            if streamed_any:
                emit(AgentEvent(type="stream_end", data={"model": model}))

            def _pack_tc(tc: Any) -> dict[str, Any]:
                entry: dict[str, Any] = {"function": {"name": tc.name, "arguments": tc.arguments}}
                if getattr(tc, "extra_content", None):
                    entry["extra_content"] = tc.extra_content
                if getattr(tc, "id", None):
                    entry["id"] = tc.id
                return entry

            self.messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": [_pack_tc(tc) for tc in response.tool_calls],
                }
            )

            single_done_summary: str | None = None
            voice_action_summaries: list[str] = []
            saw_image_attachment = False
            all_ok = True

            for tc in response.tool_calls:
                if stop_event is not None and stop_event.is_set():
                    break
                tool_calls_count += 1
                sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True, ensure_ascii=False)}"
                repeat_guard[sig] = repeat_guard.get(sig, 0) + 1
                emit(AgentEvent(type="tool_start", data={"step": steps, "tool": tc.name, "args": tc.arguments}))

                guard_limit = 6 if tc.name == "look_at_screen" else 3
                if tc.name != "wait_seconds" and repeat_guard[sig] >= guard_limit:
                    result = ToolResult(
                        ok=False,
                        summary=f"تم إيقاف التكرار لنفس الأداة '{tc.name}' بنفس المعاملات.",
                        error=f"Repeated identical tool call {guard_limit} times; choose a different approach or summarize.",
                    )
                else:
                    result = self.registry.execute(tc.name, tc.arguments)
                    if not result.ok and result.error and "Unknown tool" in result.error and not expanded_all_tools:
                        tool_schemas = self.registry.ollama_schemas()
                        known_tools = all_names
                        routed_count = total_tools
                        expanded_all_tools = True

                self.store.log_action(
                    tool=tc.name,
                    args=tc.arguments,
                    ok=result.ok,
                    summary=result.summary,
                    error=result.error,
                )
                emit(
                    AgentEvent(
                        type="tool_result",
                        data={
                            "step": steps,
                            "tool": tc.name,
                            "ok": result.ok,
                            "summary": result.summary,
                            "error": result.error,
                        },
                    )
                )
                if not result.ok:
                    all_ok = False
                    all_steps_ok = False
                else:
                    recorded_calls.append({"tool": tc.name, "args": tc.arguments})
                    if len(response.tool_calls) == 1 and tc.name in _SINGLE_STEP_DONE_TOOLS:
                        single_done_summary = format_fast_result(
                            tc.name, result.ok, result.summary, result.data, arabic=user_is_ar
                        )
                    if voice_mode and tc.name in (_SINGLE_STEP_DONE_TOOLS | {"run_powershell", "run_python_script", "uninstall_app"}):
                        voice_action_summaries.append(
                            format_fast_result(tc.name, result.ok, result.summary, result.data, arabic=user_is_ar)
                        )

                payload = result.to_prompt_json(max_chars=self.config.max_tool_output_chars)
                self.messages.append({"role": "tool", "tool_name": tc.name, "content": payload})
                if result.attachment_image_url:
                    saw_image_attachment = True
                    self.messages.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "Current screenshot (use normalized coordinates 0..1000, origin top-left):",
                                },
                                {
                                    "type": "image_url",
                                    "image_url": {"url": result.attachment_image_url},
                                },
                            ],
                        }
                    )
                    _prune_old_screenshots(self.messages, keep=1)

            if (
                all_ok
                and can_skip_followup
                and steps == 1
                and not saw_image_attachment
                and (single_done_summary is not None or (voice_mode and len(voice_action_summaries) == len(response.tool_calls) and voice_action_summaries))
            ):
                done_summary = single_done_summary if single_done_summary is not None else " · ".join(voice_action_summaries)
                if self.config.memory_enabled and all_steps_ok and recorded_calls:
                    self.memory.record(user_prompt, recorded_calls, reply_template=done_summary)
                self.messages.append({"role": "assistant", "content": done_summary})
                elapsed = round(time.perf_counter() - started, 2)
                emit(
                    AgentEvent(
                        type="assistant_message",
                        data={"text": done_summary, "model": model, "streamed": False},
                    )
                )
                emit(
                    AgentEvent(
                        type="done",
                        data={
                            "steps": steps,
                            "tool_calls": tool_calls_count,
                            "elapsed_sec": elapsed,
                            "model": model,
                            "engine": f"{active_provider}-1step",
                            "routed_tools": routed_count,
                            "total_tools": total_tools,
                        },
                    )
                )
                return AgentRunResult(
                    final_text=done_summary,
                    model=model,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    elapsed_sec=elapsed,
                    engine=f"{active_provider}-1step",
                    routed_tools=routed_count,
                    total_tools=total_tools,
                )

        elapsed = round(time.perf_counter() - started, 2)
        stop_text = (
            f"وصلت للحد الأقصى من الخطوات ({max_steps}) قبل إكمال الرد النهائي. "
            "يمكنك كتابة أمر متابعة أو رفع `max_steps` من الإعدادات."
        )
        self.messages.append({"role": "assistant", "content": stop_text})
        emit(AgentEvent(type="assistant_message", data={"text": stop_text, "model": model, "streamed": False}))
        emit(
            AgentEvent(
                type="done",
                data={
                    "steps": steps,
                    "tool_calls": tool_calls_count,
                    "elapsed_sec": elapsed,
                    "model": model,
                    "engine": active_provider,
                    "routed_tools": routed_count,
                    "total_tools": total_tools,
                },
            )
        )
        return AgentRunResult(
            final_text=stop_text,
            model=model,
            steps=steps,
            tool_calls_count=tool_calls_count,
            elapsed_sec=elapsed,
            engine=active_provider,
            routed_tools=routed_count,
            total_tools=total_tools,
        )
