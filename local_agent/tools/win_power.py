"""Zero-cost Windows power-user tools: windows, network, power plans, Settings URIs, timers, temp cleanup, winget, startup/ports."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from local_agent.hotkey import _work_area
from local_agent.tools import ToolRegistry, ToolResult

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

_SETTINGS_URIS: dict[str, str] = {
    "wifi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "ethernet": "ms-settings:network-ethernet",
    "vpn": "ms-settings:network-vpn",
    "hotspot": "ms-settings:network-mobilehotspot",
    "airplane": "ms-settings:network-airplanemode",
    "bluetooth": "ms-settings:bluetooth",
    "devices": "ms-settings:connecteddevices",
    "printers": "ms-settings:printers",
    "display": "ms-settings:display",
    "nightlight": "ms-settings:nightlight",
    "sound": "ms-settings:sound",
    "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep",
    "storage": "ms-settings:storagesense",
    "apps": "ms-settings:appsfeatures",
    "startup": "ms-settings:startupapps",
    "default_apps": "ms-settings:defaultapps",
    "updates": "ms-settings:windowsupdate",
    "defender": "ms-settings:windowsdefender",
    "privacy": "ms-settings:privacy",
    "mic": "ms-settings:privacy-microphone",
    "camera": "ms-settings:privacy-webcam",
    "notifications": "ms-settings:notifications",
    "keyboard": "ms-settings:typing",
    "language": "ms-settings:regionlanguage",
    "datetime": "ms-settings:dateandtime",
    "personalize": "ms-settings:personalization",
    "colors": "ms-settings:colors",
    "themes": "ms-settings:themes",
    "taskbar": "ms-settings:taskbar",
    "about": "ms-settings:about",
    "accessibility": "ms-settings:easeofaccess",
}

_POWER_SCHEMES: dict[str, str] = {
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "high_performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    "power_saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
}

_TIMERS_LOCK = threading.Lock()
_ACTIVE_TIMERS: dict[str, dict[str, Any]] = {}


def _run_silent(cmd: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def notify_desktop(title: str, message: str, *, sound: bool = True) -> bool:
    """Display a lightweight native Windows notification and optional chime (zero external deps)."""
    if os.name != "nt":
        return False
    if sound:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass
    try:
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
            "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
            "$nodes = $xml.GetElementsByTagName('text'); "
            "$nodes.Item(0).AppendChild($xml.CreateTextNode($env:FW_TITLE)) | Out-Null; "
            "$nodes.Item(1).AppendChild($xml.CreateTextNode($env:FW_BODY)) | Out-Null; "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Fawri').Show($toast)"
        )
        env = os.environ.copy()
        env["FW_TITLE"] = str(title)[:120]
        env["FW_BODY"] = str(message)[:240]
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            timeout=6,
            env=env,
            creationflags=_NO_WINDOW,
        )
        return res.returncode == 0
    except Exception:
        return False


class WindowManageArgs(BaseModel):
    action: Literal["maximize", "minimize", "restore", "close", "focus", "snap_left", "snap_right"] = Field(
        description="Window action to execute."
    )
    title: str | None = Field(default=None, description="Optional window title substring; omit for active window.")


class NetworkControlArgs(BaseModel):
    action: Literal["wifi_on", "wifi_off", "wifi_list", "flush_dns", "ping", "open_bluetooth", "open_wifi_settings"] = Field(
        description="Network command to run locally."
    )
    host: str = Field(default="8.8.8.8", description="Host or IP for action='ping'.")


class PowerManageArgs(BaseModel):
    action: Literal[
        "get_plan",
        "balanced",
        "high_performance",
        "power_saver",
        "schedule_shutdown",
        "schedule_restart",
        "cancel_shutdown",
        "restart_explorer",
    ] = Field(description="Power or Windows session action.")
    minutes: int = Field(default=10, ge=1, le=1440, description="Delay in minutes for scheduled shutdown/restart.")


class SettingOpenArgs(BaseModel):
    page: str = Field(description="Windows Settings page alias (e.g. wifi, bluetooth, display, sound, updates, battery).")


class TimerArgs(BaseModel):
    action: Literal["start", "list", "cancel"] = Field(description="start, list, or cancel local timers.")
    seconds: int = Field(default=60, ge=1, le=86400, description="Duration in seconds when action='start'.")
    label: str = Field(default="Fawri Timer", max_length=120)
    timer_id: str | None = Field(default=None, description="Specific timer ID to cancel (omit to cancel all).")


class TempCleanArgs(BaseModel):
    dry_run: bool = Field(default=True, description="True previews reclaimable space without deleting anything.")
    min_age_hours: int = Field(default=24, ge=0, le=720, description="Only clean temp files older than this many hours.")


class PackageArgs(BaseModel):
    action: Literal["search", "list_upgradable", "upgrade_all", "info"] = Field(description="winget package action.")
    query: str = Field(default="", description="App name or ID for search/info.")


class StartupDiagArgs(BaseModel):
    action: Literal["list_startup", "top_processes", "port_check"] = Field(description="Read-only Windows diagnostics.")
    port: int | None = Field(default=None, ge=1, le=65535, description="TCP port to inspect for action='port_check'.")


def _handle_manage_window(args: WindowManageArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="إدارة النوافذ متاحة على Windows فقط.", error="Windows only")
    import pygetwindow as gw

    target = None
    if args.title:
        needle = args.title.strip().lower()
        for w in gw.getAllWindows():
            if w.title and needle in w.title.lower():
                target = w
                break
        if target is None:
            return ToolResult(ok=False, summary=f"لم أجد نافذة بعنوان '{args.title}'.", error="Window not found")
    else:
        target = gw.getActiveWindow()
        if target is None:
            return ToolResult(ok=False, summary="لا توجد نافذة نشطة حالياً.", error="No active window")

    title = target.title or "Window"
    if args.action == "maximize":
        target.maximize()
        return ToolResult(ok=True, summary=f"تم تكبير: {title}", data={"title": title, "action": args.action})
    if args.action == "minimize":
        target.minimize()
        return ToolResult(ok=True, summary=f"تم تصغير: {title}", data={"title": title, "action": args.action})
    if args.action == "restore":
        target.restore()
        return ToolResult(ok=True, summary=f"تمت استعادة: {title}", data={"title": title, "action": args.action})
    if args.action == "close":
        target.close()
        return ToolResult(ok=True, summary=f"تم إغلاق: {title}", data={"title": title, "action": args.action})
    if args.action == "focus":
        try:
            target.restore()
        except Exception:
            pass
        target.activate()
        return ToolResult(ok=True, summary=f"تم تفعيل النافذة: {title}", data={"title": title, "action": args.action})

    # snap_left / snap_right cleanly inside desktop work area
    left, top, right, bottom = _work_area()
    half_w = max(320, (right - left) // 2)
    h = max(240, bottom - top)
    try:
        target.restore()
    except Exception:
        pass
    hwnd = getattr(target, "_hWnd", None)
    pos_x = left if args.action == "snap_left" else left + half_w
    if hwnd:
        ctypes.windll.user32.MoveWindow(wintypes.HWND(int(hwnd)), int(pos_x), int(top), int(half_w), int(h), True)
    else:
        target.moveTo(pos_x, top)
        target.resizeTo(half_w, h)
    side_ar = "اليسار" if args.action == "snap_left" else "اليمين"
    return ToolResult(ok=True, summary=f"تم تثبيت '{title}' على {side_ar}.", data={"title": title, "action": args.action})


def _handle_control_network(args: NetworkControlArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="أدوات الشبكة متاحة على Windows فقط.", error="Windows only")
    if args.action == "open_bluetooth":
        os.startfile("ms-settings:bluetooth")
        return ToolResult(ok=True, summary="تم فتح إعدادات البلوتوث.")
    if args.action == "open_wifi_settings":
        os.startfile("ms-settings:network-wifi")
        return ToolResult(ok=True, summary="تم فتح إعدادات Wi-Fi.")
    if args.action == "flush_dns":
        p = _run_silent(["ipconfig", "/flushdns"], timeout=10)
        return ToolResult(ok=p.returncode == 0, summary="تم تنظيف ذاكرة DNS." if p.returncode == 0 else "فشل تنظيف DNS.", data={"output": p.stdout.strip()[:600]})
    if args.action == "wifi_list":
        p = _run_silent(["netsh", "wlan", "show", "networks", "mode=bssid"], timeout=10)
        ssids = sorted({line.split(":", 1)[1].strip() for line in p.stdout.splitlines() if line.strip().startswith("SSID ") and ":" in line and line.split(":", 1)[1].strip()})
        return ToolResult(ok=p.returncode == 0, summary=f"تم العثور على {len(ssids)} شبكة Wi-Fi.", data={"networks": ssids[:30]})
    if args.action == "ping":
        safe_host = re.sub(r"[^a-zA-Z0-9.\-:]", "", args.host or "8.8.8.8") or "8.8.8.8"
        p = _run_silent(["ping", "-n", "3", "-w", "1500", safe_host], timeout=12)
        return ToolResult(ok=p.returncode == 0, summary=f"نتيجة Ping لـ {safe_host}: {'متصل' if p.returncode == 0 else 'لا يوجد رد'}.", data={"output": p.stdout.strip()[:1000]})
    # wifi_on / wifi_off (may require Administrator on some Windows setups)
    state = "enabled" if args.action == "wifi_on" else "disabled"
    iface_proc = _run_silent(["netsh", "wlan", "show", "interfaces"], timeout=6)
    iface = "Wi-Fi"
    for line in iface_proc.stdout.splitlines():
        if line.strip().startswith("Name") and ":" in line:
            iface = line.split(":", 1)[1].strip()
            break
    p = _run_silent(["netsh", "interface", "set", "interface", f"name={iface}", f"admin={state}"], timeout=10)
    if p.returncode != 0:
        os.startfile("ms-settings:network-wifi")
        return ToolResult(
            ok=False,
            summary="تعطيل/تفعيل Wi-Fi مباشرة يتطلب صلاحيات المسؤول — فتحت لك إعدادات Wi-Fi.",
            error=(p.stderr or p.stdout).strip()[:200],
        )
    return ToolResult(ok=True, summary=f"تم {'تشغيل' if args.action == 'wifi_on' else 'إيقاف'} Wi-Fi ({iface}).")


def _handle_manage_power(args: PowerManageArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="أدوات الطاقة متاحة على Windows فقط.", error="Windows only")
    if args.action == "get_plan":
        p = _run_silent(["powercfg", "/getactivescheme"], timeout=6)
        return ToolResult(ok=p.returncode == 0, summary=p.stdout.strip() or "تعذّر قراءة خطة الطاقة.", data={"scheme": p.stdout.strip()})
    if args.action in _POWER_SCHEMES:
        guid = _POWER_SCHEMES[args.action]
        p = _run_silent(["powercfg", "/setactive", guid], timeout=6)
        labels = {"balanced": "متوازن", "high_performance": "أداء عالٍ", "power_saver": "توفير الطاقة"}
        return ToolResult(ok=p.returncode == 0, summary=f"تم تغيير خطة الطاقة إلى: {labels[args.action]}." if p.returncode == 0 else "تعذّر تغيير خطة الطاقة (قد لا تكون متاحة على جهازك).", data={"plan": args.action})
    if args.action == "cancel_shutdown":
        p = _run_silent(["shutdown", "/a"], timeout=6)
        return ToolResult(ok=p.returncode == 0, summary="تم إلغاء الإيقاف/إعادة التشغيل المجدول." if p.returncode == 0 else "لا يوجد إيقاف مجدول حالياً.")
    if args.action == "schedule_shutdown":
        sec = max(60, int(args.minutes) * 60)
        p = _run_silent(["shutdown", "/s", "/t", str(sec)], timeout=6)
        return ToolResult(ok=p.returncode == 0, summary=f"تمت جدولة إيقاف الجهاز بعد {args.minutes} دقيقة (قل 'الغاء الايقاف' للإلغاء).", data={"delay_sec": sec})
    if args.action == "schedule_restart":
        sec = max(60, int(args.minutes) * 60)
        p = _run_silent(["shutdown", "/r", "/t", str(sec)], timeout=6)
        return ToolResult(ok=p.returncode == 0, summary=f"تمت جدولة إعادة التشغيل بعد {args.minutes} دقيقة (قل 'الغاء الايقاف' للإلغاء).", data={"delay_sec": sec})
    # restart_explorer
    _run_silent(["taskkill", "/f", "/im", "explorer.exe"], timeout=6)
    subprocess.Popen(["explorer.exe"], creationflags=_NO_WINDOW)
    return ToolResult(ok=True, summary="تم إعادة تشغيل مستكشف الملفات (Explorer).")


def _handle_open_setting(args: SettingOpenArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="إعدادات Windows متاحة على Windows فقط.", error="Windows only")
    key = args.page.strip().lower().replace("-", "_").replace(" ", "_")
    uri = _SETTINGS_URIS.get(key)
    if uri is None:
        # allow safe direct ms-settings: targets only
        clean_key = re.sub(r"[^a-z0-9\-]", "", args.page.strip().lower())
        uri = f"ms-settings:{clean_key}" if clean_key else "ms-settings:"
    os.startfile(uri)
    return ToolResult(ok=True, summary=f"تم فتح صفحة الإعدادات: {key or 'home'}", data={"uri": uri})


def _handle_timer(args: TimerArgs) -> ToolResult:
    with _TIMERS_LOCK:
        if args.action == "list":
            now = datetime.now()
            items = [
                {
                    "id": tid,
                    "label": info["label"],
                    "remaining_sec": max(0, int((info["ends_at"] - now).total_seconds())),
                }
                for tid, info in _ACTIVE_TIMERS.items()
            ]
            return ToolResult(ok=True, summary=f"المؤقتات النشطة: {len(items)}", data={"timers": items})
        if args.action == "cancel":
            if args.timer_id:
                info = _ACTIVE_TIMERS.pop(args.timer_id, None)
                if info is None:
                    return ToolResult(ok=False, summary="لم أجد المؤقت المطلوب.", error="Timer not found")
                info["timer"].cancel()
                return ToolResult(ok=True, summary=f"تم إلغاء المؤقت: {info['label']}")
            count = len(_ACTIVE_TIMERS)
            for info in _ACTIVE_TIMERS.values():
                info["timer"].cancel()
            _ACTIVE_TIMERS.clear()
            return ToolResult(ok=True, summary=f"تم إلغاء {count} مؤقت.")

        tid = uuid.uuid4().hex[:8]
        ends_at = datetime.now() + timedelta(seconds=args.seconds)

        def _fire() -> None:
            with _TIMERS_LOCK:
                _ACTIVE_TIMERS.pop(tid, None)
            notify_desktop("Fawri Timer", args.label, sound=True)

        t = threading.Timer(args.seconds, _fire)
        t.daemon = True
        _ACTIVE_TIMERS[tid] = {"label": args.label, "ends_at": ends_at, "timer": t}
        t.start()
        mins, secs = divmod(args.seconds, 60)
        dur_txt = f"{mins}د {secs}ث" if mins and secs else f"{mins} دقيقة" if mins else f"{secs} ثانية"
        return ToolResult(
            ok=True,
            summary=f"تم تشغيل مؤقت '{args.label}' لمدة {dur_txt}.",
            data={"id": tid, "seconds": args.seconds, "label": args.label},
        )


def _handle_clean_temp(args: TempCleanArgs) -> ToolResult:
    temp_dir = Path(os.environ.get("TEMP") or (Path.home() / "AppData" / "Local" / "Temp"))
    if not temp_dir.exists():
        return ToolResult(ok=False, summary="مجلد الملفات المؤقتة غير موجود.", error=str(temp_dir))
    cutoff = time.time() - (args.min_age_hours * 3600)
    reclaim_bytes = 0
    matched_count = 0
    deleted_count = 0
    skipped = 0

    for root, dirs, files in os.walk(temp_dir, topdown=False):
        for fname in files:
            p = Path(root) / fname
            try:
                st = p.stat()
                if st.st_mtime > cutoff:
                    continue
                matched_count += 1
                reclaim_bytes += st.st_size
                if not args.dry_run:
                    p.unlink()
                    deleted_count += 1
            except OSError:
                skipped += 1
        if not args.dry_run:
            for dname in dirs:
                dp = Path(root) / dname
                try:
                    if not any(dp.iterdir()):
                        dp.rmdir()
                except OSError:
                    pass

    mb = round(reclaim_bytes / (1024 * 1024), 2)
    if args.dry_run:
        return ToolResult(
            ok=True,
            summary=f"معاينة التنظيف: يمكن تحرير ~{mb} MB ({matched_count} ملف مؤقت).",
            data={"dry_run": True, "reclaim_mb": mb, "files": matched_count, "temp_dir": str(temp_dir)},
        )
    return ToolResult(
        ok=True,
        summary=f"تم تنظيف {deleted_count} ملف مؤقت (~{mb} MB)، وتخطي {skipped} ملف قيد الاستخدام.",
        data={"dry_run": False, "deleted": deleted_count, "reclaim_mb": mb, "skipped": skipped},
    )


def _handle_packages(args: PackageArgs) -> ToolResult:
    winget = shutil.which("winget")
    if not winget:
        return ToolResult(ok=False, summary="أداة winget غير متوفرة على هذا الجهاز.", error="winget missing")
    if args.action == "list_upgradable":
        p = _run_silent([winget, "upgrade", "--accept-source-agreements"], timeout=25)
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        return ToolResult(ok=p.returncode == 0, summary=f"تحديثات winget المتاحة ({max(0, len(lines) - 2)} سطر تقريباً).", data={"output": "\n".join(lines)[:2500]})
    if args.action == "search":
        q = args.query.strip()
        if not q:
            return ToolResult(ok=False, summary="أدخل اسم البرنامج للبحث.", error="Missing query")
        p = _run_silent([winget, "search", q, "--accept-source-agreements"], timeout=25)
        return ToolResult(ok=p.returncode == 0, summary=f"نتائج البحث عن '{q}' في winget.", data={"output": p.stdout.strip()[:2500]})
    if args.action == "info":
        q = args.query.strip()
        if not q:
            return ToolResult(ok=False, summary="أدخل اسم أو معرّف البرنامج.", error="Missing query")
        p = _run_silent([winget, "show", q, "--accept-source-agreements"], timeout=25)
        return ToolResult(ok=p.returncode == 0, summary=f"معلومات البرنامج '{q}'.", data={"output": p.stdout.strip()[:2500]})
    # upgrade_all
    p = _run_silent([winget, "upgrade", "--all", "--silent", "--accept-package-agreements", "--accept-source-agreements"], timeout=180)
    return ToolResult(ok=p.returncode == 0, summary="تم تشغيل تحديث جميع البرامج عبر winget." if p.returncode == 0 else "انتهى winget مع بعض الملاحظات.", data={"output": p.stdout.strip()[:2500]})


def _handle_startup_diag(args: StartupDiagArgs) -> ToolResult:
    if os.name != "nt":
        return ToolResult(ok=False, summary="هذه الأداة متاحة على Windows فقط.", error="Windows only")
    if args.action == "list_startup":
        import winreg as _wr

        entries: list[dict[str, str]] = []
        for hive, hname, sub in (
            (_wr.HKEY_CURRENT_USER, "HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (_wr.HKEY_LOCAL_MACHINE, "HKLM", r"Software\Microsoft\Windows\CurrentVersion\Run"),
        ):
            try:
                with _wr.OpenKey(hive, sub) as k:
                    i = 0
                    while True:
                        try:
                            name, val, _ = _wr.EnumValue(k, i)
                            entries.append({"scope": hname, "name": name, "command": str(val)[:200]})
                            i += 1
                        except OSError:
                            break
            except OSError:
                continue
        startup_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        if startup_dir.exists():
            for item in startup_dir.iterdir():
                if item.is_file():
                    entries.append({"scope": "StartupFolder", "name": item.name, "command": str(item)})
        return ToolResult(ok=True, summary=f"برامج بدء التشغيل: {len(entries)}", data={"items": entries[:50]})

    if args.action == "port_check":
        if not args.port:
            return ToolResult(ok=False, summary="حدد رقم المنفذ (port).", error="Missing port")
        p = _run_silent(["netstat", "-ano", "-p", "TCP"], timeout=8)
        matches = [ln.strip() for ln in p.stdout.splitlines() if f":{args.port} " in ln]
        return ToolResult(
            ok=True,
            summary=f"المنفذ {args.port}: {'مستخدم' if matches else 'حر'} ({len(matches)} تطابق).",
            data={"port": args.port, "matches": matches[:20]},
        )

    # top_processes
    p = _run_silent(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-Command",
            "Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 12 Name,Id,@{N='MemMB';E={[math]::Round($_.WorkingSet64/1MB,1)}} | ConvertTo-Json -Compress",
        ],
        timeout=8,
    )
    return ToolResult(ok=p.returncode == 0, summary="أعلى 12 عملية استهلاكاً للذاكرة.", data={"processes": p.stdout.strip()[:2500]})


def register_win_power_tools(registry: ToolRegistry) -> None:
    """Register 8 zero-cost native Windows power-user tools."""
    registry.register(
        name="manage_window",
        description="Maximize, minimize, restore, close, focus, or snap_left/snap_right any open window.",
        args_model=WindowManageArgs,
        handler=_handle_manage_window,
    )
    registry.register(
        name="control_network",
        description="Local network tools: wifi_on, wifi_off, wifi_list, flush_dns, ping, open_bluetooth, open_wifi_settings.",
        args_model=NetworkControlArgs,
        handler=_handle_control_network,
    )
    registry.register(
        name="manage_power",
        description="Windows power plans (get_plan, balanced, high_performance, power_saver), scheduled shutdown/restart/cancel, restart_explorer.",
        args_model=PowerManageArgs,
        handler=_handle_manage_power,
    )
    registry.register(
        name="open_windows_setting",
        description="Open any Windows Settings page (wifi, bluetooth, display, sound, battery, storage, apps, updates, darkmode, about, etc.).",
        args_model=SettingOpenArgs,
        handler=_handle_open_setting,
    )
    registry.register(
        name="local_timer",
        description="Start, list, or cancel offline Windows countdown timers with desktop chime notification.",
        args_model=TimerArgs,
        handler=_handle_timer,
    )
    registry.register(
        name="clean_temp_files",
        description="Safely preview (dry_run=True) or clean stale Windows %TEMP% files to reclaim disk space.",
        args_model=TempCleanArgs,
        handler=_handle_clean_temp,
    )
    registry.register(
        name="manage_packages",
        description="Built-in winget package manager: search, info, list_upgradable, upgrade_all.",
        args_model=PackageArgs,
        handler=_handle_packages,
    )
    registry.register(
        name="check_startup_and_processes",
        description="Read-only diagnostics: list_startup apps, top_processes RAM usage, or port_check for a TCP port.",
        args_model=StartupDiagArgs,
        handler=_handle_startup_diag,
    )
