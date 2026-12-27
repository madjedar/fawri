"""Voice interaction tests: Groq Whisper STT, silence hallucination filter, optional Edge TTS, and API endpoints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from local_agent.config import AppConfig
from local_agent.server import create_app
from local_agent.voice import (
    DEFAULT_AR_VOICE,
    DEFAULT_EN_VOICE,
    _is_likely_silence_hallucination,
    clean_text_for_speech,
    default_voice_for_text,
    transcribe_audio,
)


def test_voice_config_defaults_and_patch(tmp_path: Path):
    cfg = AppConfig(data_dir=str(tmp_path / "data"))
    assert cfg.voice_auto_send is True
    assert cfg.voice_tts_enabled is False  # Voice-input only by default
    assert cfg.voice_tts_engine == "edge"
    assert cfg.voice_language == "auto"
    assert cfg.voice_silence_ms == 1200

    app = create_app(config=cfg)
    client = TestClient(app)
    st = client.get("/api/status").json()
    assert st["voice_tts_enabled"] is False
    assert st["voice_auto_send"] is True

    patched = client.patch(
        "/api/config",
        json={"voice_tts_enabled": True, "voice_tts_engine": "browser", "voice_language": "ar", "voice_silence_ms": 900},
    )
    assert patched.status_code == 200
    c = patched.json()["config"]
    assert c["voice_tts_enabled"] is True
    assert c["voice_tts_engine"] == "browser"
    assert c["voice_language"] == "ar"
    assert c["voice_silence_ms"] == 900


def test_silence_hallucination_filter():
    assert _is_likely_silence_hallucination("", []) == "empty"
    assert _is_likely_silence_hallucination("Thank you.", []) == "hallucination_phrase"
    assert _is_likely_silence_hallucination("شكراً للمشاهدة", []) == "hallucination_phrase"
    assert _is_likely_silence_hallucination("افتح الحاسبة", [{"no_speech_prob": 0.85, "avg_logprob": -0.3}]) == "no_speech_prob"
    assert _is_likely_silence_hallucination("افتح الحاسبة", [{"no_speech_prob": 0.1, "avg_logprob": -0.2}]) is None


def test_transcribe_audio_and_endpoint(tmp_path: Path):
    def fake_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/audio/transcriptions")
        assert request.headers["authorization"] == "Bearer test-groq"
        return httpx.Response(
            200,
            json={
                "text": "افتح الحاسبة",
                "language": "arabic",
                "duration": 1.4,
                "segments": [{"no_speech_prob": 0.05, "avg_logprob": -0.2}],
            },
        )

    fake_bytes = b"\x00\x01" * 600
    with patch("local_agent.voice.get_provider_api_key", return_value="test-groq"):
        http = httpx.Client(transport=httpx.MockTransport(fake_handler))
        res = transcribe_audio(fake_bytes, language="auto", client=http)
        assert res.text == "افتح الحاسبة"
        assert res.language == "arabic"
        assert res.dropped_reason is None

    # Silence hallucination returns empty text safely
    def silence_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "Thank you.", "language": "english", "duration": 1.0, "segments": []})

    with patch("local_agent.voice.get_provider_api_key", return_value="test-groq"):
        http = httpx.Client(transport=httpx.MockTransport(silence_handler))
        res = transcribe_audio(fake_bytes, client=http)
        assert res.text == ""
        assert res.dropped_reason == "hallucination_phrase"

    # Missing key returns clean 503 via FastAPI endpoint
    cfg = AppConfig(data_dir=str(tmp_path / "d2"))
    app = create_app(config=cfg)
    client = TestClient(app)
    with patch("local_agent.voice.get_provider_api_key", return_value=""), patch(
        "local_agent.voice.load_cloud_session", return_value={}
    ):
        r = client.post("/api/voice/transcribe", content=fake_bytes, headers={"Content-Type": "audio/webm"})
        assert r.status_code == 503
        assert "GROQ_API_KEY" in r.json()["detail"]


def test_clean_speech_and_speak_endpoint(tmp_path: Path):
    assert default_voice_for_text("أهلاً بك") == DEFAULT_AR_VOICE
    assert default_voice_for_text("Hello world") == DEFAULT_EN_VOICE
    cleaned = clean_text_for_speech("**مرحباً** شاهد `code` هنا https://example.com ```py\n1\n```")
    assert "https://" not in cleaned
    assert "**" not in cleaned
    assert "مرحباً" in cleaned

    cfg = AppConfig(data_dir=str(tmp_path / "d3"))
    app = create_app(config=cfg)
    client = TestClient(app)
    with patch("local_agent.server.synthesize_edge_tts", new=AsyncMock(return_value=b"ID3FAKEAUDIO")):
        r = client.post("/api/voice/speak", json={"text": "مرحباً"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("audio/mpeg")
        assert r.content == b"ID3FAKEAUDIO"


def test_cloud_voice_fallback_and_strict_auth_errors() -> None:
    import pytest

    from local_agent.voice import VoiceError

    fake_bytes = b"\x00\x01" * 600

    # 1) Unreachable cloud proxy falls back to local GROQ_API_KEY when configured.
    def _fallback_handler(request: httpx.Request) -> httpx.Response:
        if "127.0.0.1:8900" in str(request.url):
            raise httpx.ConnectError("connection refused")
        assert str(request.url).endswith("/audio/transcriptions")
        return httpx.Response(
            200,
            json={"text": "افتح المفكرة", "language": "arabic", "duration": 1.1, "segments": []},
            request=request,
        )

    with patch("local_agent.voice.get_provider_api_key", return_value="test-groq"), patch(
        "local_agent.voice.load_cloud_session",
        return_value={"token": "fwr_tok", "base_url": "http://127.0.0.1:8900"},
    ):
        http = httpx.Client(transport=httpx.MockTransport(_fallback_handler))
        res = transcribe_audio(fake_bytes, prefer_cloud=True, client=http)
        assert res.text == "افتح المفكرة"
        assert res.model == "whisper-large-v3-turbo"

    # 2) Explicit 401 or 429 QUOTA_EXCEEDED never silently falls back.
    for status, body in (
        (401, {"detail": "expired"}),
        (429, {"code": "QUOTA_EXCEEDED", "detail": "limit reached"}),
    ):
        def _deny_handler(request: httpx.Request, _s=status, _b=body) -> httpx.Response:
            return httpx.Response(_s, json=_b, headers={"content-type": "application/json"}, request=request)

        with patch("local_agent.voice.get_provider_api_key", return_value="test-groq"), patch(
            "local_agent.voice.load_cloud_session",
            return_value={"token": "fwr_tok", "base_url": "https://beta.example"},
        ):
            http = httpx.Client(transport=httpx.MockTransport(_deny_handler))
            with pytest.raises(VoiceError):
                transcribe_audio(fake_bytes, prefer_cloud=True, client=http)

    # 3) voice.js resumes AudioContext and auto-stops Live on fatal server errors.
    voice_js = (Path(__file__).resolve().parent.parent / "local_agent" / "static" / "voice.js").read_text(encoding="utf-8")
    assert "audioCtx.resume()" in voice_js
    assert "shouldStopLive" in voice_js


def test_multi_model_live_voice_mode_and_barge_in(tmp_path: Path) -> None:
    from local_agent.agent import build_system_prompt

    # 1) voice_mode instructs silent instant execution (no conversational replies).
    normal_sys = build_system_prompt(voice_mode=False)
    live_sys = build_system_prompt(voice_mode=True)
    assert "Live execution mode:" not in normal_sys
    assert "Live execution mode:" in live_sys
    assert "Do NOT write conversational replies" in live_sys

    # 2) /api/run accepts voice_mode=true cleanly.
    cfg = AppConfig(data_dir=str(tmp_path / "live"))
    app = create_app(config=cfg, check_updates_on_start=False)
    tc = TestClient(app)
    r = tc.post("/api/run", json={"prompt": "حالة الرام", "voice_mode": True})
    assert r.status_code == 200
    assert r.json()["engine"] == "fast-path"

    # 3) Live mode stays SILENT unless voice_tts_enabled is explicitly turned on, and queues overlapping commands.
    static_dir = Path(__file__).resolve().parent.parent / "local_agent" / "static"
    voice_js = (static_dir / "voice.js").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    overlay_html = (static_dir / "overlay.html").read_text(encoding="utf-8")
    assert "createSpeechQueue" in voice_js
    assert "bargeThreshold" in voice_js
    assert "480" in voice_js
    # Ensure Live never forces TTS on automatically
    assert "voiceCtrl.isLive() || (stateConfig && stateConfig.voice_tts_enabled)" not in app_js
    assert "voiceCtrl.isLive() || voiceCfg.ttsEnabled" not in overlay_html
    assert "liveQueue" in app_js and "drainLiveQueue" in app_js
    assert "liveQueue" in overlay_html and "drainLiveQueue" in overlay_html
    assert "voice_mode: voiceMode" in app_js
    assert "voice_mode: voiceMode" in overlay_html
