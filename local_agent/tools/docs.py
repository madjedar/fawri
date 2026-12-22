"""Rich offline document tools: PDF, Word (.docx), Excel (.xlsx), and CSV."""

from __future__ import annotations

import csv
import textwrap
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from local_agent.bidi import has_arabic
from local_agent.safety import UndoStore
from local_agent.tools import ToolRegistry, ToolResult


def _resolve(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


def _record_doc_write(store: UndoStore, target: Path, existed: bool, backup: Path | None, label: str) -> None:
    if existed and backup is not None:
        store.record_undo("overwrite", f"تحديث {label}: {target.name}", {"path": str(target), "backup": str(backup)})
    else:
        store.record_undo("write_new", f"إنشاء {label}: {target.name}", {"path": str(target)})


def _find_arabic_ttf() -> Path | None:
    candidates = [
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/tahoma.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def _shape_pdf_line(line: str) -> str:
    if not has_arabic(line):
        return line
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display

        reshaped = arabic_reshaper.reshape(line)
        return str(get_display(reshaped, base_dir="R"))
    except Exception:
        return line


def _read_csv_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


class ReadPdfArgs(BaseModel):
    path: str = Field(description="Path to PDF file.")
    start_page: int = Field(default=1, ge=1)
    end_page: int = Field(default=10, ge=1, le=200)


class CreatePdfArgs(BaseModel):
    path: str = Field(description="Output .pdf path.")
    title: str = Field(description="Document title.")
    content: str = Field(description="Body text (supports Arabic and English).")


class ReadDocxArgs(BaseModel):
    path: str = Field(description="Path to .docx Word file.")
    max_chars: int = Field(default=4000, ge=200, le=20000)


class CreateDocxArgs(BaseModel):
    path: str = Field(description="Output .docx path.")
    title: str = Field(description="Document heading.")
    paragraphs: list[str] = Field(default_factory=list, description="Body paragraphs.")
    bullets: list[str] = Field(default_factory=list, description="Optional bullet items.")
    table_headers: list[str] = Field(default_factory=list, description="Optional table column headers.")
    table_rows: list[list[str]] = Field(default_factory=list, description="Optional table data rows.")


class ReadSpreadsheetArgs(BaseModel):
    path: str = Field(description="Path to .xlsx or .csv file.")
    sheet_name: str | None = Field(default=None, description="Sheet name for .xlsx (defaults to first sheet).")
    max_rows: int = Field(default=50, ge=1, le=500)


class CreateSpreadsheetArgs(BaseModel):
    path: str = Field(description="Output .xlsx or .csv path.")
    headers: list[str] = Field(description="Column headers.")
    rows: list[list[Any]] = Field(default_factory=list, description="Row values.")
    sheet_name: str = Field(default="Sheet1", description="Sheet name (for .xlsx).")


def register_doc_tools(registry: ToolRegistry, store: UndoStore) -> None:
    """Register PDF, Word, Excel, and CSV read/create tools."""

    def read_pdf(args: ReadPdfArgs) -> ToolResult:
        from pypdf import PdfReader

        target = _resolve(args.path)
        if not target.exists() or not target.is_file():
            return ToolResult(ok=False, summary=f"ملف PDF غير موجود: {target}", error="File not found")

        reader = PdfReader(str(target))
        total_pages = len(reader.pages)
        start_idx = max(0, args.start_page - 1)
        end_idx = min(total_pages, args.end_page)
        chunks: list[str] = []
        for idx in range(start_idx, end_idx):
            txt = (reader.pages[idx].extract_text() or "").strip()
            if txt:
                chunks.append(f"--- Page {idx + 1} ---\n{txt}")
        combined = "\n\n".join(chunks)
        return ToolResult(
            ok=True,
            summary=f"تمت قراءة صفحات {args.start_page}-{end_idx} من أصل {total_pages} ({target.name})",
            data={"path": str(target), "total_pages": total_pages, "text": combined[:5000]},
        )

    def create_pdf(args: CreatePdfArgs) -> ToolResult:
        from fpdf import FPDF

        target = _resolve(args.path)
        if target.suffix.lower() != ".pdf":
            target = target.with_suffix(".pdf")
        existed = target.exists()
        backup = store.backup_file(target) if existed else None
        target.parent.mkdir(parents=True, exist_ok=True)

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        ttf = _find_arabic_ttf()
        if ttf is not None:
            pdf.add_font("UniFont", style="", fname=str(ttf))
            font_name = "UniFont"
        else:
            font_name = "Helvetica"

        title_is_ar = has_arabic(args.title)
        pdf.set_font(font_name, size=18)
        pdf.cell(0, 12, text=_shape_pdf_line(args.title), align="R" if title_is_ar else "L", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

        pdf.set_font(font_name, size=12)
        for para in args.content.splitlines():
            if not para.strip():
                pdf.ln(5)
                continue
            is_ar = has_arabic(para)
            wrapped = textwrap.wrap(para, width=78, break_long_words=False, break_on_hyphens=False) or [para]
            for line in wrapped:
                pdf.cell(0, 8, text=_shape_pdf_line(line), align="R" if is_ar else "L", new_x="LMARGIN", new_y="NEXT")

        pdf.output(str(target))
        _record_doc_write(store, target, existed, backup, "ملف PDF")
        return ToolResult(ok=True, summary=f"تم إنشاء ملف PDF: {target}", data={"path": str(target)})

    def read_docx(args: ReadDocxArgs) -> ToolResult:
        from docx import Document

        target = _resolve(args.path)
        if not target.exists() or not target.is_file():
            return ToolResult(ok=False, summary=f"ملف Word غير موجود: {target}", error="File not found")

        doc = Document(str(target))
        parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for t_idx, table in enumerate(doc.tables, start=1):
            rows_txt = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
            if rows_txt:
                parts.append(f"[Table {t_idx}]\n" + "\n".join(rows_txt))
        full = "\n".join(parts)
        return ToolResult(
            ok=True,
            summary=f"تمت قراءة مستند Word ({len(doc.paragraphs)} فقرة، {len(doc.tables)} جدول): {target.name}",
            data={"path": str(target), "text": full[: args.max_chars]},
        )

    def create_docx(args: CreateDocxArgs) -> ToolResult:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement

        def _maybe_rtl(paragraph: Any, text: str) -> None:
            if not has_arabic(text):
                return
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            pPr = paragraph._p.get_or_add_pPr()
            bidi_el = OxmlElement("w:bidi")
            pPr.append(bidi_el)

        target = _resolve(args.path)
        if target.suffix.lower() != ".docx":
            target = target.with_suffix(".docx")
        existed = target.exists()
        backup = store.backup_file(target) if existed else None
        target.parent.mkdir(parents=True, exist_ok=True)

        doc = Document()
        h = doc.add_heading(args.title, level=1)
        _maybe_rtl(h, args.title)

        for p_text in args.paragraphs:
            p = doc.add_paragraph(p_text)
            _maybe_rtl(p, p_text)

        for b_text in args.bullets:
            p = doc.add_paragraph(b_text, style="List Bullet")
            _maybe_rtl(p, b_text)

        if args.table_headers or args.table_rows:
            cols = len(args.table_headers) if args.table_headers else max((len(r) for r in args.table_rows), default=0)
            if cols > 0:
                table = doc.add_table(rows=0, cols=cols)
                table.style = "Table Grid"
                if args.table_headers:
                    row_cells = table.add_row().cells
                    for idx, val in enumerate(args.table_headers[:cols]):
                        row_cells[idx].text = str(val)
                for r in args.table_rows:
                    row_cells = table.add_row().cells
                    for idx, val in enumerate(r[:cols]):
                        row_cells[idx].text = str(val)

        doc.save(str(target))
        _record_doc_write(store, target, existed, backup, "مستند Word")
        return ToolResult(ok=True, summary=f"تم إنشاء مستند Word: {target}", data={"path": str(target)})

    def read_spreadsheet(args: ReadSpreadsheetArgs) -> ToolResult:
        target = _resolve(args.path)
        if not target.exists() or not target.is_file():
            return ToolResult(ok=False, summary=f"ملف الجدول غير موجود: {target}", error="File not found")

        ext = target.suffix.lower()
        if ext == ".csv":
            text, encoding = _read_csv_text(target)
            reader = list(csv.reader(text.splitlines()))
            rows = reader[: args.max_rows]
            return ToolResult(
                ok=True,
                summary=f"تمت قراءة {len(rows)} صف من {len(reader)} ({target.name})",
                data={"path": str(target), "encoding": encoding, "total_rows": len(reader), "rows": rows},
            )

        if ext in {".xlsx", ".xlsm"}:
            import openpyxl

            wb = openpyxl.load_workbook(str(target), read_only=True, data_only=True)
            try:
                sheet_names = list(wb.sheetnames)
                chosen = args.sheet_name if args.sheet_name in sheet_names else sheet_names[0]
                ws = wb[chosen]
                rows: list[list[Any]] = []
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= args.max_rows:
                        break
                    rows.append(["" if v is None else str(v) for v in row])
                return ToolResult(
                    ok=True,
                    summary=f"تمت قراءة {len(rows)} صف من ورقة '{chosen}' ({target.name})",
                    data={"path": str(target), "sheets": sheet_names, "sheet": chosen, "rows": rows},
                )
            finally:
                wb.close()

        return ToolResult(ok=False, summary=f"صيغة غير مدعومة: {ext} (يدعم .xlsx و .csv)", error="Unsupported format")

    def create_spreadsheet(args: CreateSpreadsheetArgs) -> ToolResult:
        target = _resolve(args.path)
        ext = target.suffix.lower()
        if ext not in {".xlsx", ".csv"}:
            target = target.with_suffix(".xlsx")
            ext = ".xlsx"

        existed = target.exists()
        backup = store.backup_file(target) if existed else None
        target.parent.mkdir(parents=True, exist_ok=True)

        if ext == ".csv":
            with target.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                if args.headers:
                    writer.writerow(args.headers)
                for row in args.rows:
                    writer.writerow(row)
            label = "ملف CSV"
        else:
            import openpyxl

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = args.sheet_name[:31] or "Sheet1"
            if args.headers:
                ws.append(args.headers)
            for row in args.rows:
                ws.append(row)
            wb.save(str(target))
            label = "ملف Excel"

        _record_doc_write(store, target, existed, backup, label)
        return ToolResult(
            ok=True,
            summary=f"تم إنشاء {label}: {target} ({len(args.rows)} صف)",
            data={"path": str(target), "rows": len(args.rows)},
        )

    registry.register(
        name="read_pdf",
        description="Extract text from a PDF file by page range.",
        args_model=ReadPdfArgs,
        handler=read_pdf,
    )
    registry.register(
        name="create_pdf",
        description="Create a PDF file (Arabic & English supported).",
        args_model=CreatePdfArgs,
        handler=create_pdf,
    )
    registry.register(
        name="read_docx",
        description="Read text and tables from a Word .docx file.",
        args_model=ReadDocxArgs,
        handler=read_docx,
    )
    registry.register(
        name="create_docx",
        description="Create a Word .docx report with headings, bullets, and optional table.",
        args_model=CreateDocxArgs,
        handler=create_docx,
    )
    registry.register(
        name="read_spreadsheet",
        description="Read rows from an Excel (.xlsx) or CSV file.",
        args_model=ReadSpreadsheetArgs,
        handler=read_spreadsheet,
    )
    registry.register(
        name="create_spreadsheet",
        description="Create an Excel (.xlsx) or CSV file from headers and rows.",
        args_model=CreateSpreadsheetArgs,
        handler=create_spreadsheet,
    )
