"""Surgical keyword-based tool router that minimizes CPU prompt tokens."""

from __future__ import annotations

import re

_MULTI_STEP_HINT_RE = re.compile(
    r"(\b(and|then|after\s+that|next|also|step\s+by\s+step|first\b.*\bthen|ask|type|write|search|send|play|message|click|edit|inside|enter|submit|go\s+to)\b"
    r"|(?:\s|^)(ثم|وبعدها|وبعدين|بعد\s+ذلك|أولاً|اولا|وكذلك|واكتب|واسأل|واسال|وابحث|وأرسل|وارسل|واضغط|وانقر|وقص|وأنشئ|وانشئ|وأضف|واضف|وعدّل|وعدل|وشغّل|وشغل|واقرأ|وافتح|داخل\s+(?:التطبيق|البرنامج))"
    r"|\b1\.\s+.*\b2\.\s+)",
    re.IGNORECASE | re.DOTALL,
)

_APP_OPEN_INTENT_RE = re.compile(
    r"\b(open|launch|start|run)\b|افتح|شغل|شغّل",
    re.IGNORECASE,
)

_GUI_ACTION_IN_APP_RE = re.compile(
    r"\b(ask|type|write|send|click|press|play|search|message|chat|edit|cut|split|paste|enter|select|submit|fill|inside|there|in\s+it|on\s+it)\b"
    r"|اسأل|اسال|واسأل|واسال|اكتب|واكتب|أرسل|ارسل|وأرسل|وارسل|اضغط|واضغط|انقر|وانقر|ابحث|وابحث|شغل|وشغل|قص|وقص|عدل|وعدل|الصق|داخل|فيه|فيها",
    re.IGNORECASE,
)

