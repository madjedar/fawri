"""Tests for list_installed_apps, uninstall_app, and AR/EN uninstall routing."""

from __future__ import annotations

from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from local_agent.config import AppConfig
from local_agent.router import select_tools_for_prompt
from local_agent.safety import UndoStore
from local_agent.tools import build_default_registry
from local_agent.tools.system import _match_installed_app


def _make_reg(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    store = UndoStore(cfg.history_dir(), cfg.backups_dir())
    return build_default_registry(store, cfg)


def test_uninstall_routing_ar_and_en(tmp_path: Path):
    reg = _make_reg(tmp_path)
    names = reg.names()
    for prompt in (
        "uninstall CapCut",
        "delete app Spotify",
        "delete chrome",
        "delete google chrome",
        "remove the program Discord",
        "احذف تطبيق كاب كات",
        "احذف كروم",
        "إلغاء تثبيت البرنامج",
        "list installed apps",
    ):
        picked = select_tools_for_prompt(prompt, names)
        assert "uninstall_app" in picked, f"Failed for {prompt!r}: {picked}"
        assert "list_installed_apps" in picked


def test_open_app_blocks_shell_and_msiexec_misuse(tmp_path: Path):
    reg = _make_reg(tmp_path)
    for bad in ("powershell.exe", "msiexec.exe", "taskkill"):
        res = reg.execute("open_app_or_path", {"target": bad, "args": "/x {fake}"})
        assert not res.ok
        assert "uninstall_app" in (res.error or "")


def test_match_installed_app_prefers_registry_and_fuzzy():
    sample = [
        {"name": "CapCut", "source": "registry", "version": "4.0", "publisher": "", "uninstall_string": "u.exe", "quiet_uninstall_string": "", "package_full_name": ""},
        {"name": "Microsoft.Clipchamp", "source": "store", "version": "1.0", "publisher": "", "uninstall_string": "", "quiet_uninstall_string": "", "package_full_name": "Microsoft.Clipchamp_1.0"},
    ]
    assert _match_installed_app("capcut", sample)["name"] == "CapCut"
    assert _match_installed_app("capct", sample)["name"] == "CapCut"
    assert _match_installed_app("clipchamp", sample)["source"] == "store"


def test_uninstall_fast_path_and_typos():
    from local_agent.fast_path import match_fast_path

    for prompt, expected in (
        ("uninstall chrome", "Google Chrome"),
        ("unistal google chrome", "Google Chrome"),
        ("delete chrome", "Google Chrome"),
        ("احذف كروم", "Google Chrome"),
        ("no i mean unistal difinetly the main app and program of google chrome", "Google Chrome"),
        ("uninstall capcut", "CapCut"),
    ):
        fp = match_fast_path(prompt)
        assert fp is not None, f"Expected fast-path for {prompt!r}"
        assert fp.tool == "uninstall_app"
        assert fp.args["app_name"] == expected

    # File paths must NOT trigger app uninstall fast-path
    assert match_fast_path("delete C:\\temp\\chrome.txt") is None


def test_uninstall_store_and_registry_flows(tmp_path: Path):
    reg = _make_reg(tmp_path)
    fake_apps = [
        {
            "name": "DemoApp",
            "version": "1.0",
            "publisher": "Test",
            "uninstall_string": "MsiExec.exe /I{1234-5678}",
            "quiet_uninstall_string": "",
            "package_full_name": "",
            "source": "registry",
        },
        {
            "name": "DemoStore",
            "version": "2.0",
            "publisher": "Store",
            "uninstall_string": "",
            "quiet_uninstall_string": "",
            "package_full_name": "DemoStore_2.0_x64__abc",
            "source": "store",
        },
    ]

    with patch("local_agent.tools.system._query_installed_apps", return_value=fake_apps):
        # 1) Listing
        listed = reg.execute("list_installed_apps", {"query": "demo"})
        assert listed.ok and listed.data["count"] == 2

    # 2) Store Appx uninstall (verified removed on re-query)
    with (
        patch("local_agent.tools.system._query_installed_apps", side_effect=[fake_apps, []]),
        patch("local_agent.tools.system.subprocess.run", return_value=CompletedProcess([], 0, "", "")) as mock_run,
    ):
        res = reg.execute("uninstall_app", {"app_name": "DemoStore"})
        assert res.ok and res.data["method"] == "appx" and res.data["verified"] is True
        assert "Remove-AppxPackage" in " ".join(mock_run.call_args.args[0])

    # 3) Registry MSI wizard launch (/I -> /X via official Windows UAC prompt; verified=False honestly)
    with (
        patch("local_agent.tools.system._query_installed_apps", return_value=fake_apps),
        patch("local_agent.tools.system.ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac,
    ):
        res = reg.execute("uninstall_app", {"app_name": "DemoApp"})
        assert res.ok and res.data["method"] == "uninstaller_launched" and res.data["verified"] is False
        assert res.data["uac_requested"] is True
        assert "/X{1234-5678}" in res.data["command"]
        assert mock_uac.call_args.args[1] == "runas"
