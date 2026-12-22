"""Silent safety net: Recycle Bin note, overwrite backups, Undo stack, and audit log."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from send2trash import send2trash


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_trash(path: Path) -> None:
    """Move a path to OS Recycle Bin (safe deletion)."""
    send2trash(str(path))


@dataclass
class UndoOutcome:
    """Result of undoing a single recorded mutation."""

    ok: bool
    kind: str
    description: str
    message: str


class UndoStore:
    """Persists execution audit log, overwrite backups, and reversible Undo stack."""

    def __init__(self, history_dir: Path, backups_dir: Path) -> None:
        self.history_dir = history_dir
        self.backups_dir = backups_dir
        self.history_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.actions_path = self.history_dir / "actions.jsonl"
        self.undo_path = self.history_dir / "undo.jsonl"

    def log_action(
        self,
        *,
        tool: str,
        args: dict[str, Any],
        ok: bool,
        summary: str,
        error: str | None = None,
    ) -> None:
        record = {
            "ts": _now_iso(),
            "tool": tool,
            "args": args,
            "ok": ok,
            "summary": summary,
            "error": error,
        }
        with self.actions_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_history(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.actions_path.exists():
            return []
        lines = self.actions_path.read_text(encoding="utf-8").splitlines()
        out: list[dict[str, Any]] = []
        for line in lines[-max(1, limit) :]:
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
        return out

    def clear_history(self) -> int:
        """Clear the displayed action history log (keeps safety Undo backups intact)."""
        if not self.actions_path.exists():
            return 0
        lines = [ln for ln in self.actions_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.actions_path.write_text("", encoding="utf-8")
        return len(lines)

    def backup_file(self, path: Path) -> Path:
        """Copy an existing file into backups_dir and return the backup path."""
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        token = uuid.uuid4().hex[:8]
        backup_name = f"{stamp}_{token}_{path.name}"
        backup_path = self.backups_dir / backup_name
        shutil.copy2(path, backup_path)
        return backup_path

    def record_undo(self, kind: str, description: str, payload: dict[str, Any]) -> None:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "ts": _now_iso(),
            "kind": kind,
            "description": description,
            "payload": payload,
        }
        with self.undo_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _read_undo_entries(self) -> list[dict[str, Any]]:
        if not self.undo_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.undo_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    entries.append(obj)
            except json.JSONDecodeError:
                continue
        return entries

    def _write_undo_entries(self, entries: list[dict[str, Any]]) -> None:
        content = "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
        if content:
            content += "\n"
        self.undo_path.write_text(content, encoding="utf-8")

    def undo_count(self) -> int:
        return len(self._read_undo_entries())

    def undo_last(self, count: int = 1) -> list[UndoOutcome]:
        """Revert the last N recorded mutations in LIFO order."""
        entries = self._read_undo_entries()
        if not entries:
            return []

        to_undo = max(1, min(count, len(entries)))
        outcomes: list[UndoOutcome] = []
        for _ in range(to_undo):
            entry = entries.pop()
            outcomes.append(self._apply_undo_entry(entry))

        self._write_undo_entries(entries)
        return outcomes

    def _apply_undo_entry(self, entry: dict[str, Any]) -> UndoOutcome:
        kind = str(entry.get("kind", "unknown"))
        desc = str(entry.get("description", ""))
        payload = entry.get("payload") or {}

        try:
            if kind == "write_new":
                target = Path(payload["path"])
                if target.exists():
                    _safe_trash(target)
                    return UndoOutcome(True, kind, desc, f"تم نقل الملف الجديد إلى سلة المهملات: {target}")
                return UndoOutcome(True, kind, desc, f"الملف غير موجود أصلاً: {target}")

            if kind in {"overwrite", "append"}:
                target = Path(payload["path"])
                backup = Path(payload["backup"])
                if not backup.exists():
                    return UndoOutcome(False, kind, desc, f"لم يتم العثور على النسخة الاحتياطية: {backup}")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, target)
                return UndoOutcome(True, kind, desc, f"تمت استعادة النسخة السابقة للملف: {target}")

            if kind == "mkdir":
                target = Path(payload["path"])
                if target.exists() and target.is_dir():
                    if not any(target.iterdir()):
                        target.rmdir()
                        return UndoOutcome(True, kind, desc, f"تم حذف المجلد الفارغ: {target}")
                    return UndoOutcome(False, kind, desc, f"المجلد ليس فارغاً فلم يتم حذفه: {target}")
                return UndoOutcome(True, kind, desc, f"المجلد غير موجود أصلاً: {target}")

            if kind == "move":
                src = Path(payload["src"])
                dst = Path(payload["dst"])
                if not dst.exists():
                    return UndoOutcome(False, kind, desc, f"المسار المنقول غير موجود حالياً: {dst}")
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
                return UndoOutcome(True, kind, desc, f"تمت إعادة المسار إلى: {src}")

            if kind == "copy":
                dst = Path(payload["dst"])
                if dst.exists():
                    _safe_trash(dst)
                    return UndoOutcome(True, kind, desc, f"تم نقل النسخة المنشأة إلى سلة المهملات: {dst}")
                return UndoOutcome(True, kind, desc, f"النسخة غير موجودة أصلاً: {dst}")

            if kind == "batch":
                moves = list(payload.get("moves") or [])
                created_dirs = list(payload.get("created_dirs") or [])
                restored = 0
                failed = 0
                for item in reversed(moves):
                    src = Path(item["src"])
                    dst = Path(item["dst"])
                    if dst.exists():
                        src.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(dst), str(src))
                        restored += 1
                    else:
                        failed += 1
                removed_dirs = 0
                for d in reversed(created_dirs):
                    dp = Path(d)
                    if dp.exists() and dp.is_dir() and not any(dp.iterdir()):
                        dp.rmdir()
                        removed_dirs += 1
                msg = f"تم التراجع عن الدفعة: استُعيد {restored} ملف"
                if removed_dirs:
                    msg += f" وحُذف {removed_dirs} مجلد فارغ"
                if failed:
                    msg += f" (تعذّر العثور على {failed} ملف)"
                return UndoOutcome(failed == 0, kind, desc, msg)

            if kind == "trash":
                orig = payload.get("path", "")
                return UndoOutcome(
                    False,
                    kind,
                    desc,
                    f"هذا العنصر نُقل سابقاً إلى سلة مهملات Windows ويمكن استرجاعه منها: {orig}",
                )

            return UndoOutcome(False, kind, desc, f"نوع عملية غير مدعوم للتراجع: {kind}")
        except Exception as exc:
            return UndoOutcome(False, kind, desc, f"فشل التراجع: {exc}")