# Fine-grained domain rules: (compiled regex, tools list).
_SPECIFIC_RULES: list[tuple[re.Pattern[str], list[str]]] = [
    # Computer Use (Vision + mouse + keyboard inside ANY app: CapCut, Premiere, Photoshop, Canva, Chrome, etc.)
    (
        re.compile(
            r"\b(capcut|premiere|photoshop|illustrator|blender|figma|canva|obs|audacity|davinci|spotify|whatsapp|telegram|discord|"
            r"screen|screenshot|look\s+at|mouse|click|double\s*click|right\s*click|drag|scroll|hotkey|shortcut|press\s+key|"
            r"timeline|split|trim|cut\s+(?:the\s+)?(?:clip|video)|edit\s+(?:the\s+)?(?:video|image|photo)|export\s+(?:the\s+)?video|"
            r"type\s+on\s+screen|inside\s+(?:the\s+)?app|in\s+capcut)\b"
            r"|كاب\s*كات|بريمير|فوتوشوب|كانفا|مونتاج|تحرير\s+فيديو|تعديل\s+فيديو|قص\s+(?:الفيديو|المقطع)|تايملاين|(?:\s|^)(?:ال)?شاشة(?:\s|$)|لقطة\s+شاشة|"
            r"(?:\s|^)(?:ال)?ماوس(?:\s|$)|اسحب|سحب|انقر|اضغط|كيبورد|(?:\s|^)(?:ال)?اختصار(?:\s|$)|تمرير|داخل\s+(?:البرنامج|التطبيق|كاب)",
            re.IGNORECASE,
        ),
        [
            "look_at_screen",
            "mouse_click",
            "mouse_drag",
            "mouse_scroll",
            "keyboard_type",
            "keyboard_hotkey",
            "wait_seconds",
            "open_app_or_path",
        ],
    ),
    # Scheduled recurring tasks
    (
        re.compile(
            r"\b(schedule|scheduled|recurring|every\s+(?:day|week|hour|morning|sunday|monday)|daily|weekly|reminder)\b"
            r"|جدول|جدولة|مجدول|كل\s+(?:يوم|أسبوع|اسبوع|ساعة)|يومياً|يوميا|أسبوعياً|اسبوعيا|تلقائياً\s+كل",
            re.IGNORECASE,
        ),
        ["add_scheduled_task", "list_scheduled_tasks", "remove_scheduled_task"],
    ),
    # Local FTS5 search index
    (
        re.compile(
            r"\b(index|reindex|indexed|fts|search\s+index|index\s+stats)\b"
            r"|فهرس|فهرسة|أعد\s+فهرسة|ابحث\s+في\s+الفهرس|إحصائيات\s+الفهرس",
            re.IGNORECASE,
        ),
        ["index_folder", "search_index", "index_stats"],
    ),
    # Windows UI Automation (text accessibility tree)
    (
        re.compile(
            r"\b(window|windows|button|control|ui\s*automation|accessibility|click\s+(?:on|the)|press\s+button|inspect\s+window|type\s+into)\b"
            r"|نافذة|نوافذ|زر|أزرار|ازرار|اضغط|انقر|عناصر\s+النافذة|أتمتة\s+الواجهة",
            re.IGNORECASE,
        ),
        ["list_open_windows", "inspect_window_controls", "click_or_type_control"],
    ),
    # PDF
    (
        re.compile(r"\b(pdf)\b|ملف\s*pdf", re.IGNORECASE),
        ["create_pdf", "read_pdf"],
    ),
    # Word / DOCX
    (
        re.compile(r"\b(docx?|word)\b|وورد", re.IGNORECASE),
        ["create_docx", "read_docx"],
    ),
    # Excel / CSV / Spreadsheet
    (
        re.compile(r"\b(xlsx?|excel|csv|spreadsheet|sheet)\b|إكسل|اكسل|جدول", re.IGNORECASE),
        ["create_spreadsheet", "read_spreadsheet"],
    ),
    # Organize folder
    (
        re.compile(r"\b(organize|sort|tidy|clean\s+up)\b|نظم|نظّم|رتب|رتّب|تنظيم", re.IGNORECASE),
        ["organize_folder", "list_directory"],
    ),
    # Uninstall / remove installed apps (BEFORE generic file delete & app open rules; tolerates typos like "unistal"!)
    (
        re.compile(
            r"\b(un[- ]?inst+a+l+|unistal+l?|uninstal+l?|remove\s+(?:the\s+)?(?:app|program|software|application)|"
            r"delet?e?\s+(?:the\s+)?(?:app|program|software|application)|installed\s+(?:apps|programs|software)|"
            r"(?:delet?e?|dlete|rem(?:o|ov)e?)\s+(?:google\s+)?(?:chrome|edge|brave|firefox|capcut|spotify|discord|telegram|whatsapp|notion|slack|zoom|vlc|steam|obs|canva|chatgpt|vscode|word|excel|premiere|photoshop))\b"
            r"|إلغاء\s+تثبيت|الغاء\s+تثبيت|(?:احذف|حذف|امسح|مسح|أزل|ازل|إزالة|ازالة)\s+(?:ال)?(?:برنامج|تطبيق|كروم|بريف|ايدج|فايرفوكس|كاب\s*كات|سبوتيفاي|ديسكورد|تليجرام|تيليجرام|واتساب|نوشن|كانفا)|"
            r"(?:البرامج|التطبيقات)\s+المثبتة",
            re.IGNORECASE,
        ),
        ["uninstall_app", "list_installed_apps"],
    ),
    # Apps open/close
    (
        re.compile(
            r"\b(open|launch|start|close|quit|kill|app|program|notepad|calc|calculator|chrome|edge|explorer|vscode|paint|settings|taskmgr)\b"
            r"|افتح|شغل|شغّل|أغلق|اغلق|اقفل|أقفل|أوقف|اوقف|برنامج|تطبيق|حاسبة|الحاسبة|مفكرة|المفكرة|كروم|ايدج|الرسام|الاعدادات|الإعدادات",
            re.IGNORECASE,
        ),
        ["open_app_or_path", "close_app"],
    ),
    # Local zero-cost Windows controls (volume, media, brightness, clipboard, screenshot, quick actions)
    (
        re.compile(
            r"\b(volume|mute|unmute|louder|quieter|media|pause|next\s+(?:song|track)|prev(?:ious)?\s+(?:song|track)|"
            r"brightness|dim\s+screen|clipboard|lock\s+(?:screen|pc)|sleep\s+pc|recycle\s*bin|dark\s+mode|light\s+mode|show\s+desktop|minimize\s+all)\b"
            r"|الصوت|اكتم|كتم|موسيقى|اغنية|أغنية|السطوع|سطوع|الحافظة|حافظة|اقفل\s+الشاشة|وضع\s+السكون|سلة\s+المحذوفات|الوضع\s+الليلي|الوضع\s+الداكن|الوضع\s+الفاتح|سطح\s+المكتب",
            re.IGNORECASE,
        ),
        [
            "control_volume",
            "control_media",
            "set_brightness",
            "clipboard_tool",
            "take_screenshot",
            "system_quick_action",
        ],
    ),
    # Power-user Windows controls (windows, network, power, settings URIs, timers, temp clean, winget, startup/ports)
    (
        re.compile(
            r"\b(maximize|minimize|snap\s+(?:left|right)|flush\s+dns|ping|wi[- ]?fi|bluetooth|power\s+plan|high\s+performance|power\s+saver|"
            r"shutdown|restart\s+explorer|windows?\s+settings?|ms-settings|timer|alarm|countdown|temp\s+files|winget|upgrade|startup\s+apps|port\s+\d+)\b"
            r"|كبر\s+النافذة|صغر\s+النافذة|النافذة\s+(?:يمين|يسار)|تنظيف\s+dns|بلوتوث|خطة\s+الطاقة|إيقاف\s+التشغيل|مؤقت|منبه|ملفات\s+مؤقتة|بدء\s+التشغيل|منفذ|تحديثات\s+البرامج",
            re.IGNORECASE,
        ),
        [
            "manage_window",
            "control_network",
            "manage_power",
            "open_windows_setting",
            "local_timer",
            "clean_temp_files",
            "manage_packages",
            "check_startup_and_processes",
        ],
    ),
    # Offline media, image, PDF utility, zip/tar archives & duplicate/hash tools
    (
        re.compile(
            r"\b(resize|convert\s+(?:image|photo|video|audio)|webp|grayscale|rotate\s+image|merge\s+pdf|split\s+pdf|extract\s+pages|"
            r"zip|unzip|compress|extract\s+archive|tar\.gz|ffmpeg|extract\s+audio|mp3|trim\s+video|sha256|md5|checksum|duplicates?)\b"
            r"|تحويل\s+(?:صورة|فيديو|صوت)|ضغط\s+(?:ملف|مجلد|فيديو|صورة)|فك\s+الضغط|دمج\s+pdf|تقسيم\s+pdf|استخراج\s+صفحات|استخراج\s+الصوت|ملفات\s+مكررة|بصمة\s+الملف",
            re.IGNORECASE,
        ),
        [
            "convert_or_resize_image",
            "pdf_utility",
            "archive_tool",
            "media_ffmpeg",
            "hash_or_find_duplicates",
        ],
    ),
    # Offline quick utilities (toast notification, text transforms, safe math)
    (
        re.compile(
            r"\b(notify|notification|toast|base64|url\s*encode|url\s*decode|format\s+json|dedupe|word\s+count|calculate|calc)\b"
            r"|إشعار|اشعار|تنبيه|احسب|حاسبة|عد\s+الكلمات|تنسيق\s+json|مكررة\s+في\s+النص",
            re.IGNORECASE,
        ),
        ["send_notification", "text_transform", "calculate_math"],
    ),
    # System info / Battery / Network / Brightness / Uptime
    (
        re.compile(
            r"\b(system|ram|memory|disk|space|cpu|storage|process|battery|charge|charging|plugged|wi[- ]?fi|ssid|brightness|uptime|drives?|ip|network)\b"
            r"|النظام|الجهاز|الرام|الذاكرة|المساحة|القرص|الأقراص|المعالج|بطارية|البطارية|شحن|الشحن|يشحن|الشاحن|واي\s*فاي|سطوع|السطوع|مدة\s+التشغيل|شبكة",
            re.IGNORECASE,
        ),
        ["system_info"],
    ),
    (
        re.compile(r"\b(powershell|shell|terminal|cmd|command)\b|باورشيل|أمر\s+نظام", re.IGNORECASE),
        ["run_powershell"],
    ),
    (
        re.compile(r"\b(python|script|\.py)\b|بايثون|سكربت", re.IGNORECASE),
        ["run_python_script"],
    ),
    # File operations (also exposes uninstall_app so "delete <any app>" never trashes shortcuts/project files!)
    (
        re.compile(r"\b(delete|remove|trash)\b|احذف|حذف|امسح|سلة", re.IGNORECASE),
        ["uninstall_app", "list_installed_apps", "delete_to_trash", "search_files"],
    ),
    (
        re.compile(r"\b(move|rename)\b|انقل|نقل|غيّر\s*اسم|غير\s*اسم|إعادة\s*تسمية|تسمية", re.IGNORECASE),
        ["move_or_rename"],
    ),
    (
        re.compile(r"\b(copy|duplicate)\b|انسخ|نسخ", re.IGNORECASE),
        ["copy_path"],
    ),
    (
        re.compile(r"\b(mkdir|new\s+folder|create\s+(?:a\s+)?folder)\b|أنشئ\s+مجلد|انشئ\s+مجلد|مجلد\s+جديد", re.IGNORECASE),
        ["make_directory"],
    ),
    (
        re.compile(r"\b(append|add\s+to)\b|أضف\s+إلى|اضف\s+إلى|أضف\s+لـ", re.IGNORECASE),
        ["append_file", "read_file"],
    ),
    (
        re.compile(r"\b(create|write|save|note)\b|أنشئ|انشئ|اكتب|احفظ|ملاحظة", re.IGNORECASE),
        ["write_file"],
    ),
    (
        re.compile(r"\b(search|find|locate|where)\b|ابحث|بحث|دور|أين|اين", re.IGNORECASE),
        ["search_files", "list_directory"],
    ),
    (
        re.compile(r"\b(list|show|contents|ls|dir)\b|اعرض|أعرض|عرض|محتوى|محتويات", re.IGNORECASE),
        ["list_directory"],
    ),
    (
        re.compile(r"\b(read|view|summarize|summary|explain|open\s+file)\b|اقرأ|اقرا|قراءة|لخص|لخّص|تلخيص|ملخص|اشرح", re.IGNORECASE),
        ["read_file"],
    ),
]

