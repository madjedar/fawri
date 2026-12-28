"""Phase 3 tests: FastAPI server endpoints, config patching, Undo API, and WebSocket chat."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from local_agent.config import AppConfig
from local_agent.server import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = AppConfig(data_dir=str(tmp_path / "server_data"))
    app = create_app(config=cfg, active_hotkey="Alt+Space")
    return TestClient(app)


def test_desktop_and_overlay_html_served(tmp_path: Path):
    client = _make_client(tmp_path)
    r1 = client.get("/")
    assert r1.status_code == 200
    assert "Fawri" in r1.text
    assert 'dir="auto"' in r1.text

    r2 = client.get("/overlay")
    assert r2.status_code == 200
    assert "ov-input" in r2.text

    r_css = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert "--ice" in r_css.text

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    # Full desktop model selector must list models across all configured providers, not only activeProv.
    assert "models.configured_providers" in r_js.text
    assert "<optgroup label=" in r_js.text
    assert "val.indexOf(\"::\")" in r_js.text


def test_api_status_models_config_history_and_undo(tmp_path: Path):
    client = _make_client(tmp_path)

    st = client.get("/api/status")
    assert st.status_code == 200
    body = st.json()
    assert body["tools_count"] == 61
    assert body["hotkey"] == "Alt+Space"

    models = client.get("/api/models")
    assert models.status_code == 200
    assert "gemini" in models.json()["cloud_presets"]

    patched = client.patch("/api/config", json={"fast_path_enabled": False, "max_steps": 8})
    assert patched.status_code == 200
    assert patched.json()["config"]["fast_path_enabled"] is False
    assert patched.json()["config"]["max_steps"] == 8

    hist = client.get("/api/history?limit=10")
    assert hist.status_code == 200
    assert hist.json()["items"] == []

    undo = client.post("/api/undo", json={"count": 1})
    assert undo.status_code == 200
    assert undo.json()["outcomes"] == []


def test_api_run_and_websocket_fast_path(tmp_path: Path):
    client = _make_client(tmp_path)

    res = client.post("/api/run", json={"prompt": "حالة الرام"})
    assert res.status_code == 200
    data = res.json()
    assert data["engine"] == "fast-path"
    assert data["error"] is None
    assert "GB" in data["final_text"]

    # WebSocket streams live events and meta undo_count
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"action": "run", "prompt": "list files on my Desktop"})
        seen_types = []
        while True:
            msg = ws.receive_json()
            seen_types.append(msg["type"])
            if msg["type"] == "meta":
                break
        assert "tool_start" in seen_types
        assert "tool_result" in seen_types
        assert "assistant_message" in seen_types
        assert "done" in seen_types
        assert "meta" in seen_types

    # History now contains both executed actions
    hist = client.get("/api/history?limit=10").json()
    assert len(hist["items"]) == 2

    # Clearing history wipes actions.jsonl cleanly while returning cleared count
    cleared = client.post("/api/history/clear")
    assert cleared.status_code == 200
    assert cleared.json()["cleared"] == 2
    assert client.get("/api/history?limit=10").json()["items"] == []
