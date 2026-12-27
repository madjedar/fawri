"""Lightweight, non-intrusive update checker for Fawri desktop releases."""

from __future__ import annotations

import json
import re
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from local_agent import __version__

DEFAULT_RELEASES_URL = "https://fawri-website.pages.dev/api/releases/latest"
DEFAULT_FALLBACK_DOWNLOAD_URL = "https://fawri-website.pages.dev/"
DEFAULT_CHECK_INTERVAL_SEC = 12 * 3600
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "fawri-website.pages.dev",
    }
)

_SEMVER_RE = re.compile(
    r"^\s*v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<pre>[0-9A-Za-z.-]+))?",
)


def parse_version(raw: str | None) -> tuple[int, int, int, int, str] | None:
    """Parse a semver-like version into a comparable tuple.

    Final releases sort higher than pre-releases for the same major.minor.patch:
    (0, 2, 3, 1, "") > (0, 2, 3, 0, "beta.1").
    """
    if not raw or not isinstance(raw, str):
        return None
    m = _SEMVER_RE.match(raw)
    if not m:
        return None
    major = int(m.group("major"))
    minor = int(m.group("minor"))
    patch = int(m.group("patch"))
    pre = m.group("pre") or ""
    return (major, minor, patch, 0 if pre else 1, pre)


def is_newer_version(candidate: str | None, current: str | None) -> bool:
    """Return True if candidate version is strictly newer than current."""
    cand_v = parse_version(candidate)
    curr_v = parse_version(current)
    if cand_v is None or curr_v is None:
        return False
    return cand_v > curr_v


