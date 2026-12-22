"""File management and smart folder organizer tools with silent Undo safety."""

from __future__ import annotations

import fnmatch
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from send2trash import send2trash

from local_agent.safety import UndoStore
from local_agent.tools import ToolRegistry, ToolResult

CATEGORY_MAP: dict[str, set[str]] = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".heic", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
    "Code": {".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".yaml", ".yml", ".xml", ".sql", ".ps1", ".bat", ".sh", ".c", ".cpp", ".java", ".cs", ".go", ".rs"},
    "Installers": {".exe", ".msi", ".msix", ".apk", ".iso", ".dmg"},
}


def _resolve_path(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


def _human_size(size_bytes: int) -> str:
    value = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{size_bytes} B"


def _read_text_with_fallback(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "cp1256", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _classify_extension(suffix: str) -> str:
    ext = suffix.lower()
    for category, exts in CATEGORY_MAP.items():
        if ext in exts:
            return category
    return "Other"


def _unique_destination(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    counter = 1
    while True:
        candidate = dest.with_name(f"{stem} ({counter}){suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


class ListDirArgs(BaseModel):
    path: str = Field(description="Directory path to list (supports ~ and absolute/relative paths).")
    recursive: bool = Field(default=False, description="If true, list nested entries up to max_entries.")
    max_entries: int = Field(default=100, ge=1, le=500, description="Maximum items to return.")


class SearchFilesArgs(BaseModel):
    directory: str = Field(description="Root folder to search inside.")
    name_pattern: str = Field(default="*", description="Glob pattern for file name, e.g. '*.pdf' or '*report*'.")
    extension: str | None = Field(default=None, description="Optional file extension filter like '.py' or 'txt'.")
    text_query: str | None = Field(default=None, description="Optional case-insensitive text to search inside text files.")
    max_results: int = Field(default=50, ge=1, le=200)


class ReadFileArgs(BaseModel):
    path: str = Field(description="Path to the text file to read.")
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=200, ge=1, le=2000)


class WriteFileArgs(BaseModel):
    path: str = Field(description="Destination file path (creates parent folders automatically).")
    content: str = Field(description="Full UTF-8 text content to write.")


class AppendFileArgs(BaseModel):
    path: str = Field(description="File path to append text to.")
    content: str = Field(description="UTF-8 text content to append.")


class MakeDirArgs(BaseModel):
    path: str = Field(description="Directory path to create.")


class MoveRenameArgs(BaseModel):
    source: str = Field(description="Existing file or folder path.")
    destination: str = Field(description="New path or target folder.")


class CopyPathArgs(BaseModel):
    source: str = Field(description="Existing file or folder to copy.")
    destination: str = Field(description="Target file or folder path.")


class TrashPathArgs(BaseModel):
    path: str = Field(description="File or folder path to move to Windows Recycle Bin.")


class OrganizeFolderArgs(BaseModel):
    directory: str = Field(description="Folder whose top-level files will be sorted by category.")
    dry_run: bool = Field(default=False, description="If true, preview moves without modifying files.")


def register_file_tools(registry: ToolRegistry, store: UndoStore) -> None:
    """Register file management and folder organization tools."""

    def list_directory(args: ListDirArgs) -> ToolResult:
        root = _resolve_path(args.path)
        if not root.exists():
            return ToolResult(ok=False, summary=f"المسار غير موجود: {root}", error="Directory not found")
        if not root.is_dir():
            return ToolResult(ok=False, summary=f"المسار ليس مجلداً: {root}", error="Not a directory")

        iterator = root.rglob("*") if args.recursive else root.iterdir()
        entries: list[dict[str, Any]] = []
        truncated = False
        for item in sorted(iterator, key=lambda p: (not p.is_dir(), p.name.lower())):
            if len(entries) >= args.max_entries:
                truncated = True
                break
            try:
                stat = item.stat()
                entries.append(
                    {
                        "name": str(item.relative_to(root)) if args.recursive else item.name,
                        "type": "dir" if item.is_dir() else "file",
                        "size": _human_size(stat.st_size) if item.is_file() else "-",
                        "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    }
                )
            except OSError:
                continue

        return ToolResult(
            ok=True,
            summary=f"تم عرض {len(entries)} عنصر في {root}" + (" (مقتطع)" if truncated else ""),
            data={"path": str(root), "entries": entries, "truncated": truncated},
        )

    def search_files(args: SearchFilesArgs) -> ToolResult:
        root = _resolve_path(args.directory)
        if not root.exists() or not root.is_dir():
            return ToolResult(ok=False, summary=f"مجلد البحث غير صالح: {root}", error="Invalid directory")

        ext_filter = None
        if args.extension:
            ext_filter = args.extension.lower()
            if not ext_filter.startswith("."):
                ext_filter = "." + ext_filter
        needle = args.text_query.lower() if args.text_query else None
        matches: list[dict[str, Any]] = []
        skip_dirs = {
            "AppData", "node_modules", ".venv", ".git", "__pycache__",
            ".cache", ".pytest_cache", "Windows", "WinSxS", "$Recycle.Bin",
        }
        visited = 0
        max_visit = 25_000

        for dirpath, dirnames, filenames in root.walk(top_down=True):
            # Prune huge junk/system trees unless the user explicitly searched inside AppData.
            if "appdata" not in str(root).lower():
                dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for fname in filenames:
                if len(matches) >= args.max_results or visited >= max_visit:
                    break
                visited += 1
                item = dirpath / fname
                if ext_filter and item.suffix.lower() != ext_filter:
                    continue
                if not fnmatch.fnmatch(fname.lower(), args.name_pattern.lower()):
                    continue
                if needle:
                    try:
                        if item.stat().st_size > 2_000_000:
                            continue
                        text, _ = _read_text_with_fallback(item)
                        if needle not in text.lower():
                            continue
                    except OSError:
                        continue
                try:
                    stat = item.stat()
                    matches.append(
                        {
                            "path": str(item),
                            "name": fname,
                            "size": _human_size(stat.st_size),
                        }
                    )
                except OSError:
                    continue
            if len(matches) >= args.max_results or visited >= max_visit:
                break

        note = " (توقف عند حد الفحص السريع)" if visited >= max_visit else ""
        return ToolResult(
            ok=True,
            summary=f"تم العثور على {len(matches)} ملف مطابق في {root}{note}",
            data={"directory": str(root), "matches": matches},
        )

    def read_file(args: ReadFileArgs) -> ToolResult:
        target = _resolve_path(args.path)
        if not target.exists() or not target.is_file():
            return ToolResult(ok=False, summary=f"الملف غير موجود: {target}", error="File not found")

        text, encoding = _read_text_with_fallback(target)
        lines = text.splitlines()
        total_lines = len(lines)
        start = max(1, args.start_line)
        end = max(start, min(args.end_line, total_lines if total_lines else 1))
        snippet = "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(start, end + 1) if idx <= total_lines)
        return ToolResult(
            ok=True,
            summary=f"تمت قراءة الأسطر {start}-{min(end, total_lines)} من {total_lines} ({target.name})",
            data={"path": str(target), "encoding": encoding, "total_lines": total_lines, "content": snippet},
        )

    def write_file(args: WriteFileArgs) -> ToolResult:
        target = _resolve_path(args.path)
        existed = target.exists()
        if existed and target.is_dir():
            return ToolResult(ok=False, summary=f"المسار مجلد وليس ملفاً: {target}", error="Target is a directory")

        backup_path: Path | None = None
        if existed:
            backup_path = store.backup_file(target)

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args.content, encoding="utf-8")

        if existed and backup_path is not None:
            store.record_undo(
                "overwrite",
                f"الكتابة فوق الملف {target.name}",
                {"path": str(target), "backup": str(backup_path)},
            )
            msg = f"تم تحديث الملف وحفظ نسخة احتياطية: {target}"
        else:
            store.record_undo("write_new", f"إنشاء الملف {target.name}", {"path": str(target)})
            msg = f"تم إنشاء الملف: {target}"

        return ToolResult(ok=True, summary=msg, data={"path": str(target), "bytes": len(args.content.encode("utf-8"))})

    def append_file(args: AppendFileArgs) -> ToolResult:
        target = _resolve_path(args.path)
        existed = target.exists()
        if existed and target.is_dir():
            return ToolResult(ok=False, summary=f"المسار مجلد وليس ملفاً: {target}", error="Target is a directory")

        backup_path: Path | None = None
        if existed:
            backup_path = store.backup_file(target)

        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(args.content)

        if existed and backup_path is not None:
            store.record_undo(
                "append",
                f"إضافة نص إلى الملف {target.name}",
                {"path": str(target), "backup": str(backup_path)},
            )
        else:
            store.record_undo("write_new", f"إنشاء الملف {target.name}", {"path": str(target)})

        return ToolResult(ok=True, summary=f"تمت الإضافة إلى الملف: {target}", data={"path": str(target)})

    def make_directory(args: MakeDirArgs) -> ToolResult:
        target = _resolve_path(args.path)
        existed = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        if not existed:
            store.record_undo("mkdir", f"إنشاء المجلد {target.name}", {"path": str(target)})
            return ToolResult(ok=True, summary=f"تم إنشاء المجلد: {target}", data={"path": str(target)})
        return ToolResult(ok=True, summary=f"المجلد موجود مسبقاً: {target}", data={"path": str(target)})

    def move_or_rename(args: MoveRenameArgs) -> ToolResult:
        src = _resolve_path(args.source)
        if not src.exists():
            return ToolResult(ok=False, summary=f"المصدر غير موجود: {src}", error="Source not found")
        dst = _resolve_path(args.destination)
        if dst.exists() and dst.is_dir():
            dst = _unique_destination(dst / src.name)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        store.record_undo(
            "move",
            f"نقل/إعادة تسمية {src.name} -> {dst.name}",
            {"src": str(src), "dst": str(dst)},
        )
        return ToolResult(
            ok=True,
            summary=f"تم نقل {src} إلى {dst}",
            data={"source": str(src), "destination": str(dst)},
        )

    def copy_path(args: CopyPathArgs) -> ToolResult:
        src = _resolve_path(args.source)
        if not src.exists():
            return ToolResult(ok=False, summary=f"المصدر غير موجود: {src}", error="Source not found")
        dst = _resolve_path(args.destination)
        if dst.exists() and dst.is_dir():
            dst = _unique_destination(dst / src.name)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)

        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

        store.record_undo("copy", f"نسخ {src.name} إلى {dst}", {"src": str(src), "dst": str(dst)})
        return ToolResult(
            ok=True,
            summary=f"تم نسخ {src} إلى {dst}",
            data={"source": str(src), "destination": str(dst)},
        )

    def delete_to_trash(args: TrashPathArgs) -> ToolResult:
        target = _resolve_path(args.path)
        if not target.exists():
            return ToolResult(ok=False, summary=f"المسار غير موجود: {target}", error="Path not found")
        send2trash(str(target))
        store.record_undo("trash", f"نقل إلى سلة المهملات: {target.name}", {"path": str(target)})
        return ToolResult(
            ok=True,
            summary=f"تم نقل العنصر بأمان إلى سلة المهملات: {target}",
            data={"path": str(target), "recycle_bin": True},
        )

    def organize_folder(args: OrganizeFolderArgs) -> ToolResult:
        root = _resolve_path(args.directory)
        if not root.exists() or not root.is_dir():
            return ToolResult(ok=False, summary=f"المجلد غير موجود: {root}", error="Directory not found")

        files = [p for p in sorted(root.iterdir(), key=lambda x: x.name.lower()) if p.is_file()]
        if not files:
            return ToolResult(ok=True, summary=f"لا توجد ملفات مباشرة لتنظيمها في {root}", data={"moved": 0})

        plan: list[dict[str, str]] = []
        counts: dict[str, int] = {}
        created_dirs: list[str] = []
        seen_new_dirs: set[str] = set()

        for file_path in files:
            category = _classify_extension(file_path.suffix)
            cat_dir = root / category
            counts[category] = counts.get(category, 0) + 1
            if not cat_dir.exists() and str(cat_dir) not in seen_new_dirs:
                seen_new_dirs.add(str(cat_dir))
                created_dirs.append(str(cat_dir))
            dest = _unique_destination(cat_dir / file_path.name)
            plan.append({"src": str(file_path), "dst": str(dest), "category": category})

        if args.dry_run:
            return ToolResult(
                ok=True,
                summary=f"معاينة فقط: سيتم تنظيم {len(plan)} ملف في {root}",
                data={"directory": str(root), "counts": counts, "moves": plan[:40]},
            )

        moves_done: list[dict[str, str]] = []
        for item in plan:
            dst = Path(item["dst"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(item["src"], str(dst))
            moves_done.append({"src": item["src"], "dst": str(dst)})

        store.record_undo(
            "batch",
            f"تنظيم المجلد {root.name} ({len(moves_done)} ملف)",
            {"directory": str(root), "moves": moves_done, "created_dirs": created_dirs},
        )
        return ToolResult(
            ok=True,
            summary=f"تم تنظيم {len(moves_done)} ملف في {root} داخل {len(counts)} فئات (يمكن التراجع بأمر undo).",
            data={"directory": str(root), "counts": counts, "moved": len(moves_done)},
        )

    registry.register(
        name="list_directory",
        description="List files and folders inside a directory with sizes and modified dates.",
        args_model=ListDirArgs,
        handler=list_directory,
    )
    registry.register(
        name="search_files",
        description="Search files recursively by glob name pattern, extension, or text content.",
        args_model=SearchFilesArgs,
        handler=search_files,
    )
    registry.register(
        name="read_file",
        description="Read a text file (UTF-8 or Arabic cp1256) with line numbers.",
        args_model=ReadFileArgs,
        handler=read_file,
    )
    registry.register(
        name="write_file",
        description="Create or overwrite a text file (automatically backs up overwritten files for undo).",
        args_model=WriteFileArgs,
        handler=write_file,
    )
    registry.register(
        name="append_file",
        description="Append text to the end of a file (backs up prior file for undo).",
        args_model=AppendFileArgs,
        handler=append_file,
    )
    registry.register(
        name="make_directory",
        description="Create a directory (and missing parent directories).",
        args_model=MakeDirArgs,
        handler=make_directory,
    )
    registry.register(
        name="move_or_rename",
        description="Move or rename a file or folder (recorded in undo log).",
        args_model=MoveRenameArgs,
        handler=move_or_rename,
    )
    registry.register(
        name="copy_path",
        description="Copy a file or folder to a destination (recorded in undo log).",
        args_model=CopyPathArgs,
        handler=copy_path,
    )
    registry.register(
        name="delete_to_trash",
        description="Move a file or folder safely to the Windows Recycle Bin.",
        args_model=TrashPathArgs,
        handler=delete_to_trash,
    )
    registry.register(
        name="organize_folder",
        description="Sort top-level files in a folder into Images/Documents/Videos/Audio/Archives/Code/Installers/Other (single-command undo).",
        args_model=OrganizeFolderArgs,
        handler=organize_folder,
    )
