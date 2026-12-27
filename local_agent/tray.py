"""Always-on Windows system tray companion, icon generator, and Desktop/Startup shortcuts."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw

from local_agent.config import load_config
from local_agent.hotkey import GlobalHotkeyListener, ensure_topmost_watchdog, open_app_window, open_bottom_bar
from local_agent.updater import get_cached_update_status

def _package_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "local_agent"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent


ICON_PATH = _package_dir() / "static" / "fawri.ico"
LOGO_PNG_PATH = _package_dir() / "static" / "fawri_logo_transparent.png"
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)


def _app_launch_spec(*, silent: bool = False) -> tuple[Path, str, Path]:
    """Return (target_exe, arguments, working_dir) for both frozen Fawri.exe and dev venv."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return exe, ("tray --silent" if silent else "tray"), exe.parent
    return _pythonw_executable(), ("-m local_agent tray --silent" if silent else "-m local_agent tray"), PROJECT_ROOT


def _startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Fawri.lnk"


def _desktop_shortcut_path() -> Path:
    return Path.home() / "Desktop" / "Fawri.lnk"


def _pythonw_executable() -> Path:
    venv_pythonw = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.exists():
        return venv_pythonw
    fallback = Path(sys.executable).with_name("pythonw.exe")
    return fallback if fallback.exists() else Path(sys.executable)


def generate_icon_image(size: int = 256) -> Image.Image:
    """Load the crisp transparent Fawri silver emblem (scaled cleanly to `size`)."""
    if LOGO_PNG_PATH.exists():
        img = Image.open(LOGO_PNG_PATH).convert("RGBA")
        if img.size != (size, size):
            img = img.resize((size, size), Image.Resampling.LANCZOS)
        return img

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = int(size * 0.08)
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=int(size * 0.22), fill=(22, 24, 29, 255), outline=(190, 198, 210, 255), width=max(2, int(size * 0.05)))
    return img


