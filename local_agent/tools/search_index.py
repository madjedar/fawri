"""Incremental local SQLite FTS5 search index (RAG-lite) supporting Arabic and English."""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from local_agent.config import AppConfig
from local_agent.tools import ToolRegistry, ToolResult

TEXT_EXTENSIONS = {
    ".txt", ".md", ".log", ".json", ".yaml", ".yml", ".xml", ".ini", ".cfg",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".sql", ".ps1", ".bat", ".sh",
    ".c", ".cpp", ".h", ".java", ".cs", ".go", ".rs", ".toml",
}
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build", "WinSxS"}
MAX_FILE_BYTES = 5_000_000
MAX_INDEX_CHARS = 40_000

_TOKEN_RE = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)


def _extract_file_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_EXTENSIONS:
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                return raw.decode(enc)[:MAX_INDEX_CHARS]
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")[:MAX_INDEX_CHARS]

    if ext == ".csv":
        raw = path.read_bytes()
        text = ""
        for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        rows = list(csv.reader(text.splitlines()))[:200]
        return "\n".join(" ".join(r) for r in rows)[:MAX_INDEX_CHARS]

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        chunks = [(page.extract_text() or "").strip() for page in reader.pages[:25]]
        return "\n".join(c for c in chunks if c)[:MAX_INDEX_CHARS]

    if ext == ".docx":
        from docx import Document

        doc = Document(str(path))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables[:10]:
            for row in table.rows[:50]:
                parts.append(" ".join(c.text.strip() for c in row.cells if c.text.strip()))
        return "\n".join(parts)[:MAX_INDEX_CHARS]

    if ext in {".xlsx", ".xlsm"}:
        import openpyxl

        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        try:
            parts: list[str] = []
            for sheet_name in wb.sheetnames[:5]:
                ws = wb[sheet_name]
                parts.append(sheet_name)
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 150:
                        break
                    line = " ".join(str(v) for v in row if v is not None)
                    if line:
                        parts.append(line)
            return "\n".join(parts)[:MAX_INDEX_CHARS]
        finally:
            wb.close()

    return ""


def _safe_fts_query(raw_query: str) -> str:
    tokens = _TOKEN_RE.findall(raw_query.strip())
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens[:8])


class LocalSearchIndex:
    """SQLite FTS5 persistent local document index."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS indexed_files (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    mtime REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
                    path UNINDEXED,
                    name,
                    content,
                    tokenize='unicode61'
                )
                """
            )

    def index_directory(self, directory: Path, *, max_files: int = 300) -> dict[str, Any]:
        indexed = 0
        skipped = 0
        errors = 0
        supported = TEXT_EXTENSIONS | {".csv", ".pdf", ".docx", ".xlsx", ".xlsm"}

        with self._connect() as conn:
            existing = {
                row["path"]: (row["size"], row["mtime"])
                for row in conn.execute("SELECT path, size, mtime FROM indexed_files")
            }

            visited = 0
            for root_path, dirnames, filenames in directory.walk(top_down=True):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                for fname in filenames:
                    if visited >= max_files:
                        break
                    fpath = root_path / fname
                    ext = fpath.suffix.lower()
                    if ext not in supported:
                        continue
                    visited += 1
                    try:
                        st = fpath.stat()
                    except OSError:
                        errors += 1
                        continue
                    if st.st_size > MAX_FILE_BYTES or st.st_size == 0:
                        skipped += 1
                        continue
                    key = str(fpath.resolve())
                    prev = existing.get(key)
                    if prev and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 0.5:
                        skipped += 1
                        continue
                    try:
                        content = _extract_file_text(fpath)
                        if not content.strip():
                            skipped += 1
                            continue
                        conn.execute("DELETE FROM docs_fts WHERE path = ?", (key,))
                        conn.execute(
                            "INSERT INTO docs_fts (path, name, content) VALUES (?, ?, ?)",
                            (key, fpath.name, content),
                        )
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO indexed_files (path, name, ext, size, mtime)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (key, fpath.name, ext, st.st_size, st.st_mtime),
                        )
                        indexed += 1
                    except Exception:
                        errors += 1
                if visited >= max_files:
                    break

            total = int(conn.execute("SELECT COUNT(*) FROM indexed_files").fetchone()[0])

        return {
            "directory": str(directory),
            "indexed": indexed,
            "skipped_unchanged": skipped,
            "errors": errors,
            "total_indexed": total,
        }

    def search(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        fts_q = _safe_fts_query(query)
        if not fts_q:
            return []
        with self._connect() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT path, name, snippet(docs_fts, 2, '[', ']', '…', 18) AS snippet, bm25(docs_fts) AS rank
                    FROM docs_fts
                    WHERE docs_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_q, max(1, min(limit, 50))),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
        return [
            {"path": row["path"], "name": row["name"], "snippet": row["snippet"], "score": round(-float(row["rank"]), 2)}
            for row in rows
        ]

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM indexed_files").fetchone()[0])
            ext_rows = conn.execute(
                "SELECT ext, COUNT(*) AS cnt FROM indexed_files GROUP BY ext ORDER BY cnt DESC LIMIT 10"
            ).fetchall()
        size_kb = round(self.db_path.stat().st_size / 1024.0, 1) if self.db_path.exists() else 0.0
        return {
            "db_path": str(self.db_path),
            "db_size_kb": size_kb,
            "total_files": total,
            "by_extension": {r["ext"]: int(r["cnt"]) for r in ext_rows},
        }


