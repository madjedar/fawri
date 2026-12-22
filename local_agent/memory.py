"""Smart learned-commands cache: replays repeated deterministic actions in milliseconds."""

from __future__ import annotations

import difflib
import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

CACHEABLE_TOOLS: set[str] = {
    "open_app_or_path",
    "close_app",
    "run_powershell",
    "run_python_script",
    "organize_folder",
    "index_folder",
    "make_directory",
}

_PUNCT_RE = re.compile(r"[!?.،؟,;:_\"'`]+")
_SPACE_RE = re.compile(r"\s+")
_POLITE_RE = re.compile(
    r"^(?:please|pls|can you|could you|hey|kindly|من فضلك|لو سمحت|ممكن|رجاء|يا)\s+",
    re.IGNORECASE,
)
_CONTEXT_FOLLOWUP_RE = re.compile(
    r"^(?:yes|yeah|yep|yup|no|nope|ok|okay|sure|fine|great|thanks|thank you|do it|you do this|i give you permission|go ahead|continue|proceed|done|retry|try again|nothing changed|no nothing changed|no i mean|i mean"
    r"|نعم|لا|اوك|أوك|حسنا|حسناً|موافق|تمام|شكرا|شكراً|افعلها|نفذها|أكمل|اكمل|استمر|جرب|لم يتغير)\b"
    r"|\b(?:this|that|it|these|those|this tab|exept|except this)\b",
    re.IGNORECASE,
)
_BLOCKED_OPEN_TARGETS = {
    "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "cmd", "cmd.exe", "taskkill", "taskkill.exe",
    "msiexec", "msiexec.exe", "appwiz.cpl",
}


def normalize_prompt(text: str) -> str:
    """Normalize a prompt for reliable exact/fuzzy learned-command lookup."""
    s = text.strip().lower()
    s = _PUNCT_RE.sub(" ", s)
    s = _SPACE_RE.sub(" ", s).strip()
    for _ in range(2):
        new_s = _POLITE_RE.sub("", s).strip()
        if new_s == s:
            break
        s = new_s
    return s


class LearnedCommand(BaseModel):
    """A verified repeatable tool sequence learned from a prior cloud execution."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    pattern: str
    sample_prompt: str
    tool_calls: list[dict[str, Any]]
    reply_template: str = ""
    hit_count: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    last_used_at: str | None = None


class LearnedMemoryStore:
    """JSON-backed LRU cache of repeatable successful tool sequences."""

    def __init__(self, path: Path, *, max_entries: int = 200) -> None:
        self.path = path
        self.max_entries = max_entries
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def load_all(self) -> list[LearnedCommand]:
        with self._lock:
            if not self.path.exists():
                return []
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, list):
                    return []
                return [LearnedCommand.model_validate(item) for item in raw]
            except Exception:
                return []

    def _save_all(self, items: list[LearnedCommand]) -> None:
        if len(items) > self.max_entries:
            items = sorted(items, key=lambda x: (x.last_used_at or x.created_at))[-self.max_entries :]
        self.path.write_text(
            json.dumps([i.model_dump(mode="json") for i in items], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def count(self) -> int:
        return len(self.load_all())

    def is_cacheable(self, prompt: str, tool_calls: list[dict[str, Any]]) -> bool:
        """Allow caching only concise, self-contained, safe deterministic repeatable actions."""
        norm = normalize_prompt(prompt)
        if not norm or len(norm) < 6 or len(norm) > 100 or "\n" in prompt:
            return False
        if _CONTEXT_FOLLOWUP_RE.search(norm):
            return False
        if not tool_calls or len(tool_calls) > 4:
            return False
        for tc in tool_calls:
            tool = tc.get("tool")
            if tool not in CACHEABLE_TOOLS:
                return False
            if tool == "open_app_or_path":
                args = tc.get("args") or {}
                target = Path(str(args.get("target") or "").strip()).name.lower()
                if target in _BLOCKED_OPEN_TARGETS or args.get("args"):
                    return False
        return True

    def lookup(self, prompt: str) -> LearnedCommand | None:
        """Look up an exact or high-confidence fuzzy match (cutoff=0.88)."""
        norm = normalize_prompt(prompt)
        if not norm or len(norm) > 120 or "\n" in prompt:
            return None
        items = self.load_all()
        if not items:
            return None
        by_pattern = {item.pattern: item for item in items}
        if norm in by_pattern:
            return by_pattern[norm]
        if len(norm) >= 6:
            close = difflib.get_close_matches(norm, list(by_pattern.keys()), n=1, cutoff=0.88)
            if close:
                return by_pattern[close[0]]
        return None

    def record(self, prompt: str, tool_calls: list[dict[str, Any]], reply_template: str = "") -> LearnedCommand | None:
        """Save or refresh a verified repeatable command."""
        if not self.is_cacheable(prompt, tool_calls):
            return None
        norm = normalize_prompt(prompt)
        with self._lock:
            items: list[LearnedCommand] = []
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        items = [LearnedCommand.model_validate(x) for x in raw]
                except Exception:
                    items = []
            for item in items:
                if item.pattern == norm:
                    item.tool_calls = tool_calls
                    item.reply_template = reply_template
                    item.sample_prompt = prompt.strip()
                    self._save_all(items)
                    return item
            entry = LearnedCommand(
                pattern=norm,
                sample_prompt=prompt.strip(),
                tool_calls=tool_calls,
                reply_template=reply_template,
            )
            items.append(entry)
            self._save_all(items)
            return entry

    def mark_hit(self, entry_id: str) -> None:
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                items = [LearnedCommand.model_validate(x) for x in raw] if isinstance(raw, list) else []
            except Exception:
                return
            for item in items:
                if item.id == entry_id:
                    item.hit_count += 1
                    item.last_used_at = now_iso
                    break
            self._save_all(items)

    def remove(self, identifier: str) -> LearnedCommand | None:
        needle = identifier.strip().lower()
        with self._lock:
            if not self.path.exists():
                return None
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                items = [LearnedCommand.model_validate(x) for x in raw] if isinstance(raw, list) else []
            except Exception:
                return None
            for idx, item in enumerate(items):
                if item.id.lower() == needle or item.pattern == needle:
                    removed = items.pop(idx)
                    self._save_all(items)
                    return removed
            return None

    def clear(self) -> None:
        with self._lock:
            self._save_all([])
