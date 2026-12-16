"""Archive health check (residuals & missing files) and per-fanclub storage analytics."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import platform
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .db import Database
from .errors import classify_error, error_meta
from .util import redact_text, resolve_under_root


@dataclass
class FanclubStorage:
    fanclub_id: int
    name: str
    image_bytes: int = 0
    video_bytes: int = 0
    live_bytes: int = 0
    voice_bytes: int = 0
    other_bytes: int = 0
    file_count: int = 0
    total_bytes: int = 0


@dataclass
class ResidualItem:
    kind: str  # "part_file" | "empty_live_dir"
    path: Path
    bytes: int = 0


@dataclass
class MissingMediaItem:
    id: int
    fanclub_id: int
    fanclub_name: str
    source: str
    media_kind: str
    local_path: str
    url: str


@dataclass
class DoctorReport:
    media_root: Path
    storage: list[FanclubStorage] = field(default_factory=list)
    total_bytes: int = 0
    total_files: int = 0
    residuals: list[ResidualItem] = field(default_factory=list)
    residual_bytes: int = 0
    missing: list[MissingMediaItem] = field(default_factory=list)
    missing_live: list[dict[str, Any]] = field(default_factory=list)
    error_counts: dict[str, int] = field(default_factory=dict)


def _is_under_any(path: Path, parents: set[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for par in parents:
        if rp == par or par in rp.parents:
            return True
    return False


def scan_archive_health(db: Database, cfg: dict[str, Any]) -> DoctorReport:
    """Scan local storage breakdown, residual temp files/empty live dirs, and missing ok files."""
    tool_root = Path(cfg.get("_root") or db.tool_root).resolve()
    raw_media = Path(cfg.get("media_dir") or (tool_root / "media"))
    media_root = raw_media.resolve() if raw_media.is_absolute() else (tool_root / raw_media).resolve()

    fc_names: dict[int, str] = {}
    for r in db.fetchall("SELECT fanclub_id, name FROM fanclubs"):
        fc_names[int(r["fanclub_id"])] = str(r["name"] or f"fanclub_{r['fanclub_id']}")

    buckets: dict[int, FanclubStorage] = {}

    def _bucket(fid: int) -> FanclubStorage:
        st = buckets.get(fid)
        if st is None:
            st = FanclubStorage(fanclub_id=fid, name=fc_names.get(fid, f"fanclub_{fid}"))
            buckets[fid] = st
        return st

    seen_files: set[Path] = set()
    missing: list[MissingMediaItem] = []

    rows = db.fetchall(
        "SELECT id, fanclub_id, source, media_kind, local_path, url "
        "FROM media_files WHERE status='ok' ORDER BY id ASC"
    )
    for r in rows:
        fid = int(r["fanclub_id"])
        lp = str(r["local_path"] or "")
        abs_p = resolve_under_root(lp, tool_root) if lp else None
        is_valid = False
        if abs_p is not None and abs_p.is_file():
            try:
                is_valid = abs_p.stat().st_size > 0
            except OSError:
                is_valid = False
        if not is_valid:
            missing.append(
                MissingMediaItem(
                    id=int(r["id"]),
                    fanclub_id=fid,
                    fanclub_name=fc_names.get(fid, str(fid)),
                    source=str(r["source"] or ""),
                    media_kind=str(r["media_kind"] or ""),
                    local_path=lp,
                    url=str(r["url"] or ""),
                )
            )
            continue

        resolved_p = abs_p.resolve()
        if resolved_p in seen_files:
            continue
        seen_files.add(resolved_p)
        try:
            sz = int(resolved_p.stat().st_size)
        except OSError:
            sz = 0

        st = _bucket(fid)
        st.file_count += 1
        st.total_bytes += sz
        kind = str(r["media_kind"] or "").lower()
        if kind in ("image", "thumb", "profile", "cover", "avatar", "ogp"):
            st.image_bytes += sz
        elif kind == "video":
            st.video_bytes += sz
        elif kind == "live":
            st.live_bytes += sz
        elif kind == "voice":
            st.voice_bytes += sz
        else:
            st.other_bytes += sz

    # Also include completed live_recordings MP4s not already counted via media_files
    missing_live: list[dict[str, Any]] = []
    for rr in db.fetchall(
        "SELECT id, fanclub_id, local_path FROM live_recordings WHERE status='completed' AND local_path != ''"
    ):
        fid = int(rr["fanclub_id"])
        abs_p = resolve_under_root(str(rr["local_path"]), tool_root)
        live_ok = False
        if abs_p is not None and abs_p.is_file():
            try:
                live_ok = abs_p.stat().st_size > 0
            except OSError:
                live_ok = False
        if not live_ok:
            missing_live.append(
                {"id": int(rr["id"]), "fanclub_id": fid, "local_path": str(rr["local_path"])}
            )
            continue
        assert abs_p is not None
        resolved_p = abs_p.resolve()
        if resolved_p in seen_files:
            continue
        seen_files.add(resolved_p)
        try:
            sz = int(resolved_p.stat().st_size)
        except OSError:
            sz = 0
        st = _bucket(fid)
        st.file_count += 1
        st.total_bytes += sz
        st.live_bytes += sz

    # Active recording directories must never be touched as residuals
    active_dirs: set[Path] = set()
    for ar in db.fetchall(
        "SELECT local_path FROM live_recordings WHERE status='recording' AND local_path != ''"
    ):
        ap = resolve_under_root(str(ar["local_path"]), tool_root)
        if ap is not None:
            active_dirs.add(ap.resolve())

    residuals: list[ResidualItem] = []
    if media_root.exists() and media_root.is_dir():
        for dirpath, _dirnames, filenames in os.walk(media_root):
            cur_dir = Path(dirpath)
            if _is_under_any(cur_dir, active_dirs):
                continue
            for fn in filenames:
                low = fn.lower()
                if (
                    low.endswith(".part")
                    or low.endswith(".part.mp4")
                    or low.endswith(".tmp")
                    or low.endswith(".aria2")
                ):
                    fp = cur_dir / fn
                    try:
                        sz = int(fp.stat().st_size)
                    except OSError:
                        sz = 0
                    residuals.append(ResidualItem(kind="part_file", path=fp, bytes=sz))

        live_root = media_root / "_live"
        if live_root.exists() and live_root.is_dir():
            for child in live_root.iterdir():
                if not child.is_dir():
                    continue
                if child.resolve() in active_dirs:
                    continue
                try:
                    if not any(child.iterdir()):
                        residuals.append(ResidualItem(kind="empty_live_dir", path=child, bytes=0))
                except OSError:
                    continue

    storage_list = sorted(buckets.values(), key=lambda x: x.total_bytes, reverse=True)
    total_bytes = sum(s.total_bytes for s in storage_list)
    total_files = sum(s.file_count for s in storage_list)
    residual_bytes = sum(it.bytes for it in residuals)
    error_counts = _collect_error_breakdown(db)["total"]

    return DoctorReport(
        media_root=media_root,
        storage=storage_list,
        total_bytes=total_bytes,
        total_files=total_files,
        residuals=residuals,
        residual_bytes=residual_bytes,
        missing=missing,
        missing_live=missing_live,
        error_counts=error_counts,
    )


def clean_residuals(items: list[ResidualItem], media_root: Path) -> dict[str, int]:
    """Safely delete residual temp files and empty live dirs strictly inside media_root."""
    root_resolved = Path(media_root).resolve()
    removed_files = 0
    removed_dirs = 0
    freed_bytes = 0
    skipped = 0

    for it in items:
        try:
            p = Path(it.path).resolve()
            if p == root_resolved or not p.is_relative_to(root_resolved):
                skipped += 1
                continue
            if it.kind == "part_file":
                if p.is_file():
                    sz = int(p.stat().st_size)
                    p.unlink(missing_ok=True)
                    removed_files += 1
                    freed_bytes += sz
            elif it.kind == "empty_live_dir":
                if p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
                    removed_dirs += 1
        except OSError:
            skipped += 1

    return {
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "freed_bytes": freed_bytes,
        "skipped": skipped,
    }


def mark_missing_for_retry(db: Database, media_ids: list[int]) -> int:
    """Mark missing ok rows as 'fail' so Feature 1 retry can re-download them."""
    ids = [int(x) for x in media_ids if x is not None]
    if not ids:
        return 0
    updated = 0
    for i in range(0, len(ids), 400):
        chunk = ids[i : i + 400]
        placeholders = ",".join("?" for _ in chunk)
        cur = db.execute(
            f"UPDATE media_files SET status='fail', error='本地文件缺失（体检标记待补拉）' "
            f"WHERE status='ok' AND id IN ({placeholders})",
            chunk,
        )
        updated += int(cur.rowcount or 0)
    db.commit()
    return updated


def find_recoverable_cancelled_skips(db: Database) -> list[dict[str, Any]]:
    """Locate legacy 'skip' rows caused by user cancellation (never expired live URLs)."""
    rows = db.fetchall(
        """
        SELECT id, source, fanclub_id, ref_id, url, media_kind, error, updated_at
        FROM media_files
        WHERE status='skip' AND error LIKE '%取消%'
        ORDER BY updated_at DESC, id DESC
        """
    )
    return [dict(r) for r in rows]


def recover_cancelled_skips(db: Database, *, dry_run: bool = True) -> dict[str, int]:
    """Re-mark legacy cancelled-skip rows as 'fail' so they can be retried; no-op in dry_run."""
    rows = find_recoverable_cancelled_skips(db)
    candidates = len(rows)
    if dry_run or candidates == 0:
        return {"candidates": candidates, "updated": 0}
    cur = db.execute(
        "UPDATE media_files SET status='fail', error='历史取消记录（体检恢复待补拉）' "
        "WHERE status='skip' AND error LIKE '%取消%'"
    )
    db.commit()
    return {"candidates": candidates, "updated": int(cur.rowcount or 0)}


# ---------------------------------------------------------- redacted diagnostics


_RE_WIN_USER_HOME = re.compile(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s'\"<>|]+")
_RE_POSIX_USER_HOME = re.compile(r"(?:/(?:home|Users)/)[^/\s'\"<>|]+")


def _safe_int(val: Any, default: int) -> int:
    if val is None or val == "" or isinstance(val, bool):
        return int(default)
    try:
        return int(val)
    except (TypeError, ValueError):
        return int(default)


def _safe_finite_float(val: Any) -> float:
    try:
        v = float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return v if (math.isfinite(v) and v >= 0.0) else 0.0


def _sanitize_diag_text(text: Any, *, max_len: int = 300) -> str:
    """Redact URL/auth secrets and strip OS user home directory usernames."""
    s = redact_text(text)
    s = _RE_WIN_USER_HOME.sub("<HOME>", s)
    s = _RE_POSIX_USER_HOME.sub("<HOME>", s)
    return s[:max_len]


def _iso_utc(ts: Any) -> str:
    try:
        v = int(ts or 0)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    try:
        return dt.datetime.fromtimestamp(v, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, OverflowError, ValueError):
        return ""


def _safe_proxy_host(raw_url: Any) -> str:
    s = str(raw_url or "").strip()
    if not s:
        return ""
    try:
        p = urlparse(s)
        if not p.scheme or not p.hostname:
            return ""
        host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
        return f"{p.scheme}://{host}:{p.port}" if p.port else f"{p.scheme}://{host}"
    except ValueError:
        return ""


def _collect_error_breakdown(db: Database) -> dict[str, dict[str, int]]:
    media_counts: dict[str, int] = {}
    live_counts: dict[str, int] = {}
    total_counts: dict[str, int] = {}

    for r in db.fetchall("SELECT status, error FROM media_files WHERE status IN ('fail', 'cancelled')"):
        code = "cancelled" if str(r["status"]) == "cancelled" else classify_error(r["error"])
        media_counts[code] = media_counts.get(code, 0) + 1
        total_counts[code] = total_counts.get(code, 0) + 1

    for r in db.fetchall(
        "SELECT status, stop_reason, error FROM live_recordings WHERE status IN ('failed', 'partial', 'stopped')"
    ):
        code = classify_error(r["error"], stop_reason=str(r["stop_reason"] or ""))
        live_counts[code] = live_counts.get(code, 0) + 1
        total_counts[code] = total_counts.get(code, 0) + 1

    return {
        "media": dict(sorted(media_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "live": dict(sorted(live_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "total": dict(sorted(total_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


def build_diagnostic_summary(
    db: Database,
    cfg: dict[str, Any],
    *,
    limit: int = 50,
) -> dict[str, Any]:
    """Build a redacted structured diagnostic manifest.

    Explicitly excludes raw log files, sqlite.db, config.yaml, session.json,
    cookies.txt, raw media URLs, proxy credentials, and message/post bodies.
    """
    from .aria2 import find_aria2
    from .live import _find_ffprobe_for
    from .media import find_ffmpeg

    now_utc = dt.datetime.now(tz=dt.timezone.utc)
    now_local = now_utc.astimezone()
    lim = max(1, min(200, int(limit or 50)))

    ff = find_ffmpeg(cfg)
    fp = _find_ffprobe_for(ff or "")
    a2 = find_aria2(cfg)

    px = cfg.get("proxy") if isinstance(cfg.get("proxy"), dict) else {}
    dl = cfg.get("download") if isinstance(cfg.get("download"), dict) else {}
    a2_cfg = dl.get("aria2") if isinstance(dl.get("aria2"), dict) else {}
    lv = cfg.get("live") if isinstance(cfg.get("live"), dict) else {}
    ntf = cfg.get("notify") if isinstance(cfg.get("notify"), dict) else {}

    sess_raw = str(cfg.get("session_path") or "").strip()
    sess_exists = bool(sess_raw and Path(sess_raw).is_file())

    coverage_counts: dict[str, int] = {"proven": 0, "partial": 0, "unknown": 0}
    for r in db.fetchall("SELECT coverage, COUNT(*) AS n FROM live_recordings GROUP BY coverage"):
        key = str(r["coverage"] or "unknown").strip().lower()
        coverage_counts[key] = coverage_counts.get(key, 0) + int(r["n"] or 0)

    breakdown = _collect_error_breakdown(db)

    recent_media: list[dict[str, Any]] = []
    for r in db.fetchall(
        "SELECT id, fanclub_id, source, media_kind, status, error, updated_at "
        "FROM media_files WHERE status IN ('fail', 'cancelled') "
        "ORDER BY updated_at DESC, id DESC LIMIT ?",
        (lim,),
    ):
        raw_err = str(r["error"] or "")
        code = "cancelled" if str(r["status"]) == "cancelled" else classify_error(raw_err)
        recent_media.append(
            {
                "id": int(r["id"]),
                "fanclub_id": int(r["fanclub_id"]),
                "source": str(r["source"] or ""),
                "media_kind": str(r["media_kind"] or ""),
                "status": str(r["status"] or ""),
                "error_code": code,
                "error": _sanitize_diag_text(raw_err, max_len=300),
                "updated_at_utc": _iso_utc(r["updated_at"]),
            }
        )

    recent_live: list[dict[str, Any]] = []
    for r in db.fetchall(
        "SELECT id, fanclub_id, card_id, status, coverage, stop_reason, attempt_seq, "
        "segments_count, media_duration_sec, bytes, error, started_at, finished_at "
        "FROM live_recordings "
        "WHERE status IN ('failed', 'partial', 'stopped') OR coverage='partial' "
        "ORDER BY id DESC LIMIT ?",
        (lim,),
    ):
        raw_err = str(r["error"] or "")
        reason = str(r["stop_reason"] or "")
        code = classify_error(raw_err, stop_reason=reason)
        recent_live.append(
            {
                "id": int(r["id"]),
                "fanclub_id": int(r["fanclub_id"]),
                "card_id": str(r["card_id"] or ""),
                "status": str(r["status"] or ""),
                "coverage": str(r["coverage"] or "unknown"),
                "stop_reason": reason,
                "attempt_seq": int(r["attempt_seq"] or 1),
                "segments_count": int(r["segments_count"] or 0),
                "media_duration_sec": round(_safe_finite_float(r["media_duration_sec"]), 2),
                "bytes": int(r["bytes"] or 0),
                "error_code": code,
                "error": _sanitize_diag_text(raw_err, max_len=300),
                "started_at_utc": _iso_utc(r["started_at"]),
                "finished_at_utc": _iso_utc(r["finished_at"]),
            }
        )

    return {
        "schema": "fanicon-live-diagnostic-v1",
        "generated_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_at_local": now_local.isoformat(timespec="seconds"),
        "app_version": __version__,
        "environment": {
            "os": platform.system(),
            "os_release": platform.release(),
            "python": platform.python_version(),
            "frozen": bool(getattr(sys, "frozen", False)),
        },
        "tools": {
            "ffmpeg_available": bool(ff),
            "ffmpeg_name": Path(ff).name if ff else "",
            "ffprobe_available": bool(fp),
            "aria2_available": bool(a2),
            "aria2_name": Path(a2).name if a2 else "",
        },
        "config_snapshot": {
            "proxy": {
                "enabled": bool(px.get("enabled", False)),
                "for_api": bool(px.get("for_api", True)),
                "for_media": bool(px.get("for_media", False)),
                "for_live": bool(px.get("for_live", False)),
                "scheme_host": _safe_proxy_host(px.get("url")) if px.get("enabled") else "",
            },
            "download": {
                "workers": _safe_int(dl.get("workers"), 4),
                "live_workers": _safe_int(dl.get("live_workers"), 2),
                "max_retries": _safe_int(dl.get("max_retries"), 3),
                "timeout_sec": _safe_int(dl.get("timeout_sec"), 60),
                "skip_existing": bool(dl.get("skip_existing", True)),
                "aria2_enabled": bool(a2_cfg.get("enabled", False)),
                "aria2_mode": str(a2_cfg.get("mode") or "auto"),
                "aria2_split": _safe_int(a2_cfg.get("split"), 4),
                "aria2_max_concurrent": _safe_int(a2_cfg.get("max_concurrent"), 2),
            },
            "live": {
                "poll_seconds": _safe_int(lv.get("poll_seconds"), 60),
                "page_limit": _safe_int(lv.get("page_limit"), 1),
                "auto_record": bool(lv.get("auto_record", True)),
                "segment_seconds": _safe_int(lv.get("segment_seconds"), 10),
                "max_record_seconds": _safe_int(lv.get("max_record_seconds"), 0),
                "max_bytes": _safe_int(lv.get("max_bytes"), 0),
                "max_reconnect_attempts": _safe_int(lv.get("max_reconnect_attempts"), 5),
            },
            "notify": {
                "toast": bool(ntf.get("toast", True)),
                "webhook_configured": bool(str(ntf.get("webhook_url") or "").strip()),
            },
            "auth": {
                "session_file_exists": sess_exists,
                "cookies_file_configured": bool(str(cfg.get("cookies_path") or "").strip()),
                "password_configured": bool(
                    str(cfg.get("password") or "").strip() or cfg.get("_password_ciphertext")
                ),
            },
        },
        "db_stats": db.stats(),
        "live_stats": db.live_stats(),
        "live_coverage": coverage_counts,
        "error_breakdown": breakdown,
        "recent_media_failures": recent_media,
        "recent_live_issues": recent_live,
        "exclusions": [
            "raw_logs",
            "sqlite_db",
            "config_yaml",
            "session_json",
            "cookies_txt",
            "media_urls",
            "message_bodies",
        ],
    }


def format_diagnostic_markdown(summary: dict[str, Any]) -> str:
    """Render a redacted diagnostic summary dict as a concise Markdown report."""
    env = summary.get("environment") or {}
    tools = summary.get("tools") or {}
    cfg_s = summary.get("config_snapshot") or {}
    px = cfg_s.get("proxy") or {}
    dl = cfg_s.get("download") or {}
    db_st = summary.get("db_stats") or {}
    cov = summary.get("live_coverage") or {}
    eb = (summary.get("error_breakdown") or {}).get("total") or {}

    lines = [
        f"# fanicon-live 脱敏诊断摘要 (`v{summary.get('app_version', '')}`)",
        "",
        f"- 生成时间（UTC）：`{summary.get('generated_at_utc', '')}`",
        f"- 生成时间（本地）：`{summary.get('generated_at_local', '')}`",
        f"- 运行环境：`{env.get('os', '')} {env.get('os_release', '')}` · Python `{env.get('python', '')}` · frozen=`{env.get('frozen', False)}`",
        f"- 工具链：ffmpeg=`{tools.get('ffmpeg_available', False)}` (`{tools.get('ffmpeg_name') or '-'}`) · ffprobe=`{tools.get('ffprobe_available', False)}` · aria2=`{tools.get('aria2_available', False)}` (`{tools.get('aria2_name') or '-'}`)",
        f"- 配置快照：proxy=`{px.get('enabled', False)}` (`{px.get('scheme_host') or 'direct'}`) · workers=`{dl.get('workers')}`/`{dl.get('live_workers')}` · aria2=`{dl.get('aria2_enabled', False)}` (`{dl.get('aria2_mode')}`)",
        f"- 归档统计：cards=`{db_st.get('cards', 0)}` · media_ok=`{db_st.get('media_ok', 0)}` · media_fail=`{db_st.get('media_fail', 0)}` · live_coverage=`proven:{cov.get('proven', 0)}, partial:{cov.get('partial', 0)}, unknown:{cov.get('unknown', 0)}`",
        "- 隐私排除项：已排除原始日志、数据库文件、`config.yaml`、`session.json`、`cookies.txt`、媒体原始 URL 与消息正文。",
        "",
        "## 结构化错误分布",
        "",
    ]
    if eb:
        lines.append("| 错误码 | 分类 | 次数 | 建议 |")
        lines.append("| --- | --- | ---: | --- |")
        for code, cnt in eb.items():
            meta = error_meta(code)
            lines.append(f"| `{code}` | {meta['label']} | {cnt} | {meta['hint']} |")
    else:
        lines.append("当前无失败或中断记录。")

    recent_media = summary.get("recent_media_failures") or []
    if recent_media:
        lines.extend(["", "## 近期失败媒体（脱敏）", ""])
        lines.append("| 时间 (UTC) | 来源 | 类型 | 错误码 | 摘要 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for m in recent_media:
            err_cell = str(m.get("error") or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ")[:160]
            lines.append(
                f"| `{m.get('updated_at_utc', '')}` | `{m.get('source', '')}` | `{m.get('media_kind', '')}` | `{m.get('error_code', '')}` | {err_cell} |"
            )

    recent_live = summary.get("recent_live_issues") or []
    if recent_live:
        lines.extend(["", "## 近期直播异常/部分片段（脱敏）", ""])
        lines.append("| 开始 (UTC) | card | 状态 | 完整度 | 原因 | 错误码 | 摘要 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for lv_it in recent_live:
            err_cell = str(lv_it.get("error") or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ")[:140]
            lines.append(
                f"| `{lv_it.get('started_at_utc', '')}` | `{lv_it.get('card_id', '')}` | `{lv_it.get('status', '')}` | "
                f"`{lv_it.get('coverage', '')}` | `{lv_it.get('stop_reason', '') or '-'}` | `{lv_it.get('error_code', '')}` | {err_cell} |"
            )

    return "\n".join(lines) + "\n"


def export_diagnostic_report(
    db: Database,
    cfg: dict[str, Any],
    out_path: Path,
    *,
    fmt: str | None = None,
    limit: int = 50,
) -> Path:
    """Write a redacted diagnostic summary atomically as JSON or Markdown."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    chosen = (fmt or "").strip().lower()
    if not chosen:
        chosen = "md" if target.suffix.lower() in {".md", ".markdown"} else "json"

    summary = build_diagnostic_summary(db, cfg, limit=limit)
    if chosen == "md":
        content = format_diagnostic_markdown(summary)
    elif chosen == "json":
        content = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    else:
        raise ValueError(f"unsupported diagnostic format: {chosen!r}")

    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return target
