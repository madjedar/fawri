"""Configuration management for LocalAgent (Online Cloud API mode)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

CloudProvider = Literal["fawri_cloud", "gemini", "groq", "openai", "openrouter", "custom"]

BOOL_KEYS = {
    "fast_path_enabled",
    "tool_routing_enabled",
    "stream_output",
    "memory_enabled",
    "voice_auto_send",
    "voice_tts_enabled",
    "auto_update_check",
}


def resolve_data_dir(custom_dir: str | None = None) -> Path:
    """Resolve persistent storage root for config, history, backups, index, and schedules."""
    env_home = os.environ.get("LOCAL_AGENT_HOME", "").strip()
    if env_home:
        base = Path(env_home).expanduser()
    elif custom_dir:
        base = Path(custom_dir).expanduser()
    else:
        base = Path.home() / ".local-agent"
    base.mkdir(parents=True, exist_ok=True)
    return base


class AppConfig(BaseModel):
    """Validated LocalAgent configuration."""

    provider: CloudProvider = Field(default="gemini")
    cloud_proxy_url: str = Field(default="https://web-production-3257b4bf.up.railway.app")
    cloud_model: str | None = Field(default=None)
    cloud_base_url: str | None = Field(default=None)
    cloud_timeout_sec: int = Field(default=60, ge=10, le=300)
    max_steps: int = Field(default=12, ge=1, le=30)
    command_timeout_sec: int = Field(default=60, ge=5, le=600)
    temperature: float = Field(default=0.2, ge=0.0, le=1.5)
    num_predict: int = Field(default=1024, ge=64, le=8192)
    fast_path_enabled: bool = Field(default=True)
    memory_enabled: bool = Field(default=True)
    tool_routing_enabled: bool = Field(default=True)
    stream_output: bool = Field(default=True)
    max_routed_tools: int = Field(default=7, ge=3, le=30)
    arabic_bidi: Literal["auto", "on", "off"] = Field(default="auto")
    max_tool_output_chars: int = Field(default=6000, ge=1000, le=30000)
    voice_auto_send: bool = Field(default=True)
    voice_tts_enabled: bool = Field(default=False)
    voice_tts_engine: Literal["edge", "browser"] = Field(default="edge")
    voice_language: Literal["auto", "ar", "en"] = Field(default="auto")
    voice_silence_ms: int = Field(default=1200, ge=500, le=4000)
    auto_update_check: bool = Field(default=True)
    data_dir: str | None = Field(default=None)

    def active_model(self) -> str:
        """Return the active model name, or 'auto' when automatic per-prompt selection is enabled."""
        if self.cloud_model:
            return self.cloud_model
        from local_agent.cloud_client import PROVIDER_PRESETS

        return PROVIDER_PRESETS.get(self.provider, {}).get("default_model", "gemini-3.5-flash-lite")

    def storage_dir(self) -> Path:
        return resolve_data_dir(self.data_dir)

    def config_path(self) -> Path:
        return self.storage_dir() / "config.json"

    def history_dir(self) -> Path:
        path = self.storage_dir() / "history"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def backups_dir(self) -> Path:
        path = self.storage_dir() / "backups"
        path.mkdir(parents=True, exist_ok=True)
        return path


def load_config(data_dir: str | None = None) -> AppConfig:
    """Load config from disk, migrating legacy offline configs cleanly to Gemini."""
    base = resolve_data_dir(data_dir)
    path = base / "config.json"
    if not path.exists():
        return AppConfig(data_dir=data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig(data_dir=data_dir)
        # Drop removed Ollama keys / migrate old `provider: "ollama"` cleanly.
        if raw.get("provider") == "ollama" or not raw.get("provider"):
            raw["provider"] = "gemini"
        filtered = {k: v for k, v in raw.items() if k in AppConfig.model_fields}
        if data_dir and "data_dir" not in filtered:
            filtered["data_dir"] = data_dir
        return AppConfig.model_validate(filtered)
    except Exception:
        return AppConfig(data_dir=data_dir)


def save_config(config: AppConfig) -> Path:
    """Persist config as UTF-8 JSON (never stores API keys)."""
    path = config.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(config.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def update_config_key(config: AppConfig, key: str, raw_value: str) -> AppConfig:
    """Update a single config key from CLI string input with Pydantic validation."""
    if key not in AppConfig.model_fields:
        valid = ", ".join(sorted(AppConfig.model_fields.keys()))
        raise ValueError(f"Unknown config key '{key}'. Valid keys: {valid}")

    value: Any = raw_value
    if raw_value.lower() in {"none", "null", ""}:
        value = None
    elif raw_value.lower() in {"true", "yes", "1"} and key in BOOL_KEYS:
        value = True
    elif raw_value.lower() in {"false", "no", "0"} and key in BOOL_KEYS:
        value = False

    merged = config.model_dump()
    merged[key] = value
    return AppConfig.model_validate(merged)
