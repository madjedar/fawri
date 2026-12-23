"""Online-only OpenAI-compatible cloud LLM client (Gemini, Groq, OpenAI, OpenRouter, custom)."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx


class LLMError(RuntimeError):
    """Raised when a cloud LLM API call fails or configuration is missing."""


class QuotaExceededError(LLMError):
    """Raised when a Fawri Cloud beta user hits their daily command or vision limit."""

    def __init__(self, message: str, *, code: str = "QUOTA_EXCEEDED", quota: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.quota = quota or {}


@dataclass
class ParsedToolCall:
    """Normalized tool call returned by a cloud provider or text fallback."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    extra_content: dict[str, Any] | None = None
    id: str | None = None


@dataclass
class ChatResponse:
    """Normalized cloud chat response."""

    content: str
    tool_calls: list[ParsedToolCall] = field(default_factory=list)
    raw_message: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    eval_count: int = 0
    total_duration_ms: float = 0.0


PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "fawri_cloud": {
        "label": "Fawri Beta",
        "base_url": "https://web-production-3257b4bf.up.railway.app",
        "default_model": "fawri-beta",
        "env_key": "",
        "models": ["fawri-beta"],
    },
    "gemini": {
        "label": "Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-3.5-flash-lite",
        "env_key": "GEMINI_API_KEY",
        "models": [
            "gemini-3-flash-preview",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.1-flash-lite",
            "gemini-3.1-pro-preview",
        ],
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "env_key": "GROQ_API_KEY",
        "models": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
        "models": ["gpt-4o-mini", "gpt-4o"],
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "nvidia/nemotron-3.5-super-vl:free",
        "env_key": "OPENROUTER_API_KEY",
        "models": [
            "nvidia/nemotron-3.5-super-vl:free",
            "google/gemma-4-31b-it:free",
            "nvidia/nemotron-3.5-lightning:free",
            "z-ai/glm-5.3:free",
            "openrouter/free",
        ],
    },
    "custom": {
        "label": "Custom API",
        "base_url": "",
        "default_model": "",
        "env_key": "CUSTOM_API_KEY",
        "models": [],
    },
}

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

_LOADED_ENV_PATHS: set[str] = set()


def strip_thinking_blocks(text: str) -> str:
    """Remove <think>...</think> blocks emitted by reasoning models."""
    return _THINK_BLOCK_RE.sub("", text).strip()


def _coerce_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {}
    return {}


def _extract_tool_call_from_obj(obj: Any, known_tools: set[str]) -> ParsedToolCall | None:
    if not isinstance(obj, dict):
        return None
    name = obj.get("name") or obj.get("tool") or obj.get("function")
    if isinstance(name, dict):
        args = _coerce_args(name.get("arguments") or name.get("args") or name.get("parameters") or {})
        name = name.get("name")
    else:
        args = _coerce_args(obj.get("arguments") or obj.get("args") or obj.get("parameters") or {})
    if isinstance(name, str) and name in known_tools:
        return ParsedToolCall(name=name, arguments=args)
    return None


def extract_fallback_tool_calls(content: str, known_tools: set[str]) -> tuple[str, list[ParsedToolCall]]:
    """Extract JSON tool calls emitted as plain text if a model skips native tool_calls."""
    if not content or not known_tools:
        return content, []

    found: list[ParsedToolCall] = []
    for pattern in (_TOOL_CALL_TAG_RE, _FENCED_JSON_RE):
        matches = list(pattern.finditer(content))
        if matches:
            for match in matches:
                try:
                    obj = json.loads(match.group(1))
                except json.JSONDecodeError:
                    continue
                tc = _extract_tool_call_from_obj(obj, known_tools)
                if tc is not None:
                    found.append(tc)
            if found:
                cleaned = pattern.sub("", content).strip()
                return cleaned, found

    stripped = content.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            return content, []
        tc = _extract_tool_call_from_obj(obj, known_tools)
        if tc is not None:
            return "", [tc]

    return content, []


def project_env_path() -> Path:
    """Return path to the writable .env file (user home when running as a frozen Windows app)."""
    if getattr(sys, "frozen", False):
        return Path.home() / ".local-agent" / ".env"
    return Path(__file__).resolve().parent.parent / ".env"