_CREATE_INTENT_RE = re.compile(r"\b(create|make|generate|write|build|export|new)\b|أنشئ|انشئ|اكتب|اصنع|تصدير|جديد", re.IGNORECASE)
_READ_INTENT_RE = re.compile(r"\b(read|summarize|summary|extract|view|inspect|open|check)\b|اقرأ|اقرا|لخص|لخّص|تلخيص|ملخص|استخرج|اعرض|شوف", re.IGNORECASE)


def is_multi_step_prompt(prompt: str) -> bool:
    """Return True when the prompt describes a chained multi-step workflow."""
    return bool(_MULTI_STEP_HINT_RE.search(prompt))


def select_tools_for_prompt(prompt: str, available_names: set[str], max_tools: int = 7) -> list[str]:
    """Select the smallest exact tool subset matching the user's intent."""
    wants_create = bool(_CREATE_INTENT_RE.search(prompt))
    wants_read = bool(_READ_INTENT_RE.search(prompt))
    multi = is_multi_step_prompt(prompt)

    selected: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        if name in available_names and name not in seen:
            selected.append(name)
            seen.add(name)

    matched_doc = False
    matched_uninstall = False
    for pattern, tools in _SPECIFIC_RULES:
        if not pattern.search(prompt):
            continue
        if tools == ["uninstall_app", "list_installed_apps"]:
            matched_uninstall = True
            for t in tools:
                _add(t)
            continue
        if matched_uninstall and not multi and tools in (
            ["open_app_or_path", "close_app"],
            ["uninstall_app", "list_installed_apps", "delete_to_trash", "search_files"],
        ):
            continue
        is_doc_rule = any(t.endswith(("_pdf", "_docx", "_spreadsheet")) for t in tools)
        if is_doc_rule:
            matched_doc = True
            # Split read vs create tightly for docs so CPU only evaluates 1 schema!
            if wants_create and not wants_read:
                for t in tools:
                    if t.startswith("create_"):
                        _add(t)
            elif wants_read and not wants_create:
                for t in tools:
                    if t.startswith("read_"):
                        _add(t)
                if "search_files" in available_names and re.search(r"\b(find|search|where)\b|ابحث|أين", prompt, re.IGNORECASE):
                    _add("search_files")
            else:
                for t in tools:
                    _add(t)
            continue

        # Skip generic `write_file` when a specific doc creator already matched (unless multi-step).
        if matched_doc and not multi and tools == ["write_file"]:
            continue
        for t in tools:
            _add(t)

    # Whenever a prompt opens an app AND asks to do something inside it, automatically attach Computer Use tools!
    if _APP_OPEN_INTENT_RE.search(prompt) and _GUI_ACTION_IN_APP_RE.search(prompt):
        for cu_tool in (
            "open_app_or_path",
            "wait_seconds",
            "look_at_screen",
            "mouse_click",
            "mouse_drag",
            "mouse_scroll",
            "keyboard_type",
            "keyboard_hotkey",
        ):
            _add(cu_tool)

    # Pure conversational fallback: send only a tiny set when nothing matched.
    if not selected:
        for fallback in ("list_directory", "search_files", "read_file", "write_file", "open_app_or_path", "system_info"):
            _add(fallback)

    cap = max(max_tools, 12) if multi or "look_at_screen" in selected else max_tools
    return selected[:cap]


