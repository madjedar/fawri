"""System, PowerShell, Python runner, app launcher, and PC diagnostics tools."""

from __future__ import annotations

import ctypes
import difflib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

from pydantic import BaseModel, Field

from local_agent.config import AppConfig
from local_agent.tools import ToolRegistry, ToolResult

APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "المفكرة": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "الحاسبة": "calc.exe",
    "explorer": "explorer.exe",
    "الملفات": "explorer.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "paint": "mspaint.exe",
    "الرسام": "mspaint.exe",
    "taskmgr": "taskmgr.exe",
    "code": "code",
    "vscode": "code",
    "chrome": "chrome",
    "كروم": "chrome",
    "edge": "msedge",
    "ايدج": "msedge",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "settings": "ms-settings:",
    "الاعدادات": "ms-settings:",
    "الإعدادات": "ms-settings:",
}


def find_desktop_or_startmenu_shortcut(query: str) -> Path | None:
    """Find a matching .lnk/.url shortcut on Desktop or Start Menu in milliseconds."""
    needle = query.strip().lower()
    if not needle or len(needle) < 2:
        return None
    roots: list[Path] = [Path.home() / "Desktop"]
    public_desk = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"
    if public_desk.exists():
        roots.append(public_desk)
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    progdata = os.environ.get("PROGRAMDATA", "")
    if progdata:
        roots.append(Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")

    exact: list[Path] = []
    prefix: list[Path] = []
    contains: list[Path] = []
    needle_compact = needle.replace(" ", "")

    for root in roots:
        if not root.exists():
            continue
        is_desktop = root.name.lower() == "desktop"
        iterator = root.iterdir() if is_desktop else root.rglob("*")
        try:
            for item in iterator:
                if item.suffix.lower() not in {".lnk", ".url"}:
                    continue
                stem = item.stem.lower()
                stem_compact = stem.replace(" ", "")
                if stem == needle or stem_compact == needle_compact:
                    exact.append(item)
                elif stem.startswith(needle) or stem_compact.startswith(needle_compact):
                    prefix.append(item)
                elif needle in stem or needle_compact in stem_compact:
                    contains.append(item)
        except OSError:
            continue

    for bucket in (exact, prefix, contains):
        if bucket:
            return sorted(bucket, key=lambda p: len(p.stem))[0]

    # Fuzzy typo fallback (e.g. "notboklm" -> "NotebookLM.lnk", "instgram" -> "Instagram.lnk")
    all_items: dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        is_desktop = root.name.lower() == "desktop"
        iterator = root.iterdir() if is_desktop else root.rglob("*")
        try:
            for item in iterator:
                if item.suffix.lower() not in {".lnk", ".url"}:
                    continue
                key = item.stem.lower().replace(" ", "")
                all_items.setdefault(key, item)
        except OSError:
            continue

    close = difflib.get_close_matches(needle_compact, list(all_items.keys()), n=1, cutoff=0.62)
    if close:
        return all_items[close[0]]
    return None


def _launch_startapp_by_name(query: str) -> str | None:
    """Silently find and launch a Windows Store / Chrome PWA app via Get-StartApps."""
    if os.name != "nt" or not query.strip():
        return None
    ps = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$needle = $env:LA_APP.ToLower(); "
        "$app = Get-StartApps | Where-Object { $_.Name -and $_.Name.ToLower().Contains($needle) } | Select-Object -First 1; "
        "if ($app) { Start-Process ('shell:AppsFolder\\' + $app.AppID); Write-Output $app.Name }"
    )
    env = os.environ.copy()
    env["LA_APP"] = query.strip()
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            env=env,
            creationflags=_NO_WINDOW,
        )
        name = proc.stdout.strip()
        return name if proc.returncode == 0 and name else None
    except Exception:
        return None


