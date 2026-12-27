"""Local-only FastAPI backend & WebSocket event streamer for LocalAgent Desktop UI & Overlay."""

from __future__ import annotations

import asyncio
import shutil
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from local_agent import __version__
from local_agent.agent import AgentEvent, LocalAgent
from local_agent.cloud_client import (
    LLMError,
    PROVIDER_PRESETS,
    activate_fawri_cloud,
    clear_cloud_session,
    configured_providers,
    project_env_path,
    public_cloud_session,
    refresh_fawri_cloud_quota,
    reload_local_env,
    submit_fawri_waitlist,
)
from local_agent.config import AppConfig, CloudProvider, load_config, save_config
from local_agent.safety import UndoStore
from local_agent.scheduler import ScheduledTask, ScheduleStore, TaskScheduler
from local_agent.tools.search_index import LocalSearchIndex
from local_agent.tools.system import get_ram_info_gb
from local_agent.updater import (
    check_for_updates,
    dismiss_update,
    get_cached_update_status,
    open_download_url,
)
from local_agent.voice import VoiceError, synthesize_edge_tts, transcribe_audio

def _static_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "local_agent" / "static"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _static_dir()


class RunRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=10000)
    provider: CloudProvider | None = None
    model: str | None = None
    voice_mode: bool = False


class UndoRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=50)


class ConfigPatch(BaseModel):
    provider: CloudProvider | None = None
    cloud_proxy_url: str | None = None
    cloud_model: str | None = None
    cloud_base_url: str | None = None
    fast_path_enabled: bool | None = None
    memory_enabled: bool | None = None
    tool_routing_enabled: bool | None = None
    stream_output: bool | None = None
    max_steps: int | None = Field(default=None, ge=1, le=30)
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    voice_auto_send: bool | None = None
    voice_tts_enabled: bool | None = None
    voice_tts_engine: Literal["edge", "browser"] | None = None
    voice_language: Literal["auto", "ar", "en"] | None = None
    voice_silence_ms: int | None = Field(default=None, ge=500, le=4000)
    auto_update_check: bool | None = None


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voice: str | None = None


class ScheduleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    schedule_type: Literal["interval", "daily", "weekly"] = "weekly"
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str = "09:00"
    weekday: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] | None = "sun"


class CloudActivateRequest(BaseModel):
    invite_code: str = Field(min_length=4, max_length=32)
    email: str = Field(min_length=5, max_length=180)
    base_url: str | None = Field(default=None, max_length=300)


class CloudWaitlistRequest(BaseModel):
    email: str = Field(min_length=5, max_length=180)
    note: str = Field(default="", max_length=300)


class IndexFolderRequest(BaseModel):
    directory: str = Field(min_length=1, max_length=1000)
    max_files: int = Field(default=300, ge=10, le=5000)


class UpdateDismissRequest(BaseModel):
    version: str = Field(min_length=1, max_length=40)


class AppState:
    """Shared offline runtime state protected by a run lock."""

    def __init__(self, config: AppConfig | None = None) -> None:
        self.config = config or load_config()
        self.store = UndoStore(self.config.history_dir(), self.config.backups_dir())
        self.schedule_store = ScheduleStore(self.config.storage_dir() / "schedules.json")
        self.search_index = LocalSearchIndex(self.config.storage_dir() / "search_index.db")
        self.agent = LocalAgent(self.config, store=self.store)
        self.run_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.active_hotkey: str = "Alt+Space"
        self.scheduler = TaskScheduler(self.schedule_store, self._run_scheduled_prompt, poll_sec=30.0)

    def _run_scheduled_prompt(self, prompt: str) -> str:
        if not self.run_lock.acquire(blocking=False):
            return "skipped (agent busy)"
        try:
            res = self.agent.run_prompt(prompt)
            return f"error: {res.error}" if res.error else f"ok ({res.elapsed_sec}s)"
        finally:
            self.run_lock.release()

    def refresh_agent_config(self, cfg: AppConfig) -> None:
        self.config = cfg
        self.agent.config = cfg
        save_config(cfg)


