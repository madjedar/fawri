"""Bilingual (Arabic/English) Typer + Rich CLI for LocalAgent (Online Cloud API mode)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Literal, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from local_agent import __version__
from local_agent.agent import AgentEvent, LocalAgent
from local_agent.bidi import BidiMode, shape_line, shape_text
from local_agent.cloud_client import PROVIDER_PRESETS, configured_providers, project_env_path, reload_local_env
from local_agent.config import AppConfig, load_config, save_config, update_config_key
from local_agent.safety import UndoStore
from local_agent.tools.system import get_ram_info_gb


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_configure_utf8()
console = Console()
_ACTIVE_BIDI_MODE: BidiMode = "auto"

app = typer.Typer(
    name="local-agent",
    help="LocalAgent — وكيل ذكاء اصطناعي سحابي سريع ينفذ المهام محلياً على Windows (عربي / English).",
    no_args_is_help=False,
)


def _set_bidi_mode(mode: BidiMode) -> None:
    global _ACTIVE_BIDI_MODE
    _ACTIVE_BIDI_MODE = mode


def _ar(text: str, *, base_dir: Literal["L", "R"] | None = None, wrap_width: int | None = None) -> str:
    return shape_text(text, mode=_ACTIVE_BIDI_MODE, wrap_width=wrap_width, base_dir=base_dir)


def _ar_line(text: str, *, base_dir: Literal["L", "R"] | None = None) -> str:
    return shape_line(text, mode=_ACTIVE_BIDI_MODE, base_dir=base_dir)


def _panel_width() -> int:
    return max(28, (console.width or 80) - 6)


def _render_event(event: AgentEvent) -> None:
    t = event.type
    d = event.data
    if t == "thinking":
        label = _ar_line(f"خطوة {d.get('step')}", base_dir="R")
        routed = d.get("routed_tools")
        total = d.get("total_tools")
        route_note = f" [{routed}/{total}]" if routed and total else ""
        console.print(f"[dim]… {escape(label)} ({escape(str(d.get('model')))}{escape(route_note)})[/dim]")
    elif t == "tool_start":
        args_preview = json.dumps(d.get("args", {}), ensure_ascii=False)
        if len(args_preview) > 140:
            args_preview = args_preview[:137] + "..."
        lbl = _ar_line("تشغيل الأداة:", base_dir="R")
        fast_tag = " [yellow](fast)[/yellow]" if d.get("fast_path") else ""
        console.print(
            f"[cyan]  ▸ {escape(lbl)}[/cyan] [bold]{escape(str(d.get('tool')))}[/bold]{fast_tag} "
            f"[dim]{escape(_ar_line(args_preview))}[/dim]"
        )
    elif t == "tool_result":
        summary = _ar(str(d.get("summary", "")), wrap_width=_panel_width() - 4)
        if d.get("ok"):
            console.print(Text.assemble(("    ✓ ", "green"), (summary, "")))
        else:
            err = str(d.get("error") or "")
            err_suffix = f" — {_ar(err, wrap_width=_panel_width() - 4)}" if err else ""
            console.print(Text.assemble(("    ✗ ", "red"), (summary + err_suffix, "")))
    elif t == "stream_start":
        console.print(f"[bold green]── LocalAgent ({escape(str(d.get('model')))}) ──[/bold green]")
    elif t == "stream_line":
        line = _ar(str(d.get("text", "")), wrap_width=_panel_width())
        console.print(Text(line))
    elif t == "stream_end":
        console.print("[green]────────────────────────────────[/green]")
    elif t == "assistant_message":
        if d.get("streamed"):
            return
        body = _ar(str(d.get("text", "")), wrap_width=_panel_width())
        console.print(
            Panel(
                Text(body),
                title=f"[bold green]LocalAgent ({escape(str(d.get('model')))})[/bold green]",
                border_style="green",
            )
        )
    elif t == "error":
        body = _ar(str(d.get("message", "Unknown error")), wrap_width=_panel_width())
        console.print(
            Panel(
                Text(body),
                title=f"[bold red]{escape(_ar_line('خطأ', base_dir='R'))}[/bold red]",
                border_style="red",
            )
        )
    elif t == "done":
        engine = d.get("engine") or "cloud"
        done_line = _ar_line(
            f"اكتمل في {d.get('elapsed_sec')}s | خطوات: {d.get('steps')} | أدوات: {d.get('tool_calls')}",
            base_dir="R",
        )
        console.print(f"[dim]{escape(done_line)} | {escape(str(engine))}[/dim]")


def _print_status(cfg: AppConfig) -> None:
    _set_bidi_mode(cfg.arabic_bidi)
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    cloud_flags = configured_providers()
    ready = [k for k, v in cloud_flags.items() if v]
    active_ready = bool(cloud_flags.get(cfg.provider))
    ram = get_ram_info_gb()
    disk = shutil.disk_usage(Path.home().anchor or "C:\\")
    free_gb = round(disk.free / (1024**3), 1)

    title = _ar_line(f"LocalAgent v{__version__} — الحالة")
    table = Table(title=title, show_header=False, border_style="cyan")
    table.add_column("Item", style="bold")
    table.add_column("Value")
    table.add_row(_ar_line("المزوّد النشط", base_dir="R"), f"{cfg.provider} ({'ready' if active_ready else 'missing key'})")
    table.add_row(_ar_line("النموذج النشط", base_dir="R"), cfg.active_model())
    table.add_row(_ar_line("مفاتيح .env الجاهزة", base_dir="R"), ", ".join(ready) if ready else Text(_ar_line("لا يوجد", base_dir="R"), style="yellow"))
    table.add_row(_ar_line("ملف المفاتيح", base_dir="R"), str(project_env_path()))
    table.add_row(_ar_line("الرام", base_dir="R"), f"{ram.get('used_gb', '?')} / {ram.get('total_gb', '?')} GB ({ram.get('load_pct', '?')}%)")
    table.add_row(_ar_line("القرص المتاح", base_dir="R"), f"{free_gb} GB")
    table.add_row(_ar_line("عمليات قابلة للتراجع", base_dir="R"), str(store.undo_count()))
    table.add_row(_ar_line("مجلد البيانات", base_dir="R"), str(cfg.storage_dir()))
    console.print(table)


def _print_providers() -> None:
    flags = configured_providers()
    table = Table(title=_ar_line("المزوّدات السحابية المدعومة", base_dir="R"))
    table.add_column("Provider", style="bold green")
    table.add_column("Default Model")
    table.add_column("Env Key")
    table.add_column("Status")
    for name, info in PROVIDER_PRESETS.items():
        status_txt = "[green]ready[/green]" if flags.get(name) else "[dim]missing[/dim]"
        table.add_row(name, info["default_model"] or "(custom)", info["env_key"], status_txt)
    console.print(table)


def _print_history(store: UndoStore, limit: int = 20) -> None:
    items = store.read_history(limit=limit)
    if not items:
        console.print(Text(_ar_line("السجل فارغ حالياً.", base_dir="R"), style="dim"))
        return
    table = Table(title=_ar_line(f"آخر {len(items)} عملية نفذها الوكيل", base_dir="R"))
    table.add_column(_ar_line("الوقت", base_dir="R"), style="dim")
    table.add_column(_ar_line("الأداة", base_dir="R"), style="cyan")
    table.add_column(_ar_line("الحالة", base_dir="R"))
    table.add_column(_ar_line("الملخص", base_dir="R"))
    summary_width = max(24, min(50, _panel_width() - 36))
    for rec in items:
        status_txt = "[green]✓[/green]" if rec.get("ok") else "[red]✗[/red]"
        table.add_row(
            str(rec.get("ts", "")),
            str(rec.get("tool", "")),
            status_txt,
            _ar(str(rec.get("summary", "")), wrap_width=summary_width),
        )
    console.print(table)


def _run_undo(store: UndoStore, count: int) -> None:
    outcomes = store.undo_last(count)
    if not outcomes:
        console.print(Text(_ar_line("لا توجد عمليات قابلة للتراجع.", base_dir="R"), style="dim"))
        return
    for out in outcomes:
        style = "green" if out.ok else "yellow"
        icon = "✓" if out.ok else "!"
        console.print(Text.assemble((f"{icon} [{out.kind}] ", style), (_ar(out.message, wrap_width=_panel_width() - 10), "")))


def _print_help_commands() -> None:
    rows = [
        ("/status", "عرض الحالة والاتصال"),
        ("/providers", "عرض المزوّدات السحابية وحالة المفاتيح"),
        ("/provider <name>", "التبديل بين gemini / groq / openai / openrouter / custom"),
        ("/model <name>", "تحديد نموذج سحابي مخصص"),
        ("/bidi auto|on|off", "ضبط عرض العربية في الطرفية"),
        ("/fast on|off", "تفعيل/إيقاف المسار السريع الفوري"),
        ("/memory [clear]", "عرض أو مسح ذاكرة الأوامر المتعلَّمة"),
        ("/route on|off", "تفعيل/إيقاف التوجيه الذكي للأدوات"),
        ("/history [n]", "عرض سجل العمليات"),
        ("/undo [n]", "التراجع عن آخر عمليات تعديل ملفات"),
        ("/clear", "بدء محادثة جديدة"),
        ("/exit", "خروج"),
    ]
    for cmd, desc in rows:
        console.print(f"  [bold cyan]{escape(cmd):20s}[/bold cyan] — {escape(_ar_line(desc, base_dir='R'))}")


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is not None:
        return
    cfg = load_config()
    _print_status(cfg)
    console.print(f"\n[bold]{escape(_ar_line('الأوامر السريعة:', base_dir='R'))}[/bold]")
    rows = [
        ("local-agent tray", "تشغيل صامت في شريط المهام مع اختصار Alt+Space دائماً"),
        ("local-agent shortcuts", "إنشاء اختصار سطح المكتب + التشغيل التلقائي مع Windows"),
        ("local-agent ui", "تشغيل واجهة سطح المكتب + الاختصار العام Alt+Space"),
        ("local-agent serve", "تشغيل الخادم المحلي فقط (127.0.0.1:8765)"),
        ("local-agent chat", "بدء محادثة تفاعلية (عربي / English)"),
        ('local-agent run "<order>"', "تنفيذ مهمة واحدة مباشرة"),
        ("local-agent status", "فحص الحالة ومفاتيح .env"),
        ("local-agent providers", "عرض المزوّدات السحابية وحالة المفاتيح"),
        ("local-agent history", "عرض سجل العمليات المنفذة"),
        ("local-agent undo [n]", "التراجع عن آخر عمليات تعديل ملفات"),
        ("local-agent config", "عرض أو تعديل الإعدادات"),
    ]
    for cmd, desc in rows:
        console.print(f"  {escape(cmd):28s} — {escape(_ar_line(desc, base_dir='R'))}")


@app.command()
def tray(
    port: int = typer.Option(8765, "--port", "-p", help="المنفذ المحلي (127.0.0.1)."),
    silent: bool = typer.Option(False, "--silent", help="تشغيل بالخلفية بدون فتح النافذة عند البدء."),
) -> None:
    """تشغيل LocalAgent كمساعد دائم في شريط المهام بجانب الساعة (بدون طرفية)."""
    from local_agent.tray import run_tray_companion

    run_tray_companion(port=port, silent=silent)


@app.command()
def shortcuts(
    autostart: bool = typer.Option(True, "--autostart/--no-autostart", help="تفعيل التشغيل التلقائي مع Windows."),
    desktop: bool = typer.Option(True, "--desktop/--no-desktop", help="إنشاء اختصار على سطح المكتب."),
) -> None:
    """إنشاء أيقونة التطبيق واختصار سطح المكتب واختصار التشغيل التلقائي."""
    from local_agent.tray import install_shortcuts

    created = install_shortcuts(desktop=desktop, autostart=autostart)
    console.print(Panel(json.dumps(created, indent=2, ensure_ascii=False), title="[green]Shortcuts Ready[/green]"))


@app.command()
def serve(
    port: int = typer.Option(8765, "--port", "-p", help="المنفذ المحلي (127.0.0.1)."),
) -> None:
    """تشغيل خادم LocalAgent المحلي (FastAPI + WebSocket)."""
    import uvicorn

    from local_agent.server import create_app

    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    url = f"http://127.0.0.1:{port}"
    console.print(f"[bold green]LocalAgent Server:[/bold green] {url}")
    console.print(f"[dim]Overlay URL: {url}/overlay  (Ctrl+C to stop)[/dim]")
    fastapi_app = create_app(cfg, active_hotkey="inactive")
    uvicorn.run(fastapi_app, host="127.0.0.1", port=port, log_level="warning")


@app.command()
def ui(
    port: int = typer.Option(8765, "--port", "-p", help="المنفذ المحلي (127.0.0.1)."),
    hotkey: bool = typer.Option(True, "--hotkey/--no-hotkey", help="تفعيل اختصار Alt+Space العالمي."),
    open_window: bool = typer.Option(True, "--open/--no-open", help="فتح شريط الأوامر الصغير تلقائياً."),
    full: bool = typer.Option(False, "--full", help="فتح النافذة الكاملة بدل الشريط السفلي الصغير."),
) -> None:
    """تشغيل الخادم المحلي + شريط الأوامر الصغير أسفل الشاشة + اختصار Alt+Space."""
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    from local_agent.hotkey import GlobalHotkeyListener, open_app_window, open_bottom_bar
    from local_agent.server import create_app

    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)

    def _port_in_use(target_port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            return sock.connect_ex(("127.0.0.1", target_port)) == 0

    def _is_local_agent(target_port: int) -> dict | None:
        try:
            resp = httpx.get(f"http://127.0.0.1:{target_port}/api/status", timeout=2.5)
            if resp.status_code == 200:
                data = resp.json()
                if "tools_count" in data and "undo_count" in data:
                    return data
        except Exception:
            pass
        return None

    if _port_in_use(port):
        existing = _is_local_agent(port)
        url = f"http://127.0.0.1:{port}"
        if existing is not None:
            console.print(f"[green]LocalAgent is already running:[/green] {url} (hotkey: {existing.get('hotkey', '?')})")
            if open_window:
                if full:
                    open_app_window(url, width=1160, height=780, profile_name="desktop")
                else:
                    open_bottom_bar(f"{url}/overlay")
            return
        for candidate in range(port + 1, port + 20):
            if not _port_in_use(candidate):
                console.print(f"[yellow]Port {port} is busy; switching to {candidate}.[/yellow]")
                port = candidate
                break

    url = f"http://127.0.0.1:{port}"
    overlay_url = f"{url}/overlay"

    hk_listener: GlobalHotkeyListener | None = None
    active_hk = "inactive"
    if hotkey:
        hk_listener = GlobalHotkeyListener(lambda: open_bottom_bar(overlay_url))
        active_hk = hk_listener.start()

    fastapi_app = create_app(cfg, active_hotkey=active_hk)

    if open_window:
        def _launch_desktop() -> None:
            time.sleep(0.8)
            if full:
                open_app_window(url, width=1160, height=780, profile_name="desktop")
            else:
                open_bottom_bar(overlay_url)

        threading.Thread(target=_launch_desktop, daemon=True).start()

    console.print(f"[bold green]LocalAgent Desktop UI:[/bold green] {url}")
    console.print(f"[cyan]Quick Overlay Hotkey:[/cyan] {active_hk}  ({overlay_url})")
    console.print("[dim]Press Ctrl+C in this window to stop the local server.[/dim]")
    try:
        uvicorn.run(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        if hk_listener is not None:
            hk_listener.stop()


@app.command()
def status() -> None:
    _print_status(load_config())


@app.command()
def providers() -> None:
    _print_providers()


@app.command()
def memory(clear: bool = typer.Option(False, "--clear", help="مسح ذاكرة الأوامر المتعلَّمة.")) -> None:
    """عرض أو مسح ذاكرة الأوامر المتعلَّمة التي تُنفّذ فوراً."""
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    from local_agent.memory import LearnedMemoryStore

    mem = LearnedMemoryStore(cfg.storage_dir() / "learned_commands.json")
    if clear:
        mem.clear()
        console.print(Text(_ar_line("تم مسح ذاكرة الأوامر المتعلَّمة.", base_dir="R"), style="green"))
        return
    items = mem.load_all()
    if not items:
        console.print(Text(_ar_line("الذاكرة فارغة حالياً — ستتعلم تلقائياً مع الاستخدام.", base_dir="R"), style="dim"))
        return
    table = Table(title=_ar_line(f"الأوامر المتعلَّمة ({len(items)})", base_dir="R"))
    table.add_column("ID", style="dim")
    table.add_column("Pattern")
    table.add_column("Hits")
    for it in sorted(items, key=lambda x: x.hit_count, reverse=True):
        table.add_row(it.id, _ar_line(it.pattern), str(it.hit_count))
    console.print(table)


@app.command()
def history(limit: int = typer.Option(20, "--limit", "-n", help="عدد السجلات المراد عرضها.")) -> None:
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    _print_history(UndoStore(cfg.history_dir(), cfg.backups_dir()), limit=limit)


@app.command()
def undo(count: int = typer.Argument(1, help="عدد العمليات المراد التراجع عنها.")) -> None:
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    _run_undo(UndoStore(cfg.history_dir(), cfg.backups_dir()), count=count)


@app.command()
def config(
    set_value: Optional[str] = typer.Option(None, "--set", help="تحديث إعداد بصيغة KEY=VALUE."),
) -> None:
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    if set_value:
        if "=" not in set_value:
            console.print(Text(_ar_line("استخدم الصيغة: --set KEY=VALUE", base_dir="R"), style="red"))
            raise typer.Exit(code=1)
        key, val = set_value.split("=", 1)
        try:
            cfg = update_config_key(cfg, key.strip(), val.strip())
        except Exception as exc:
            console.print(Text(_ar(str(exc), wrap_width=_panel_width()), style="red"))
            raise typer.Exit(code=1)
        _set_bidi_mode(cfg.arabic_bidi)
        path = save_config(cfg)
        console.print(Text(f"✓ {_ar_line('تم حفظ الإعداد في', base_dir='R')} {path}", style="green"))

    console.print(
        Panel(
            Text(json.dumps(cfg.model_dump(mode="json"), indent=2, ensure_ascii=False)),
            title=escape(_ar_line("الإعدادات", base_dir="R")),
        )
    )


@app.command()
def run(
    prompt: str = typer.Argument(..., help="الأمر باللغة العربية أو الإنجليزية."),
    provider: Optional[str] = typer.Option(None, "--provider", "-p", help="gemini / groq / openai / openrouter / custom"),
    model: Optional[str] = typer.Option(None, "--model", help="تحديد اسم نموذج سحابي معين."),
    max_steps: Optional[int] = typer.Option(None, "--max-steps", help="الحد الأقصى للخطوات."),
) -> None:
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    if provider:
        if provider not in PROVIDER_PRESETS:
            console.print(Text(f"Unknown provider: {provider}", style="red"))
            raise typer.Exit(code=1)
        cfg.provider = provider  # type: ignore[assignment]

    agent = LocalAgent(cfg)
    result = agent.run_prompt(
        prompt,
        model_override=model,
        max_steps_override=max_steps,
        on_event=_render_event,
    )
    if result.error:
        raise typer.Exit(code=1)


@app.command()
def chat() -> None:
    cfg = load_config()
    _set_bidi_mode(cfg.arabic_bidi)
    agent = LocalAgent(cfg)

    welcome = Text()
    welcome.append(_ar_line("مرحباً! LocalAgent جاهز (الوضع السحابي السريع).", base_dir="R") + "\n")
    welcome.append(_ar_line(f"المزوّد: {cfg.provider} | النموذج: {cfg.active_model()}", base_dir="R") + "\n")
    welcome.append(_ar("اكتب أمرك بالعربية أو الإنجليزية. اكتب /help للأوامر السريعة أو /exit للخروج.", wrap_width=_panel_width(), base_dir="R"))

    console.print(Panel(welcome, title=f"[bold green]LocalAgent v{__version__}[/bold green]", border_style="cyan"))

    prompt_label = f"\n[bold yellow]{escape(_ar_line('أنت', base_dir='R'))} > [/bold yellow]"

    while True:
        try:
            user_input = console.input(prompt_label).strip()
        except (EOFError, KeyboardInterrupt):
            console.print(f"\n[dim]{escape(_ar_line('إلى اللقاء!', base_dir='R'))}[/dim]")
            break

        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in {"/exit", "/quit", "/q"}:
                console.print(f"[dim]{escape(_ar_line('إلى اللقاء!', base_dir='R'))}[/dim]")
                break
            if cmd == "/help":
                _print_help_commands()
            elif cmd == "/status":
                _print_status(cfg)
            elif cmd == "/providers":
                _print_providers()
            elif cmd == "/provider":
                if arg in PROVIDER_PRESETS:
                    reload_local_env()
                    cfg.provider = arg  # type: ignore[assignment]
                    cfg.cloud_model = None
                    save_config(cfg)
                    agent.config = cfg
                    console.print(Text(f"✓ provider = {arg} | model = {cfg.active_model()}", style="green"))
                    if not configured_providers().get(arg):
                        env_key = PROVIDER_PRESETS[arg]["env_key"]
                        console.print(Text(f"! Add {env_key}=... in {project_env_path()}", style="yellow"))
                else:
                    console.print(Text(f"Valid providers: {', '.join(PROVIDER_PRESETS.keys())}", style="yellow"))
            elif cmd == "/model":
                if arg:
                    cfg.cloud_model = arg
                    save_config(cfg)
                    agent.config = cfg
                    console.print(Text(f"✓ النموذج النشط الآن: {arg}", style="green"))
                else:
                    console.print(Text(f"{_ar_line('النموذج الحالي:', base_dir='R')} {cfg.active_model()}", style="cyan"))
            elif cmd == "/bidi":
                if arg in {"auto", "on", "off"}:
                    cfg.arabic_bidi = arg  # type: ignore[assignment]
                    save_config(cfg)
                    agent.config = cfg
                    _set_bidi_mode(cfg.arabic_bidi)
                    prompt_label = f"\n[bold yellow]{escape(_ar_line('أنت', base_dir='R'))} > [/bold yellow]"
                    console.print(Text(f"✓ {_ar_line('تم ضبط عرض العربية على:', base_dir='R')} {arg}", style="green"))
                else:
                    console.print(Text(_ar_line("الاستخدام: /bidi auto أو on أو off", base_dir="R"), style="yellow"))
            elif cmd == "/fast":
                if arg in {"on", "off"}:
                    cfg.fast_path_enabled = arg == "on"
                    save_config(cfg)
                    agent.config = cfg
                    console.print(Text(f"✓ fast_path = {cfg.fast_path_enabled}", style="green"))
                else:
                    console.print(Text(f"fast_path = {cfg.fast_path_enabled} (use /fast on|off)", style="yellow"))
            elif cmd == "/memory":
                if arg == "clear":
                    agent.memory.clear()
                    console.print(Text(f"✓ {_ar_line('تم مسح ذاكرة الأوامر المتعلَّمة.', base_dir='R')}", style="green"))
                else:
                    items = agent.memory.load_all()
                    if not items:
                        console.print(Text(_ar_line("الذاكرة فارغة حالياً.", base_dir="R"), style="dim"))
                    else:
                        for it in sorted(items, key=lambda x: x.hit_count, reverse=True)[:20]:
                            console.print(f"  [cyan]{it.id}[/cyan] ({it.hit_count}x) — {escape(_ar_line(it.pattern))}")
            elif cmd == "/route":
                if arg in {"on", "off"}:
                    cfg.tool_routing_enabled = arg == "on"
                    save_config(cfg)
                    agent.config = cfg
                    console.print(Text(f"✓ tool_routing = {cfg.tool_routing_enabled}", style="green"))
                else:
                    console.print(Text(f"tool_routing = {cfg.tool_routing_enabled} (use /route on|off)", style="yellow"))
            elif cmd == "/history":
                lim = int(arg) if arg.isdigit() else 15
                _print_history(agent.store, limit=lim)
            elif cmd == "/undo":
                cnt = int(arg) if arg.isdigit() else 1
                _run_undo(agent.store, count=cnt)
            elif cmd == "/clear":
                agent.reset()
                console.print(Text(f"✓ {_ar_line('تم مسح سياق المحادثة.', base_dir='R')}", style="green"))
            else:
                console.print(Text(f"{_ar_line('أمر غير معروف:', base_dir='R')} {cmd} ({_ar_line('اكتب /help', base_dir='R')})", style="yellow"))
            continue

        agent.run_prompt(user_input, on_event=_render_event)


if __name__ == "__main__":
    app()
