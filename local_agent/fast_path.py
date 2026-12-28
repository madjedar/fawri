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


def match_win_control_fast_path(text: str, arabic: bool) -> FastPathMatch | None:
    """Zero-cost (<0.1s) deterministic matcher for native Windows volume, media, brightness, clipboard, screenshot & quick actions."""
    low = text.strip().rstrip(".!?؟").lower()
    if not low or len(low) > 80:
        return None

    # 1) Volume controls
    m_vol_set = re.match(
        r"^(?:(?:set\s+)?volume(?:\s+to)?\s+(\d{1,3})\s*%?|(?:خلي\s+|اضبط\s+|حط\s+)?(?:ال)?صوت(?:\s+على|\s+عند)?\s+(\d{1,3})\s*%?)$",
        low,
    )
    if m_vol_set:
        lvl = max(0, min(100, int(m_vol_set.group(1) or m_vol_set.group(2))))
        return FastPathMatch(tool="control_volume", args={"action": "set", "level": lvl}, arabic=arabic)
    if re.match(r"^(?:un)?mute(?:\s+(?:the\s+)?(?:volume|sound|audio))?$|^(?:اكتم|إكتم|كتم|فك\s+كتم|الغاء\s+كتم|إلغاء\s+كتم)\s*(?:ال)?صوت?$", low):
        return FastPathMatch(tool="control_volume", args={"action": "mute"}, arabic=arabic)
    if re.match(r"^(?:(?:turn\s+up|increase|raise)\s+(?:the\s+)?volume|volume\s+up|louder)$|^(?:ارفع|علي|علّي|زود|زيد)\s+(?:ال)?صوت$", low):
        return FastPathMatch(tool="control_volume", args={"action": "up", "steps": 5}, arabic=arabic)
    if re.match(r"^(?:(?:turn\s+down|decrease|lower)\s+(?:the\s+)?volume|volume\s+down|quieter|softer)$|^(?:خفض|اخفض|نقص|وطي|وطّي|قلل)\s+(?:ال)?صوت$", low):
        return FastPathMatch(tool="control_volume", args={"action": "down", "steps": 5}, arabic=arabic)

    # 2) Media controls
    if re.match(r"^(?:play\s*/?\s*pause|pause(?:\s+(?:music|video|media))?|resume(?:\s+(?:music|video|media))?|play\s+music)$|^(?:اوقف|أوقف|وقف|إيقاف\s+مؤقت|ايقاف\s+مؤقت|كمل|كمّل)\s+(?:ال)?(?:موسيقى|اغنية|أغنية|فيديو|صوت)$|^(?:إيقاف|ايقاف)\s+مؤقت$", low):
        return FastPathMatch(tool="control_media", args={"action": "play_pause"}, arabic=arabic)
    if re.match(r"^(?:next\s+(?:song|track|video)|skip(?:\s+(?:song|track))?)$|^(?:ال)?(?:اغنية|أغنية|مقطع)\s+(?:ال)?تالي(?:ة)?$|^التالي$", low):
        return FastPathMatch(tool="control_media", args={"action": "next"}, arabic=arabic)
    if re.match(r"^(?:prev(?:ious)?\s+(?:song|track|video))$|^(?:ال)?(?:اغنية|أغنية|مقطع)\s+(?:ال)?سابق(?:ة)?$|^السابق$", low):
        return FastPathMatch(tool="control_media", args={"action": "prev"}, arabic=arabic)

    # 3) Screen brightness
    m_br_set = re.match(
        r"^(?:(?:set\s+)?(?:screen\s+)?brightness(?:\s+to)?\s+(\d{1,3})\s*%?|(?:خلي\s+|اضبط\s+|حط\s+)?(?:ال)?سطوع(?:\s+الشاشة)?(?:\s+على|\s+عند)?\s+(\d{1,3})\s*%?)$",
        low,
    )
    if m_br_set:
        lvl = max(0, min(100, int(m_br_set.group(1) or m_br_set.group(2))))
        return FastPathMatch(tool="set_brightness", args={"level": lvl}, arabic=arabic)
    if re.match(r"^(?:brightness\s+up|increase\s+brightness|raise\s+brightness|brighter)$|^(?:ارفع|علي|علّي|زيد|زود)\s+(?:ال)?(?:سطوع|اضاءة|إضاءة)(?:\s+الشاشة)?$", low):
        return FastPathMatch(tool="set_brightness", args={"delta": 15}, arabic=arabic)
    if re.match(r"^(?:brightness\s+down|decrease\s+brightness|lower\s+brightness|dim(?:\s+screen)?)$|^(?:خفض|اخفض|نقص|قلل|خفف)\s+(?:ال)?(?:سطوع|اضاءة|إضاءة)(?:\s+الشاشة)?$", low):
        return FastPathMatch(tool="set_brightness", args={"delta": -15}, arabic=arabic)

    # 4) Clipboard read/clear (never collides with file copy)
    if re.match(r"^(?:read|show|check|get|what'?s\s+in)\s+(?:my\s+)?clipboard$|^(?:اقرأ|اعرض|شوف|وش\s+في)\s+(?:ال)?حافظة$", low):
        return FastPathMatch(tool="clipboard_tool", args={"action": "read"}, arabic=arabic)
    if re.match(r"^(?:clear|empty|wipe)\s+(?:my\s+)?clipboard$|^(?:امسح|فرغ|فرّغ|نظف)\s+(?:ال)?حافظة$", low):
        return FastPathMatch(tool="clipboard_tool", args={"action": "clear"}, arabic=arabic)

    # 5) Local PNG screenshot (zero Vision LLM cost!)
    if re.match(r"^(?:take\s+(?:a\s+)?screenshot|screenshot|capture\s+(?:the\s+)?screen|print\s*screen)$|^(?:خذ\s+)?لقطة\s+شاشة$|^(?:صور|صوّر|التقط)\s+(?:ال)?شاشة$", low):
        return FastPathMatch(tool="take_screenshot", args={}, arabic=arabic)

    # 6) Safe Windows quick actions
    if re.match(r"^(?:lock(?:\s+(?:the\s+)?(?:screen|pc|computer|laptop))?)$|^(?:اقفل|أقفل|قفل)\s+(?:ال)?(?:شاشة|جهاز|كمبيوتر)$", low):
        return FastPathMatch(tool="system_quick_action", args={"action": "lock"}, arabic=arabic)
    if re.match(r"^(?:sleep(?:\s+(?:pc|computer|laptop))?|go\s+to\s+sleep)$|^(?:وضع\s+السكون|سكون|نوم\s+الجهاز)$", low):
        return FastPathMatch(tool="system_quick_action", args={"action": "sleep"}, arabic=arabic)
    if re.match(r"^(?:empty|clear)\s+(?:the\s+)?(?:recycle\s*bin|trash)$|^(?:فرغ|فرّغ|افرغ|أفرغ|امسح|نظف)\s+(?:ال)?(?:سلة|سلة\s+المحذوفات)$", low):
        return FastPathMatch(tool="system_quick_action", args={"action": "empty_recycle_bin"}, arabic=arabic)
    if re.match(r"^(?:toggle\s+dark\s+mode|dark\s+mode|light\s+mode|switch\s+theme)$|^(?:الوضع\s+(?:الليلي|الداكن|الفاتح)|غير\s+(?:ال)?ثيم|غيّر\s+(?:ال)?ثيم)$", low):
        return FastPathMatch(tool="system_quick_action", args={"action": "toggle_dark_mode"}, arabic=arabic)
    if re.match(r"^(?:show\s+desktop|minimize\s+all(?:\s+windows)?|hide\s+all\s+windows)$|^(?:اظهر|أظهر)\s+سطح\s+المكتب$|^(?:صغر|صغّر)\s+(?:كل\s+)?(?:ال)?نوافذ$", low):
        return FastPathMatch(tool="system_quick_action", args={"action": "show_desktop"}, arabic=arabic)

    # 7) Window management (active window)
    if re.match(r"^(?:maximize(?:\s+(?:window|this))?)$|^(?:كبر|كبّر)\s+(?:ال)?نافذة$", low):
        return FastPathMatch(tool="manage_window", args={"action": "maximize"}, arabic=arabic)
    if re.match(r"^(?:minimize(?:\s+(?:window|this))?)$|^(?:صغر|صغّر)\s+(?:ال)?نافذة$", low):
        return FastPathMatch(tool="manage_window", args={"action": "minimize"}, arabic=arabic)
    if re.match(r"^(?:snap\s+(?:window\s+)?left|move\s+window\s+left)$|^(?:حط|ثبت|انقل)\s+(?:ال)?نافذة\s+(?:على\s+)?(?:ال)?يسار$", low):
        return FastPathMatch(tool="manage_window", args={"action": "snap_left"}, arabic=arabic)
    if re.match(r"^(?:snap\s+(?:window\s+)?right|move\s+window\s+right)$|^(?:حط|ثبت|انقل)\s+(?:ال)?نافذة\s+(?:على\s+)?(?:ال)?يمين$", low):
        return FastPathMatch(tool="manage_window", args={"action": "snap_right"}, arabic=arabic)

    # 8) Network & power shortcuts
    if re.match(r"^(?:flush\s+dns|clear\s+dns(?:\s+cache)?)$|^(?:نظف|فرغ|امسح)\s+(?:ال)?(?:dns|كاش\s+الانترنت|ذاكرة\s+الشبكة)$", low):
        return FastPathMatch(tool="control_network", args={"action": "flush_dns"}, arabic=arabic)
    if re.match(r"^(?:list\s+wi[- ]?fi(?:\s+networks)?|wi[- ]?fi\s+networks)$|^(?:اعرض|شوف)\s+شبكات\s+(?:ال)?واي\s*فاي$", low):
        return FastPathMatch(tool="control_network", args={"action": "wifi_list"}, arabic=arabic)
    if re.match(r"^(?:cancel\s+shutdown|abort\s+shutdown)$|^(?:الغاء|إلغاء|الغي|ألغِ)\s+(?:ال)?(?:ايقاف|إيقاف|إطفاء|اطفاء)$", low):
        return FastPathMatch(tool="manage_power", args={"action": "cancel_shutdown"}, arabic=arabic)
    if re.match(r"^(?:power\s+plan|battery\s+plan)$|^(?:خطة|وضع)\s+(?:ال)?طاقة$", low):
        return FastPathMatch(tool="manage_power", args={"action": "get_plan"}, arabic=arabic)
    if re.match(r"^(?:restart\s+explorer)$|^(?:أعد|اعد)\s+تشغيل\s+(?:ال)?(?:explorer|اكسبلورر|مستكشف\s+الملفات)$", low):
        return FastPathMatch(tool="manage_power", args={"action": "restart_explorer"}, arabic=arabic)

    # 9) Temp cleanup, winget updates, startup apps
    if re.match(r"^(?:clean\s+temp(?:\s+files)?(?:\s+preview)?|temp\s+cleanup)$|^(?:فحص|معاينة)\s+(?:ال)?ملفات\s+(?:ال)?مؤقتة$", low):
        return FastPathMatch(tool="clean_temp_files", args={"dry_run": True}, arabic=arabic)
    if re.match(r"^(?:check\s+(?:app|software)\s+updates|list\s+upgradable|winget\s+upgrade)$|^(?:تحديثات\s+البرامج|التطبيقات\s+القابلة\s+للتحديث)$", low):
        return FastPathMatch(tool="manage_packages", args={"action": "list_upgradable"}, arabic=arabic)
    if re.match(r"^(?:startup\s+apps|list\s+startup)$|^(?:برامج|تطبيقات)\s+بدء\s+التشغيل$", low):
        return FastPathMatch(tool="check_startup_and_processes", args={"action": "list_startup"}, arabic=arabic)

    # 10) Local countdown timers (e.g. "timer 5 minutes", "مؤقت 10 ثواني", "cancel timers")
    if re.match(r"^(?:cancel|stop|clear)\s+timers?$|^(?:الغاء|إلغاء|اوقف|أوقف)\s+(?:ال)?مؤقت(?:ات)?$", low):
        return FastPathMatch(tool="local_timer", args={"action": "cancel"}, arabic=arabic)
    if re.match(r"^(?:list|show)\s+timers?$|^(?:اعرض|شوف)\s+(?:ال)?مؤقت(?:ات)?$", low):
        return FastPathMatch(tool="local_timer", args={"action": "list"}, arabic=arabic)
    m_timer = re.match(
        r"^(?:set\s+)?(?:a\s+)?(?:timer|alarm)\s+(?:for\s+)?(\d+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?)?$"
        r"|^(?:مؤقت|منبه|تايمر)\s+(?:لمدة\s+)?(\d+)\s*(ثانية|ثوان|ثواني|ث|دقيقة|دقائق|د|ساعة|ساعات|س)?$",
        low,
    )
    if m_timer:
        num = int(m_timer.group(1) or m_timer.group(3))
        unit = (m_timer.group(2) or m_timer.group(4) or "s").lower()
        mult = 3600 if unit.startswith(("h", "س")) else 60 if unit.startswith(("m", "د")) else 1
        secs = max(1, min(86400, num * mult))
        return FastPathMatch(tool="local_timer", args={"action": "start", "seconds": secs}, arabic=arabic)

    # 11) Windows Settings pages
    m_set = re.match(
        r"^(?:open\s+)?(wifi|wi-fi|bluetooth|display|sound|battery|power|storage|apps|startup|updates?|defender|privacy|mic|camera|keyboard|language|datetime|personalize|themes|taskbar|about|network|notifications)\s+settings?$"
        r"|^(?:افتح\s+)?(?:إعدادات|اعدادات)\s+(الواي\s*فاي|واي\s*فاي|البلوتوث|بلوتوث|الشاشة|الصوت|البطارية|الطاقة|التخزين|التطبيقات|بدء\s+التشغيل|التحديثات|الحماية|الخصوصية|الميكروفون|الكاميرا|الكيبورد|اللغة|الوقت|المظهر|الثيمات|شريط\s+المهام|الشبكة|الاشعارات|الإشعارات|النظام)$",
        low,
    )
    if m_set:
        raw_page = (m_set.group(1) or m_set.group(2) or "").strip()
        ar_map = {
            "الواي فاي": "wifi", "واي فاي": "wifi", "البلوتوث": "bluetooth", "بلوتوث": "bluetooth",
            "الشاشة": "display", "الصوت": "sound", "البطارية": "battery", "الطاقة": "power",
            "التخزين": "storage", "التطبيقات": "apps", "بدء التشغيل": "startup", "التحديثات": "updates",
            "الحماية": "defender", "الخصوصية": "privacy", "الميكروفون": "mic", "الكاميرا": "camera",
            "الكيبورد": "keyboard", "اللغة": "language", "الوقت": "datetime", "المظهر": "personalize",
            "الثيمات": "themes", "شريط المهام": "taskbar", "الشبكة": "network", "الاشعارات": "notifications",
            "الإشعارات": "notifications", "النظام": "about",
        }
        page = ar_map.get(re.sub(r"\s+", " ", raw_page), raw_page.replace("wi-fi", "wifi").replace("update", "updates").replace("updatess", "updates"))
        return FastPathMatch(tool="open_windows_setting", args={"page": page}, arabic=arabic)

    # 12) Safe offline calculator (e.g. "calc 2500*1.19", "احسب 1500/3")
    m_calc = re.match(r"^(?:calc(?:ulate)?|احسب)\s+([0-9+\-*/().\s^×÷]+)$", low)
    if m_calc and any(op in m_calc.group(1) for op in "+-*/^×÷"):
        return FastPathMatch(tool="calculate_math", args={"expression": m_calc.group(1).strip()}, arabic=arabic)

    return None


def match_fast_path(prompt: str) -> FastPathMatch | None:
    """Return a deterministic tool match if the order is simple & unambiguous."""
    text = prompt.strip()
    if not text or len(text) > 120 or "\n" in text:
        return None
    arabic = has_arabic(text)

    # Check system info FIRST (allows ? / ؟ for battery, Wi-Fi, IP, brightness, uptime questions).
    if _SYSINFO_RE.match(text):
        return FastPathMatch(tool="system_info", args={}, arabic=arabic)

    # Check zero-cost native Windows utility controls (volume, media, brightness, clipboard, screenshot, quick actions).
    win_match = match_win_control_fast_path(text, arabic)
    if win_match is not None:
        return win_match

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
