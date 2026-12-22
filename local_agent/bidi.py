"""Arabic reshaping and BiDi display helper for LTR-only terminals."""

from __future__ import annotations

import os
import re
import textwrap
from typing import Literal

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    _HAS_BIDI = True
except ImportError:
    _HAS_BIDI = False

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_RESHAPER = (
    arabic_reshaper.ArabicReshaper(
        configuration={
            "delete_harakat": False,
            "support_ligatures": True,
        }
    )
    if _HAS_BIDI
    else None
)

BidiMode = Literal["auto", "on", "off"]


def has_arabic(text: str) -> bool:
    """Return True if the string contains any Arabic script characters."""
    return bool(_ARABIC_RE.search(text))


def is_bidi_enabled(mode: BidiMode = "auto") -> bool:
    """Determine whether to reshape & reorder Arabic text for terminal display."""
    if not _HAS_BIDI or mode == "off":
        return False
    if mode == "on":
        return True
    # Auto mode: enable in VS Code / Antigravity integrated terminal (xterm.js)
    # and classic Windows conhost where WT_SESSION is absent.
    term_prog = os.environ.get("TERM_PROGRAM", "").lower()
    if "vscode" in term_prog or "cursor" in term_prog:
        return True
    if os.environ.get("WT_SESSION"):
        return False
    return os.name == "nt"


def shape_line(line: str, *, mode: BidiMode = "auto", base_dir: Literal["L", "R"] | None = None) -> str:
    """Shape Arabic ligatures and apply BiDi ordering to a single line."""
    if not line or not has_arabic(line) or not is_bidi_enabled(mode):
        return line
    assert _RESHAPER is not None
    reshaped = _RESHAPER.reshape(line)
    if base_dir is not None:
        return str(get_display(reshaped, base_dir=base_dir))
    return str(get_display(reshaped))


def shape_text(
    text: str,
    *,
    mode: BidiMode = "auto",
    wrap_width: int | None = None,
    base_dir: Literal["L", "R"] | None = None,
) -> str:
    """Shape multi-line Arabic text safely, wrapping logical lines before BiDi reordering."""
    if not text or not has_arabic(text) or not is_bidi_enabled(mode):
        return text

    output_lines: list[str] = []
    for raw_line in text.splitlines():
        if not raw_line.strip():
            output_lines.append("")
            continue
        if wrap_width and wrap_width > 12 and len(raw_line) > wrap_width:
            chunks = textwrap.wrap(
                raw_line,
                width=wrap_width,
                break_long_words=False,
                break_on_hyphens=False,
            ) or [raw_line]
            for chunk in chunks:
                output_lines.append(shape_line(chunk, mode=mode, base_dir=base_dir))
        else:
            output_lines.append(shape_line(raw_line, mode=mode, base_dir=base_dir))

    if text.endswith("\n"):
        return "\n".join(output_lines) + "\n"
    return "\n".join(output_lines)
