"""Cloud STT (Groq Whisper large-v3-turbo) and optional TTS (Edge Neural) for LocalAgent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from local_agent.bidi import has_arabic
from local_agent.cloud_client import PROVIDER_PRESETS, get_provider_api_key, load_cloud_session

GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_STT_MODEL = "whisper-large-v3-turbo"
DEFAULT_AR_VOICE = "ar-SA-HamedNeural"
DEFAULT_EN_VOICE = "en-US-AriaNeural"

_SILENCE_HALLUCINATIONS = re.compile(
    r"^\s*(?:"
    r"thank\s+you\.?|thanks\s+for\s+watching\.?|thanks\.?|you\.?|bye\.?|okay\.?|ok\.?|mm-?hmm\.?|"
    r"subtitles?\s+by.*|amara\.org.*|music|\[.*\]|\(.*\)|"
    r"شكرا(?:ً)?(?:\s+(?:لك|لكم|للمشاهدة|جزيلا))?\.?|اشترك\s+في\s+القناة.*|ترجمة.*|"
    r"[.\s,…!؟?]+"
    r")\s*$",
    re.IGNORECASE,
)

_MARKDOWN_CLEAN_RE = re.compile(r"```.*?```|`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|#+\s*", re.DOTALL)
_URL_RE = re.compile(r"https?://\S+")


class VoiceError(RuntimeError):
    """Raised when cloud transcription or speech synthesis fails."""


@dataclass
class TranscriptionResult:
    """Normalized transcription output with silence-hallucination metadata."""

    text: str
    language: str = ""
    duration_sec: float = 0.0
    model: str = DEFAULT_STT_MODEL
    dropped_reason: str | None = None


def _is_likely_silence_hallucination(text: str, segments: list[dict[str, Any]]) -> str | None:
    clean = text.strip()
    if not clean:
        return "empty"
    if _SILENCE_HALLUCINATIONS.match(clean):
        return "hallucination_phrase"
    if segments:
        no_speech_vals = [float(s.get("no_speech_prob", 0.0)) for s in segments if isinstance(s, dict)]
        avg_logprobs = [float(s.get("avg_logprob", 0.0)) for s in segments if isinstance(s, dict)]
        max_no_speech = max(no_speech_vals) if no_speech_vals else 0.0
        min_logprob = min(avg_logprobs) if avg_logprobs else 0.0
        if max_no_speech >= 0.72:
            return "no_speech_prob"
        if max_no_speech >= 0.45 and min_logprob < -1.15:
            return "low_confidence_silence"
    return None


def transcribe_audio(
    audio_bytes: bytes,
    *,
    filename: str = "speech.webm",
    content_type: str = "audio/webm",
    language: str = "auto",
    model: str = DEFAULT_STT_MODEL,
    timeout_sec: float = 30.0,
    prefer_cloud: bool = False,
    client: httpx.Client | None = None,
) -> TranscriptionResult:
    """Transcribe recorded microphone audio via Fawri Cloud proxy (Beta) or direct Groq Whisper."""
    if not audio_bytes or len(audio_bytes) < 512:
        return TranscriptionResult(text="", model=model, dropped_reason="too_short")

    lang = (language or "auto").strip().lower()
    safe_ct = (content_type or "audio/webm").split(";")[0].strip() or "audio/webm"
    safe_name = filename.strip() or "speech.webm"
    if "." not in safe_name:
        ext = "wav" if "wav" in safe_ct else "ogg" if "ogg" in safe_ct else "mp4" if "mp4" in safe_ct else "webm"
        safe_name = f"{safe_name}.{ext}"

    direct_groq_key = get_provider_api_key("groq")
    sess = load_cloud_session()
    beta_token = str(sess.get("token") or "").strip()
    use_cloud = prefer_cloud or (not direct_groq_key and bool(beta_token))
    if use_cloud:
        if not beta_token:
            raise VoiceError("فعّل نسختك التجريبية (Beta) بكود الدعوة أولاً لاستخدام الأوامر الصوتية.")
        base_url = str(sess.get("base_url") or PROVIDER_PRESETS["fawri_cloud"]["base_url"]).rstrip("/")
        owns_client = client is None
        http = client or httpx.Client(timeout=timeout_sec)
        fallback_to_groq = False
        try:
            resp = http.post(
                f"{base_url}/api/voice/transcribe",
                params={"lang": lang},
                headers={
                    "Authorization": f"Bearer {beta_token}",
                    "Content-Type": safe_ct,
                    "X-Filename": safe_name,
                },
                content=audio_bytes,
            )
            if resp.status_code == 401:
                raise VoiceError("انتهت جلسة النسخة التجريبية — أعد تفعيل كود الدعوة.")
            if resp.status_code == 429:
                try:
                    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
                except ValueError:
                    data = {}
                if data.get("code") == "QUOTA_EXCEEDED":
                    raise VoiceError("انتهت حصتك المجانية لليوم — سجّل في قائمة الانتظار لباقة Pro للمتابعة.")
                raise VoiceError("الخدمة الصوتية مزدحمة مؤقتاً — حاول بعد لحظات.")
            if resp.status_code >= 500 and direct_groq_key:
                fallback_to_groq = True
            elif resp.status_code >= 400:
                raise VoiceError(f"تعذّر تحويل الصوت مؤقتاً (HTTP {resp.status_code}).")
            else:
                try:
                    data = resp.json()
                except ValueError as exc:
                    if direct_groq_key:
                        fallback_to_groq = True
                    else:
                        raise VoiceError("استجابة غير صالحة من خدمة الصوت السحابية.") from exc
                if not fallback_to_groq:
                    return TranscriptionResult(
                        text=str(data.get("text") or ""),
                        language=str(data.get("language") or ""),
                        duration_sec=float(data.get("duration_sec") or 0.0),
                        model="fawri-voice",
                        dropped_reason=data.get("dropped_reason"),
                    )
        except VoiceError:
            raise
        except httpx.TimeoutException as exc:
            if direct_groq_key:
                fallback_to_groq = True
            else:
                raise VoiceError(f"انتهت مهلة تحويل الصوت ({timeout_sec}s).") from exc
        except httpx.HTTPError as exc:
            if direct_groq_key:
                fallback_to_groq = True
            else:
                raise VoiceError("تعذّر الاتصال بخدمة الصوت السحابية — تحقق من الاتصال بالإنترنت أو أعد تفعيل Beta.") from exc
        finally:
            if owns_client:
                http.close()

        if not fallback_to_groq:
            raise VoiceError("تعذّر الاتصال بخدمة الصوت السحابية.")

    api_key = direct_groq_key
    if not api_key:
        raise VoiceError("فعّل نسختك التجريبية (Beta) بكود الدعوة أو أضف GROQ_API_KEY لتفعيل الإدخال الصوتي.")

    form_data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
        "temperature": "0",
    }
    if lang in {"ar", "en"}:
        form_data["language"] = lang

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_sec)
    try:
        resp = http.post(
            GROQ_TRANSCRIBE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": (safe_name, audio_bytes, safe_ct)},
            data=form_data,
        )
        if resp.status_code in {401, 403}:
            raise VoiceError("مفتاح GROQ_API_KEY مرفوض أو غير صالح لخدمة الصوت.")
        if resp.status_code == 429:
            raise VoiceError("تجاوزت حد طلبات الصوت مؤقتاً على Groq (HTTP 429).")
        if resp.status_code >= 400:
            raise VoiceError(f"فشل تحويل الصوت إلى نص (HTTP {resp.status_code}): {resp.text[:220]}")
        payload = resp.json()
    except VoiceError:
        raise
    except httpx.TimeoutException as exc:
        raise VoiceError(f"انتهت مهلة تحويل الصوت ({timeout_sec}s).") from exc
    except httpx.HTTPError as exc:
        raise VoiceError(f"تعذّر الاتصال بخدمة الصوت في Groq: {exc}") from exc
    finally:
        if owns_client:
            http.close()

    raw_text = str(payload.get("text") or "").strip()
    segments = payload.get("segments") if isinstance(payload.get("segments"), list) else []
    dropped = _is_likely_silence_hallucination(raw_text, segments)
    return TranscriptionResult(
        text="" if dropped else raw_text,
        language=str(payload.get("language") or ""),
        duration_sec=float(payload.get("duration") or 0.0),
        model=model,
        dropped_reason=dropped,
    )


def clean_text_for_speech(text: str, max_chars: int = 800) -> str:
    """Strip markdown/code blocks/URLs before optional TTS playback."""
    cleaned = _URL_RE.sub("", text or "")
    cleaned = _MARKDOWN_CLEAN_RE.sub(lambda m: m.group(1) or m.group(2) or m.group(3) or " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0]
    return cleaned


def default_voice_for_text(text: str) -> str:
    """Pick natural Arabic or English Edge Neural voice based on script."""
    return DEFAULT_AR_VOICE if has_arabic(text) else DEFAULT_EN_VOICE


async def synthesize_edge_tts(text: str, *, voice: str | None = None) -> bytes:
    """Synthesize MP3 audio bytes via free Edge Neural TTS (optional, off by default)."""
    clean = clean_text_for_speech(text)
    if not clean:
        return b""
    try:
        import edge_tts  # type: ignore[import-not-found]
    except ImportError as exc:
        raise VoiceError("مكتبة edge-tts غير مثبتة.") from exc

    selected_voice = (voice or "").strip() or default_voice_for_text(clean)
    comm = edge_tts.Communicate(clean, selected_voice)
    chunks: list[bytes] = []
    async for chunk in comm.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    audio = b"".join(chunks)
    if not audio:
        raise VoiceError("لم يُرجع محرك الصوت أي بيانات.")
    return audio
