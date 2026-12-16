"""Pure-function structured error classification for media/live diagnostics.

Maps free-text errors, HTTP status codes, and live stop reasons into stable
machine-readable short codes without altering existing exception hierarchies.
"""

from __future__ import annotations

import re
from typing import Any

ERROR_CATALOG: dict[str, dict[str, str]] = {
    "auth_expired": {
        "code": "auth_expired",
        "label": "登录会话失效",
        "hint": "请重新登录或更新 Cookie（HTTP 401）；注意区分 403 链接过期。",
    },
    "url_expired": {
        "code": "url_expired",
        "label": "链接过期或无权访问",
        "hint": "媒体或直播播放地址可能已过期（403/404/410），请重新同步或检查原帖权限。",
    },
    "probe_failed": {
        "code": "probe_failed",
        "label": "探测或内容校验失败",
        "hint": "输出媒体未通过 ffprobe/内容校验或接口返回异常，原始分片未被覆盖。",
    },
    "network_proxy": {
        "code": "network_proxy",
        "label": "网络或代理异常",
        "hint": "请检查网络连通性、代理开关/端口，或适当降低下载并发数。",
    },
    "mux_failed": {
        "code": "mux_failed",
        "label": "封装或转码失败",
        "hint": "请检查 ffmpeg 可执行文件路径与版本；中断保留的 .ts 分片可手动合并。",
    },
    "disk_error": {
        "code": "disk_error",
        "label": "磁盘空间或文件权限异常",
        "hint": "请检查磁盘剩余空间、目标目录写入权限或文件是否被占用/移除。",
    },
    "cancelled": {
        "code": "cancelled",
        "label": "任务已取消或中断",
        "hint": "任务由用户主动停止或应用中断退出，可按需重试或合并保留的分片。",
    },
    "unknown_error": {
        "code": "unknown_error",
        "label": "其他错误",
        "hint": "请查看脱敏诊断摘要中的详细错误说明。",
    },
}

_RE_HTTP_401 = re.compile(r"(?:http(?:/\d(?:\.\d)?)?\s+|status=|code=)-?401\b", re.IGNORECASE)
_RE_HTTP_EXPIRED = re.compile(
    r"(?:http(?:/\d(?:\.\d)?)?\s+|status=|code=)(?:403|404|410)\b|\b(?:403|404|410)\s+client\s+error\b",
    re.IGNORECASE,
)
_RE_HTTP_TRANSIENT = re.compile(
    r"(?:http(?:/\d(?:\.\d)?)?\s+|status=|code=)(?:429|500|502|503|504)\b|\b(?:429|500|502|503|504)\s+(?:client|server)\s+error\b",
    re.IGNORECASE,
)


def _classify_message(raw: str) -> str:
    low = raw.lower()
    if not low:
        return "unknown_error"

    # 1. Explicit HTTP status codes first so "HTTP 403 Unauthorized" stays
    # url_expired and "non-json response HTTP 502" stays network_proxy.
    if _RE_HTTP_401.search(low):
        return "auth_expired"
    if _RE_HTTP_EXPIRED.search(low):
        return "url_expired"
    if _RE_HTTP_TRANSIENT.search(low):
        return "network_proxy"

    # 2. Explicit authentication expiry phrases
    if (
        "未登录" in low
        or "会话失效" in low
        or "authentication required" in low
        or "unauthorized" in low
        or "ログイン" in raw
    ):
        return "auth_expired"

    # 3. User cancellation / app interruption
    if (
        "用户取消" in raw
        or "manual stop" in low
        or "merge cancelled" in low
        or "interrupted (app closed" in low
    ):
        return "cancelled"

    # 4. Local filesystem / disk / permission issues
    if any(
        tok in low
        for tok in (
            "no space left",
            "disk full",
            "errno 28",
            "errno 13",
            "winerror 112",
            "winerror 5",
            "permission denied",
            "permissionerror",
            "prepare failed",
            "rename failed",
            "本地文件缺失",
        )
    ):
        return "disk_error"

    # 5. Probe / content validation / API pagination or schema errors
    if any(
        tok in low
        for tok in (
            "ffprobe",
            "corrupt",
            "invalid nal",
            "non-json",
            "pagination",
            "got html/xml error page",
            "got m3u8 playlist via http",
            "mp4 too small",
            "truncated body",
            "size mismatch",
            "empty body",
        )
    ):
        return "probe_failed"

    # 6. Expired/forbidden media or live playback URL phrases
    if (
        "expired" in low
        or "playbackurl" in low
        or "server returned 403" in low
        or "server returned 404" in low
        or "server returned 410" in low
    ):
        return "url_expired"

    # 7. Network / proxy / timeout / transient upstream errors (before generic ffmpeg/mux)
    if any(
        tok in low
        for tok in (
            "timed out",
            "timeout",
            "proxy",
            "httpproxy",
            "connection",
            "handshake",
            "reset by peer",
            "incompleteread",
            "getaddrinfo",
            "name resolution",
            "ssl",
            "tls",
            "network",
            "stream stalled",
            "no data within",
        )
    ):
        return "network_proxy"

    # 8. Local mux / ffmpeg / concat failures
    if any(
        tok in low
        for tok in (
            "merge failed",
            "找不到 ffmpeg",
            "ffmpeg",
            "concat",
            "spawn failed",
        )
    ):
        return "mux_failed"

    return "unknown_error"


def classify_error(
    message: Any = "",
    *,
    status_code: int | None = None,
    stop_reason: str = "",
) -> str:
    """Classify an error message / HTTP status / live stop_reason into a stable code."""
    if status_code is not None:
        try:
            sc = int(status_code)
        except (TypeError, ValueError):
            sc = 0
        if sc == 401:
            return "auth_expired"
        if sc in {403, 404, 410}:
            return "url_expired"
        if sc in {429, 500, 502, 503, 504}:
            return "network_proxy"

    # Inspect explicit error text before stop_reason so merge/disk/probe errors
    # occurring during manual_stop or stall_timeout are never masked.
    raw = str(message or "").strip()
    if raw:
        msg_code = _classify_message(raw)
        if msg_code != "unknown_error":
            return msg_code

    reason = str(stop_reason or "").strip().lower()
    if reason in {"manual_stop", "interrupted", "limit_seconds", "limit_bytes", "manual_merge"}:
        return "cancelled"
    if reason in {"stall_timeout", "startup_timeout"}:
        return "network_proxy"
    if reason == "error_exit":
        return "mux_failed"

    return "unknown_error"


def error_meta(code: str) -> dict[str, str]:
    """Return display label and remediation hint for a structured error code."""
    return dict(ERROR_CATALOG.get(str(code or "").strip().lower(), ERROR_CATALOG["unknown_error"]))
