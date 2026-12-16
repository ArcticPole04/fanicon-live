from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


_WIN_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_SPACE = re.compile(r"\s+")

# Minimum valid size (bytes) for a completed MP4 archive, shared by DB checks,
# local completeness checks, and HLS download validation.
MIN_MP4_BYTES = 2_000


def safe_name(name: str, max_len: int = 80) -> str:
    s = (name or "").strip() or "unknown"
    s = _WIN_INVALID.sub("_", s)
    s = _MULTI_SPACE.sub(" ", s).strip(" .")
    if not s:
        s = "unknown"
    return s[:max_len]


def ext_from_url(url: str, default: str = ".bin") -> str:
    if not url:
        return default
    path = unquote(urlparse(url).path)
    suffix = Path(path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".m4a", ".mp3", ".mov", ".m3u8", ".ts"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    # GCS sometimes ends without useful suffix; sniff common patterns
    low = url.lower()
    for key, ext in (
        (".jpeg", ".jpg"),
        (".jpg", ".jpg"),
        (".png", ".png"),
        (".webp", ".webp"),
        (".gif", ".gif"),
        (".mp4", ".mp4"),
        (".m3u8", ".m3u8"),
        (".m4a", ".m4a"),
        (".mp3", ".mp3"),
    ):
        if key in low:
            return ext
    return default


def url_fingerprint(url: str) -> str:
    """Stable short id from URL path (ignore query/sign)."""
    if not url:
        return "empty"
    p = urlparse(url)
    base = f"{p.netloc}{p.path}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:12]


def filename_from_url(url: str) -> str:
    path = unquote(urlparse(url).path)
    name = Path(path).name
    if not name or name in {"/", "."}:
        return url_fingerprint(url) + ext_from_url(url)
    return safe_name(name, 120)


def dig(obj: Any, *keys: str, default=None):
    cur = obj
    for k in keys:
        if cur is None:
            return default
        if isinstance(cur, dict):
            cur = cur.get(k, default if k == keys[-1] else None)
        else:
            return default
    return cur if cur is not None else default


def sleep_rate(sec: float) -> None:
    if sec and sec > 0:
        time.sleep(sec)


def ym_from_ts(ts: Any) -> tuple[str, str]:
    """Return (yyyy, mm) from unix sec/ms or ISO-ish string."""
    import datetime as dt

    now = dt.datetime.now()
    if ts is None:
        return f"{now.year:04d}", f"{now.month:02d}"
    try:
        if isinstance(ts, (int, float)):
            val = float(ts)
            if val > 1e12:  # ms
                val /= 1000.0
            d = dt.datetime.fromtimestamp(val)
            return f"{d.year:04d}", f"{d.month:02d}"
        s = str(ts)
        # 2026-07-21T... or 2026/07/21
        m = re.search(r"(20\d{2})[-/](\d{1,2})", s)
        if m:
            return m.group(1), f"{int(m.group(2)):02d}"
    except Exception:
        pass
    return f"{now.year:04d}", f"{now.month:02d}"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def to_rel_under_root(path: Path | str, root: Path) -> str:
    """Store path relative to tool root when inside it; preserve external absolute paths."""
    root = Path(root).resolve()
    p = Path(path)
    try:
        p = p.resolve()
    except OSError:
        p = Path(path)
    if p.is_relative_to(root):
        return str(p.relative_to(root))
    return str(p)


def resolve_under_root(stored: str | Path | None, root: Path) -> Path | None:
    """Resolve DB/config stored path against tool root while blocking relative traversal."""
    if stored is None or stored == "":
        return None
    root = Path(root).resolve()
    p = Path(str(stored))
    if not p.is_absolute():
        cand = (root / p).resolve()
        if not cand.is_relative_to(root):
            return None
        return cand
    try:
        if p.exists():
            return p.resolve()
    except OSError:
        pass
    # Legacy cross-drive relocation fallback: only remap \media\... tail under root.
    s = str(p).replace("/", "\\")
    idx = s.lower().find("\\media\\")
    if idx >= 0:
        tail = s[idx + 1 :]
        cand = (root / tail).resolve()
        if cand.is_relative_to(root) and cand.exists():
            return cand
    return p


_RE_URL_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^\s/?#'\"<>|]+@)")
_RE_BOT_TOKEN = re.compile(r"(/bot)[^/\s'\"<>|]+(/)", re.IGNORECASE)
_RE_DISCORD_WEBHOOK = re.compile(r"(/api/webhooks/[^/\s'\"<>|]+/)[^/\s?'\"<>|]+", re.IGNORECASE)
_RE_SLACK_WEBHOOK = re.compile(r"(/services/[^/\s'\"<>|]+/[^/\s'\"<>|]+/)[^/\s?'\"<>|]+", re.IGNORECASE)
_RE_SENSITIVE_QS = re.compile(
    r"([?&](?:token|key|sig|signature|auth|authorization|password|passwd|pwd|secret|"
    r"access_token|id_token|refresh_token|session|cookie|policy|key-pair-id|"
    r"x-amz-signature|x-amz-credential|x-amz-security-token|googleaccessid|"
    r"credential|api_key|apikey)=)[^&\s'\"<>|)\]]+",
    re.IGNORECASE,
)
_RE_URL_IN_TEXT = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"<>|]+")
_RE_AUTH_HEADER = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie|x-csrf-token)(\s*[:=]\s*)([^\r\n]+)"
)


