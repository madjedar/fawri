"""Hybrid mode tests: .env loading, secret safety, OpenAI message translation, and CloudChatClient."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from local_agent.agent import LocalAgent
from local_agent.cloud_client import (
    CloudChatClient,
    _to_openai_messages,
    configured_providers,
    reload_local_env,
)
from local_agent.config import AppConfig
from local_agent.safety import UndoStore
from local_agent.server import create_app
from local_agent.tools import build_default_registry


def test_env_loader_and_no_secret_leak_in_api(tmp_path: Path, monkeypatch):
    fake_env = tmp_path / ".env"
    fake_secret = "sk-test-secret-do-not-leak-999"
    fake_env.write_text(f"GEMINI_API_KEY={fake_secret}\n# comment\n", encoding="utf-8")
    for env_key in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GROQ_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "CUSTOM_API_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)

    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    with patch("local_agent.cloud_client.project_env_path", return_value=fake_env), patch(
        "local_agent.cloud_client.Path.home", return_value=fake_home
    ):
        reload_local_env()
        flags = configured_providers()
        assert flags["gemini"] is True
        assert flags["groq"] is False

        cfg = AppConfig(data_dir=str(tmp_path / "data"), provider="gemini")
        assert cfg.active_model() == "gemini-3.5-flash-lite"

        app = create_app(config=cfg, check_updates_on_start=False)
        client = TestClient(app)
        status = client.get("/api/status")
        assert status.status_code == 200
        raw_text = status.text
        assert fake_secret not in raw_text
        assert status.json()["cloud_providers"]["gemini"] is True
        assert status.json()["provider"] == "gemini"


def test_openai_message_translation_pairs_tool_call_ids():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "list_directory", "arguments": {"path": "C:/"}}},
            ],
        },
        {"role": "tool", "tool_name": "list_directory", "content": '{"ok": true}'},
    ]
    translated = _to_openai_messages(msgs)
    assert translated[2]["content"] is None
    tc = translated[2]["tool_calls"][0]
    assert tc["type"] == "function"
    assert json.loads(tc["function"]["arguments"]) == {"path": "C:/"}
    assert translated[3]["role"] == "tool"
    assert translated[3]["tool_call_id"] == tc["id"]


def test_cloud_client_non_stream_and_missing_key_error(tmp_path: Path):
    def fake_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "model": "gemini-2.5-flash",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "tc_1",
                                    "type": "function",
                                    "function": {
                                        "name": "system_info",
                                        "arguments": "{}",
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"completion_tokens": 12},
            },
        )

    transport = httpx.MockTransport(fake_handler)
    real_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    with patch("local_agent.cloud_client.httpx.Client", side_effect=patched_client):
        cloud = CloudChatClient(provider="gemini", api_key="test-key")
        resp = cloud.chat(
            model="gemini-2.5-flash",
            messages=[{"role": "user", "content": "status"}],
            tools=[{"type": "function", "function": {"name": "system_info", "parameters": {"type": "object"}}}],
        )
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0].name == "system_info"
        assert resp.tool_calls[0].arguments == {}

    # Missing key fails gracefully with clear .env guidance (never hangs or crashes)
    with patch("local_agent.agent.get_provider_api_key", return_value=""):
        cfg = AppConfig(data_dir=str(tmp_path / "d2"), provider="groq", fast_path_enabled=False)
        store = UndoStore(cfg.history_dir(), cfg.backups_dir())
        agent = LocalAgent(cfg, store=store, registry=build_default_registry(store, cfg))
        res = agent.run_prompt("اشرح لي كيف يعمل النظام")
        assert res.error is not None
        assert "GROQ_API_KEY" in res.error
        assert ".env" in res.error


def test_cloud_client_sse_streaming():
    sse_payload = "\n".join(
        [
            'data: {"model":"gemini-2.5-flash","choices":[{"delta":{"content":"Hello from "}}]}',
            'data: {"model":"gemini-2.5-flash","choices":[{"delta":{"content":"cloud!\\nDone."}}]}',
            "data: [DONE]",
        ]
    )

    def stream_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse_payload, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(stream_handler)
    real_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    tokens: list[str] = []
    with patch("local_agent.cloud_client.httpx.Client", side_effect=patched_client):
        cloud = CloudChatClient(provider="gemini", api_key="test-key")
        resp = cloud.chat(
            model="gemini-2.5-flash",
            messages=[{"role": "user", "content": "hi"}],
            on_token=tokens.append,
        )
        assert resp.content == "Hello from cloud!\nDone."
        assert "".join(tokens) == "Hello from cloud!\nDone."


def test_cloud_client_sse_parallel_tool_calls_without_distinct_index():
    """Regression test: Gemini SSE may send index=0 on parallel tool calls; never concatenate names."""
    sse_payload = "\n".join(
        [
            'data: {"model":"gemini-3-flash-preview","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"wait_seconds","arguments":"{\\"seconds\\": 2}"}}]}}]}',
            'data: {"model":"gemini-3-flash-preview","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"look_at_screen","arguments":"{}"}}]}}]}',
            "data: [DONE]",
        ]
    )

    def stream_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse_payload, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(stream_handler)
    real_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    with patch("local_agent.cloud_client.httpx.Client", side_effect=patched_client):
        cloud = CloudChatClient(provider="gemini", api_key="test-key")
        resp = cloud.chat(
            model="gemini-3-flash-preview",
            messages=[{"role": "user", "content": "wait and look"}],
            on_token=lambda _t: None,
        )
        assert [tc.name for tc in resp.tool_calls] == ["wait_seconds", "look_at_screen"]
        assert resp.tool_calls[0].arguments == {"seconds": 2}
        assert resp.tool_calls[1].arguments == {}


def test_text_only_model_flattens_multimodal_screenshots():
    msgs = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Current screenshot:"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}},
            ],
        }
    ]
    out = _to_openai_messages(msgs, allow_images=False)
    assert isinstance(out[0]["content"], str)
    assert "Current screenshot:" in out[0]["content"]


def test_openrouter_vision_support_matrix():
    from local_agent.cloud_client import PROVIDER_PRESETS, _model_supports_vision

    assert PROVIDER_PRESETS["openrouter"]["default_model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert _model_supports_vision("openrouter", "nvidia/nemotron-3.5-super-vl:free") is True
    assert _model_supports_vision("openrouter", "google/gemma-4-31b-it:free") is True
    assert _model_supports_vision("openrouter", "z-ai/glm-5.3:free") is False
    assert _model_supports_vision("openrouter", "nvidia/nemotron-3.5-lightning:free") is False


def test_gemini_flattens_cross_provider_tool_calls_without_thought_signature():
    """Regression: Groq/OpenRouter tool calls in history lack thought_signature and must not 400 on Gemini."""
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "copy file"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "copy_path", "arguments": {"source": "a.txt", "destination": "b.txt"}}},
                {"function": {"name": "system_info", "arguments": {}}},
            ],
        },
        {"role": "tool", "tool_name": "copy_path", "content": '{"ok": true}'},
        {"role": "tool", "tool_name": "system_info", "content": '{"ram_free_gb": 5.2}'},
        {"role": "user", "content": "now take a screenshot"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "gem_1",
                    "function": {"name": "look_at_screen", "arguments": {}},
                    "extra_content": {"google": {"thought_signature": "SIG_OK"}},
                }
            ],
        },
        {"role": "tool", "tool_name": "look_at_screen", "content": '{"ok": true}'},
        {"role": "user", "content": "clear my ram"},
    ]
    out = _to_openai_messages(msgs, require_thought_signature=True)
    # First cross-provider turn collapsed into a single assistant text message (no tool_calls, no orphaned tool rows)
    assert out[2]["role"] == "assistant"
    assert "tool_calls" not in out[2]
    assert "copy_path" in out[2]["content"]
    assert "ram_free_gb" in out[2]["content"]
    assert out[3] == {"role": "user", "content": "now take a screenshot"}
    # Gemini's own signed turn stays native
    assert out[4]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "SIG_OK"
    assert out[5]["role"] == "tool"
    assert out[5]["tool_call_id"] == "gem_1"
    assert out[6] == {"role": "user", "content": "clear my ram"}


def test_gemini_never_ends_with_model_turn_after_failover():
    """Regression: flattening the active unsigned tool step must append a user continuation for Gemini."""
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "clear my ram"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "system_info", "arguments": {}}}],
        },
        {"role": "tool", "tool_name": "system_info", "content": '{"ram_free_gb": 4.1}'},
    ]
    out = _to_openai_messages(msgs, require_thought_signature=True)
    assert out[-2]["role"] == "assistant"
    assert "system_info" in out[-2]["content"]
    assert "ram_free_gb" in out[-2]["content"]
    assert out[-1]["role"] == "user"
    assert "Continue" in out[-1]["content"]
