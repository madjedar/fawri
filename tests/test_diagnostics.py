"""Tests for Windows PC diagnostics (battery, uptime, drives, Wi-Fi/IP, brightness) and fast-path routing."""

from __future__ import annotations

from local_agent.config import AppConfig
from local_agent.fast_path import format_fast_result, match_fast_path
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry
from local_agent.tools.pc_diagnostics import collect_full_diagnostics, get_battery_info, get_uptime_info


def test_diagnostics_live_fields():
    bat = get_battery_info()
    assert isinstance(bat, dict)
    assert "present" in bat
    up = get_uptime_info()
    assert up.get("seconds", 0) >= 0

    full = collect_full_diagnostics(include_brightness=False)
    for key in ("battery", "uptime", "drives", "network"):
        assert key in full
    assert isinstance(full["drives"], list) and len(full["drives"]) >= 1


def test_fast_path_accepts_battery_wifi_brightness_questions():
    for prompt in (
        "كم نسبة البطارية؟",
        "هل الجهاز يشحن؟",
        "what is my battery level?",
        "is my laptop charging?",
        "what is my wifi?",
        "brightness?",
        "uptime?",
    ):
        fp = match_fast_path(prompt)
        assert fp is not None, f"Expected fast-path for {prompt!r}"
        assert fp.tool == "system_info"

    # Format shows live battery line cleanly in Arabic & English
    sample = {
        "ram": {"used_gb": 8.0, "total_gb": 16.0, "load_pct": 50},
        "disk_c": {"free_gb": 180.0, "total_gb": 375.0},
        "battery": {"present": True, "percent": 64, "plugged_in": True, "charging": True, "remaining_minutes": None},
        "brightness_pct": 100,
        "network": {"local_ip": "192.168.100.5", "wifi_ssid": "HomeWiFi", "wifi_signal": "80%"},
        "uptime": {"human": "2h 15m"},
        "os": "Windows 11",
        "top_processes": [],
    }
    ar_out = format_fast_result("system_info", True, "ok", sample, arabic=True)
    assert "64%" in ar_out and "يشحن" in ar_out and "100%" in ar_out and "HomeWiFi" in ar_out
    en_out = format_fast_result("system_info", True, "ok", sample, arabic=False)
    assert "64%" in en_out and "charging" in en_out and "100%" in en_out


def test_system_info_tool_includes_battery(tmp_path):
    cfg = AppConfig(data_dir=str(tmp_path / "d"))
    reg = build_default_registry(UndoStore(cfg.history_dir(), cfg.backups_dir()), cfg)
    res = reg.execute("system_info", {})
    assert res.ok
    assert "battery" in res.data
    assert "uptime" in res.data
    assert "network" in res.data
    assert "drives" in res.data
