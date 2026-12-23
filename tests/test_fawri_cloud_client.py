"""End-to-end tests for Fawri Cloud Beta client integration and Waitlist-only quota handling."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from local_agent.agent import AgentEvent, LocalAgent
from local_agent.cloud_client import (
    CloudChatClient,
    QuotaExceededError,
    activate_fawri_cloud,
    public_cloud_session,
    save_cloud_session,
)
from local_agent.config import AppConfig
from local_agent.server import create_app


def _make_response(status: int, payload: dict) -> httpx.Response:
    return httpx.Response(status, json=payload, headers={"content-type": "application/json"})


def test_session_never_leaks_token_and_activate(tmp_path: Path) -> None:
    sess_file = tmp_path / "cloud_session.json"
    fake_tok = "fwr_super_secret_session_token"

    with patch("local_agent.cloud_client.cloud_session_path", return_value=sess_file), patch(
        "local_agent.cloud_client.httpx.post",
        return_value=_make_response(
            200,
            {
                "token": fake_tok,
                "email": "tester@example.com",
                "quota": {"daily_used": 0, "daily_limit": 20, "daily_remaining": 20, "vision_used": 0, "vision_limit": 2, "vision_remaining": 2},
            },
        ),
    ):
        pub = activate_fawri_cloud("FAWRI-AAAA-BBBB", "tester@example.com", "http://127.0.0.1:8900")
        assert pub["active"] is True
        assert pub["email"] == "tester@example.com"
        assert "token" not in pub
        assert fake_tok not in json.dumps(pub)

        # Ensure /api/status also never exposes raw bearer token
        cfg = AppConfig(provider="fawri_cloud", data_dir=str(tmp_path))
        tc = TestClient(create_app(cfg))
        st = tc.get("/api/status").json()
        assert st["cloud_beta"]["active"] is True
        assert fake_tok not in json.dumps(st)


def test_quota_exceeded_emits_waitlist_event_without_fallback(tmp_path: Path) -> None:
    sess_file = tmp_path / "cloud_session.json"
    with patch("local_agent.cloud_client.cloud_session_path", return_value=sess_file):
        save_cloud_session(
            {
                "token": "fwr_test",
                "email": "u@example.com",
                "base_url": "http://127.0.0.1:8900",
                "quota": {"daily_used": 20, "daily_limit": 20, "daily_remaining": 0, "vision_used": 0, "vision_limit": 2, "vision_remaining": 2},
            }
        )
        client = CloudChatClient(provider="fawri_cloud", api_key="fwr_test", base_url="http://127.0.0.1:8900")
        with patch.object(
            client._http,
            "post",
            return_value=_make_response(
                429,
                {
                    "code": "QUOTA_EXCEEDED",
                    "detail": "limit reached",
                    "quota": {"daily_used": 20, "daily_limit": 20, "daily_remaining": 0, "vision_used": 0, "vision_limit": 2, "vision_remaining": 2},
                },
            ),
        ):
            with pytest.raises(QuotaExceededError) as exc_info:
                client.chat(model="fawri-beta", messages=[{"role": "user", "content": "tell me a joke"}])
            assert exc_info.value.code == "QUOTA_EXCEEDED"

        # Agent emits quota_exceeded event and never falls back to another provider
        cfg = AppConfig(provider="fawri_cloud", data_dir=str(tmp_path), fast_path_enabled=False, memory_enabled=False)

        class _QuotaClient:
            def chat(self, **_kw):
                raise QuotaExceededError("انتهت حصتك", code="QUOTA_EXCEEDED", quota={"daily_remaining": 0})

        agent = LocalAgent(cfg, client=_QuotaClient())
        events: list[AgentEvent] = []
        res = agent.run_prompt("write a short poem about coding", on_event=events.append)
        assert res.error
        assert any(e.type == "quota_exceeded" for e in events)
        assert "token" not in public_cloud_session()


def test_waitlist_modal_has_no_byok() -> None:
    html = (Path(__file__).resolve().parent.parent / "local_agent" / "static" / "index.html").read_text(encoding="utf-8")
    start = html.index('id="waitlist-modal"')
    end = html.index("</div>\n  </div>", start)
    modal_html = html[start:end].lower()
    assert "byok" not in modal_html
    assert ".env" not in modal_html
    assert "api_key" not in modal_html
    # Beta activation modal must NOT expose the Railway URL input to end users
    b_start = html.index('id="beta-modal"')
    b_end = html.index("</div>\n  </div>", b_start)
    beta_html = html[b_start:b_end].lower()
    assert "beta-url" not in beta_html
    assert "railway.app" not in beta_html


def test_voice_routes_through_fawri_cloud_without_groq_key(tmp_path: Path) -> None:
    from local_agent.voice import transcribe_audio

    sess_file = tmp_path / "cloud_session.json"
    with patch("local_agent.cloud_client.cloud_session_path", return_value=sess_file):
        save_cloud_session({"token": "fwr_voice_tok", "email": "u@example.com", "base_url": "https://beta.example"})
        fake_resp = _make_response(200, {"ok": True, "text": "افتح الحاسبة", "language": "ar", "duration_sec": 1.4})
        with patch("httpx.Client.post", return_value=fake_resp) as mock_post:
            res = transcribe_audio(b"a" * 1024, language="ar", prefer_cloud=True)
            assert res.text == "افتح الحاسبة"
            assert res.model == "fawri-voice"
            assert mock_post.call_args[0][0] == "https://beta.example/api/voice/transcribe"