def load_local_env(extra_dirs: list[Path] | None = None) -> None:
    """Load KEY=VALUE pairs from local .env files into os.environ (without overwriting existing vars)."""
    candidates = [project_env_path(), Path.home() / ".local-agent" / ".env"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(sys.executable).resolve().parent / ".env")
    if extra_dirs:
        candidates.extend(d / ".env" for d in extra_dirs)

    for path in candidates:
        key_path = str(path.resolve()) if path.exists() else ""
        if not key_path or key_path in _LOADED_ENV_PATHS:
            continue
        try:
            for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("\"'")
                if k and k not in os.environ and v:
                    os.environ[k] = v
            _LOADED_ENV_PATHS.add(key_path)
        except OSError:
            continue


def reload_local_env(extra_dirs: list[Path] | None = None) -> None:
    """Force re-reading .env files after the user adds a new key."""
    _LOADED_ENV_PATHS.clear()
    load_local_env(extra_dirs=extra_dirs)


def get_provider_api_key(provider: str) -> str:
    """Return API key for provider from environment / .env (or session token for fawri_cloud)."""
    if provider == "fawri_cloud":
        return str(load_cloud_session().get("token") or "").strip()
    load_local_env()
    preset = PROVIDER_PRESETS.get(provider)
    if not preset:
        return ""
    key = os.environ.get(preset["env_key"], "").strip()
    if not key and provider == "gemini":
        key = os.environ.get("GOOGLE_API_KEY", "").strip()
    return key


def cloud_session_path() -> Path:
    """Private local file storing the Fawri Cloud beta session (never committed or returned raw)."""
    return Path.home() / ".local-agent" / "cloud_session.json"


def load_cloud_session() -> dict[str, Any]:
    path = cloud_session_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_cloud_session(data: dict[str, Any]) -> Path:
    path = cloud_session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def clear_cloud_session() -> None:
    path = cloud_session_path()
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def public_cloud_session() -> dict[str, Any]:
    """Return safe session metadata (NEVER includes the raw bearer token)."""
    sess = load_cloud_session()
    active = bool(sess.get("token"))
    return {
        "active": active,
        "email": str(sess.get("email") or ""),
        "base_url": str(sess.get("base_url") or PROVIDER_PRESETS["fawri_cloud"]["base_url"]),
        "quota": sess.get("quota") if isinstance(sess.get("quota"), dict) else None,
    }