def _truncate(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [TRUNCATED]"


def get_ram_info_gb() -> dict[str, float]:
    """Read Windows physical memory info quickly without external packages."""
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            total = stat.ullTotalPhys / (1024**3)
            free = stat.ullAvailPhys / (1024**3)
            used = total - free
            return {
                "total_gb": round(total, 2),
                "used_gb": round(used, 2),
                "free_gb": round(free, 2),
                "load_pct": float(stat.dwMemoryLoad),
            }
    return {}


class PowerShellArgs(BaseModel):
    command: str = Field(description="PowerShell command to execute.")
    cwd: str | None = Field(default=None, description="Optional working directory.")
    timeout_sec: int | None = Field(default=None, ge=5, le=600)


class PythonScriptArgs(BaseModel):
    code: str | None = Field(default=None, description="Inline Python code to execute.")
    script_path: str | None = Field(default=None, description="Path to an existing .py file to execute.")
    timeout_sec: int | None = Field(default=None, ge=5, le=600)


class OpenAppArgs(BaseModel):
    target: str = Field(description="App alias (notepad, calc, chrome, explorer, code...), executable, file, folder, or URL.")
    args: str | None = Field(default=None, description="Optional arguments string when launching an app.")


class CloseAppArgs(BaseModel):
    process_name: str = Field(description="Process name such as 'notepad' or 'notepad.exe'.")
    force: bool = Field(default=False, description="Force terminate if normal close does not work.")


class ListInstalledAppsArgs(BaseModel):
    query: str = Field(default="", description="Optional search text to filter installed apps by name.")
    max_results: int = Field(default=40, ge=5, le=100)


class UninstallAppArgs(BaseModel):
    app_name: str = Field(description="Name of the app/program to uninstall (Win32, Desktop, or Microsoft Store).")
    silent: bool = Field(default=True, description="Try silent uninstall first when supported; otherwise launch the official uninstaller.")


class EmptyArgs(BaseModel):
    pass


def _query_registry_apps() -> list[dict[str, str]]:
    """Read Win32 installed programs from HKLM, WOW6432Node, and HKCU via stdlib winreg (<10ms)."""
    if os.name != "nt":
        return []
    import winreg

    hives = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    rows: list[dict[str, str]] = []

    def _read_str(key: Any, val_name: str) -> str:
        try:
            v, _ = winreg.QueryValueEx(key, val_name)
            return str(v).strip()
        except OSError:
            return ""

    for root, subkey in hives:
        try:
            with winreg.OpenKey(root, subkey) as base:
                idx = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(base, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(base, child_name) as item:
                            try:
                                sys_comp, _ = winreg.QueryValueEx(item, "SystemComponent")
                                if int(sys_comp) == 1:
                                    continue
                            except (OSError, ValueError, TypeError):
                                pass
                            name = _read_str(item, "DisplayName")
                            uninst = _read_str(item, "UninstallString")
                            quiet = _read_str(item, "QuietUninstallString")
                            if not name or not (uninst or quiet):
                                continue
                            rows.append(
                                {
                                    "name": name,
                                    "version": _read_str(item, "DisplayVersion"),
                                    "publisher": _read_str(item, "Publisher"),
                                    "uninstall_string": uninst,
                                    "quiet_uninstall_string": quiet,
                                    "package_full_name": "",
                                    "source": "registry",
                                }
                            )
                    except OSError:
                        continue
        except OSError:
            continue
    return rows


def _query_store_apps() -> list[dict[str, str]]:
    """Query non-system Microsoft Store / Appx packages silently."""
    if os.name != "nt":
        return []
    ps = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        "$pkgs = @(Get-AppxPackage -ErrorAction SilentlyContinue | "
        "Where-Object { -not $_.IsFramework -and $_.SignatureKind -ne 'System' -and $_.Name } | "
        "Select-Object Name, Version, Publisher, PackageFullName)\n"
        "if ($pkgs.Count -gt 0) { $pkgs | ConvertTo-Json -Compress }\n"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=_NO_WINDOW,
        )
        raw = proc.stdout.strip()
        if proc.returncode != 0 or not raw:
            return []
        parsed = json.loads(raw)
        items = parsed if isinstance(parsed, list) else [parsed]
    except Exception:
        return []
    rows: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        if not name:
            continue
        rows.append(
            {
                "name": name,
                "version": str(item.get("Version") or ""),
                "publisher": str(item.get("Publisher") or ""),
                "uninstall_string": "",
                "quiet_uninstall_string": "",
                "package_full_name": str(item.get("PackageFullName") or ""),
                "source": "store",
            }
        )
    return rows


def _query_installed_apps(query: str = "") -> list[dict[str, str]]:
    """Query installed Win32 registry apps and Microsoft Store (Appx) packages silently."""
    if os.name != "nt":
        return []
    rows = _query_registry_apps() + _query_store_apps()
    seen: set[tuple[str, str]] = set()
    needle = query.strip().lower()
    results: list[dict[str, str]] = []
    for row in rows:
        name = row["name"]
        src = row["source"]
        key = (name.lower(), src)
        if key in seen:
            continue
        if needle and needle not in name.lower():
            continue
        seen.add(key)
        results.append(row)
    results.sort(key=lambda r: r["name"].lower())
    return results


def _match_installed_app(query: str, apps: list[dict[str, str]]) -> dict[str, str] | None:
    """Pick the best matching installed app via exact, prefix, substring, or fuzzy match."""
    needle = query.strip().lower()
    if not needle or not apps:
        return None
    compact = needle.replace(" ", "")
    exact = [a for a in apps if a["name"].lower() == needle or a["name"].lower().replace(" ", "") == compact]
    if exact:
        return sorted(exact, key=lambda a: (a["source"] != "registry", len(a["name"])))[0]
    prefix = [a for a in apps if a["name"].lower().startswith(needle) or a["name"].lower().replace(" ", "").startswith(compact)]
    if prefix:
        return sorted(prefix, key=lambda a: (a["source"] != "registry", len(a["name"])))[0]
    contains = [a for a in apps if needle in a["name"].lower() or compact in a["name"].lower().replace(" ", "")]
    if contains:
        return sorted(contains, key=lambda a: (a["source"] != "registry", len(a["name"])))[0]
    name_map: dict[str, dict[str, str]] = {}
    for a in apps:
        name_map.setdefault(a["name"].lower().replace(" ", ""), a)
    close = difflib.get_close_matches(compact, list(name_map.keys()), n=1, cutoff=0.62)
    return name_map[close[0]] if close else None


def register_system_tools(registry: ToolRegistry, config: AppConfig) -> None:
    """Register PowerShell, Python execution, app launching/closing, and system info tools."""

    def run_powershell(args: PowerShellArgs) -> ToolResult:
        timeout = args.timeout_sec or config.command_timeout_sec
        cwd = str(Path(args.cwd).expanduser().resolve()) if args.cwd else None
        wrapped = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "$OutputEncoding = [System.Text.Encoding]::UTF8; "
            + args.command
        )
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", wrapped],
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_NO_WINDOW,
            )
            stdout = _truncate(proc.stdout.strip())
            stderr = _truncate(proc.stderr.strip())
            ok = proc.returncode == 0
            return ToolResult(
                ok=ok,
                summary=f"انتهى أمر PowerShell برمز خروج {proc.returncode}.",
                data={"returncode": proc.returncode, "stdout": stdout, "stderr": stderr},
                error=stderr if not ok and stderr else None,
            )
        except subprocess.TimeoutExpired:
            return ToolResult(
                ok=False,
                summary=f"انتهت مهلة أمر PowerShell ({timeout}s).",
                error="Command timed out",
            )

    def run_python_script(args: PythonScriptArgs) -> ToolResult:
        if not args.code and not args.script_path:
            return ToolResult(
                ok=False,
                summary="يجب تمرير code أو script_path.",
                error="Missing both code and script_path",
            )
        timeout = args.timeout_sec or config.command_timeout_sec
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        temp_file: Path | None = None
        try:
            if args.script_path:
                target = Path(args.script_path).expanduser().resolve()
                if not target.exists():
                    return ToolResult(ok=False, summary=f"ملف Python غير موجود: {target}", error="File not found")
                script_to_run = str(target)
            else:
                fd, tmp_name = tempfile.mkstemp(prefix="local_agent_", suffix=".py")
                os.close(fd)
                temp_file = Path(tmp_name)
                temp_file.write_text(args.code or "", encoding="utf-8")
                script_to_run = str(temp_file)

            proc = subprocess.run(
                [sys.executable, script_to_run],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
                creationflags=_NO_WINDOW,
            )
            stdout = _truncate(proc.stdout.strip())
            stderr = _truncate(proc.stderr.strip())
            ok = proc.returncode == 0
            return ToolResult(
                ok=ok,
                summary=f"انتهى تنفيذ Python برمز خروج {proc.returncode}.",
                data={"returncode": proc.returncode, "stdout": stdout, "stderr": stderr},
                error=stderr if not ok and stderr else None,
            )
        except subprocess.TimeoutExpired:
            return ToolResult(
                ok=False,
                summary=f"انتهت مهلة سكربت Python ({timeout}s).",
                error="Script timed out",
            )
        finally:
            if temp_file and temp_file.exists():
                try:
                    temp_file.unlink()
                except OSError:
                    pass

    def open_app_or_path(args: OpenAppArgs) -> ToolResult:
        raw = args.target.strip()
        if not raw:
            return ToolResult(ok=False, summary="الهدف فارغ.", error="Empty target")

        mapped = APP_ALIASES.get(raw.lower(), raw)
        candidate = Path(mapped).expanduser()

        # URL or Windows URI scheme (e.g. ms-settings:)
        if mapped.startswith(("http://", "https://", "ms-settings:")):
            os.startfile(mapped)  # type: ignore[attr-defined]
            return ToolResult(ok=True, summary=f"تم الفتح: {mapped}", data={"target": mapped})

        # Prevent misusing open_app_or_path to fire-and-forget shell/uninstaller commands without tracking results.
        base_exe = Path(mapped).name.lower()
        if args.args and base_exe in {
            "powershell", "powershell.exe", "pwsh", "pwsh.exe",
            "cmd", "cmd.exe", "taskkill", "taskkill.exe", "msiexec", "msiexec.exe",
        }:
            return ToolResult(
                ok=False,
                summary="لا تستخدم open_app_or_path لتشغيل أوامر نظام أو إلغاء تثبيت.",
                error="Use `uninstall_app` for uninstalling programs, `close_app` to close apps, or `run_powershell` for shell commands.",
            )

        if candidate.exists():
            if args.args:
                subprocess.Popen([str(candidate), args.args])
            else:
                os.startfile(str(candidate.resolve()))  # type: ignore[attr-defined]
            return ToolResult(ok=True, summary=f"تم الفتح: {candidate.resolve()}", data={"target": str(candidate.resolve())})

        exe = shutil.which(mapped)
        if exe:
            cmd = [exe] + ([args.args] if args.args else [])
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return ToolResult(ok=True, summary=f"تم تشغيل التطبيق: {mapped}", data={"target": exe})

        # Look up matching Desktop / Start Menu shortcut (.lnk / .url) with fuzzy typo match!
        cleaned_query = raw.strip().strip("\"'`")
        if args.args:
            exe_with_args = shutil.which(mapped)
            if exe_with_args:
                subprocess.Popen([exe_with_args, args.args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return ToolResult(ok=True, summary=f"تم تشغيل {mapped} مع المعاملات.", data={"target": exe_with_args, "args": args.args})
        shortcut = find_desktop_or_startmenu_shortcut(cleaned_query)
        if shortcut is not None:
            try:
                if args.args and shortcut.suffix.lower() == ".lnk":
                    subprocess.Popen(
                        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
                         "$sc=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LA_LNK); Start-Process $sc.TargetPath -ArgumentList $env:LA_ARG"],
                        env={**os.environ, "LA_LNK": str(shortcut), "LA_ARG": args.args},
                        creationflags=_NO_WINDOW,
                    )
                else:
                    os.startfile(str(shortcut))  # type: ignore[attr-defined]
                return ToolResult(ok=True, summary=f"تم فتح الاختصار: {shortcut.name}", data={"target": str(shortcut)})
            except OSError:
                pass

        # Fallback: silently launch matching Windows Store / PWA app via Get-StartApps (no console flash!)
        started_app = _launch_startapp_by_name(cleaned_query)
        if started_app:
            return ToolResult(ok=True, summary=f"تم تشغيل التطبيق: {started_app}", data={"target": started_app})

        # Fallback to Windows ShellExecute via os.startfile (handles registered App Paths like winword, chrome)
        try:
            os.startfile(mapped)  # type: ignore[attr-defined]
            return ToolResult(ok=True, summary=f"تم الفتح عبر Windows: {mapped}", data={"target": mapped})
        except OSError as exc:
            return ToolResult(
                ok=False,
                summary=f"تعذّر فتح '{raw}'.",
                error=str(exc),
            )

    def close_app(args: CloseAppArgs) -> ToolResult:
        name = args.process_name.strip()
        if not name:
            return ToolResult(ok=False, summary="اسم العملية فارغ.", error="Empty process_name")
        image = name if name.lower().endswith(".exe") else f"{name}.exe"
        cmd = ["taskkill", "/IM", image]
        if args.force:
            cmd.append("/F")
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_NO_WINDOW,
        )
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        if proc.returncode == 0:
            return ToolResult(ok=True, summary=f"تم إغلاق {image}.", data={"stdout": stdout})
        return ToolResult(
            ok=False,
            summary=f"تعذّر إغلاق {image}.",
            error=stderr or stdout or f"exit code {proc.returncode}",
        )

    def system_info(_args: EmptyArgs) -> ToolResult:
        home = Path.home()
        disk = shutil.disk_usage(home.anchor or "C:\\")
        ram = get_ram_info_gb()
        top_procs: list[dict[str, Any]] = []
        try:
            ps = (
                "Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 8 "
                "Name, Id, @{N='MemMB';E={[math]::Round($_.WorkingSet64/1MB,1)}} | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                top_procs = parsed if isinstance(parsed, list) else [parsed]
        except Exception:
            pass

        from local_agent.tools.pc_diagnostics import collect_full_diagnostics

        diag = collect_full_diagnostics(include_brightness=True)
        battery = diag.get("battery") or {}
        info = {
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "machine": platform.machine(),
            "cpu_count_logical": os.cpu_count(),
            "ram": ram,
            "battery": battery,
            "uptime": diag.get("uptime") or {},
            "brightness_pct": diag.get("brightness_pct"),
            "network": diag.get("network") or {},
            "drives": diag.get("drives") or [],
            "disk_c": {
                "total_gb": round(disk.total / (1024**3), 1),
                "used_gb": round(disk.used / (1024**3), 1),
                "free_gb": round(disk.free / (1024**3), 1),
            },
            "cwd": str(Path.cwd()),
            "top_processes": top_procs,
        }
        bat_part = f" | البطارية: {battery.get('percent')}%" if battery.get("present") else ""
        return ToolResult(
            ok=True,
            summary=(
                f"الرام: {ram.get('used_gb', '?')}/{ram.get('total_gb', '?')} GB "
                f"| القرص المتاح: {info['disk_c']['free_gb']} GB{bat_part}"
            ),
            data=info,
        )

    def list_installed_apps(args: ListInstalledAppsArgs) -> ToolResult:
        apps = _query_installed_apps(args.query)
        trimmed = [
            {"name": a["name"], "version": a["version"], "source": a["source"]}
            for a in apps[: args.max_results]
        ]
        if not trimmed:
            msg = (
                f"لم يتم العثور على تطبيقات مطابقة لـ '{args.query}'."
                if args.query
                else "لم يتم العثور على تطبيقات مثبتة."
            )
            return ToolResult(ok=True, summary=msg, data={"count": 0, "apps": []})
        return ToolResult(
            ok=True,
            summary=f"تم العثور على {len(apps)} تطبيق (عرض {len(trimmed)}).",
            data={"count": len(apps), "apps": trimmed},
        )

    def uninstall_app(args: UninstallAppArgs) -> ToolResult:
        query = args.app_name.strip().strip("\"'`")
        if not query:
            return ToolResult(ok=False, summary="اسم التطبيق فارغ.", error="Empty app_name")

        apps = _query_installed_apps()
        match = _match_installed_app(query, apps)

        def _split_cmd(cmd_str: str) -> tuple[str, str]:
            s = cmd_str.strip()
            if s.startswith('"'):
                end_q = s.find('"', 1)
                if end_q > 1:
                    return s[1:end_q], s[end_q + 1 :].strip()
            parts = s.split(None, 1)
            return parts[0], (parts[1].strip() if len(parts) > 1 else "")

        def _is_still_installed(target_name: str) -> bool:
            remaining = _query_installed_apps(target_name)
            low = target_name.lower()
            return any(a["name"].lower() == low for a in remaining)

        # Fallback: try winget if no registry/Appx match was found.
        if match is None:
            winget = shutil.which("winget")
            if winget:
                try:
                    proc = subprocess.run(
                        [winget, "uninstall", "--name", query, "--silent", "--disable-interactivity", "--accept-source-agreements"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=90,
                        creationflags=_NO_WINDOW,
                    )
                    if proc.returncode == 0 and not _is_still_installed(query):
                        return ToolResult(
                            ok=True,
                            summary=f"تم إلغاء تثبيت '{query}' والتحقق من حذفه عبر winget.",
                            data={"app": query, "method": "winget", "verified": True},
                        )
                except subprocess.TimeoutExpired:
                    return ToolResult(
                        ok=False,
                        summary=f"انتهت مهلة إلغاء تثبيت '{query}' عبر winget.",
                        error="winget timeout",
                    )
            return ToolResult(
                ok=False,
                summary=f"لم أجد تطبيقاً مثبتاً باسم '{query}'. استخدم list_installed_apps لمعرفة الاسم الدقيق.",
                error="App not found in Registry, Microsoft Store, or winget",
            )

        app_name = match["name"]
        # 1) Microsoft Store / UWP / MSIX package
        if match["source"] == "store" and match["package_full_name"]:
            env = os.environ.copy()
            env["LA_PKG"] = match["package_full_name"]
            try:
                proc = subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-WindowStyle",
                        "Hidden",
                        "-Command",
                        "Remove-AppxPackage -Package $env:LA_PKG -ErrorAction Stop",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                    env=env,
                    creationflags=_NO_WINDOW,
                )
                if proc.returncode == 0:
                    still_there = _is_still_installed(app_name)
                    if not still_there:
                        return ToolResult(
                            ok=True,
                            summary=f"تم إلغاء تثبيت تطبيق المتجر '{app_name}' والتحقق من إزالته.",
                            data={"app": app_name, "method": "appx", "verified": True},
                        )
                    return ToolResult(
                        ok=False,
                        summary=f"لم يُحذف '{app_name}' فعلياً — لا يزال ظاهراً ضمن تطبيقات المتجر.",
                        error="Package still present after Remove-AppxPackage",
                    )
                err = (proc.stderr or proc.stdout).strip()
                return ToolResult(
                    ok=False,
                    summary=f"تعذّر إلغاء تثبيت '{app_name}': {err[:220]}",
                    error=err or f"exit code {proc.returncode}",
                )
            except subprocess.TimeoutExpired:
                return ToolResult(ok=False, summary=f"انتهت مهلة حذف '{app_name}'.", error="Remove-AppxPackage timed out")

        # 2) Classic Win32 Registry uninstaller
        quiet_cmd = match["quiet_uninstall_string"].strip()
        raw_cmd = match["uninstall_string"].strip()
        if args.silent and quiet_cmd:
            try:
                proc = subprocess.run(
                    quiet_cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=90,
                    creationflags=_NO_WINDOW,
                )
                if proc.returncode == 0 and not _is_still_installed(app_name):
                    return ToolResult(
                        ok=True,
                        summary=f"تم إلغاء تثبيت '{app_name}' والتحقق من حذفه (صامتاً).",
                        data={"app": app_name, "method": "quiet_uninstall", "verified": True},
                    )
            except Exception:
                pass  # Fall through to launching official uninstaller wizard.

        if not raw_cmd:
            return ToolResult(
                ok=False,
                summary=f"تم العثور على '{app_name}' لكن بدون أمر إلغاء تثبيت.",
                error="Missing UninstallString",
            )

        launch_cmd = raw_cmd
        if "msiexec" in raw_cmd.lower() and "/i" in raw_cmd.lower():
            import re as _re

            launch_cmd = _re.sub(r"/I(?=\s|\{)", "/X", raw_cmd, flags=_re.IGNORECASE)

        exe_path, exe_args = _split_cmd(launch_cmd)
        needs_elevation = (
            os.name == "nt"
            and (
                "program files" in exe_path.lower()
                or "--system-level" in exe_args.lower()
                or "msiexec" in exe_path.lower()
            )
        )
        try:
            if needs_elevation:
                # Official Windows UAC consent prompt (never bypasses UAC).
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe_path, exe_args or None, None, 1)
                if int(rc) <= 32:
                    return ToolResult(
                        ok=False,
                        summary=(
                            f"لم يُحذف '{app_name}' — ألغيت أو فشل طلب صلاحيات المسؤول (UAC، رمز {rc})."
                        ),
                        error=f"ShellExecuteW runas returned {rc}",
                    )
            else:
                subprocess.Popen(launch_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return ToolResult(
                ok=True,
                summary=(
                    f"لم يُحذف '{app_name}' بعد — تم فتح أداة إلغاء التثبيت الرسمية"
                    f"{' مع طلب صلاحيات المسؤول (UAC)' if needs_elevation else ''}. "
                    "اضغط موافقة وأكمل خطوات الإزالة لإتمام الحذف."
                ),
                data={
                    "app": app_name,
                    "method": "uninstaller_launched",
                    "verified": False,
                    "uac_requested": needs_elevation,
                    "command": launch_cmd,
                },
            )
        except OSError as exc:
            return ToolResult(
                ok=False,
                summary=f"تعذّر تشغيل أداة إلغاء التثبيت لبرنامج '{app_name}'.",
                error=str(exc),
            )

    registry.register(
        name="run_powershell",
        description="Execute a PowerShell command on Windows with UTF-8 output.",
        args_model=PowerShellArgs,
        handler=run_powershell,
    )
    registry.register(
        name="run_python_script",
        description="Run inline Python code or a .py script file with UTF-8 output.",
        args_model=PythonScriptArgs,
        handler=run_python_script,
    )
    registry.register(
        name="open_app_or_path",
        description="Open an application (e.g. notepad, calc, chrome, explorer, code), file, folder, or URL.",
        args_model=OpenAppArgs,
        handler=open_app_or_path,
    )
    registry.register(
        name="close_app",
        description="Close a running Windows application by process name (e.g. notepad or chrome.exe).",
        args_model=CloseAppArgs,
        handler=close_app,
    )
    registry.register(
        name="list_installed_apps",
        description="List installed Windows Desktop (Win32) and Microsoft Store apps, optionally filtered by name.",
        args_model=ListInstalledAppsArgs,
        handler=list_installed_apps,
    )
    registry.register(
        name="uninstall_app",
        description="Uninstall/delete an installed Windows application (Win32, Store/Appx, or winget). Never use delete_to_trash on shortcuts to uninstall apps.",
        args_model=UninstallAppArgs,
        handler=uninstall_app,
    )
    registry.register(
        name="system_info",
        description="Show Windows OS, CPU, RAM usage, free disk space, and top processes by memory.",
        args_model=EmptyArgs,
        handler=system_info,
    )