_DEEP_REASONING_RE = re.compile(
    r"\b(analyz(?:e|is)|compare|architect(?:ure)?|refactor|algorithm|debug|troubleshoot|comprehensive|detailed\s+report|"
    r"step-by-step\s+plan|explain\s+in\s+detail|proof|optimize|review\s+code|design\s+system)\b"
    r"|حلل|حلّل|تحليل|مقارنة|قارن|تقرير\s+مفصل|خوارزمية|أعد\s+هيكلة|اشرح\s+بالتفصيل|خطوة\s+بخطوة|تصحيح\s+خطأ|راجع\s+الكود|صمم\s+نظام",
    re.IGNORECASE,
)


def select_best_model_for_prompt(
    prompt: str,
    provider: str,
    *,
    multi_step: bool = False,
    computer_use: bool = False,
) -> str:
    """Auto-pick the strongest fast model matched to the prompt's complexity and modality."""
    text = prompt.strip()
    is_deep = bool(_DEEP_REASONING_RE.search(text)) or len(text) > 220

    if provider == "gemini":
        if is_deep and not computer_use:
            return "gemini-3.5-flash"
        if computer_use or multi_step or len(text) > 70:
            return "gemini-3-flash-preview"
        return "gemini-3.5-flash-lite"

    if provider == "groq":
        if is_deep or multi_step or len(text) > 70:
            return "openai/gpt-oss-120b"
        return "openai/gpt-oss-20b"

    if provider == "openai":
        if is_deep and not computer_use:
            return "gpt-4o"
        return "gpt-4o-mini"

    from local_agent.cloud_client import PROVIDER_PRESETS

    return PROVIDER_PRESETS.get(provider, {}).get("default_model", "gemini-3.5-flash-lite")