def activate_fawri_cloud(invite_code: str, email: str, base_url: str | None = None) -> dict[str, Any]:
    url = (base_url or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).rstrip("/")
    try:
        resp = httpx.post(
            f"{url}/api/auth/activate",
            json={"invite_code": invite_code.strip(), "email": email.strip()},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        raise LLMError(f"تعذّر الاتصال بخادم التجربة ({url}).") from exc
    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code >= 400:
        raise LLMError(str(data.get("detail") or f"فشل التفعيل (HTTP {resp.status_code})."))
    token = str(data.get("token") or "").strip()
    if not token:
        raise LLMError("لم يُرجع الخادم رمز جلسة صالح.")
    save_cloud_session(
        {
            "token": token,
            "email": str(data.get("email") or email.strip().lower()),
            "base_url": url,
            "quota": data.get("quota") or {},
        }
    )
    return public_cloud_session()


def refresh_fawri_cloud_quota(base_url: str | None = None) -> dict[str, Any]:
    sess = load_cloud_session()
    token = str(sess.get("token") or "").strip()
    if not token:
        return public_cloud_session()
    url = (base_url or sess.get("base_url") or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).rstrip("/")
    try:
        resp = httpx.get(f"{url}/api/me/quota", headers={"Authorization": f"Bearer {token}"}, timeout=8.0)
        if resp.status_code == 200:
            q = resp.json()
            sess["quota"] = q
            sess["email"] = q.get("email") or sess.get("email") or ""
            save_cloud_session(sess)
        elif resp.status_code == 401:
            clear_cloud_session()
    except httpx.HTTPError:
        pass
    return public_cloud_session()


def submit_fawri_waitlist(email: str, *, note: str = "", source: str = "app", base_url: str | None = None) -> dict[str, Any]:
    sess = load_cloud_session()
    url = (base_url or sess.get("base_url") or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).rstrip("/")
    try:
        resp = httpx.post(
            f"{url}/api/waitlist",
            json={"email": email.strip(), "source": source, "note": note.strip()},
            timeout=12.0,
        )
    except httpx.HTTPError as exc:
        raise LLMError("تعذّر إرسال البريد حالياً. تأكد من تشغيل خادم Fawri Cloud.") from exc
    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code >= 400:
        raise LLMError(str(data.get("detail") or f"HTTP {resp.status_code}"))
    return data


def configured_providers() -> dict[str, bool]:
    """Return safe boolean map indicating which cloud providers have keys set (never leaks secrets)."""
    return {name: bool(get_provider_api_key(name)) for name in PROVIDER_PRESETS}


def _model_supports_vision(provider: str, model: str) -> bool:
    low = model.lower()
    if provider == "groq" and "gpt-oss" in low:
        return False
    if provider == "groq" and "llama-3.3" in low:
        return False
    if provider == "openrouter" and any(
        tok in low
        for tok in ("nemotron-3.5-lightning", "nemotron-3-ultra", "glm-", "intellect-", "lfm-", "flint-", "toolcall")
    ):
        return False
    return True


def _to_openai_messages(
    messages: list[dict[str, Any]],
    *,
    allow_images: bool = True,
    require_thought_signature: bool = False,
) -> list[dict[str, Any]]:
    """Translate internal tool-call messages to OpenAI-compatible format (preserving thought_signature)."""
    out: list[dict[str, Any]] = []
    pending_ids: list[str] = []
    skip_tool_count = 0
    call_counter = 0

    for msg in messages:
        role = msg.get("role", "user")
        if role == "assistant" and msg.get("tool_calls"):
            tcs = msg["tool_calls"]
            missing_sig = require_thought_signature and any(
                not ((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature")
                for tc in tcs
            )
            if missing_sig:
                # Cross-provider history (e.g. Groq/OpenRouter -> Gemini) lacks Gemini thought_signature.
                # Flatten the call + upcoming tool outputs into one concise assistant text note so Gemini never 400s.
                pending_ids = []
                skip_tool_count = len(tcs)
                parts: list[str] = []
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or {}
                    args_str = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                    parts.append(f"{fn.get('name', '')}({args_str[:160]})")
                text_body = str(msg.get("content") or "").strip()
                note = "[Previous action(s): " + "; ".join(parts) + "]"
                merged = f"{text_body}\n{note}".strip() if text_body else note
                out.append({"role": "assistant", "content": merged})
                continue

            skip_tool_count = 0
            pending_ids = []
            oa_tcs: list[dict[str, Any]] = []
            for tc in tcs:
                fn = tc.get("function") or {}
                call_id = tc.get("id") or f"call_{call_counter}"
                call_counter += 1
                pending_ids.append(call_id)
                args = fn.get("arguments") or {}
                args_str = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                tc_payload: dict[str, Any] = {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": str(fn.get("name", "")), "arguments": args_str},
                }
                if tc.get("extra_content"):
                    tc_payload["extra_content"] = tc["extra_content"]
                oa_tcs.append(tc_payload)
            content = msg.get("content") or None
            out.append({"role": "assistant", "content": content, "tool_calls": oa_tcs})
            continue

        if role == "tool":
            if skip_tool_count > 0:
                skip_tool_count -= 1
                tool_name = str(msg.get("tool_name") or "tool")
                snippet = str(msg.get("content") or "")[:1200]
                note = f"\n[Result of {tool_name}: {snippet}]"
                if out and out[-1].get("role") == "assistant" and isinstance(out[-1].get("content"), str):
                    out[-1]["content"] += note
                continue
            if not pending_ids:
                # Guard against orphaned tool outputs after trimming/switching providers.
                tool_name = str(msg.get("tool_name") or "tool")
                snippet = str(msg.get("content") or "")[:1200]
                out.append({"role": "assistant", "content": f"[Result of {tool_name}: {snippet}]"})
                continue
            call_id = msg.get("tool_call_id") or pending_ids.pop(0)
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": str(msg.get("content") or ""),
                }
            )
            continue

        pending_ids = []
        skip_tool_count = 0
        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            if allow_images:
                out.append({"role": role, "content": raw_content})
            else:
                text_parts = [
                    str(part.get("text", ""))
                    for part in raw_content
                    if isinstance(part, dict) and part.get("type") == "text"
                ]
                merged = " ".join(p.strip() for p in text_parts if p.strip())
                out.append({"role": role, "content": merged or "[Screenshot omitted — text-only model]"})
        else:
            out.append({"role": role, "content": str(raw_content or "")})

    # Gemini rejects requests whose final message is an assistant/model turn
    # (e.g. when the active step's unsigned tool call from Groq/OpenRouter was flattened on failover).
    if require_thought_signature and out and out[-1].get("role") == "assistant":
        out.append(
            {
                "role": "user",
                "content": "Continue based on the tool result(s) above and complete the user's request concisely.",
            }
        )

    return out


class CloudChatClient:
    """Calls any OpenAI-compatible /chat/completions endpoint via httpx."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        base_url: str | None = None,
        timeout_sec: float = 60.0,
    ) -> None:
        preset = PROVIDER_PRESETS.get(provider)
        if not preset:
            raise LLMError(f"مزوّد سحابي غير معروف: '{provider}'.")
        resolved_base = (base_url or preset["base_url"]).rstrip("/")
        if not resolved_base:
            raise LLMError(f"يجب تحديد cloud_base_url للمزوّد '{provider}'.")
        self.provider = provider
        self.api_key = api_key
        self.base_url = resolved_base
        self.timeout_sec = timeout_sec
        self._http = httpx.Client(timeout=timeout_sec)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.provider == "openrouter":
            headers["HTTP-Referer"] = "http://127.0.0.1:8765"
            headers["X-Title"] = "LocalAgent"
        return headers

    def _endpoint(self) -> str:
        if self.provider == "fawri_cloud":
            return self.base_url if self.base_url.endswith("/api/chat") else f"{self.base_url}/api/chat"
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _raise_http_error(self, status_code: int, body_text: str) -> None:
        if self.provider == "fawri_cloud":
            parsed: dict[str, Any] = {}
            try:
                parsed = json.loads(body_text)
            except ValueError:
                pass
            code = str(parsed.get("code") or "")
            detail = str(parsed.get("detail") or "").strip()
            if status_code == 429 and code in {"QUOTA_EXCEEDED", "VISION_QUOTA_EXCEEDED"}:
                q = parsed.get("quota") if isinstance(parsed.get("quota"), dict) else {}
                if q:
                    sess = load_cloud_session()
                    if sess:
                        sess["quota"] = q
                        save_cloud_session(sess)
                msg = (
                    "انتهت حصتك المجانية لليوم (20/20). سجّل في قائمة الانتظار لباقة Pro للمتابعة."
                    if code == "QUOTA_EXCEEDED"
                    else "انتهت حصة لقطات الشاشة اليومية (2/2). سجّل في قائمة الانتظار لباقة Pro للمزيد."
                )
                raise QuotaExceededError(msg, code=code, quota=q)
            if status_code == 401:
                clear_cloud_session()
                raise LLMError("انتهت أو أُلغيت جلسة النسخة التجريبية. أعد إدخال كود الدعوة والإيميل.")
            raise LLMError(detail or f"خدمة التجربة غير متاحة مؤقتاً (HTTP {status_code}).")
        if status_code in {401, 403}:
            env_key = PROVIDER_PRESETS.get(self.provider, {}).get("env_key", "API_KEY")
            raise LLMError(
                f"مفتاح API للمزوّد '{self.provider}' مرفوض أو غير صالح (HTTP {status_code}). "
                f"تحقق من {env_key} داخل ملف .env."
            )
        if status_code == 429:
            raise LLMError(f"تجاوزت حد الطلبات مؤقتاً للمزوّد '{self.provider}' (HTTP 429). حاول بعد قليل.")
        raise LLMError(f"{self.provider} HTTP {status_code}: {body_text[:350]}")

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        num_predict: int = 1024,
        known_tools: set[str] | None = None,
        on_token: Callable[[str], None] | None = None,
        **_ignored: Any,
    ) -> ChatResponse:
        stream = on_token is not None and self.provider != "fawri_cloud"
        body: dict[str, Any] = {
            "model": model,
            "messages": _to_openai_messages(
                messages,
                allow_images=_model_supports_vision(self.provider, model),
                require_thought_signature=(self.provider == "gemini"),
            ),
            "temperature": temperature,
            "max_tokens": max(256, num_predict),
            "stream": stream,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        # Unlock peak speed on Gemini 3.x Flash and Groq gpt-oss models by capping thinking level to 'low'.
        if self.provider == "gemini" and "flash" in model.lower() and "lite" not in model.lower():
            body["reasoning_effort"] = "low"
        elif self.provider == "groq" and "gpt-oss" in model.lower():
            body["reasoning_effort"] = "low"

        endpoint = self._endpoint()
        headers = self._headers()

        if self.provider == "fawri_cloud":
            proxy_body: dict[str, Any] = {
                "messages": body["messages"],
                "temperature": temperature,
                "max_tokens": min(2048, max(64, num_predict)),
            }
            if tools:
                proxy_body["tools"] = tools
            try:
                resp = self._http.post(endpoint, headers=headers, json=proxy_body)
                if resp.status_code >= 400:
                    self._raise_http_error(resp.status_code, resp.text)
                data = resp.json()
            except LLMError:
                raise
            except httpx.TimeoutException as exc:
                raise LLMError(f"انتهت مهلة الاتصال بخادم التجربة ({self.timeout_sec}s).") from exc
            except httpx.HTTPError as exc:
                raise LLMError("تعذّر الاتصال بخادم التجربة السحابية.") from exc

            if isinstance(data.get("quota"), dict):
                sess = load_cloud_session()
                if sess:
                    sess["quota"] = data["quota"]
                    save_cloud_session(sess)
            raw_content = str(data.get("content") or "")
            content = strip_thinking_blocks(raw_content)
            tool_calls = _parse_openai_tool_calls(data.get("tool_calls") or [])
            if not tool_calls and known_tools:
                content, tool_calls = extract_fallback_tool_calls(content, known_tools)
            if not tool_calls and content and on_token is not None:
                on_token(content)
            return ChatResponse(
                content=content,
                tool_calls=tool_calls,
                raw_message=data.get("raw_message") or {"role": "assistant", "content": raw_content},
                model="fawri-beta",
            )

        if not stream:
            try:
                resp = self._http.post(endpoint, headers=headers, json=body)
                if resp.status_code >= 400:
                    self._raise_http_error(resp.status_code, resp.text)
                data = resp.json()
            except LLMError:
                raise
            except httpx.TimeoutException as exc:
                raise LLMError(f"انتهت مهلة الاتصال بـ '{self.provider}' ({self.timeout_sec}s).") from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"تعذّر الاتصال بـ '{self.provider}': {exc}") from exc

            choice = ((data.get("choices") or [{}])[0]).get("message") or {}
            raw_content = choice.get("content") or ""
            content = strip_thinking_blocks(raw_content)
            tool_calls = _parse_openai_tool_calls(choice.get("tool_calls") or [])
            if not tool_calls and known_tools:
                content, tool_calls = extract_fallback_tool_calls(content, known_tools)
            usage = data.get("usage") or {}
            return ChatResponse(
                content=content,
                tool_calls=tool_calls,
                raw_message=choice,
                model=data.get("model") or model,
                eval_count=int(usage.get("completion_tokens") or 0),
            )

        content_parts: list[str] = []
        tc_acc: list[dict[str, Any]] = []
        tc_index_map: dict[Any, int] = {}
        resolved_model = model
        suppress_stream = False
        buffer = ""

        try:
            with self._http.stream("POST", endpoint, headers=headers, json=body) as resp:
                if resp.status_code >= 400:
                    err_txt = resp.read().decode("utf-8", errors="replace")
                    self._raise_http_error(resp.status_code, err_txt)
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("model"):
                        resolved_model = str(chunk["model"])
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    for tc_delta in delta.get("tool_calls") or []:
                        suppress_stream = True
                        raw_id = tc_delta.get("id")
                        raw_idx = tc_delta.get("index")
                        fn = tc_delta.get("function") or {}
                        fn_name = fn.get("name")
                        fn_args = fn.get("arguments")

                        # Gemini's OpenAI-compat SSE sometimes sends index=0 for multiple parallel calls;
                        # split slots cleanly whenever a new call id OR a brand-new complete call name arrives!
                        slot_pos: int | None = None
                        if raw_id and raw_id in tc_index_map:
                            slot_pos = tc_index_map[raw_id]
                        elif raw_id and raw_id not in tc_index_map:
                            slot_pos = len(tc_acc)
                            tc_acc.append({"id": str(raw_id), "name": "", "arguments": "", "extra_content": None})
                            tc_index_map[raw_id] = slot_pos
                        elif raw_idx is not None and raw_idx in tc_index_map:
                            candidate = tc_index_map[raw_idx]
                            existing = tc_acc[candidate]
                            if fn_name and existing["name"] and existing["arguments"].rstrip().endswith("}"):
                                slot_pos = len(tc_acc)
                                tc_acc.append({"id": "", "name": "", "arguments": "", "extra_content": None})
                                tc_index_map[raw_idx] = slot_pos
                            else:
                                slot_pos = candidate
                        elif raw_idx is not None:
                            slot_pos = len(tc_acc)
                            tc_acc.append({"id": "", "name": "", "arguments": "", "extra_content": None})
                            tc_index_map[raw_idx] = slot_pos
                        else:
                            if not tc_acc or (fn_name and tc_acc[-1]["name"]):
                                tc_acc.append({"id": "", "name": "", "arguments": "", "extra_content": None})
                            slot_pos = len(tc_acc) - 1

                        slot = tc_acc[slot_pos]
                        if tc_delta.get("extra_content"):
                            slot["extra_content"] = tc_delta["extra_content"]
                        if fn_name:
                            slot["name"] += str(fn_name)
                        if fn_args:
                            slot["arguments"] += str(fn_args)
                    text_delta = delta.get("content") or ""
                    if text_delta:
                        content_parts.append(text_delta)
                        if not suppress_stream and on_token is not None:
                            buffer += text_delta
                            head = buffer.lstrip()
                            if head.startswith(("<tool_call>", "<think>", "```json", "{")):
                                suppress_stream = True
                            elif len(head) >= 8 or "\n" in buffer:
                                on_token(buffer)
                                buffer = ""
        except LLMError:
            raise
        except httpx.TimeoutException as exc:
            raise LLMError(f"انتهت مهلة الاتصال بـ '{self.provider}' ({self.timeout_sec}s).") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"تعذّر الاتصال بـ '{self.provider}': {exc}") from exc

        if buffer and not suppress_stream and on_token is not None:
            on_token(buffer)

        raw_content = "".join(content_parts)
        content = strip_thinking_blocks(raw_content)
        tool_calls: list[ParsedToolCall] = []
        for slot in tc_acc:
            name = slot["name"].strip()
            if not name:
                continue
            raw_args = slot["arguments"].strip()
            try:
                parsed_args = json.loads(raw_args) if raw_args else {}
                if isinstance(parsed_args, dict):
                    parsed_args = {k: v for k, v in parsed_args.items() if k}
                else:
                    parsed_args = {"value": parsed_args}
            except json.JSONDecodeError:
                parsed_args = {}
            tool_calls.append(
                ParsedToolCall(
                    name=name,
                    arguments=parsed_args,
                    extra_content=slot.get("extra_content"),
                    id=slot.get("id") or None,
                )
            )

        if not tool_calls and known_tools:
            content, tool_calls = extract_fallback_tool_calls(content, known_tools)

        return ChatResponse(
            content=content,
            tool_calls=tool_calls,
            raw_message={"role": "assistant", "content": raw_content},
            model=resolved_model,
        )


def _parse_openai_tool_calls(raw_list: list[dict[str, Any]]) -> list[ParsedToolCall]:
    parsed: list[ParsedToolCall] = []
    for tc in raw_list:
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        raw_args = fn.get("arguments")
        if isinstance(raw_args, dict):
            args = raw_args
        elif isinstance(raw_args, str) and raw_args.strip():
            try:
                obj = json.loads(raw_args)
                if isinstance(obj, dict):
                    args = {k: v for k, v in obj.items() if k}
                else:
                    args = {"value": obj}
            except json.JSONDecodeError:
                args = {}
        else:
            args = {}
        parsed.append(
            ParsedToolCall(
                name=name,
                arguments=args,
                extra_content=tc.get("extra_content"),
                id=tc.get("id"),
            )
        )
    return parsed