def ensure_icon_file() -> Path:
    """Ensure multi-resolution Windows .ico file exists on disk."""
    if getattr(sys, "frozen", False) and ICON_PATH.exists():
        return ICON_PATH
    ICON_PATH.parent.mkdir(parents=True, exist_ok=True)
    img = generate_icon_image(256)
    img.save(
        ICON_PATH,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return ICON_PATH


def _create_windows_shortcut(lnk_path: Path, target_exe: Path, arguments: str, work_dir: Path, icon_path: Path, description: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut($env:LA_LNK); "
        "$sc.TargetPath = $env:LA_TGT; "
        "$sc.Arguments = $env:LA_ARGS; "
        "$sc.WorkingDirectory = $env:LA_WD; "
        "$sc.IconLocation = $env:LA_ICO; "
        "$sc.Description = $env:LA_DESC; "
        "$sc.WindowStyle = 7; "
        "$sc.Save()"
    )
    env = os.environ.copy()
    env.update(
        {
            "LA_LNK": str(lnk_path),
            "LA_TGT": str(target_exe),
            "LA_ARGS": arguments,
            "LA_WD": str(work_dir),
            "LA_ICO": str(icon_path),
            "LA_DESC": description,
        }
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
        check=True,
        capture_output=True,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )


def is_autostart_enabled() -> bool:
    return _startup_shortcut_path().exists()


def set_autostart(enabled: bool) -> bool:
    startup_lnk = _startup_shortcut_path()
    if enabled:
        icon = ensure_icon_file()
        target_exe, args, work_dir = _app_launch_spec(silent=True)
        _create_windows_shortcut(
            lnk_path=startup_lnk,
            target_exe=target_exe,
            arguments=args,
            work_dir=work_dir,
            icon_path=icon,
            description="Fawri always-on background assistant (Alt+Space)",
        )
        return True
    if startup_lnk.exists():
        startup_lnk.unlink()
    return False


def install_shortcuts(*, desktop: bool = True, autostart: bool = True) -> dict[str, str]:
    """Create Desktop & Windows Startup shortcuts pointing to the silent tray companion."""
    icon = ensure_icon_file()
    target_exe, args, work_dir = _app_launch_spec(silent=False)
    created: dict[str, str] = {"icon": str(icon)}
    if desktop:
        old_desk = Path.home() / "Desktop" / "LocalAgent.lnk"
        if old_desk.exists():
            old_desk.unlink(missing_ok=True)
        desk_lnk = _desktop_shortcut_path()
        _create_windows_shortcut(
            lnk_path=desk_lnk,
            target_exe=target_exe,
            arguments=args,
            work_dir=work_dir,
            icon_path=icon,
            description="Fawri — Instant Desktop AI & Alt+Space Quick Bar",
        )
        created["desktop_shortcut"] = str(desk_lnk)
    if autostart:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        old_startup = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "LocalAgent.lnk"
        if old_startup.exists():
            old_startup.unlink(missing_ok=True)
        set_autostart(True)
        created["startup_shortcut"] = str(_startup_shortcut_path())
    return created


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _is_local_agent(port: int) -> bool:
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/api/status", timeout=2.0)
        if r.status_code == 200:
            data = r.json()
            return "tools_count" in data and "undo_count" in data
    except Exception:
        pass
    return False


def _redirect_null_streams(log_path: Path) -> None:
    """Guard pythonw.exe where stdout/stderr are None so Uvicorn/Rich never crash."""
    if sys.stdout is None or sys.stderr is None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = log_path.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh


def _acquire_single_instance_mutex(name: str = "Local\\LocalAgent_Tray_Mutex") -> int | None:
    """Return a Win32 mutex handle if we are the sole instance, else None."""
    if os.name != "nt":
        return 1
    import ctypes

    kernel32 = ctypes.windll.kernel32
    ERROR_ALREADY_EXISTS = 183
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def run_tray_companion(*, port: int = 8765, silent: bool = False) -> None:
    """Run LocalAgent invisibly in the Windows system tray with always-on Alt+Space access."""
    import pystray
    import uvicorn

    from local_agent.server import create_app

    cfg = load_config()
    _redirect_null_streams(cfg.storage_dir() / "tray.log")

    url = f"http://127.0.0.1:{port}"
    overlay_url = f"{url}/overlay"

    # Ironclad single-instance lock: never spawn duplicate tray icons or fight over port 8765.
    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle is None:
        if not silent:
            open_bottom_bar(overlay_url)
        return

    if _port_in_use(port):
        if not silent:
            open_bottom_bar(overlay_url)
        return

    hk_listener = GlobalHotkeyListener(lambda: open_bottom_bar(overlay_url))
    active_hk = hk_listener.start()
    ensure_topmost_watchdog("Fawri Bar")

    fastapi_app = create_app(cfg, active_hotkey=active_hk)
    uv_config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(uv_config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    # Wait briefly for server socket before opening the slim bottom prompt bar.
    if not silent:
        def _open_when_ready() -> None:
            for _ in range(25):
                if _port_in_use(port):
                    break
                time.sleep(0.15)
            open_bottom_bar(overlay_url)

        threading.Thread(target=_open_when_ready, daemon=True).start()

    def _open_overlay(_icon: Any = None, _item: Any = None) -> None:
        open_bottom_bar(overlay_url)

    def _open_full(_icon: Any = None, _item: Any = None) -> None:
        open_app_window(url, width=1160, height=780, profile_name="desktop")

    def _undo_last(_icon: Any = None, _item: Any = None) -> None:
        try:
            httpx.post(f"{url}/api/undo", json={"count": 1}, timeout=5.0)
        except Exception:
            pass

    def _toggle_autostart(_icon: Any = None, _item: Any = None) -> None:
        set_autostart(not is_autostart_enabled())

    def _update_menu_text(_item: Any = None) -> str:
        st = get_cached_update_status(cfg.storage_dir())
        if st.get("should_notify") and st.get("latest_version"):
            return f"Update Available (v{st['latest_version']})"
        return "Check for Updates"

    def _check_updates(_icon: Any = None, _item: Any = None) -> None:
        def _worker() -> None:
            try:
                r = httpx.post(f"{url}/api/update/check", timeout=8.0)
                if r.status_code == 200 and r.json().get("update_available"):
                    open_app_window(f"{url}/?update=1", width=1160, height=780, profile_name="desktop")
                    return
            except Exception:
                pass
            open_app_window(f"{url}/?update=1", width=1160, height=780, profile_name="desktop")

        threading.Thread(target=_worker, daemon=True).start()

    def _quit(icon: Any, _item: Any = None) -> None:
        hk_listener.stop()
        server.should_exit = True
        icon.stop()

    hk_label = f"Quick Bar ({active_hk})" if active_hk not in {"inactive", "unavailable"} else "Quick Bar"
    menu = pystray.Menu(
        pystray.MenuItem(hk_label, _open_overlay, default=True),
        pystray.MenuItem("Open Full App", _open_full),
        pystray.MenuItem(_update_menu_text, _check_updates),
        pystray.MenuItem("Undo Last Change", _undo_last),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Auto-start with Windows",
            _toggle_autostart,
            checked=lambda _item: is_autostart_enabled(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit Fawri", _quit),
    )

    tooltip = f"Fawri — {active_hk}" if active_hk not in {"inactive", "unavailable"} else "Fawri"
    tray_icon = pystray.Icon("fawri", generate_icon_image(64), tooltip, menu)
    try:
        tray_icon.run()
    finally:
        hk_listener.stop()
        server.should_exit = True
        srv_thread.join(timeout=3.0)