class IndexFolderArgs(BaseModel):
    directory: str = Field(description="Folder path to index recursively.")
    max_files: int = Field(default=300, ge=10, le=5000)


class SearchIndexArgs(BaseModel):
    query: str = Field(description="Arabic or English keywords to search inside indexed files.")
    limit: int = Field(default=10, ge=1, le=50)


class EmptyIndexArgs(BaseModel):
    pass


def register_search_index_tools(registry: ToolRegistry, config: AppConfig) -> LocalSearchIndex:
    """Register local SQLite FTS5 indexing & instant search tools."""
    index = LocalSearchIndex(config.storage_dir() / "search_index.db")

    def index_folder(args: IndexFolderArgs) -> ToolResult:
        root = Path(args.directory).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            return ToolResult(ok=False, summary=f"المجلد غير موجود: {root}", error="Directory not found")
        stats = index.index_directory(root, max_files=args.max_files)
        return ToolResult(
            ok=True,
            summary=(
                f"تمت فهرسة {stats['indexed']} ملف جديد/محدّث "
                f"(تُخطي {stats['skipped_unchanged']} غير متغير | الإجمالي: {stats['total_indexed']})."
            ),
            data=stats,
        )

    def search_index(args: SearchIndexArgs) -> ToolResult:
        matches = index.search(args.query, limit=args.limit)
        if not matches:
            return ToolResult(
                ok=True,
                summary=f"لا توجد نتائج في الفهرس لـ '{args.query}'. يمكنك تشغيل index_folder أولاً.",
                data={"query": args.query, "matches": []},
            )
        return ToolResult(
            ok=True,
            summary=f"تم العثور على {len(matches)} نتيجة فورية لـ '{args.query}'.",
            data={"query": args.query, "matches": matches},
        )

    def index_stats(_args: EmptyIndexArgs) -> ToolResult:
        st = index.stats()
        return ToolResult(
            ok=True,
            summary=f"الفهرس يحتوي على {st['total_files']} ملف ({st['db_size_kb']} KB).",
            data=st,
        )

    registry.register(
        name="index_folder",
        description="Index text/PDF/DOCX/XLSX/CSV/code files in a folder into local SQLite FTS5 for instant search.",
        args_model=IndexFolderArgs,
        handler=index_folder,
    )
    registry.register(
        name="search_index",
        description="Instant full-text search across previously indexed local files (Arabic & English).",
        args_model=SearchIndexArgs,
        handler=search_index,
    )
    registry.register(
        name="index_stats",
        description="Show total indexed files and database size for the local search index.",
        args_model=EmptyIndexArgs,
        handler=index_stats,
    )
    return index