def create_app(
    config: AppConfig | None = None,
    *,
    active_hotkey: str = "Alt+Space",
    check_updates_on_start: bool = True,
) -> FastAPI:
    """Construct the local-only FastAPI app."""
    state = AppState(config=config)
    state.active_hotkey = active_hotkey

    def _background_update_check() -> None:
        try:
            check_for_updates(state.config.storage_dir(), current_version=__version__, force=False)
        except Exception:
            pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        state.scheduler.start()
        if check_updates_on_start and state.config.auto_update_check:
            threading.Thread(target=_background_update_check, daemon=True).start()
        try:
            yield
        finally:
            state.scheduler.stop()

    app = FastAPI(title="LocalAgent", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.local_agent = state

    @app.middleware("http")
    async def disable_static_cache(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        p = request.url.path
        if p in {"/", "/overlay"} or p.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def serve_desktop_ui() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/overlay")
    async def serve_overlay_ui() -> FileResponse:
        return FileResponse(STATIC_DIR / "overlay.html")

    @app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        cfg = state.config
        cloud_map = configured_providers()
        ram = get_ram_info_gb()
        disk = shutil.disk_usage(Path.home().anchor or "C:\\")
        upd = get_cached_update_status(state.config.storage_dir(), current_version=__version__)
        return {
            "version": __version__,
            "auto_update_check": cfg.auto_update_check,
            "update_available": upd["update_available"],
            "update_should_notify": upd["should_notify"],
            "latest_version": upd["latest_version"],
            "provider": cfg.provider,
            "api_ready": bool(cloud_map.get(cfg.provider)),
            "cloud_providers": cloud_map,
            "cloud_beta": public_cloud_session(),
            "env_path": str(project_env_path()),
            "active_model": cfg.active_model(),
            "ram": ram,
            "disk_free_gb": round(disk.free / (1024**3), 1),
            "undo_count": state.store.undo_count(),
            "memory_count": state.agent.memory.count(),
            "tools_count": len(state.agent.registry.names()),
            "fast_path_enabled": cfg.fast_path_enabled,
            "memory_enabled": cfg.memory_enabled,
            "tool_routing_enabled": cfg.tool_routing_enabled,
            "stream_output": cfg.stream_output,
            "voice_ready": bool(cloud_map.get("groq")) or bool(cloud_map.get("fawri_cloud")),
            "voice_auto_send": cfg.voice_auto_send,
            "voice_tts_enabled": cfg.voice_tts_enabled,
            "voice_tts_engine": cfg.voice_tts_engine,
            "voice_language": cfg.voice_language,
            "voice_silence_ms": cfg.voice_silence_ms,
            "hotkey": state.active_hotkey,
            "busy": state.run_lock.locked(),
        }

    @app.get("/api/models")
    async def api_models() -> dict[str, Any]:
        cfg = state.config
        return {
            "provider": cfg.provider,
            "active_model": cfg.active_model(),
            "cloud_presets": PROVIDER_PRESETS,
            "configured_providers": configured_providers(),
        }

    @app.post("/api/env/reload")
    async def api_reload_env() -> dict[str, Any]:
        reload_local_env()
        return {
            "ok": True,
            "cloud_providers": configured_providers(),
            "env_path": str(project_env_path()),
        }

    @app.get("/api/cloud/session")
    async def api_cloud_session() -> dict[str, Any]:
        return await asyncio.to_thread(refresh_fawri_cloud_quota, state.config.cloud_proxy_url)

    @app.post("/api/cloud/activate")
    async def api_cloud_activate(req: CloudActivateRequest) -> dict[str, Any]:
        target_url = (req.base_url or state.config.cloud_proxy_url or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).strip().rstrip("/")
        try:
            sess = await asyncio.to_thread(activate_fawri_cloud, req.invite_code, req.email, target_url)
        except LLMError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        merged = state.config.model_dump()
        merged["provider"] = "fawri_cloud"
        merged["cloud_proxy_url"] = target_url
        merged["cloud_model"] = "fawri-beta"
        state.refresh_agent_config(AppConfig.model_validate(merged))
        return {"ok": True, **sess}

    @app.post("/api/cloud/logout")
    async def api_cloud_logout() -> dict[str, Any]:
        clear_cloud_session()
        return {"ok": True, **public_cloud_session()}

    @app.post("/api/cloud/waitlist")
    async def api_cloud_waitlist(req: CloudWaitlistRequest) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(
                submit_fawri_waitlist,
                req.email,
                note=req.note,
                source="desktop_quota",
                base_url=state.config.cloud_proxy_url,
            )
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return res

    @app.get("/api/update/status")
    async def api_update_status() -> dict[str, Any]:
        return get_cached_update_status(state.config.storage_dir(), current_version=__version__)

    @app.post("/api/update/check")
    async def api_update_check() -> dict[str, Any]:
        return await asyncio.to_thread(
            check_for_updates,
            state.config.storage_dir(),
            current_version=__version__,
            force=True,
        )

    @app.post("/api/update/dismiss")
    async def api_update_dismiss(req: UpdateDismissRequest) -> dict[str, Any]:
        try:
            return dismiss_update(req.version, state.config.storage_dir(), current_version=__version__)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/update/open")
    async def api_update_open() -> dict[str, Any]:
        opened, target_url = await asyncio.to_thread(
            open_download_url,
            state.config.storage_dir(),
            current_version=__version__,
        )
        return {"ok": opened, "url": target_url}

    @app.get("/api/history")
    async def api_history(limit: int = 40) -> dict[str, Any]:
        safe_limit = max(1, min(limit, 200))
        items = state.store.read_history(limit=safe_limit)
        items.reverse()  # newest first for UI
        return {"items": items, "undo_count": state.store.undo_count()}

    @app.post("/api/history/clear")
    async def api_clear_history() -> dict[str, Any]:
        cleared = await asyncio.to_thread(state.store.clear_history)
        return {"ok": True, "cleared": cleared, "undo_count": state.store.undo_count()}

    @app.post("/api/undo")
    async def api_undo(req: UndoRequest) -> dict[str, Any]:
        outcomes = await asyncio.to_thread(state.store.undo_last, req.count)
        return {
            "outcomes": [
                {"ok": o.ok, "kind": o.kind, "description": o.description, "message": o.message}
                for o in outcomes
            ],
            "undo_count": state.store.undo_count(),
        }

    @app.get("/api/config")
    async def api_get_config() -> dict[str, Any]:
        return state.config.model_dump(mode="json")

    @app.patch("/api/config")
    async def api_patch_config(patch: ConfigPatch) -> dict[str, Any]:
        merged = state.config.model_dump()
        if patch.provider is not None:
            merged["provider"] = patch.provider
        if patch.cloud_proxy_url is not None and patch.cloud_proxy_url.strip():
            merged["cloud_proxy_url"] = patch.cloud_proxy_url.strip().rstrip("/")
        if patch.cloud_model is not None:
            merged["cloud_model"] = patch.cloud_model.strip() or None
        if patch.cloud_base_url is not None:
            merged["cloud_base_url"] = patch.cloud_base_url.strip() or None
        if patch.fast_path_enabled is not None:
            merged["fast_path_enabled"] = patch.fast_path_enabled
        if patch.memory_enabled is not None:
            merged["memory_enabled"] = patch.memory_enabled
        if patch.tool_routing_enabled is not None:
            merged["tool_routing_enabled"] = patch.tool_routing_enabled
        if patch.stream_output is not None:
            merged["stream_output"] = patch.stream_output
        if patch.max_steps is not None:
            merged["max_steps"] = patch.max_steps
        if patch.temperature is not None:
            merged["temperature"] = patch.temperature
        if patch.voice_auto_send is not None:
            merged["voice_auto_send"] = patch.voice_auto_send
        if patch.voice_tts_enabled is not None:
            merged["voice_tts_enabled"] = patch.voice_tts_enabled
        if patch.voice_tts_engine is not None:
            merged["voice_tts_engine"] = patch.voice_tts_engine
        if patch.voice_language is not None:
            merged["voice_language"] = patch.voice_language
        if patch.voice_silence_ms is not None:
            merged["voice_silence_ms"] = patch.voice_silence_ms
        if patch.auto_update_check is not None:
            merged["auto_update_check"] = patch.auto_update_check

        try:
            new_cfg = AppConfig.model_validate(merged)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        state.refresh_agent_config(new_cfg)
        return {
            "config": new_cfg.model_dump(mode="json"),
            "active_model": new_cfg.active_model(),
        }

    @app.post("/api/stop")
    async def api_stop() -> dict[str, Any]:
        state.stop_event.set()
        return {"ok": True, "stopping": state.run_lock.locked()}

    @app.post("/api/window/open-full")
    async def api_open_full_window(request: Request) -> dict[str, Any]:
        from local_agent.hotkey import open_full_app_window

        port = request.url.port or 8765
        ok = await asyncio.to_thread(open_full_app_window, f"http://127.0.0.1:{port}/")
        return {"ok": ok}

    @app.post("/api/voice/transcribe")
    async def api_voice_transcribe(request: Request) -> dict[str, Any]:
        audio_bytes = await request.body()
        if len(audio_bytes) > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم التسجيل الصوتي كبير جداً.")
        content_type = request.headers.get("content-type", "audio/webm")
        filename = request.headers.get("x-filename", "speech.webm")
        language = request.query_params.get("lang") or state.config.voice_language
        try:
            res = await asyncio.to_thread(
                transcribe_audio,
                audio_bytes,
                filename=filename,
                content_type=content_type,
                language=language,
                prefer_cloud=(state.config.provider == "fawri_cloud"),
            )
        except VoiceError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {
            "ok": True,
            "text": res.text,
            "language": res.language,
            "duration_sec": res.duration_sec,
            "model": res.model,
            "dropped_reason": res.dropped_reason,
        }

    @app.post("/api/voice/speak")
    async def api_voice_speak(req: SpeakRequest) -> Response:
        try:
            audio = await synthesize_edge_tts(req.text, voice=req.voice)
        except VoiceError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not audio:
            raise HTTPException(status_code=400, detail="لا يوجد نص قابل للنطق.")
        return Response(content=audio, media_type="audio/mpeg")

    @app.get("/api/memory")
    async def api_list_memory() -> dict[str, Any]:
        items = state.agent.memory.load_all()
        items.sort(key=lambda x: (x.hit_count, x.last_used_at or x.created_at), reverse=True)
        return {"items": [i.model_dump(mode="json") for i in items]}

    @app.delete("/api/memory/{entry_id}")
    async def api_delete_memory(entry_id: str) -> dict[str, Any]:
        removed = state.agent.memory.remove(entry_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="العنصر غير موجود.")
        return {"ok": True, "id": removed.id}

    @app.post("/api/memory/clear")
    async def api_clear_memory() -> dict[str, Any]:
        state.agent.memory.clear()
        return {"ok": True}

    @app.post("/api/reset")
    async def api_reset() -> dict[str, Any]:
        if state.run_lock.locked():
            raise HTTPException(status_code=409, detail="يوجد أمر قيد التنفيذ حالياً.")
        state.agent.reset()
        return {"ok": True}

    @app.get("/api/schedules")
    async def api_list_schedules() -> dict[str, Any]:
        return {"tasks": [t.model_dump(mode="json") for t in state.schedule_store.load()]}

    @app.post("/api/schedules")
    async def api_add_schedule(req: ScheduleCreateRequest) -> dict[str, Any]:
        task = ScheduledTask(
            name=req.name,
            prompt=req.prompt,
            schedule_type=req.schedule_type,
            interval_minutes=req.interval_minutes,
            time_of_day=req.time_of_day,
            weekday=req.weekday if req.schedule_type == "weekly" else None,
        )
        saved = state.schedule_store.add(task)
        return {"task": saved.model_dump(mode="json")}

    @app.post("/api/schedules/{task_id}/toggle")
    async def api_toggle_schedule(task_id: str) -> dict[str, Any]:
        t = state.schedule_store.toggle(task_id)
        if t is None:
            raise HTTPException(status_code=404, detail="المهمة غير موجودة.")
        return {"task": t.model_dump(mode="json")}

    @app.delete("/api/schedules/{task_id}")
    async def api_delete_schedule(task_id: str) -> dict[str, Any]:
        removed = state.schedule_store.remove(task_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="المهمة غير موجودة.")
        return {"ok": True, "id": removed.id}

    @app.post("/api/schedules/{task_id}/run")
    async def api_run_schedule_now(task_id: str) -> dict[str, Any]:
        tasks = state.schedule_store.load()
        target = next((t for t in tasks if t.id == task_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="المهمة غير موجودة.")
        status = await asyncio.to_thread(state._run_scheduled_prompt, target.prompt)
        state.schedule_store.mark_executed(target.id, status)
        return {"ok": status.startswith("ok"), "status": status}

    @app.get("/api/index/stats")
    async def api_index_stats() -> dict[str, Any]:
        return await asyncio.to_thread(state.search_index.stats)

    @app.post("/api/index/folder")
    async def api_index_folder(req: IndexFolderRequest) -> dict[str, Any]:
        root = Path(req.directory).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise HTTPException(status_code=400, detail=f"المجلد غير موجود: {root}")
        return await asyncio.to_thread(state.search_index.index_directory, root, max_files=req.max_files)

    @app.post("/api/run")
    async def api_run(req: RunRequest) -> dict[str, Any]:
        if not state.run_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="يوجد أمر قيد التنفيذ حالياً.")
        try:
            events: list[dict[str, Any]] = []
            prev_provider = state.config.provider
            if req.provider is not None:
                state.config.provider = req.provider
            model_override = req.model

            def _collect(ev: AgentEvent) -> None:
                events.append({"type": ev.type, "data": ev.data})

            state.stop_event.clear()
            try:
                res = await asyncio.to_thread(
                    state.agent.run_prompt,
                    req.prompt,
                    model_override=model_override,
                    voice_mode=req.voice_mode,
                    stop_event=state.stop_event,
                    on_event=_collect,
                )
            finally:
                state.config.provider = prev_provider
            return {
                "final_text": res.final_text,
                "model": res.model,
                "engine": res.engine,
                "steps": res.steps,
                "tool_calls_count": res.tool_calls_count,
                "elapsed_sec": res.elapsed_sec,
                "routed_tools": res.routed_tools,
                "total_tools": res.total_tools,
                "error": res.error,
                "events": events,
                "undo_count": state.store.undo_count(),
            }
        finally:
            state.run_lock.release()

    @app.websocket("/ws/chat")
    async def ws_chat(ws: WebSocket) -> None:
        await ws.accept()
        loop = asyncio.get_running_loop()

        try:
            while True:
                payload = await ws.receive_json()
                action = payload.get("action", "run")
                if action == "ping":
                    await ws.send_json({"type": "pong", "data": {}})
                    continue
                if action == "stop":
                    state.stop_event.set()
                    await ws.send_json({"type": "stopping", "data": {}})
                    continue
                if action == "reset":
                    if not state.run_lock.locked():
                        state.agent.reset()
                    await ws.send_json({"type": "reset_ok", "data": {}})
                    continue

                prompt = str(payload.get("prompt", "")).strip()
                if not prompt:
                    await ws.send_json({"type": "error", "data": {"message": "الأمر فارغ."}})
                    continue

                if not state.run_lock.acquire(blocking=False):
                    await ws.send_json({"type": "error", "data": {"message": "يوجد أمر قيد التنفيذ حالياً، انتظر لحظة."}})
                    continue

                model_override = payload.get("model") or None
                voice_mode = bool(payload.get("voice_mode"))
                queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

                def _emit(ev: AgentEvent) -> None:
                    loop.call_soon_threadsafe(queue.put_nowait, {"type": ev.type, "data": ev.data})

                def _worker() -> None:
                    state.stop_event.clear()
                    try:
                        state.agent.run_prompt(
                            prompt,
                            model_override=model_override,
                            voice_mode=voice_mode,
                            stop_event=state.stop_event,
                            on_event=_emit,
                        )
                    except Exception as exc:
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            {"type": "error", "data": {"message": f"خطأ داخلي: {type(exc).__name__}"}},
                        )
                    finally:
                        state.run_lock.release()
                        loop.call_soon_threadsafe(queue.put_nowait, None)

                thread = threading.Thread(target=_worker, daemon=True)
                thread.start()

                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    await ws.send_json(item)

                # Notify client of refreshed undo count after each run completes.
                await ws.send_json({"type": "meta", "data": {"undo_count": state.store.undo_count()}})
        except WebSocketDisconnect:
            return
        except Exception:
            try:
                await ws.close()
            except Exception:
                pass

    return app
