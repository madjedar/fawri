"""Instant (<0.5s) deterministic fast-path dispatcher for unambiguous AR/EN orders."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from local_agent.bidi import has_arabic

_MULTI_STEP_RE = re.compile(
    r"(\b(and|then|after\s+that|next|also|summarize|explain|read|write|type|ask|send|click|press|play|create|make|search|find|edit|cut|split|pdf|word|docx|excel|xlsx|csv|report|confirm|check\s+if|inside)\b"
    r"|(?:\s|^)(و|ثم|وبعدها|وبعدين|وكذلك|لخص|لخّص|اشرح|اقرأ|اكتب|اسأل|اسال|أنشئ|انشئ|ابحث|أرسل|ارسل|اضغط|انقر|تقرير|تأكد|واكتب|واسأل|واسال|وابحث|وأرسل|وارسل|واضغط|وانقر|وقص|وشغل|وشغّل|وأنشئ|وانشئ|وأضف|واضف|وعدّل|وعدل|واقرأ|وافتح)(?:\s|$)"
    r"|,|;)",
    re.IGNORECASE,
)

_UNINSTALL_VERB_RE = re.compile(
    r"^(?:please\s+|no\s+i\s+mean\s+)?(?:un[- ]?inst+a+l+|unistal+l?|uninstal+l?|إلغاء\s+تثبيت|الغاء\s+تثبيت)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_DELETE_KNOWN_APP_RE = re.compile(
    r"^(?:please\s+)?(?:delet?e?|dlete|rem(?:o|ov)e?|erase|احذف|امسح|أزل|ازل)\s+"
    r"(?:(?:the|my)\s+)?(?:(?:app|program|application|software|تطبيق|برنامج)\s+)?(.+?)\s*$",
    re.IGNORECASE,
)
_UNINSTALLABLE_APP_ALIASES: dict[str, str] = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "كروم": "Google Chrome",
    "جوجل كروم": "Google Chrome",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "ايدج": "Microsoft Edge",
    "brave": "Brave",
    "بريف": "Brave",
    "firefox": "Firefox",
    "فايرفوكس": "Firefox",
    "capcut": "CapCut",
    "كاب كات": "CapCut",
    "كابكات": "CapCut",
    "spotify": "Spotify",
    "سبوتيفاي": "Spotify",
    "discord": "Discord",
    "ديسكورد": "Discord",
    "telegram": "Telegram",
    "تليجرام": "Telegram",
    "تيليجرام": "Telegram",
    "whatsapp": "WhatsApp",
    "واتساب": "WhatsApp",
    "notion": "Notion",
    "نوشن": "Notion",
    "slack": "Slack",
    "zoom": "Zoom",
    "vlc": "VLC",
    "steam": "Steam",
    "obs": "OBS",
    "canva": "Canva",
    "كانفا": "Canva",
    "chatgpt": "ChatGPT",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
}
_UNINSTALL_FILLER_RE = re.compile(
    r"\b(?:definit(?:e|ely)|difinetly|completely|permanently|forever|main|the|my|app|application|program|software|and|of|from|pc|computer|desktop|please)\b"
    r"|(?:نهائياً|نهائيا|تماماً|تماما|التطبيق|البرنامج|تطبيق|برنامج|الرئيسي|(?:\s|^)(?:من|الجهاز|الكمبيوتر|و)(?=\s|$))",
    re.IGNORECASE,
)
_OPEN_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start|افتح|شغل|شغّل)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_CLOSE_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?:close|quit|stop|kill|أغلق|اغلق|أقفل|اقفل|أوقف|اوقف)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_SYSINFO_RE = re.compile(
    r"^(?:please\s+)?(?:(?:show|get|check|what(?:'s| is)|how\s+much(?:\s+is)?|is)\s+)?(?:my\s+|the\s+|laptop\s+|pc\s+)*"
    r"(?:system\s*info|pc\s*info|pc\s*status|status|ram|memory|disk\s*space|free\s*space|storage|cpu|drives?|"
    r"battery(?:\s+(?:level|percent(?:age)?|status|charge|life))?|charging|charge\s+level|plugged\s+in|"
    r"wi[- ]?fi(?:\s+name|\s+signal|\s+status)?|ip(?:\s+address)?|network(?:\s+status)?|"
    r"(?:screen\s+)?brightness|uptime)"
    r"(?:\s+(?:level|status|now|please|left|remaining))?[\s?!.؟]*$|"
    r"^(?:اعرض|اعطني|أعطني|ما\s+هي|ما\s+هو|كم|فحص|حالة|نسبة|هل\s+الجهاز)?\s*"
    r"(?:حالة\s*|نسبة\s*|شحن\s*|مدة\s*|مستوى\s*)?"
    r"(?:الجهاز|النظام|الكمبيوتر|الرام|الذاكرة|المساحة(?:\s+المتاحة)?|القرص|الأقراص|"
    r"البطارية|بطارية|الشحن|يشحن|الشاحن|الواي\s*فاي|واي\s*فاي|شبكة\s+الواي\s*فاي|عنوان\s+الاي\s*بي|"
    r"سطوع(?:\s+الشاشة)?|السطوع|تشغيل\s+الجهاز)(?:\s+[cC]:?|\s+الآن|\s+حالياً|\s+المتبقي)?[\s?!.؟]*$",
    re.IGNORECASE,
)
_LIST_DIR_RE = re.compile(
    r"^(?:please\s+)?(?:list|show|ls|dir|اعرض|أعرض|عرض|شوف)\s+"
    r"(?:the\s+)?(?:files|items|folders|contents|الملفات|المحتويات)?\s*"
    r"(?:in|on|inside|of|في|على|داخل)?\s*(?:my\s+|مجلد\s+)?(.+?)\s*$",
    re.IGNORECASE,
)
_ORGANIZE_RE = re.compile(
    r"^(?:please\s+)?(?:organize|sort|tidy|clean\s+up|نظم|نظّم|رتب|رتّب)\s+"
    r"(?:my\s+|مجلد\s+)?(.+?)\s*$",
    re.IGNORECASE,
)

KNOWN_OPEN_TARGETS: dict[str, str] = {
    "calc": "calc",
    "calculator": "calc",
    "the calculator": "calc",
    "الحاسبة": "calc",
    "حاسبة": "calc",
    "آلة حاسبة": "calc",
    "الالة الحاسبة": "calc",
    "notepad": "notepad",
    "the notepad": "notepad",
    "المفكرة": "notepad",
    "مفكرة": "notepad",
    "chrome": "chrome",
    "google chrome": "chrome",
    "كروم": "chrome",
    "جوجل كروم": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "ايدج": "edge",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "الملفات": "explorer",
    "مستكشف الملفات": "explorer",
    "paint": "paint",
    "الرسام": "paint",
    "cmd": "cmd",
    "powershell": "powershell",
    "taskmgr": "taskmgr",
    "task manager": "taskmgr",
    "مدير المهام": "taskmgr",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "settings": "settings",
    "الاعدادات": "settings",
    "الإعدادات": "settings",
    "word": "word",
    "excel": "excel",
    "powerpoint": "powerpoint",
}


def _known_folder(raw: str) -> str | None:
    cleaned = raw.strip().strip("\"'`").rstrip(".!?؟")
    low = cleaned.lower()
    home = Path.home()
    folder_map = {
        "desktop": home / "Desktop",
        "my desktop": home / "Desktop",
        "سطح المكتب": home / "Desktop",
        "downloads": home / "Downloads",
        "my downloads": home / "Downloads",
        "التنزيلات": home / "Downloads",
        "التحميلات": home / "Downloads",
        "documents": home / "Documents",
        "my documents": home / "Documents",
        "المستندات": home / "Documents",
        "pictures": home / "Pictures",
        "الصور": home / "Pictures",
        "home": home,
        "current": Path.cwd(),
        "here": Path.cwd(),
        "هذا المجلد": Path.cwd(),
        "هنا": Path.cwd(),
    }
    if low in folder_map:
        return str(folder_map[low])
    candidate = Path(cleaned).expanduser()
    if (":" in cleaned or cleaned.startswith(("/", "\\", "~", "."))) and candidate.exists():
        return str(candidate.resolve())
    return None


@dataclass
class FastPathMatch:
    """Direct single-tool match bypassing LLM inference for near-instant response."""

    tool: str
    args: dict[str, Any]
    arabic: bool


def match_fast_path(prompt: str) -> FastPathMatch | None:
    """Return a deterministic tool match if the order is simple & unambiguous."""
    text = prompt.strip()
    if not text or len(text) > 120 or "\n" in text:
        return None
    arabic = has_arabic(text)

    # Check system info FIRST (allows ? / ؟ for battery, Wi-Fi, IP, brightness, uptime questions).
    if _SYSINFO_RE.match(text):
        return FastPathMatch(tool="system_info", args={}, arabic=arabic)

    if "?" in text or "؟" in text:
        return None

    # Check explicit uninstall / delete-app BEFORE multi-step regex (handles typos like "unistal google chrome").
    m_uninst = _UNINSTALL_VERB_RE.match(text)
    if m_uninst:
        cleaned = _UNINSTALL_FILLER_RE.sub(" ", m_uninst.group(1))
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,!?؟\"'`")
        if cleaned:
            target_name = _UNINSTALLABLE_APP_ALIASES.get(cleaned.lower(), cleaned)
            return FastPathMatch(tool="uninstall_app", args={"app_name": target_name}, arabic=arabic)

    m_del_app = _DELETE_KNOWN_APP_RE.match(text)
    if m_del_app and not re.search(r"[\\/:]|\.\w{1,5}$", text):
        cleaned = _UNINSTALL_FILLER_RE.sub(" ", m_del_app.group(1))
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,!?؟\"'`")
        if cleaned.lower() in _UNINSTALLABLE_APP_ALIASES:
            return FastPathMatch(
                tool="uninstall_app",
                args={"app_name": _UNINSTALLABLE_APP_ALIASES[cleaned.lower()]},
                arabic=arabic,
            )

    # Check system info BEFORE multi-step regex (single status phrases may use Arabic connectors).
    if _SYSINFO_RE.match(text):
        return FastPathMatch(tool="system_info", args={}, arabic=arabic)

    # Check dry-run / organize single-intent order.
    m_org = _ORGANIZE_RE.match(text)
    if m_org and not re.search(r"\b(and|then|summarize|report)\b|(?:\s|^)(ثم|لخص|تقرير)(?:\s|$)", text, re.IGNORECASE):
        raw_rest = m_org.group(1)
        dry_run = bool(re.search(r"dry[_\s-]?run|preview|معاينة|تجربة|فقط", raw_rest, re.IGNORECASE))
        cleaned_target = re.sub(
            r"\s*(?:in|with|using|as|بوضع|مع)?\s*(?:dry[_\s-]?run|preview|only|معاينة|تجربة|فقط)\s*",
            " ",
            raw_rest,
            flags=re.IGNORECASE,
        ).strip()
        folder = _known_folder(cleaned_target)
        if folder:
            return FastPathMatch(
                tool="organize_folder",
                args={"directory": folder, "dry_run": dry_run},
                arabic=arabic,
            )

    # Reject anything that looks multi-step or analytical for open/close/list.
    if _MULTI_STEP_RE.search(text):
        return None

    m_open = _OPEN_PREFIX_RE.match(text)
    if m_open:
        raw_target = m_open.group(1).strip().strip("\"'`").rstrip(".!")
        # Strip natural location filler phrases (both English & Arabic, including "in/on my desktop").
        cleaned_app = re.sub(
            r"\s+(?:(?:in|on|from|at)\s+(?:my\s+|the\s+)?(?:desktop|pc|computer|app)|app|program"
            r"|(?:في|على|من)\s+(?:سطح\s+المكتب|جهازي|الكمبيوتر|التطبيقات)|برنامج|تطبيق)$",
            "",
            raw_target,
            flags=re.IGNORECASE,
        ).strip()
        cleaned_app = re.sub(r"^(?:the\s+)?(?:app|application|program|تطبيق|برنامج)\s+", "", cleaned_app, flags=re.IGNORECASE).strip()
        if not cleaned_app:
            cleaned_app = raw_target
        low = cleaned_app.lower()
        if low in KNOWN_OPEN_TARGETS:
            return FastPathMatch(tool="open_app_or_path", args={"target": KNOWN_OPEN_TARGETS[low]}, arabic=arabic)
        if low.startswith(("http://", "https://")):
            return FastPathMatch(tool="open_app_or_path", args={"target": cleaned_app}, arabic=arabic)
        folder = _known_folder(cleaned_app)
        if folder:
            return FastPathMatch(tool="open_app_or_path", args={"target": folder}, arabic=arabic)
        # Instant fuzzy lookup of any Desktop or Start Menu shortcut (e.g. "notboklm" -> NotebookLM.lnk)!
        from local_agent.tools.system import find_desktop_or_startmenu_shortcut

        shortcut = find_desktop_or_startmenu_shortcut(cleaned_app)
        if shortcut is not None:
            return FastPathMatch(tool="open_app_or_path", args={"target": str(shortcut)}, arabic=arabic)

    m_close = _CLOSE_PREFIX_RE.match(text)
    if m_close:
        raw_target = m_close.group(1).strip().strip("\"'`").rstrip(".!")
        low = raw_target.lower()
        mapped = KNOWN_OPEN_TARGETS.get(low)
        if mapped:
            return FastPathMatch(tool="close_app", args={"process_name": mapped}, arabic=arabic)

    m_list = _LIST_DIR_RE.match(text)
    if m_list:
        folder = _known_folder(m_list.group(1))
        if folder:
            return FastPathMatch(tool="list_directory", args={"path": folder}, arabic=arabic)

    return None


def format_fast_result(tool: str, ok: bool, summary: str, data: Any, *, arabic: bool) -> str:
    """Format a crisp human-readable reply for fast-path executions."""
    if not ok:
        return summary if arabic else f"Failed: {summary}"

    if tool == "system_info" and isinstance(data, dict):
        ram = data.get("ram") or {}
        disk = data.get("disk_c") or {}
        bat = data.get("battery") or {}
        net = data.get("network") or {}
        uptime = data.get("uptime") or {}
        bright = data.get("brightness_pct")
        top = data.get("top_processes") or []
        top_lines = [f"- {p.get('Name')}: {p.get('MemMB')} MB" for p in top[:5]]
        if arabic:
            lines = ["حالة الجهاز الحالية:"]
            if bat.get("present"):
                state = "يشحن (موصول بالشاحن)" if bat.get("charging") else ("موصول بالشاحن" if bat.get("plugged_in") else "على البطارية")
                extra_rem = f" · المتبقي ~{bat['remaining_minutes']} د" if bat.get("remaining_minutes") is not None else ""
                lines.append(f"- البطارية: {bat.get('percent')}% ({state}){extra_rem}")
            lines.append(f"- الرام: {ram.get('used_gb', '?')} / {ram.get('total_gb', '?')} GB ({ram.get('load_pct', '?')}%)")
            lines.append(f"- المساحة المتاحة على القرص C: {disk.get('free_gb', '?')} / {disk.get('total_gb', '?')} GB")
            if bright is not None:
                lines.append(f"- سطوع الشاشة: {bright}%")
            if net.get("wifi_ssid") or net.get("local_ip"):
                wifi_txt = f"{net.get('wifi_ssid')} ({net.get('wifi_signal')})" if net.get("wifi_ssid") else "—"
                lines.append(f"- الشبكة: Wi-Fi {wifi_txt} | IP: {net.get('local_ip', '—')}")
            if uptime.get("human"):
                lines.append(f"- مدة تشغيل الجهاز: {uptime['human']}")
            lines.append(f"- النظام: {data.get('os', '?')}")
            if top_lines:
                lines.append("- أكثر البرامج استهلاكاً للذاكرة:")
                lines.extend(top_lines)
            return "\n".join(lines)
        lines = ["Current PC Status:"]
        if bat.get("present"):
            state = "charging" if bat.get("charging") else ("plugged in" if bat.get("plugged_in") else "on battery")
            extra_rem = f" · ~{bat['remaining_minutes']} min left" if bat.get("remaining_minutes") is not None else ""
            lines.append(f"- Battery: {bat.get('percent')}% ({state}){extra_rem}")
        lines.append(f"- RAM: {ram.get('used_gb', '?')} / {ram.get('total_gb', '?')} GB ({ram.get('load_pct', '?')}%)")
        lines.append(f"- Disk C Free: {disk.get('free_gb', '?')} / {disk.get('total_gb', '?')} GB")
        if bright is not None:
            lines.append(f"- Brightness: {bright}%")
        if net.get("wifi_ssid") or net.get("local_ip"):
            wifi_txt = f"{net.get('wifi_ssid')} ({net.get('wifi_signal')})" if net.get("wifi_ssid") else "—"
            lines.append(f"- Network: Wi-Fi {wifi_txt} | IP: {net.get('local_ip', '—')}")
        if uptime.get("human"):
            lines.append(f"- Uptime: {uptime['human']}")
        lines.append(f"- OS: {data.get('os', '?')}")
        if top_lines:
            lines.append("- Top Memory Processes:")
            lines.extend(top_lines)
        return "\n".join(lines)

    if tool == "list_directory" and isinstance(data, dict):
        entries = data.get("entries") or []
        path = data.get("path", "")
        shown = entries[:25]
        if arabic:
            lines = [f"محتويات {path} ({len(entries)} عنصر):"]
        else:
            lines = [f"Contents of {path} ({len(entries)} items):"]
        for item in shown:
            icon = "[DIR]" if item.get("type") == "dir" else f"({item.get('size', '')})"
            lines.append(f"- {item.get('name')} {icon}")
        if len(entries) > 25:
            more = len(entries) - 25
            lines.append(f"... +{more} عناصر أخرى" if arabic else f"... +{more} more items")
        return "\n".join(lines)

    if tool == "organize_folder" and isinstance(data, dict):
        counts = data.get("counts") or {}
        if counts:
            parts = ", ".join(f"{k}: {v}" for k, v in counts.items())
            return f"{summary}\n{parts}"

    if not arabic and isinstance(data, dict):
        path = data.get("path") or data.get("destination") or data.get("target")
        if tool == "create_pdf" and path:
            return f"PDF created: {path}"
        if tool == "create_docx" and path:
            return f"Word document created: {path}"
        if tool == "create_spreadsheet" and path:
            rows_n = data.get("rows", 0)
            return f"Spreadsheet created: {path} ({rows_n} rows)"
        if tool == "move_or_rename" and path:
            return f"Moved/renamed to: {path}"
        if tool == "copy_path" and path:
            return f"Copied to: {path}"
        if tool == "make_directory" and path:
            return f"Folder created: {path}"
        if tool == "open_app_or_path" and path:
            return f"Opened: {path}"
        if tool == "close_app":
            return "Application closed."
        if tool == "delete_to_trash" and path:
            return f"Moved to Recycle Bin: {path}"
        if tool == "append_file" and path:
            return f"Appended text to: {path}"

    return summary
