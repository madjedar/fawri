"""Unit and API tests for the Fawri lightweight auto-update checker."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from local_agent.config import AppConfig
from local_agent.server import create_app
from local_agent.updater import (
    DEFAULT_FALLBACK_DOWNLOAD_URL,
    check_for_updates,
    dismiss_update,
    get_cached_update_status,
    is_newer_version,
    is_safe_download_url,
    open_download_url,
    parse_version,
)


def _mock_release(
    version: str = "0.2.4",
    download_url: str | None = None,
) -> httpx.Response:
    url = download_url or f"https://github.com/madjedar/fawri/releases/download/v{version}/Fawri-Setup-v{version}.exe"
    return httpx.Response(
        200,
        json={
            "version": version,
            "channel": "stable",
            "file_name": f"Fawri-Setup-v{version}.exe",
            "download_url": url,
            "external_url": url,
            "size_mb": 31.2,
            "sha256": "abc123def456",
            "notes_ar": "تحسينات سرعة · إصلاح أخطاء",
            "notes_en": "Speed improvements · Bug fixes",
            "release_date": "2026-12-30",
        },
        headers={"content-type": "application/json"},
        request=httpx.Request("GET", "https://fawri-website.pages.dev/api/releases/latest"),
    )


def test_semver_parsing_and_comparison() -> None:
    assert parse_version("0.2.3") == (0, 2, 3, 1, "")
    assert parse_version("v0.2.3") == (0, 2, 3, 1, "")
    assert parse_version("0.2.3-beta.1") == (0, 2, 3, 0, "beta.1")
    assert parse_version("invalid") is None
    assert parse_version("") is None

    assert is_newer_version("0.2.4", "0.2.3") is True
    assert is_newer_version("v0.10.0", "0.2.9") is True
    assert is_newer_version("0.2.3", "0.2.3-beta.1") is True
    assert is_newer_version("0.2.3", "0.2.3") is False
    assert is_newer_version("0.2.2", "0.2.3") is False
    assert is_newer_version("not-a-version", "0.2.3") is False


def test_safe_download_url_allowlist() -> None:
    assert is_safe_download_url("https://github.com/madjedar/fawri/releases/download/v0.2.4/Fawri.exe") is True
    assert is_safe_download_url("https://objects.githubusercontent.com/some/asset.exe") is True
    assert is_safe_download_url("https://fawri-website.pages.dev/") is True

    assert is_safe_download_url("http://github.com/madjedar/fawri/releases/latest") is False
    assert is_safe_download_url("https://evil.example.com/Fawri-Setup.exe") is False
    assert is_safe_download_url("javascript:alert(1)") is False
    assert is_safe_download_url("") is False


def test_check_cache_dismiss_and_offline_fallback(tmp_path: Path) -> None:
    calls = {"n": 0}

    def _fake_get(url: str, **_kw) -> httpx.Response:
        calls["n"] += 1
        return _mock_release("0.2.4")

    st = check_for_updates(tmp_path, current_version="0.2.3", http_get=_fake_get)
    assert st["ok"] is True
    assert st["update_available"] is True
    assert st["should_notify"] is True
    assert st["latest_version"] == "0.2.4"
    assert st["cached"] is False
    assert calls["n"] == 1

    # Second call within interval hits cache without another HTTP request.
    st2 = check_for_updates(tmp_path, current_version="0.2.3", http_get=_fake_get)
    assert st2["cached"] is True
    assert calls["n"] == 1

    # Dismiss hides banner for 0.2.4, but a newer 0.2.5 notifies again.
    d = dismiss_update("0.2.4", tmp_path, current_version="0.2.3")
    assert d["update_available"] is True
    assert d["dismissed"] is True
    assert d["should_notify"] is False

    st3 = check_for_updates(
        tmp_path,
        current_version="0.2.3",
        force=True,
        http_get=lambda _u, **_kw: _mock_release("0.2.5"),
    )
    assert st3["latest_version"] == "0.2.5"
    assert st3["dismissed"] is False
    assert st3["should_notify"] is True

    # Offline error preserves cached release gracefully instead of crashing.
    def _boom(_u: str, **_kw):
        raise httpx.ConnectError("offline")

    st_err = check_for_updates(tmp_path, current_version="0.2.3", force=True, http_get=_boom)
    assert st_err["ok"] is False
    assert st_err["error"]
    assert st_err["latest_version"] == "0.2.5"
    assert st_err["update_available"] is True


def test_unsafe_download_url_falls_back_to_official_site(tmp_path: Path) -> None:
    st = check_for_updates(
        tmp_path,
        current_version="0.2.3",
        http_get=lambda _u, **_kw: _mock_release("0.2.4", download_url="https://attacker.invalid/malware.exe"),
    )
    assert st["download_url"] == DEFAULT_FALLBACK_DOWNLOAD_URL
    with patch("local_agent.updater.webbrowser.open", return_value=True) as mock_open:
        ok, target = open_download_url(tmp_path, current_version="0.2.3")
        assert ok is True
        assert target == DEFAULT_FALLBACK_DOWNLOAD_URL
        mock_open.assert_called_once_with(DEFAULT_FALLBACK_DOWNLOAD_URL)


def test_update_endpoints_and_config_toggle(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=str(tmp_path), auto_update_check=True)
    app = create_app(cfg, check_updates_on_start=False)
    tc = TestClient(app)

    # Initial cached status is empty and instant.
    from local_agent import __version__

    init_st = tc.get("/api/update/status").json()
    assert init_st["update_available"] is False
    assert init_st["current_version"] == __version__

    # Toggle auto_update_check via /api/config.
    patched = tc.patch("/api/config", json={"auto_update_check": False})
    assert patched.status_code == 200
    assert patched.json()["config"]["auto_update_check"] is False
    assert tc.get("/api/status").json()["auto_update_check"] is False

    # Force check via /api/update/check updates cache & /api/status.
    with patch("local_agent.updater.httpx.get", return_value=_mock_release("0.3.0")):
        res = tc.post("/api/update/check")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["update_available"] is True
        assert body["latest_version"] == "0.3.0"

    api_status = tc.get("/api/status").json()
    assert api_status["update_available"] is True
    assert api_status["update_should_notify"] is True
    assert api_status["latest_version"] == "0.3.0"

    # Dismiss via API hides notification flag cleanly.
    dis = tc.post("/api/update/dismiss", json={"version": "0.3.0"})
    assert dis.status_code == 200
    assert dis.json()["should_notify"] is False
    assert tc.get("/api/status").json()["update_should_notify"] is False

    # Invalid dismiss version fails with 400.
    bad = tc.post("/api/update/dismiss", json={"version": "not-semver"})
    assert bad.status_code == 400

    # Open download URL invokes webbrowser safely with verified GitHub release link.
    with patch("local_agent.updater.webbrowser.open", return_value=True) as mock_open:
        opened = tc.post("/api/update/open").json()
        assert opened["ok"] is True
        assert opened["url"].startswith("https://github.com/madjedar/fawri/releases/download/v0.3.0/")
        mock_open.assert_called_once()


def test_update_ui_elements_present() -> None:
    root = Path(__file__).resolve().parent.parent / "local_agent" / "static"
    index_html = (root / "index.html").read_text(encoding="utf-8")
    overlay_html = (root / "overlay.html").read_text(encoding="utf-8")

    for marker in (
        'id="update-banner"',
        'id="update-modal"',
        'id="btn-check-update"',
        'id="cfg-auto-update"',
    ):
        assert marker in index_html

    assert "has-update" in overlay_html
    assert "update_should_notify" in overlay_html
    assert get_cached_update_status(root / "__nonexistent_cache_check__")["update_available"] is False


def test_dismiss_rejects_bad_version(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        dismiss_update("abc", tmp_path)
