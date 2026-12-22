"""Standalone Windows PC diagnostics script (battery, uptime, drives, Wi-Fi/IP, brightness).

Run directly anytime:
    python -m local_agent.tools.pc_diagnostics
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import string
import subprocess
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def get_battery_info() -> dict[str, Any]:
    """Read live battery percentage, AC/charging status, and battery saver via Win32 kernel32."""
    if os.name != "nt":
        return {"present": False}
    sps = _SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {"present": False}

    raw_flag = int(sps.BatteryFlag) & 0xFF
    raw_pct = int(sps.BatteryLifePercent) & 0xFF
    ac_status = int(sps.ACLineStatus) & 0xFF
    life_sec = int(sps.BatteryLifeTime)

    # 128 = No system battery; 255 = unknown
    if raw_flag == 128 or raw_pct == 255:
        return {"present": False, "plugged_in": ac_status == 1 if ac_status in (0, 1) else None}

    charging = bool(raw_flag & 8)
    remaining_min = None
    if life_sec not in (0, 0xFFFFFFFF):
        remaining_min = round(life_sec / 60)

    return {
        "present": True,
        "percent": raw_pct,
        "plugged_in": ac_status == 1,
        "charging": charging,
        "battery_saver": (int(sps.SystemStatusFlag) & 0xFF) == 1,
        "remaining_minutes": remaining_min,
    }


def get_uptime_info() -> dict[str, Any]:
    """Return Windows system uptime via GetTickCount64."""
    if os.name != "nt":
        return {}
    kernel32 = ctypes.windll.kernel32
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    total_sec = int(kernel32.GetTickCount64() // 1000)
    days, rem = divmod(total_sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return {"seconds": total_sec, "human": " ".join(parts)}


def get_all_drives_info() -> list[dict[str, Any]]:
    """Return capacity and free space for every mounted drive letter."""
    drives: list[dict[str, Any]] = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if not os.path.exists(root):
            continue
        try:
            u = shutil.disk_usage(root)
            drives.append(
                {
                    "drive": root,
                    "total_gb": round(u.total / (1024**3), 1),
                    "used_gb": round(u.used / (1024**3), 1),
                    "free_gb": round(u.free / (1024**3), 1),
                }
            )
        except OSError:
            continue
    return drives


def get_network_info() -> dict[str, Any]:
    """Return local IP plus active Wi-Fi SSID and signal strength."""
    local_ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            local_ip = sock.getsockname()[0]
    except Exception:
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            local_ip = ""

    ssid = ""
    signal = ""
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                creationflags=_NO_WINDOW,
            )
            for line in proc.stdout.splitlines():
                st = line.strip()
                if st.startswith("SSID") and "BSSID" not in st and ":" in st:
                    ssid = st.split(":", 1)[1].strip()
                elif st.startswith("Signal") and ":" in st:
                    signal = st.split(":", 1)[1].strip()
        except Exception:
            pass
    return {"local_ip": local_ip, "wifi_ssid": ssid, "wifi_signal": signal}


def get_brightness_pct() -> int | None:
    """Read current laptop display brightness (0..100) via WMI if supported."""
    if os.name != "nt":
        return None
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=_NO_WINDOW,
        )
        raw = proc.stdout.strip()
        return int(raw) if raw.isdigit() else None
    except Exception:
        return None


def collect_full_diagnostics(*, include_brightness: bool = True) -> dict[str, Any]:
    """Collect battery, uptime, drives, network, and optional screen brightness."""
    data: dict[str, Any] = {
        "battery": get_battery_info(),
        "uptime": get_uptime_info(),
        "drives": get_all_drives_info(),
        "network": get_network_info(),
    }
    if include_brightness:
        data["brightness_pct"] = get_brightness_pct()
    return data


if __name__ == "__main__":
    print(json.dumps(collect_full_diagnostics(), indent=2, ensure_ascii=False))
