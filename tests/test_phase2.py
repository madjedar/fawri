"""Phase 2 tests: fast-path, tool router, PDF/DOCX/XLSX/CSV tools, and 1-step shortcut."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_agent.agent import LocalAgent
from local_agent.config import AppConfig
from local_agent.fast_path import match_fast_path
from local_agent.cloud_client import ChatResponse, ParsedToolCall
from local_agent.router import is_multi_step_prompt, select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry


@pytest.fixture()
def env2(tmp_path: Path):
    data_dir = tmp_path / "data"
    work_dir = tmp_path / "work"
    work_dir.mkdir(parents=True)
    cfg = AppConfig(data_dir=str(data_dir))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    registry = build_default_registry(store, cfg)
    return cfg, store, registry, work_dir


def test_fast_path_matches_simple_orders_and_skips_complex():
    m1 = match_fast_path("open calculator")
    assert m1 is not None and m1.tool == "open_app_or_path" and m1.args["target"] == "calc"

    m2 = match_fast_path("افتح الحاسبة")
    assert m2 is not None and m2.tool == "open_app_or_path" and m2.args["target"] == "calc" and m2.arabic

    m3 = match_fast_path("حالة الرام")
    assert m3 is not None and m3.tool == "system_info"

    m4 = match_fast_path("list files on my Desktop")
    assert m4 is not None and m4.tool == "list_directory" and m4.args["path"].endswith("Desktop")

    m5 = match_fast_path("نظم التنزيلات معاينة")
    assert m5 is not None and m5.tool == "organize_folder" and m5.args["dry_run"] is True

    # Complex / multi-step orders must go to the LLM, not fast-path.
    assert match_fast_path("open notepad and write a summary report") is None
    assert match_fast_path("لخص ملف pdf على سطح المكتب") is None
    assert match_fast_path("what is the ram usage?") is None


def test_tool_router_shrinks_tool_count(env2):
    _cfg, _store, registry, _work = env2
    all_names = registry.names()
    assert len(all_names) == 39

    pdf_tools = select_tools_for_prompt("لخص ملف PDF هذا", all_names)
    assert "read_pdf" in pdf_tools
    assert len(pdf_tools) <= 8

    app_tools = select_tools_for_prompt("افتح تطبيق الرسام", all_names)
    assert "open_app_or_path" in app_tools
    assert len(app_tools) <= 7

    assert is_multi_step_prompt("أولاً ابحث عن الملف ثم أنشئ تقريراً")
    assert not is_multi_step_prompt("open notepad")


def test_pdf_create_and_read_bilingual(env2):
    _cfg, store, registry, work_dir = env2
    pdf_path = work_dir / "تقرير.pdf"

    res_create = registry.execute(
        "create_pdf",
        {
            "path": str(pdf_path),
            "title": "تقرير الأداء الشهري",
            "content": "هذا ملخص سريع للنتائج.\nTotal sales: 4200 USD",
        },
    )
    assert res_create.ok and pdf_path.exists()

    res_read = registry.execute("read_pdf", {"path": str(pdf_path), "start_page": 1, "end_page": 3})
    assert res_read.ok
    assert res_read.data["total_pages"] == 1
    assert "4200 USD" in res_read.data["text"]

    # Undo moves created PDF to Recycle Bin (verify undo entry exists)
    assert store.undo_count() == 1


def test_docx_create_and_read_bilingual(env2):
    _cfg, _store, registry, work_dir = env2
    docx_path = work_dir / "report.docx"

    res_create = registry.execute(
        "create_docx",
        {
            "path": str(docx_path),
            "title": "خطة المشروع",
            "paragraphs": ["هذا مستند Word تجريبي تم إنشاؤه محلياً."],
            "bullets": ["المرحلة الأولى مكتملة", "المرحلة الثانية قيد الاختبار"],
            "table_headers": ["Item", "Status"],
            "table_rows": [["FastPath", "Done"], ["Docs", "Done"]],
        },
    )
    assert res_create.ok and docx_path.exists()

    res_read = registry.execute("read_docx", {"path": str(docx_path)})
    assert res_read.ok
    assert "خطة المشروع" in res_read.data["text"]
    assert "FastPath" in res_read.data["text"]


def test_spreadsheet_xlsx_and_csv_roundtrip(env2):
    _cfg, _store, registry, work_dir = env2
    xlsx_path = work_dir / "sales.xlsx"
    csv_path = work_dir / "sales.csv"

    r1 = registry.execute(
        "create_spreadsheet",
        {
            "path": str(xlsx_path),
            "headers": ["المنتج", "السعر"],
            "rows": [["لابتوب", 950], ["ماوس", 25]],
            "sheet_name": "المبيعات",
        },
    )
    assert r1.ok and xlsx_path.exists()

    r1_read = registry.execute("read_spreadsheet", {"path": str(xlsx_path)})
    assert r1_read.ok
    assert r1_read.data["sheet"] == "المبيعات"
    assert r1_read.data["rows"][1] == ["لابتوب", "950"]

    r2 = registry.execute(
        "create_spreadsheet",
        {
            "path": str(csv_path),
            "headers": ["Name", "Score"],
            "rows": [["Ali", 98], ["Sara", 95]],
        },
    )
    assert r2.ok and csv_path.exists()

    r2_read = registry.execute("read_spreadsheet", {"path": str(csv_path)})
    assert r2_read.ok
    assert r2_read.data["rows"][1] == ["Ali", "98"]


def test_agent_fast_path_bypasses_llm_completely(env2):
    cfg, store, registry, _work = env2

    class ExplodingClient:
        def chat(self, **_kwargs):
            raise AssertionError("LLM should NOT be called on fast-path command!")

    agent = LocalAgent(cfg, client=ExplodingClient(), store=store, registry=registry)
    res = agent.run_prompt("حالة الرام")
    assert res.error is None
    assert res.engine == "fast-path"
    assert res.steps == 1
    assert "GB" in res.final_text
    assert res.elapsed_sec < 10.0


def test_agent_skips_second_llm_step_for_single_action_tool(env2):
    cfg, store, registry, work_dir = env2
    (work_dir / "a.png").write_bytes(b"img")

    class OneCallClient:
        def __init__(self):
            self.calls = 0

        def chat(self, **_kwargs):
            self.calls += 1
            if self.calls > 1:
                raise AssertionError("Should skip 2nd LLM round-trip for completed organize_folder!")
            return ChatResponse(
                content="",
                tool_calls=[ParsedToolCall(name="organize_folder", arguments={"directory": str(work_dir), "dry_run": True})],
                model="mock",
            )

    cfg.fast_path_enabled = False
    agent = LocalAgent(cfg, client=OneCallClient(), store=store, registry=registry)
    res = agent.run_prompt(f"sort folder {work_dir} preview")
    assert res.error is None
    assert res.engine == "gemini-1step"
    assert res.steps == 1
    assert "Images" in res.final_text


def test_agent_streams_lines_without_duplicate_panel(env2):
    cfg, store, registry, _work = env2

    class StreamingClient:
        def chat(self, *, on_token=None, **_kwargs):
            assert on_token is not None
            on_token("First line of reply\n")
            on_token("Second line of reply")
            return ChatResponse(
                content="First line of reply\nSecond line of reply",
                tool_calls=[],
                model="mock",
            )

    events = []
    agent = LocalAgent(cfg, client=StreamingClient(), store=store, registry=registry)
    res = agent.run_prompt("tell me a short story", on_event=events.append)
    assert res.error is None
    assert any(e.type == "stream_start" for e in events)
    streamed_lines = [e.data["text"] for e in events if e.type == "stream_line"]
    assert streamed_lines == ["First line of reply", "Second line of reply"]
    msg_evts = [e for e in events if e.type == "assistant_message"]
    assert msg_evts[0].data["streamed"] is True