def select_best_route_for_prompt(
    prompt: str,
    default_provider: str,
    *,
    available_providers: dict[str, bool],
    multi_step: bool = False,
    computer_use: bool = False,
) -> tuple[str, str]:
    """Cross-provider Auto router picking the fastest + strongest (provider, model) pair."""
    has_gemini = bool(available_providers.get("gemini"))
    has_groq = bool(available_providers.get("groq"))
    has_openrouter = bool(available_providers.get("openrouter"))

    # Vision / GUI / CapCut screenshots -> Gemini 3 Flash (pixel-accurate grounding, ~1.75s)
    if computer_use:
        if has_gemini:
            return "gemini", "gemini-3-flash-preview"
        if has_groq:
            return "groq", "qwen/qwen3.8-27b"
        if has_openrouter:
            return "openrouter", "nvidia/nemotron-3.5-super-vl:free"

    # Text / code / documents / tool calling -> Groq 120B/20B (blazing 0.6s speed!)
    if has_groq and not computer_use:
        text = prompt.strip()
        is_deep = bool(_DEEP_REASONING_RE.search(text)) or len(text) > 70 or multi_step
        return "groq", ("openai/gpt-oss-120b" if is_deep else "openai/gpt-oss-20b")

    if has_gemini:
        return "gemini", select_best_model_for_prompt(
            prompt, "gemini", multi_step=multi_step, computer_use=computer_use
        )

    if has_openrouter:
        return "openrouter", "nvidia/nemotron-3.5-super-vl:free"

    return default_provider, select_best_model_for_prompt(
        prompt, default_provider, multi_step=multi_step, computer_use=computer_use
    )