def is_safe_download_url(url: str | None) -> bool:
    """Allow only HTTPS URLs pointing to official Fawri/GitHub release hosts."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_DOWNLOAD_HOSTS


def update_cache_path(storage_dir: Path) -> Path:
    return Path(storage_dir) / "update_check.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _load_cache(storage_dir: Path) -> dict[str, Any]:
    path = update_cache_path(storage_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(storage_dir: Path, payload: dict[str, Any]) -> None:
    path = update_cache_path(storage_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def _normalize_release_payload(data: dict[str, Any]) -> dict[str, Any] | None:
    raw_version = str(data.get("version") or "").strip()
    if parse_version(raw_version) is None:
        return None
    clean_version = raw_version.lstrip("vV")

    raw_url = str(data.get("download_url") or data.get("external_url") or "").strip()
    download_url = raw_url if is_safe_download_url(raw_url) else DEFAULT_FALLBACK_DOWNLOAD_URL

    size_mb: float | None = None
    if data.get("size_mb") is not None:
        try:
            size_mb = round(float(data["size_mb"]), 2)
        except Exception:
            size_mb = None
    elif data.get("size_bytes") is not None:
        try:
            size_mb = round(float(data["size_bytes"]) / (1024 * 1024), 2)
        except Exception:
            size_mb = None

    return {
        "version": clean_version,
        "channel": str(data.get("channel") or "stable").strip(),
        "file_name": str(data.get("file_name") or "").strip() or None,
        "download_url": download_url,
        "size_mb": size_mb,
        "sha256": str(data.get("sha256") or "").strip() or None,
        "notes_ar": str(data.get("notes_ar") or "").strip(),
        "notes_en": str(data.get("notes_en") or "").strip(),
        "release_date": str(data.get("release_date") or "").strip() or None,
    }


def _build_status(
    *,
    current_version: str,
    latest: dict[str, Any] | None,
    dismissed_version: str | None,
    checked_at: str | None,
    cached: bool,
    ok: bool,
    error: str | None = None,
) -> dict[str, Any]:
    latest_version = latest.get("version") if latest else None
    update_available = bool(latest_version and is_newer_version(latest_version, current_version))
    dismissed = bool(
        update_available
        and dismissed_version
        and parse_version(dismissed_version) is not None
        and parse_version(latest_version) == parse_version(dismissed_version)
    )
    should_notify = update_available and not dismissed
    return {
        "ok": ok,
        "current_version": current_version.lstrip("vV"),
        "latest_version": latest_version,
        "update_available": update_available,
        "dismissed": dismissed,
        "should_notify": should_notify,
        "file_name": latest.get("file_name") if latest else None,
        "download_url": (latest.get("download_url") if latest else None) or DEFAULT_FALLBACK_DOWNLOAD_URL,
        "size_mb": latest.get("size_mb") if latest else None,
        "sha256": latest.get("sha256") if latest else None,
        "notes_ar": latest.get("notes_ar", "") if latest else "",
        "notes_en": latest.get("notes_en", "") if latest else "",
        "release_date": latest.get("release_date") if latest else None,
        "checked_at": checked_at,
        "cached": cached,
        "error": error,
    }


def get_cached_update_status(
    storage_dir: Path,
    *,
    current_version: str = __version__,
) -> dict[str, Any]:
    """Read the last cached update status immediately without making network requests."""
    cache = _load_cache(storage_dir)
    latest = cache.get("latest") if isinstance(cache.get("latest"), dict) else None
    return _build_status(
        current_version=current_version,
        latest=latest,
        dismissed_version=cache.get("dismissed_version"),
        checked_at=cache.get("last_checked_at"),
        cached=True,
        ok=latest is not None,
        error=None,
    )


def check_for_updates(
    storage_dir: Path,
    *,
    current_version: str = __version__,
    url: str = DEFAULT_RELEASES_URL,
    force: bool = False,
    min_interval_sec: int = DEFAULT_CHECK_INTERVAL_SEC,
    timeout_sec: float = 6.0,
    http_get: Callable[..., httpx.Response] | None = None,
) -> dict[str, Any]:
    """Check the official releases endpoint with local caching and graceful offline fallback."""
    cache = _load_cache(storage_dir)
    cached_latest = cache.get("latest") if isinstance(cache.get("latest"), dict) else None
    dismissed_version = cache.get("dismissed_version")
    last_checked_raw = cache.get("last_checked_at")

    if not force and cached_latest is not None:
        last_dt = _parse_iso(last_checked_raw)
        if last_dt is not None:
            age_sec = (datetime.now(timezone.utc) - last_dt).total_seconds()
            if 0 <= age_sec < min_interval_sec:
                return _build_status(
                    current_version=current_version,
                    latest=cached_latest,
                    dismissed_version=dismissed_version,
                    checked_at=last_checked_raw,
                    cached=True,
                    ok=True,
                )

    getter = http_get or httpx.get
    try:
        resp = getter(url, timeout=timeout_sec, follow_redirects=True, headers={"Accept": "application/json"})
        resp.raise_for_status()
        raw_json = resp.json()
        if not isinstance(raw_json, dict):
            raise ValueError("Invalid releases payload")
        normalized = _normalize_release_payload(raw_json)
        if normalized is None:
            raise ValueError("Missing or invalid release version")
    except Exception as exc:
        return _build_status(
            current_version=current_version,
            latest=cached_latest,
            dismissed_version=dismissed_version,
            checked_at=last_checked_raw,
            cached=True,
            ok=False,
            error=str(exc) or type(exc).__name__,
        )

    checked_at = _utc_now_iso()
    new_cache: dict[str, Any] = {
        "last_checked_at": checked_at,
        "dismissed_version": dismissed_version,
        "latest": normalized,
    }
    _save_cache(storage_dir, new_cache)
    return _build_status(
        current_version=current_version,
        latest=normalized,
        dismissed_version=dismissed_version,
        checked_at=checked_at,
        cached=False,
        ok=True,
    )


def dismiss_update(
    version: str,
    storage_dir: Path,
    *,
    current_version: str = __version__,
) -> dict[str, Any]:
    """Suppress update banner notifications for the specified version only."""
    clean = str(version or "").strip().lstrip("vV")
    if parse_version(clean) is None:
        raise ValueError(f"Invalid version: {version}")
    cache = _load_cache(storage_dir)
    cache["dismissed_version"] = clean
    _save_cache(storage_dir, cache)
    latest = cache.get("latest") if isinstance(cache.get("latest"), dict) else None
    return _build_status(
        current_version=current_version,
        latest=latest,
        dismissed_version=clean,
        checked_at=cache.get("last_checked_at"),
        cached=True,
        ok=True,
    )


def open_download_url(storage_dir: Path, *, current_version: str = __version__) -> tuple[bool, str]:
    """Open the validated official release download URL in the user's default browser."""
    status = get_cached_update_status(storage_dir, current_version=current_version)
    target = status.get("download_url") or DEFAULT_FALLBACK_DOWNLOAD_URL
    if not is_safe_download_url(target):
        target = DEFAULT_FALLBACK_DOWNLOAD_URL
    opened = bool(webbrowser.open(target))
    return opened, target
