"""Tests for all 16 new zero-cost local Windows power, media/PDF, archive, and utility tools."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pypdf import PdfWriter

from local_agent.config import AppConfig
from local_agent.fast_path import match_fast_path
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry
from local_agent.tools.quick_utils import safe_calculate


def _reg(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    return build_default_registry(store, cfg)


def test_all_61_tools_registered(tmp_path: Path) -> None:
    names = _reg(tmp_path).names()
    assert len(names) == 61
    for t in (
        "manage_window",
        "control_network",
        "manage_power",
        "open_windows_setting",
        "local_timer",
        "clean_temp_files",
        "manage_packages",
        "check_startup_and_processes",
        "convert_or_resize_image",
        "pdf_utility",
        "archive_tool",
        "media_ffmpeg",
        "hash_or_find_duplicates",
        "send_notification",
        "text_transform",
        "calculate_math",
    ):
        assert t in names


def test_power_pack_fast_paths_ar_and_en() -> None:
    cases = [
        ("maximize", "manage_window", {"action": "maximize"}),
        ("كبر النافذة", "manage_window", {"action": "maximize"}),
        ("snap left", "manage_window", {"action": "snap_left"}),
        ("حط النافذة يمين", "manage_window", {"action": "snap_right"}),
        ("flush dns", "control_network", {"action": "flush_dns"}),
        ("cancel shutdown", "manage_power", {"action": "cancel_shutdown"}),
        ("power plan", "manage_power", {"action": "get_plan"}),
        ("clean temp preview", "clean_temp_files", {"dry_run": True}),
        ("check app updates", "manage_packages", {"action": "list_upgradable"}),
        ("startup apps", "check_startup_and_processes", {"action": "list_startup"}),
        ("timer 5 minutes", "local_timer", {"action": "start", "seconds": 300}),
        ("مؤقت 10 ثواني", "local_timer", {"action": "start", "seconds": 10}),
        ("cancel timers", "local_timer", {"action": "cancel"}),
        ("open bluetooth settings", "open_windows_setting", {"page": "bluetooth"}),
        ("افتح اعدادات الصوت", "open_windows_setting", {"page": "sound"}),
        ("calc 250*4", "calculate_math", {"expression": "250*4"}),
        ("احسب 1500/3", "calculate_math", {"expression": "1500/3"}),
    ]
    for prompt, expected_tool, expected_args in cases:
        m = match_fast_path(prompt)
        assert m is not None, f"No match for {prompt!r}"
        assert m.tool == expected_tool, f"Wrong tool for {prompt!r}: {m.tool}"
        assert m.args == expected_args, f"Wrong args for {prompt!r}: {m.args}"


def test_safe_math_and_text_transform(tmp_path: Path) -> None:
    reg = _reg(tmp_path)
    assert safe_calculate("(2500 * 1.19) / 10") == 297.5
    assert safe_calculate("sqrt(144) + 2^3") == 20
    assert reg.execute("calculate_math", {"expression": "__import__('os').system('echo hi')"}).ok is False

    assert reg.execute("text_transform", {"action": "count", "text": "hello world\nمرحبا"}).data["words"] == 3
    assert reg.execute("text_transform", {"action": "dedupe_lines", "text": "a\nb\na\nc"}).data["result"] == "a\nb\nc"
    b64 = reg.execute("text_transform", {"action": "base64_encode", "text": "فوري"}).data["result"]
    assert reg.execute("text_transform", {"action": "base64_decode", "text": b64}).data["result"] == "فوري"
    assert '"a": 1' in reg.execute("text_transform", {"action": "json_format", "text": '{"a":1}'}).data["result"]


def test_image_pdf_archive_and_duplicates(tmp_path: Path) -> None:
    reg = _reg(tmp_path)

    # Image convert & resize
    src_img = tmp_path / "sample.png"
    Image.new("RGBA", (400, 200), (20, 120, 200, 255)).save(src_img)
    r_img = reg.execute(
        "convert_or_resize_image",
        {"input_path": str(src_img), "output_format": "jpg", "max_size": 200, "grayscale": True},
    )
    assert r_img.ok is True
    assert Path(r_img.data["path"]).exists()
    assert r_img.data["width"] == 200 and r_img.data["height"] == 100

    # PDF merge / info / extract / split
    p1, p2 = tmp_path / "a.pdf", tmp_path / "b.pdf"
    for p in (p1, p2):
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with p.open("wb") as fh:
            w.write(fh)
    merged = tmp_path / "merged.pdf"
    assert reg.execute("pdf_utility", {"action": "merge", "inputs": [str(p1), str(p2)], "output_path": str(merged)}).data["pages"] == 2
    assert reg.execute("pdf_utility", {"action": "info", "inputs": [str(merged)]}).data["pages"] == 2
    extracted = tmp_path / "one.pdf"
    assert reg.execute("pdf_utility", {"action": "extract_pages", "inputs": [str(merged)], "pages": "2", "output_path": str(extracted)}).data["pages"] == 1
    assert reg.execute("pdf_utility", {"action": "split", "inputs": [str(merged)], "output_path": str(tmp_path / "pages")}).data["count"] == 2

    # Archive compress / list / safe extract + zip-slip block
    folder = tmp_path / "pack"
    folder.mkdir()
    (folder / "hello.txt").write_text("hi", encoding="utf-8")
    zip_path = tmp_path / "pack.zip"
    assert reg.execute("archive_tool", {"action": "compress", "source": str(folder), "destination": str(zip_path)}).ok is True
    assert "hello.txt" in reg.execute("archive_tool", {"action": "list", "source": str(zip_path)}).data["entries"]
    out_dir = tmp_path / "unzipped"
    assert reg.execute("archive_tool", {"action": "extract", "source": str(zip_path), "destination": str(out_dir)}).ok is True
    assert (out_dir / "hello.txt").read_text(encoding="utf-8") == "hi"

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside.txt", "bad")
    assert reg.execute("archive_tool", {"action": "extract", "source": str(evil_zip), "destination": str(tmp_path / "safe")}).ok is False

    # Duplicates & hash
    dup_dir = tmp_path / "dups"
    dup_dir.mkdir()
    (dup_dir / "x.bin").write_bytes(b"SAME" * 100)
    (dup_dir / "y.bin").write_bytes(b"SAME" * 100)
    (dup_dir / "z.bin").write_bytes(b"DIFF" * 50)
    h = reg.execute("hash_or_find_duplicates", {"action": "hash_file", "path": str(dup_dir / "x.bin")})
    assert h.ok is True and len(h.data["hash"]) == 64
    dups = reg.execute("hash_or_find_duplicates", {"action": "find_duplicates", "path": str(dup_dir)})
    assert dups.ok is True and len(dups.data["groups"]) == 1


def test_timers_temp_clean_and_settings(tmp_path: Path) -> None:
    reg = _reg(tmp_path)

    t_start = reg.execute("local_timer", {"action": "start", "seconds": 120, "label": "Tea"})
    assert t_start.ok is True
    t_list = reg.execute("local_timer", {"action": "list"})
    assert any(item["label"] == "Tea" for item in t_list.data["timers"])
    assert reg.execute("local_timer", {"action": "cancel"}).ok is True

    fake_tmp = tmp_path / "tempdir"
    fake_tmp.mkdir()
    old_file = fake_tmp / "stale.tmp"
    old_file.write_bytes(b"x" * 2048)
    os.utime(old_file, (0, 0))
    with patch.dict(os.environ, {"TEMP": str(fake_tmp)}):
        prev = reg.execute("clean_temp_files", {"dry_run": True, "min_age_hours": 1})
        assert prev.ok is True and prev.data["files"] == 1 and old_file.exists()
        cleaned = reg.execute("clean_temp_files", {"dry_run": False, "min_age_hours": 1})
        assert cleaned.ok is True and cleaned.data["deleted"] == 1 and not old_file.exists()

    with patch("local_agent.tools.win_power.os.startfile") as mock_open:
        assert reg.execute("open_windows_setting", {"page": "bluetooth"}).ok is True
        mock_open.assert_called_once_with("ms-settings:bluetooth")