def redact_url(text: str) -> str:
    """Mask URL userinfo, webhook/bot tokens, and sensitive query params for logging."""
    s = str(text or "")
    s = _RE_URL_USERINFO.sub(r"\1***@", s)
    s = _RE_BOT_TOKEN.sub(r"\1***\2", s)
    s = _RE_DISCORD_WEBHOOK.sub(r"\1***", s)
    s = _RE_SLACK_WEBHOOK.sub(r"\1***", s)
    s = _RE_SENSITIVE_QS.sub(r"\1***", s)
    return s


def safe_int(
    val: Any,
    default: int,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Parse an integer safely: rejects bool/NaN/Inf, preserves explicit 0, and clamps."""
    if val is None or val == "" or isinstance(val, bool):
        n = int(default)
    elif isinstance(val, int):
        n = val
    elif isinstance(val, float):
        n = int(val) if math.isfinite(val) else int(default)
    else:
        try:
            n = int(str(val).strip())
        except (TypeError, ValueError):
            n = int(default)
    if min_val is not None:
        n = max(int(min_val), n)
    if max_val is not None:
        n = min(int(max_val), n)
    return n


def safe_finite_float(
    val: Any,
    default: float = 0.0,
    *,
    min_val: float | None = None,
) -> float:
    """Parse a finite float safely: rejects bool, NaN, +/-Inf, overflow, and values < min_val.

    Values below ``min_val`` are rejected and fall back to ``default`` (unlike
    ``safe_int`` which clamps into ``[min_val, max_val]``); ``-0.0`` is
    normalized to ``0.0``.
    """
    if val is None or val == "" or isinstance(val, bool):
        f = float(default)
    else:
        try:
            f = float(val)
        except (TypeError, ValueError, OverflowError):
            f = float(default)
    if not math.isfinite(f):
        f = float(default)
    if min_val is not None and f < min_val:
        f = float(default)
    if f == 0.0:
        f = 0.0
    return f


def redact_text(text: Any) -> str:
    """Redact credentials, signed URL params, and auth headers in arbitrary error/log text."""
    s = str(text or "")
    if not s:
        return ""
    s = _RE_URL_IN_TEXT.sub(lambda m: redact_url(m.group(0)), s)
    s = _RE_AUTH_HEADER.sub(r"\1\2***", s)
    return s


class RedactingFormatter(logging.Formatter):
    """Logging formatter that guarantees URL credentials, tokens, and auth headers
    (including inside formatted exception tracebacks) are always redacted before emission."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))
