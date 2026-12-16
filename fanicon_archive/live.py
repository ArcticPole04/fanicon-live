from __future__ import annotations

"""Live watching + realtime recording.

The upstream project deliberately skips ``playback.live-video.net`` URLs because
they expire once a stream ends (see media.py ``is_realtime_playback_url``).
That is correct for an *archiver*, but those same URLs are the only way to
capture a stream **while it is airing**. This module adds that missing half:

  watch  -> poll newest cards, detect ``media.isOnLive``
  record -> spawn ffmpeg with the segment muxer so a crash/reboot keeps parts
  notify -> Windows toast / webhook the moment a stream goes on air

Nothing here bypasses the paywall: it only reads cards the logged-in account can
already see, and records the URL the API already handed us.
"""

import datetime as dt
import logging
import math
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

from .cancel import CancelToken
from .client import ApiError, FaniconClient, is_auth_error
from .db import Database
from .lock import PROCESS_OWNER_TOKEN
from .media import find_ffmpeg
from .util import (
    ensure_dir,
    redact_text,
    resolve_under_root,
    safe_finite_float,
    safe_name,
    to_rel_under_root,
    url_fingerprint,
)

log = logging.getLogger("fanicon.live")


class LiveError(RuntimeError):
    """Raised when a recording cannot even be started (bad config, no ffmpeg)."""


# media_type values that can carry a live stream (see sync.MEDIA)
LIVE_MEDIA_TYPES = {10, 12, 14, 15, 16}

# Windows: hide the ffmpeg console window
def _hidden_kwargs() -> dict[str, Any]:
    kw: dict[str, Any] = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kw


# ---------------------------------------------------------------- notifications


def _win_toast(title: str, message: str) -> bool:
    """Balloon tip via PowerShell; no extra modules required.

    Fired without waiting: the script has to stay alive while the balloon is
    on screen (``Start-Sleep``), and blocking the poll loop for 8 seconds per
    notification stalled the watcher whenever two communities went live
    together. Text is passed strictly via environment variables so untrusted
    remote titles cannot break out of PowerShell string delimiters.
    """
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "Add-Type -AssemblyName System.Drawing;"
        "$n = New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon = [System.Drawing.SystemIcons]::Information;"
        "$n.Visible = $true;"
        "$n.ShowBalloonTip(8000,$env:FANICON_TOAST_TITLE,$env:FANICON_TOAST_MSG,[System.Windows.Forms.ToolTipIcon]::Info);"
        "Start-Sleep -Milliseconds 8200;"
        "$n.Dispose()"
    )
    env = os.environ.copy()
    env["FANICON_TOAST_TITLE"] = str(title or "")
    env["FANICON_TOAST_MSG"] = str(message or "")
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            **_hidden_kwargs(),
        )
        return True
    except Exception as e:  # noqa: BLE001
        log.debug("toast failed: %s", e)
        return False


def _webhook_notify(cfg: dict, title: str, message: str) -> bool:
    """Generic POST; works with Telegram bot API / Discord / Slack incoming hooks.

    ``notify.webhook_token`` + ``notify.webhook_chat_id`` fills a Telegram-style
    ``{"chat_id":..,"text":..}`` body. Anything else gets ``{"title":..,"text":..}``.
    """
    n = cfg.get("notify") or {}
    url = (n.get("webhook_url") or "").strip()
    if not url:
        return False
    token = n.get("webhook_token") or ""
    chat = n.get("webhook_chat_id") or ""
    if token and "{token}" in url:
        url = url.replace("{token}", str(token))
    if chat:
        payload: dict[str, Any] = {"chat_id": chat, "text": f"{title}\n{message}"}
    else:
        payload = {"title": title, "text": message}
    px = cfg.get("proxy") or {}
    proxies: dict[str, str] | None = None
    if px.get("enabled") and str(px.get("url") or "").strip() and px.get("for_api", True):
        purl = str(px["url"]).strip()
        proxies = {"http": purl, "https": purl}
    try:
        r = requests.post(url, json=payload, timeout=15, proxies=proxies)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        msg = redact_text(e)
        if token:
            msg = msg.replace(str(token), "***")
        log.warning("webhook failed: %s", msg)
        return False


def notify(cfg: dict, title: str, message: str) -> None:
    n = cfg.get("notify") or {}
    if n.get("toast", True) and os.name == "nt":
        _win_toast(title, message)
    if n.get("webhook_url"):
        # Fire-and-forget so a slow or unreachable webhook never stalls polling.
        threading.Thread(
            target=_webhook_notify,
            args=(cfg, title, message),
            daemon=True,
            name="live-webhook",
        ).start()
    log.info("NOTIFY %s | %s", title, message)


# ---------------------------------------------------------------- card probing


def live_url_of(card: dict) -> str | None:
    """Return the *realtime* playback URL if this card is on air right now."""
    media = card.get("media")
    if not isinstance(media, dict):
        return None
    if not media.get("isOnLive"):
        return None
    url = media.get("playbackUrl") or ""
    if not url.startswith("http"):
        # The list endpoint normally carries playbackUrl, but it is not
        # guaranteed for every plan/multihost state. Staying silent here made
        # those misses invisible, so say it once at debug level.
        log.debug(
            "card %s reports isOnLive but the list payload has no playbackUrl",
            card.get("id"),
        )
        return None
    return url


def live_url_from_detail(client: FaniconClient, card: dict, fanclub_id: int) -> str | None:
    """Fall back to the card detail endpoint when the list entry lacks a URL.

    Only called after ``live_url_of`` came back empty while ``isOnLive`` was
    true -- one extra request per such card, not per poll.
    """
    media = card.get("media")
    if not isinstance(media, dict) or not media.get("isOnLive"):
        return None
    try:
        detail = client.get_card(int(card.get("id")), int(fanclub_id))
    except (ApiError, ValueError, TypeError) as e:
        log.warning("live detail lookup failed for card %s: %s", card.get("id"), redact_text(e))
        return None
    dmedia = detail.get("media") if isinstance(detail.get("media"), dict) else {}
    for candidate in (dmedia.get("playbackUrl"), media.get("playbackUrl")):
        if isinstance(candidate, str) and candidate.startswith("http"):
            log.info("card %s: playbackUrl recovered from detail endpoint", card.get("id"))
            return candidate
    log.warning("card %s isOnLive but no playbackUrl in list or detail", card.get("id"))
    return None


def live_title_of(card: dict) -> str:
    media = card.get("media") if isinstance(card.get("media"), dict) else {}
    for key in ("title", "name", "liveTitle"):
        v = media.get(key) or card.get(key)
        if v:
            return str(v)[:120]
    return f"live-{card.get('id')}"


def live_started_at_of(card: dict) -> float | None:
    """Return tz-aware broadcast start epoch seconds from card metadata, or None."""
    media = card.get("media") if isinstance(card.get("media"), dict) else {}
    return _parse_card_ts(media.get("startedAt") or media.get("liveStartedAt") or card.get("createdAt"))


def scan_fanclub_live_cards(
    client: FaniconClient,
    fanclub_id: int,
    fanclub_name: str,
    *,
    page_limit: int = 1,
    cancel: CancelToken | None = None,
) -> list[dict[str, Any]]:
    """Scan one community's recent cards and return normalized on-air targets."""
    fid = int(fanclub_id)
    fname = str(fanclub_name or fid)
    found: list[dict[str, Any]] = []
    if cancel is not None:
        cancel.check()
    cards = list(client.iter_cards(fid, page_limit=max(1, int(page_limit or 1))))
    for card in cards:
        if cancel is not None:
            cancel.check()
        if not isinstance(card, dict) or card.get("id") is None:
            continue
        url = live_url_of(card)
        if not url:
            media = card.get("media")
            if isinstance(media, dict) and media.get("isOnLive"):
                url = live_url_from_detail(client, card, fid)
        if not url:
            continue
        found.append(
            {
                "fanclub_id": fid,
                "fanclub_name": fname,
                "card_id": str(card.get("id")),
                "title": live_title_of(card),
                "url": url,
                "started_at": live_started_at_of(card),
                "is_on_live": True,
                "card": card,
            }
        )
    return found


def probe_live_targets(
    client: FaniconClient,
    *,
    fanclub_ids: list[Any] | None = None,
    page_limit: int = 2,
    cancel: CancelToken | None = None,
) -> list[dict[str, Any]]:
    """Probe joined communities (read-only) and return all currently on-air targets."""
    want: set[int] = set()
    if fanclub_ids:
        for raw_id in fanclub_ids:
            try:
                want.add(int(raw_id))
            except (TypeError, ValueError):
                log.debug("ignoring malformed fanclub_id in probe filter: %r", raw_id)
    targets: list[dict[str, Any]] = []
    seen_cards: set[tuple[int, str]] = set()
    attempted = 0
    succeeded = 0
    last_api_err: ApiError | None = None
    for it in client.list_my_fanclubs():
        if cancel is not None:
            cancel.check()
        fc = it.get("fanclub") if isinstance(it, dict) else None
        fc = fc if isinstance(fc, dict) else (it if isinstance(it, dict) else {})
        fid = fc.get("id")
        if fid is None:
            continue
        try:
            fid_int = int(fid)
        except (TypeError, ValueError):
            log.debug("ignoring malformed fanclub id from API: %r", fid)
            continue
        if want and fid_int not in want:
            continue
        fname = str(fc.get("name") or fid_int)
        attempted += 1
        try:
            items = scan_fanclub_live_cards(
                client, fid_int, fname, page_limit=page_limit, cancel=cancel
            )
            succeeded += 1
        except ApiError as e:
            if is_auth_error(e):
                raise
            last_api_err = e
            log.warning("probe cards failed for fanclub %s: %s", fid_int, redact_text(e))
            continue
        for item in items:
            key = (fid_int, item["card_id"])
            if key in seen_cards:
                continue
            seen_cards.add(key)
            targets.append(item)
        if cancel is not None:
            cancel.check()
    if attempted > 0 and succeeded == 0 and last_api_err is not None:
        raise last_api_err
    return targets


def refresh_live_target(
    client: FaniconClient,
    *,
    fanclub_id: int,
    card_id: str,
    fanclub_name: str = "",
) -> dict[str, Any]:
    """Re-fetch card detail right before recording to lock the live playback URL.

    Raises ``LiveError`` if the stream has ended or no valid playbackUrl is
    available (never silently falls back to a stale URL or alternate stream).
    """
    fid = int(fanclub_id)
    cid = str(card_id or "").strip()
    if not cid:
        raise LiveError("缺少直播卡片 ID，无法刷新录制目标。")
    try:
        card = client.get_card(int(cid), fid)
    except (ApiError, ValueError, TypeError) as e:
        raise LiveError(f"刷新直播目标失败（card {cid}）：{redact_text(e)}") from e
    if not isinstance(card, dict):
        raise LiveError(f"刷新直播目标失败（card {cid}）：接口未返回有效卡片数据。")
    url = live_url_of(card)
    if not url:
        raise LiveError(
            f"目标直播已下播或播放地址已失效（card {cid}，isOnLive 为假或无有效 playbackUrl），"
            "已取消启动（不自动降级替代）。"
        )
    return {
        "fanclub_id": fid,
        "fanclub_name": str(fanclub_name or fid),
        "card_id": str(card.get("id") or cid),
        "title": live_title_of(card),
        "url": url,
        "started_at": live_started_at_of(card),
        "is_on_live": True,
        "card": card,
    }


_PROBED_DURATIONS: dict[tuple[str, int, int], float] = {}
_PROBED_DURATIONS_LOCK = threading.Lock()


def _parse_part_seq(name: str) -> int | None:
    low = name.lower()
    if not (low.startswith("part_") and low.endswith(".ts")):
        return None
    digits = low[5:-3]
    if not digits or not digits.isascii() or not digits.isdecimal():
        return None
    return int(digits)


def _parse_card_ts(val: Any) -> float | None:
    """Parse card/media timestamp (unix s/ms or tz-aware ISO-8601) into epoch seconds.

    Timezone-naive ISO strings return None so cross-timezone clock assumptions
    can never falsely promote a late-joined capture to ``proven``.
    """
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            v = float(val)
        except OverflowError:
            return None
        if not math.isfinite(v) or v <= 0:
            return None
        return v / 1000.0 if v > 1e12 else v
    s = str(val).strip()
    if not s:
        return None
    if s.isascii() and s.isdecimal():
        try:
            v = float(s)
        except ValueError:
            return None
        if not math.isfinite(v) or v <= 0:
            return None
        return v / 1000.0 if v > 1e12 else v
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            return None
        ts = parsed.timestamp()
        return ts if (math.isfinite(ts) and ts > 0) else None
    except ValueError:
        return None


def _parts_are_contiguous(parts: list[Path]) -> bool:
    """Verify part_0000.ts..part_N.ts form an unbroken zero-based non-empty sequence."""
    if not parts:
        return False
    seqs: list[int] = []
    for p in parts:
        seq = _parse_part_seq(p.name)
        if seq is None:
            return False
        try:
            if not p.exists() or p.stat().st_size <= 0:
                return False
        except OSError:
            return False
        seqs.append(seq)
    seqs.sort()
    return seqs == list(range(len(seqs)))


def evaluate_live_coverage(
    *,
    status: str,
    stop_reason: str,
    merged: bool,
    attempt_seq: int = 1,
    segments_count: int = 0,
    parts_contiguous: bool = False,
    media_duration_sec: float = 0.0,
    started_at_broadcast_open: bool = False,
    stream_confirmed_ended: bool = False,
    manual_merge: bool = False,
) -> str:
    """Evaluate broadcast coverage orthogonally to task completion status.

    Returns one of ``'proven'``, ``'partial'``, or ``'unknown'``.
    A playable MP4 or ffmpeg EOF alone is NEVER sufficient for ``'proven'``.
    """
    st = str(status or "").strip().lower()
    reason = str(stop_reason or "").strip().lower()
    seq = max(1, int(attempt_seq or 1))
    segs = max(0, int(segments_count or 0))
    dur = safe_finite_float(media_duration_sec, 0.0, min_val=0.0)

    if manual_merge:
        return "partial"
    if st in {"partial", "stopped"}:
        return "partial"
    if st == "failed":
        return "partial" if segs > 0 else "unknown"
    if not merged:
        return "partial" if segs > 0 else "unknown"
    if reason in {
        "manual_stop",
        "limit_seconds",
        "limit_bytes",
        "error_exit",
        "stall_timeout",
        "interrupted",
        "manual_merge",
    }:
        return "partial"
    if seq > 1:
        return "partial"
    if segs > 0 and not parts_contiguous:
        return "partial"
    if (
        st == "completed"
        and merged
        and reason == "eof"
        and seq == 1
        and segs >= 1
        and parts_contiguous
        and dur > 0.0
        and started_at_broadcast_open
        and stream_confirmed_ended
    ):
        return "proven"
    return "unknown"


# ---------------------------------------------------------------- the recorder


@dataclass
class Recording:
    rec_id: int
    fanclub_id: int
    card_id: str
    title: str
    url: str
    parts_dir: Path
    ffmpeg: str
    started_at: float = field(default_factory=time.time)
    proc: subprocess.Popen | None = None
    stop_ev: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    error: str = ""
    stop_reason: str = ""
    last_rc: int | None = None
    attempt_seq: int = 1
    started_at_broadcast_open: bool = False


class LiveRecorder:
    """Records one live stream to crash-resilient TS parts, then muxes to mp4."""

    def __init__(
        self,
        cfg: dict,
        db: Database,
        *,
        fanclub_id: int,
        card_id: str,
        title: str,
        url: str,
        cancel: CancelToken | None = None,
        started_at_broadcast_open: bool = False,
        end_verifier: Callable[[], bool] | None = None,
    ):
        self.cfg = cfg
        self.db = db
        self.fanclub_id = int(fanclub_id)
        self.card_id = str(card_id)
        self.title = title
        self.url = url
        self.cancel = cancel or CancelToken()
        self.started_at_broadcast_open = bool(started_at_broadcast_open)
        self.end_verifier = end_verifier
        self.ffmpeg = find_ffmpeg(cfg)
        live_cfg = cfg.get("live") or {}
        self.segment_seconds = max(2, int(live_cfg.get("segment_seconds") or 10))
        self.max_bytes = int(live_cfg.get("max_bytes") or 0)
        self.max_seconds = int(live_cfg.get("max_record_seconds") or 0)
        self.stall_timeout = max(30, int(live_cfg.get("stall_timeout_sec") or 120))
        self.startup_timeout = max(5, int(live_cfg.get("startup_timeout_sec") or 25))
        if not self.ffmpeg:
            # Popen([None, ...]) otherwise dies as a bare "spawn failed" and the
            # user has no idea that ffmpeg simply is not on PATH.
            raise LiveError(
                "找不到 ffmpeg：请在 设置 → ffmpeg 路径 填写可执行文件全路径，"
                "或把 ffmpeg.exe 放到 PATH 上。"
            )
        out_root = Path(cfg.get("media_dir") or "./media")
        self.live_root = ensure_dir(out_root / "_live")
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        # The timestamp keeps two broadcasts with the same title apart; card_id
        # alone is reused across restarts and would overwrite the earlier file.
        self.parts_dir = self.live_root / f"{safe_name(str(fanclub_id))}-{safe_name(str(self.card_id))}-{stamp}"
        self.rec: Recording | None = None
        self._status: str = ""

    # -- db plumbing ------------------------------------------------------
    def _register(self) -> Recording:
        rel_parts = to_rel_under_root(self.parts_dir, Path(self.cfg.get("_root") or "."))
        rec_id = self.db.start_live_recording(
            fanclub_id=self.fanclub_id,
            card_id=self.card_id,
            title=self.title,
            url=self.url,
            url_fp=url_fingerprint(self.url),
            local_path=rel_parts,
            owner_pid=os.getpid(),
            owner_token=PROCESS_OWNER_TOKEN,
        )
        attempt_seq = 1
        fetchone = getattr(self.db, "fetchone", None)
        if callable(fetchone):
            try:
                r = fetchone("SELECT attempt_seq FROM live_recordings WHERE id=?", (rec_id,))
                if r is not None:
                    attempt_seq = max(1, int(r["attempt_seq"] or 1))
            except Exception:  # noqa: BLE001
                attempt_seq = 1
        rec = Recording(
            rec_id=rec_id,
            fanclub_id=self.fanclub_id,
            card_id=self.card_id,
            title=self.title,
            url=self.url,
            parts_dir=self.parts_dir,
            ffmpeg=self.ffmpeg or "",
            attempt_seq=attempt_seq,
            started_at_broadcast_open=self.started_at_broadcast_open,
        )
        self.rec = rec
        return rec

    # -- ffmpeg -----------------------------------------------------------
    def _cmd(self, rec: Recording) -> list[str]:
        ensure_dir(self.parts_dir)
        cmd = [
            rec.ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-stats",
            "-reconnect",
            "1",
            "-reconnect_streamed",
            "1",
            "-reconnect_on_network_error",
            "1",
            "-reconnect_delay_max",
            "15",
            "-rw_timeout",
            "30000000",
            "-protocol_whitelist",
            "file,http,https,tcp,tls,crypto",
            "-i",
            self.url,
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_time",
            str(self.segment_seconds),
            "-reset_timestamps",
            "1",
            "-segment_format",
            "mpegts",
        ]
        if self.max_seconds > 0:
            # Output-side limit: ffmpeg stops cleanly and finalizes the segment
            # instead of aborting the input read with a nonzero exit code.
            cmd += ["-t", str(self.max_seconds)]
        cmd.append(str(self.parts_dir / "part_%04d.ts"))
        return cmd

    def _proxy_modes(self) -> list[bool]:
        """Network routes to try, in order. First one is the user's preference.

        Historically only one direction existed (proxy -> direct), so a machine
        that could not reach the CDN directly had no way back to the proxy, and
        a machine that wanted direct still inherited system proxy env vars.
        Both directions now fall back to the other.
        """
        px = self.cfg.get("proxy") or {}
        dl = self.cfg.get("download") or {}
        usable = bool(px.get("enabled") and str(px.get("url") or "").strip())
        if not usable:
            return [False]
        if px.get("for_live") or dl.get("live_via_proxy", False):
            return [True, False]
        return [False, True]

    def _attempt(self, rec: Recording, *, use_proxy: bool) -> int:
        """Run ffmpeg once; return the bytes captured (0 means nothing usable)."""
        rec.stop_reason = ""
        rec.last_rc = None
        cmd = self._cmd(rec)
        env = os.environ.copy()
        px = self.cfg.get("proxy") or {}
        if use_proxy:
            url = str(px["url"]).strip()
            cmd = cmd[:1] + ["-http_proxy", url] + cmd[1:]
            env["https_proxy"] = env["http_proxy"] = url
            env["HTTPS_PROXY"] = env["HTTP_PROXY"] = url
        else:
            # Honour "direct" literally: drop inherited proxy env, otherwise a
            # system-wide HTTP_PROXY silently routes the stream through the proxy.
            for key in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
                env.pop(key, None)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                bufsize=1,
                **_hidden_kwargs(),
            )
        except Exception as e:  # noqa: BLE001
            rec.error = redact_text(f"spawn failed: {e}")[:200]
            return 0
        rec.proc = proc
        t: threading.Thread | None = None
        registered = False
        try:
            self.cancel.register(proc)
            registered = True

            def _reap() -> None:
                if proc.stderr is None:
                    return
                try:
                    for line in proc.stderr:
                        line = line.strip()
                        if not line:
                            continue
                        if "error" in line.lower() or "failed" in line.lower():
                            safe_line = redact_text(line)[:200]
                            log.debug("ffmpeg: %s", safe_line)
                            rec.error = safe_line
                except ValueError:
                    pass

            t = threading.Thread(target=_reap, daemon=True)
            t.start()
            # Wall-clock deadline as well as ffmpeg's own -t: -t counts media time,
            # so a stalled stream (no packets arriving) would never hit the limit.
            deadline = (time.monotonic() + self.max_seconds) if self.max_seconds > 0 else 0.0
            started_mono = time.monotonic()
            last_bytes = _dir_size(self.parts_dir)
            last_growth = started_mono
            while proc.poll() is None:
                if rec.stop_ev.is_set() or self.cancel.is_cancelled():
                    rec.stop_reason = "manual_stop"
                    _terminate(proc)
                    break
                if deadline and time.monotonic() >= deadline:
                    log.info("max_record_seconds reached (wall clock), stopping card=%s", self.card_id)
                    rec.stop_reason = "limit_seconds"
                    _terminate(proc)
                    break
                try:
                    cur_bytes = _dir_size(self.parts_dir)
                except OSError:
                    cur_bytes = last_bytes
                if self.max_bytes > 0 and cur_bytes > self.max_bytes:
                    log.info("max_bytes reached, stopping card=%s", self.card_id)
                    rec.stop_reason = "limit_bytes"
                    _terminate(proc)
                    break
                if cur_bytes > last_bytes:
                    last_bytes = cur_bytes
                    last_growth = time.monotonic()
                elif last_bytes == 0 and cur_bytes == 0 and (time.monotonic() - started_mono >= self.startup_timeout):
                    log.warning("stream produced no data within %ss, stopping card=%s", self.startup_timeout, self.card_id)
                    rec.stop_reason = "startup_timeout"
                    rec.error = f"no data within {self.startup_timeout}s"
                    _terminate(proc)
                    break
                elif time.monotonic() - last_growth >= self.stall_timeout:
                    log.warning("stream stalled for %ss, stopping card=%s", self.stall_timeout, self.card_id)
                    rec.stop_reason = "stall_timeout"
                    rec.error = f"stream stalled for {self.stall_timeout}s"
                    _terminate(proc)
                    break
                if rec.stop_ev.wait(timeout=0.5):
                    rec.stop_reason = "manual_stop"
                    _terminate(proc)
                    break
        finally:
            try:
                if proc.poll() is None:
                    _terminate(proc)
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except (subprocess.TimeoutExpired, OSError):
                    pass
            except OSError:
                pass
            rec.last_rc = proc.returncode
            if not rec.stop_reason:
                rec.stop_reason = "eof" if proc.returncode == 0 else "error_exit"
            if registered:
                self.cancel.unregister(proc)
            stdin = getattr(proc, "stdin", None)
            if stdin is not None:
                try:
                    stdin.close()
                except OSError:
                    pass
            if t is not None:
                t.join(timeout=2.0)
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass
            if t is not None and t.is_alive():
                t.join(timeout=1.0)
        return _dir_size(self.parts_dir)

    def _run(self, rec: Recording) -> None:
        try:
            ensure_dir(self.parts_dir)
        except Exception as e:  # noqa: BLE001
            rec.error = redact_text(f"prepare failed: {e}")[:200]
            self.db.finish_live_recording(rec.rec_id, status="failed", error=rec.error, coverage="unknown")
            return
        log.info("live record start card=%s -> %s", self.card_id, self.parts_dir)
        modes = self._proxy_modes()
        try:
            for idx, use_proxy in enumerate(modes):
                route = "proxy" if use_proxy else "direct"
                if idx:
                    # Falling back to a secondary route after a failed attempt
                    # means capture did not cleanly start at broadcast open;
                    # drop any tiny stale fragments from the failed route too.
                    rec.started_at_broadcast_open = False
                    for stale in self.parts_dir.glob("part_*.ts"):
                        try:
                            stale.unlink(missing_ok=True)
                        except OSError:
                            pass
                    log.info("retrying card=%s via %s (%s)", self.card_id, route, redact_text(rec.error) or "no data")
                captured = self._attempt(rec, use_proxy=use_proxy)
                # A run that pulled real bytes is the answer, even if it then dropped:
                # switching routes mid-broadcast would duplicate or truncate footage.
                if captured >= 200 * 1024:
                    break
                if self.cancel.is_cancelled() or rec.stop_ev.is_set():
                    break
        except InterruptedError:
            log.info("live record cancelled card=%s", self.card_id)
        except Exception as e:  # noqa: BLE001
            safe_e = redact_text(e)
            rec.error = rec.error or safe_e[:200]
            log.warning("live record error card=%s: %s", self.card_id, safe_e)
        finally:
            self._finalize(rec)

    # -- finalize ---------------------------------------------------------
    def _finalize(self, rec: Recording) -> None:
        parts = sorted(self.parts_dir.glob("part_*.ts"))
        total = sum(p.stat().st_size for p in parts if p.exists())
        seg_count = len(parts)
        contiguous = _parts_are_contiguous(parts)
        if not parts or total < 200 * 1024:
            self._status = "stopped" if rec.stop_reason == "manual_stop" else "failed"
            cov = evaluate_live_coverage(
                status=self._status,
                stop_reason=rec.stop_reason,
                merged=False,
                attempt_seq=rec.attempt_seq,
                segments_count=seg_count,
                parts_contiguous=contiguous,
            )
            self.db.finish_live_recording(
                rec.rec_id,
                status=self._status,
                error=redact_text(rec.error) or ("manual stop" if self._status == "stopped" else "no data"),
                bytes=total,
                stop_reason=rec.stop_reason,
                coverage=cov,
                segments_count=seg_count,
                media_duration_sec=0.0,
            )
            log.warning("live record empty card=%s (%s bytes)", self.card_id, total)
            return
        out = self._unique_out_path()
        try:
            merged = self._merge(parts, out)
        except InterruptedError:
            # Cancelled mid-merge: keep the parts so the run stays
            # recoverable as "partial" instead of losing the footage.
            log.info("live merge cancelled card=%s; parts kept", self.card_id)
            merged = None
            rec.error = rec.error or "merge cancelled, parts kept"
        final_bytes = int(total)
        media_dur = 0.0
        if merged:
            try:
                final_bytes = int(merged.stat().st_size)
            except OSError:
                pass
            media_dur = _probe_mp4_duration(self.ffmpeg or "", merged)
        # Parts exist here (empty/tiny runs returned above), so a missing
        # merge means recoverable "partial" footage regardless of how the
        # recording stopped -- including a manual stop, whose TS parts stay
        # manually mergeable. Only a manual stop that actually merged lands
        # as "stopped". The watcher suppresses manually stopped cards by
        # stop reason, decoupled from this persisted status.
        if not merged:
            self._status = "partial"
        elif rec.stop_reason == "manual_stop":
            self._status = "stopped"
        elif rec.stop_reason in {"limit_seconds", "limit_bytes", "error_exit", "stall_timeout"}:
            self._status = "partial"
        elif rec.stop_reason == "eof" and merged:
            self._status = "completed"
        else:
            self._status = "completed" if (merged and not rec.stop_reason) else "partial"

        stream_ended = False
        if (
            self._status == "completed"
            and merged
            and rec.stop_reason == "eof"
            and rec.attempt_seq == 1
            and rec.started_at_broadcast_open
            and contiguous
            and media_dur > 0.0
            and callable(self.end_verifier)
        ):
            try:
                stream_ended = bool(self.end_verifier())
            except Exception:  # noqa: BLE001
                stream_ended = False

        coverage = evaluate_live_coverage(
            status=self._status,
            stop_reason=rec.stop_reason,
            merged=bool(merged),
            attempt_seq=rec.attempt_seq,
            segments_count=seg_count,
            parts_contiguous=contiguous,
            media_duration_sec=media_dur,
            started_at_broadcast_open=rec.started_at_broadcast_open,
            stream_confirmed_ended=stream_ended,
        )

        if merged:
            persist_error = ""
        elif rec.error:
            # Merge failure stays visible ahead of the recording-phase error
            # instead of being masked by it.
            safe_rec_err = redact_text(rec.error)
            persist_error = f"merge failed: parts kept; record: {safe_rec_err}" if "merge cancelled" not in safe_rec_err else safe_rec_err
        else:
            persist_error = "merge failed, parts kept"
        self.db.finish_live_recording(
            rec.rec_id,
            status=self._status,
            local_path=to_rel_under_root(merged or self.parts_dir, Path(self.cfg.get("_root") or ".")),
            bytes=final_bytes,
            error=persist_error,
            stop_reason=rec.stop_reason,
            coverage=coverage,
            segments_count=seg_count,
            media_duration_sec=media_dur,
        )
        if merged:
            # Record-first: only delete the TS parts once the merged file
            # is durable in the DB, so a crash in between never loses both.
            for p in parts:
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                (self.parts_dir / "concat.txt").unlink(missing_ok=True)
                self.parts_dir.rmdir()
            except OSError:
                pass
        log.info(
            "live record done card=%s status=%s coverage=%s reason=%s | segs=%s | %.1fMB | %s",
            self.card_id,
            self._status,
            coverage,
            rec.stop_reason or "-",
            seg_count,
            final_bytes / 1048576,
            "mp4" if merged else "ts parts kept",
        )

    def _unique_out_path(self) -> Path:
        """Never overwrite an earlier mp4: titles repeat across broadcasts."""
        return _unique_live_out_path(self.live_root, self.title, self.card_id)

    def _merge(self, parts: list[Path], out: Path) -> Path | None:
        if not self.ffmpeg or not parts:
            return None
        # Pass the recorder's cancel token: merging can take minutes and must
        # stay abortable; a cancelled merge keeps the TS parts (see _finalize).
        return _concat_ts_to_mp4(self.ffmpeg, parts, self.parts_dir, out, cancel=self.cancel)

    # -- public -----------------------------------------------------------
    def start(self) -> None:
        rec = self._register()
        rec.thread = threading.Thread(target=self._run, args=(rec,), daemon=True)
        rec.thread.start()

    def stop(self, timeout: float = 30.0) -> None:
        if not self.rec:
            return
        self.rec.stop_ev.set()
        if self.rec.thread:
            self.rec.thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return bool(self.rec and self.rec.thread and self.rec.thread.is_alive())

    @property
    def status_of_last_run(self) -> str:
        """Terminal status of this recorder's run, or '' while it is still live."""
        return self._status


def _terminate(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        stdin = getattr(proc, "stdin", None)
        if stdin is not None:
            try:
                payload: str | bytes = "q\n" if hasattr(stdin, "encoding") else b"q\n"
                stdin.write(payload)  # type: ignore[arg-type]
                stdin.flush()
                stdin.close()
            except (OSError, ValueError, TypeError):
                pass
            try:
                proc.wait(timeout=3.0)
                return
            except subprocess.TimeoutExpired:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=4.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=3.0)
            except (subprocess.TimeoutExpired, OSError):
                pass
    except OSError:
        pass


def _dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.glob("part_*.ts") if p.exists())


def _unique_live_out_path(live_root: Path, title: str, card_id: str) -> Path:
    """Never overwrite an earlier mp4: titles repeat across broadcasts.

    Build ``{stem}.mp4`` directly rather than ``Path(...).with_suffix('.mp4')``
    so dots inside titles (e.g. ``Vol.2`` or ``2026.12.05``) never truncate the
    trailing ``-{card_id}`` suffix.
    """
    stem = f"{safe_name(title)}-{safe_name(str(card_id))}"
    candidate = live_root / f"{stem}.mp4"
    n = 2
    while candidate.exists():
        candidate = live_root / f"{stem}-{n}.mp4"
        n += 1
    return candidate


def _cache_duration_key(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
        return (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _store_probed_duration(path: Path, dur: float) -> None:
    if not math.isfinite(dur) or dur <= 0.0:
        return
    key = _cache_duration_key(path)
    if key is None:
        return
    with _PROBED_DURATIONS_LOCK:
        if len(_PROBED_DURATIONS) >= 256:
            _PROBED_DURATIONS.clear()
        _PROBED_DURATIONS[key] = float(dur)


def _lookup_probed_duration(path: Path) -> float | None:
    key = _cache_duration_key(path)
    if key is None:
        return None
    with _PROBED_DURATIONS_LOCK:
        return _PROBED_DURATIONS.get(key)


def _find_ffprobe_for(ffmpeg: str) -> str | None:
    probe: str | None = None
    if ffmpeg:
        try:
            p = Path(ffmpeg)
            cand = p.with_name("ffprobe" + p.suffix)
            if cand.exists():
                probe = str(cand)
            elif p.suffix.lower() == ".exe":
                for alt in ("ffprobe.exe", "ffprobe"):
                    c2 = p.with_name(alt)
                    if c2.exists():
                        probe = str(c2)
                        break
        except OSError:
            pass
    if not probe:
        probe = shutil.which("ffprobe")
    return probe


def _probe_mp4_clean(ffmpeg: str, path: Path) -> tuple[bool, str]:
    """Verify a merged MP4 has a valid demuxable duration via ffprobe."""
    if not path.exists():
        return False, "missing output file"
    probe = _find_ffprobe_for(ffmpeg)
    if not probe:
        return True, ""
    try:
        r = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            **_hidden_kwargs(),
        )
    except Exception as e:  # noqa: BLE001
        return True, f"ffprobe unavailable: {redact_text(e)}"
    dur = (r.stdout or "").strip()
    err = redact_text((r.stderr or "").strip())
    if r.returncode != 0 or not dur or dur.startswith("N/A"):
        return False, err[:300] or f"ffprobe rc={r.returncode} no duration"
    try:
        dur_val = float(dur)
    except ValueError:
        return False, err[:300] or f"ffprobe invalid duration: {dur[:60]}"
    if not math.isfinite(dur_val) or dur_val <= 0.0:
        return False, err[:300] or f"ffprobe non-positive duration: {dur[:60]}"
    _store_probed_duration(path, dur_val)
    return True, err[:300]


def _probe_mp4_duration(ffmpeg: str, path: Path) -> float:
    """Return probed MP4 duration in seconds (0.0 if ffprobe unavailable or failed)."""
    if not path.exists():
        return 0.0
    cached = _lookup_probed_duration(path)
    if cached is not None:
        return cached
    ok, _why = _probe_mp4_clean(ffmpeg, path)
    if not ok:
        return 0.0
    return float(_lookup_probed_duration(path) or 0.0)


def _concat_ts_to_mp4(
    ffmpeg: str,
    parts: list[Path],
    parts_dir: Path,
    out: Path,
    *,
    min_bytes: int = 200 * 1024,
    cancel: CancelToken | None = None,
) -> Path | None:
    if not ffmpeg or not parts:
        return None
    if cancel is not None:
        cancel.check()
    lst = parts_dir / "concat.txt"
    try:
        def _esc_concat(path: Path) -> str:
            return path.resolve().as_posix().replace("'", "'\\''")

        lst.write_text(
            "\n".join(f"file '{_esc_concat(p)}'" for p in parts), encoding="utf-8"
        )
    except OSError as e:
        log.warning("concat list failed: %s", e)
        return None
    tmp = out.with_suffix(".part.mp4")

    codec_modes = [
        ["-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"],
        ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"],
    ]

    for extra_args in codec_modes:
        if tmp.exists():
            tmp.unlink()
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file,concat",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(lst),
            *extra_args,
            str(tmp),
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                **_hidden_kwargs(),
            )
        except Exception as e:  # noqa: BLE001
            log.warning("merge spawn failed: %s", e)
            return None

        registered = False
        err_chunks: list[bytes] = []

        def _drain_stderr(stream=proc.stderr, chunks=err_chunks) -> None:
            if stream is None:
                return
            try:
                chunks.append(stream.read() or b"")
            except Exception:  # noqa: BLE001
                pass

        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_err.start()
        cleanup_tmp = False
        try:
            if cancel is not None:
                cancel.register(proc)
                registered = True
            deadline = time.monotonic() + 3600.0
            while proc.poll() is None:
                if cancel is not None and cancel.is_cancelled():
                    cleanup_tmp = True
                    _terminate(proc)
                    raise InterruptedError("用户取消")
                if time.monotonic() >= deadline:
                    cleanup_tmp = True
                    _terminate(proc)
                    log.warning("merge timed out after 3600s")
                    return None
                time.sleep(0.2)
            rc = proc.returncode
        except InterruptedError:
            cleanup_tmp = True
            raise
        finally:
            if registered and cancel is not None:
                cancel.unregister(proc)
            try:
                if proc.poll() is None:
                    _terminate(proc)
                proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except (subprocess.TimeoutExpired, OSError):
                    pass
            stdin = getattr(proc, "stdin", None)
            if stdin is not None:
                try:
                    stdin.close()
                except OSError:
                    pass
            t_err.join(timeout=2.0)
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass
            if t_err.is_alive():
                t_err.join(timeout=1.0)
            if cleanup_tmp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

        stderr_bytes = b"".join(err_chunks)
        stderr_text = redact_text(stderr_bytes.decode("utf-8", errors="replace").strip())
        if rc != 0 or not tmp.exists() or tmp.stat().st_size < min_bytes:
            log.warning("merge attempt rc=%s size=%s: %s", rc, tmp.stat().st_size if tmp.exists() else 0, stderr_text[-400:])
            tmp.unlink(missing_ok=True)
            continue
        ok_probe, why_probe = _probe_mp4_clean(ffmpeg, tmp)
        if not ok_probe:
            log.warning("merge ffprobe rejected output: %s", redact_text(why_probe))
            tmp.unlink(missing_ok=True)
            continue
        probed_dur = _lookup_probed_duration(tmp)
        try:
            tmp.replace(out)
        except OSError as e:
            log.warning("merge rename failed: %s", redact_text(e))
            tmp.unlink(missing_ok=True)
            return None
        if probed_dur is not None and probed_dur > 0.0:
            _store_probed_duration(out, probed_dur)
        return out
    return None


def find_parts_dir_for_recording(
    cfg: dict,
    rec_row: dict[str, Any],
    *,
    db: Database | None = None,
) -> Path | None:
    """Locate the TS parts directory for a recording/partial DB row (including legacy empty-path rows)."""
    root = Path(cfg.get("_root") or ".").resolve()
    lp = str(rec_row.get("local_path") or "").strip()
    if lp:
        p = resolve_under_root(lp, root)
        if p is not None and p.is_dir():
            return p

    # Fallback for legacy interrupted rows whose local_path was empty at start_live_recording.
    media_dir = Path(cfg.get("media_dir") or (root / "media"))
    if not media_dir.is_absolute():
        media_dir = (root / media_dir).resolve()
    live_root = media_dir / "_live"
    if not live_root.is_dir():
        return None
    fid = safe_name(str(rec_row.get("fanclub_id") or ""))
    cid = safe_name(str(rec_row.get("card_id") or ""))
    if not cid:
        return None

    # Exclude directories already claimed by other DB rows (especially active recordings).
    claimed: set[Path] = set()
    if db is not None:
        my_id = rec_row.get("id")
        try:
            for other in db.fetchall(
                "SELECT id, local_path FROM live_recordings WHERE local_path != ''"
            ):
                if my_id is not None and int(other["id"]) == int(my_id):
                    continue
                op = resolve_under_root(other["local_path"], root)
                if op is not None:
                    claimed.add(op.resolve())
        except Exception:  # noqa: BLE001
            pass

    prefix = f"{fid}-{cid}-"
    cands = [
        d.resolve()
        for d in live_root.iterdir()
        if d.is_dir()
        and d.name.startswith(prefix)
        and d.resolve() not in claimed
        and any(d.glob("part_*.ts"))
    ]
    if not cands:
        return None

    started_at = int(rec_row.get("started_at") or 0)
    if started_at > 0:
        best: Path | None = None
        best_diff = 10**9
        for d in cands:
            stamp = d.name[len(prefix) :]
            try:
                ts = int(time.mktime(time.strptime(stamp, "%Y%m%d-%H%M%S")))
                diff = abs(ts - started_at)
                if diff < best_diff:
                    best_diff = diff
                    best = d
            except ValueError:
                continue
        if best is not None and best_diff <= 120:
            return best
        # Do not match an unrelated directory from a different broadcast.
        return None
    return cands[0] if len(cands) == 1 else None


def merge_live_parts(
    cfg: dict,
    db: Database,
    rec_row: dict[str, Any],
    *,
    cancel: CancelToken | None = None,
) -> Path:
    """Manually merge a partial live recording's TS parts into a finished MP4."""
    ffmpeg = find_ffmpeg(cfg)
    if not ffmpeg:
        raise LiveError(
            "找不到 ffmpeg：请在 设置 → ffmpeg 路径 填写可执行文件全路径，或把 ffmpeg.exe 放到 PATH 上。"
        )
    rec_id = int(rec_row["id"])
    fresh = db.fetchone(
        "SELECT id, fanclub_id, card_id, title, url, local_path, status, error,"
        " bytes, started_at, finished_at, stop_reason, attempt_seq FROM live_recordings WHERE id=?",
        (rec_id,),
    )
    if fresh is None:
        raise LiveError("找不到该录制记录。")
    row = dict(fresh)
    if row.get("status") != "partial":
        raise LiveError(f"当前记录状态为「{row.get('status')}」，仅「部分」状态可手动合并。")

    parts_dir = find_parts_dir_for_recording(cfg, row, db=db)
    if parts_dir is None or not parts_dir.is_dir():
        raise LiveError("找不到该记录的分片目录，可能已被手动清理或正被其他任务占用。")
    parts = sorted(parts_dir.glob("part_*.ts"))
    if not parts:
        raise LiveError("分片目录中没有可合并的 .ts 分片文件。")

    # Preserve original finished_at (or derive from latest segment mtime) so merging
    # an old interrupted recording days later does not inflate its recorded duration.
    orig_fin = int(row.get("finished_at") or 0)
    if orig_fin <= 0:
        try:
            orig_fin = max(int(p.stat().st_mtime) for p in parts if p.exists())
        except (OSError, ValueError):
            orig_fin = int(time.time())

    root = Path(cfg.get("_root") or ".").resolve()
    media_dir = Path(cfg.get("media_dir") or (root / "media"))
    if not media_dir.is_absolute():
        media_dir = (root / media_dir).resolve()
    live_root = ensure_dir(media_dir / "_live")

    title = str(row.get("title") or f"live-{row.get('card_id')}")
    card_id = str(row.get("card_id") or "")
    out = _unique_live_out_path(live_root, title, card_id)
    merged = _concat_ts_to_mp4(ffmpeg, parts, parts_dir, out, min_bytes=2_000, cancel=cancel)
    if merged is None:
        raise LiveError("ffmpeg 合并失败，原始 .ts 分片已完整保留。")

    final_bytes = int(merged.stat().st_size)
    media_dur = _probe_mp4_duration(ffmpeg, merged)
    orig_reason = str(row.get("stop_reason") or "").strip() or "manual_merge"
    # Record-first (same invariant as LiveRecorder._finalize): the DB write
    # must land before the TS parts are deleted, or a crash in between
    # leaves a "partial" row pointing at a deleted parts dir.
    # Task status transitions to 'completed' (playable MP4 exists), while
    # coverage stays explicitly 'partial' so a recovered interrupt is never
    # mistaken for a proven full-broadcast capture.
    db.finish_live_recording(
        rec_id,
        status="completed",
        local_path=to_rel_under_root(merged, root),
        bytes=final_bytes,
        error="",
        finished_at=orig_fin,
        stop_reason=orig_reason,
        coverage="partial",
        segments_count=len(parts),
        media_duration_sec=media_dur,
    )
    for p in parts:
        try:
            p.unlink()
        except OSError:
            pass
    try:
        (parts_dir / "concat.txt").unlink(missing_ok=True)
        parts_dir.rmdir()
    except OSError:
        pass

    log.info("merged partial live rec=%s -> %s (%.1fMB)", rec_id, merged.name, final_bytes / 1048576)
    return merged


# ---------------------------------------------------------------- the watcher


class LiveWatcher:
    """Polls the newest cards of every joined community and records new lives.

    One HTTP request per community per cycle: the cards endpoint already returns
    newest-first, so the first page is enough to notice a stream starting.
    """

    def __init__(
        self,
        cfg: dict,
        client: FaniconClient,
        db: Database,
        *,
        cancel: CancelToken | None = None,
        on_event: Any = None,
    ):
        self.cfg = cfg
        self.client = client
        self.db = db
        self.cancel = cancel or CancelToken()
        self.on_event = on_event
        live_cfg = cfg.get("live") or {}
        self.poll_seconds = max(20, int(live_cfg.get("poll_seconds") or 60))
        self.page_limit = max(1, int(live_cfg.get("page_limit") or 1))
        self.auto_record = bool(live_cfg.get("auto_record", True))
        self.recorders: dict[str, LiveRecorder] = {}
        self._seen_live: set[str] = set()
        self._manually_stopped: set[str] = set()
        self._limit_reached: set[str] = set()
        self._retry_counts: dict[str, int] = {}
        self._max_reconnect_attempts = max(0, int(live_cfg.get("max_reconnect_attempts") or 5))
        self._lock = threading.RLock()
        self._consec_auth_errors: int = 0
        self._auth_alerted: bool = False

    def _record_api_success(self) -> None:
        was_alerted = self._auth_alerted
        self._consec_auth_errors = 0
        self._auth_alerted = False
        if was_alerted:
            self._emit(type="auth_recovered")

    def _record_api_error(self, err: ApiError) -> None:
        if not is_auth_error(err):
            return
        sp = self.cfg.get("session_path")
        if sp:
            try:
                self.client.load_session(Path(sp))
            except Exception:  # noqa: BLE001
                pass
        self._consec_auth_errors += 1
        if self._consec_auth_errors >= 2 and not self._auth_alerted:
            self._auth_alerted = True
            safe_err = redact_text(err)
            log.error("live watcher auth expired: %s", safe_err)
            self._emit(type="auth_expired", error=safe_err)
            notify(
                self.cfg,
                "[Fanicon] 登录会话已过期",
                "直播守望拉取失败，请尽快重新登录或更新 Cookie。",
            )

    def _emit(self, **payload: Any) -> None:
        if not self.on_event:
            return
        try:
            self.on_event(payload)
        except Exception:  # noqa: BLE001
            pass

    def fanclubs(self) -> list[dict]:
        ids = self.cfg.get("fanclub_ids") or []
        try:
            items = self.client.list_my_fanclubs()
            self._record_api_success()
        except ApiError as e:
            log.warning("list fanclubs failed: %s", redact_text(e))
            self._record_api_error(e)
            return []
        out = []
        for it in items:
            fc = it.get("fanclub") if isinstance(it, dict) else None
            fc = fc if isinstance(fc, dict) else (it if isinstance(it, dict) else {})
            fid = fc.get("id")
            if fid is None:
                continue
            if ids and int(fid) not in {int(x) for x in ids}:
                continue
            out.append({"id": int(fid), "name": fc.get("name") or str(fid)})
        return out

    def poll_once(self, fanclubs: list[dict]) -> list[dict]:
        """Return the list of streams found on air during this cycle."""
        found: list[dict] = []
        for fc in fanclubs:
            self.cancel.check()
            fid, name = fc["id"], fc["name"]
            try:
                items = scan_fanclub_live_cards(self.client, fid, name, page_limit=self.page_limit)
                self._record_api_success()
            except ApiError as e:
                log.warning("cards %s: %s", fid, redact_text(e))
                self._record_api_error(e)
                continue
            for item in items:
                card = item["card"]
                url = item["url"]
                cid = item["card_id"]
                title = item["title"]
                found.append(
                    {
                        "fanclub_id": fid,
                        "fanclub_name": name,
                        "card_id": cid,
                        "title": title,
                        "url": url,
                    }
                )
                if cid in self._seen_live:
                    continue
                self._seen_live.add(cid)
                log.info("LIVE ON AIR: %s / %s (card %s)", name, title, cid)
                self._emit(type="live_start", fanclub=name, card_id=cid, title=title)
                if self.auto_record:
                    self._start_recording(fc, card, url)
                notify(self.cfg, f"[Fanicon] {name} 正在直播", title)
        return found

    def _is_broadcast_open(self, card: dict) -> bool:
        """True only when tz-aware card metadata places broadcast start within a tight window."""
        ts = live_started_at_of(card)
        if ts is None:
            return False
        # Cap maximum age at 90s regardless of poll_seconds: a slow 600s poll
        # interval weakens start proof and must never expand the proven window.
        max_age = min(90.0, max(30.0, float(self.poll_seconds) + 15.0))
        age = time.time() - ts
        return -15.0 <= age <= max_age

    def _make_end_verifier(self, fanclub_id: int, card_id: str) -> Callable[[], bool]:
        def _verify() -> bool:
            try:
                detail = self.client.get_card(int(card_id), int(fanclub_id))
            except Exception:  # noqa: BLE001
                return False
            media = detail.get("media") if isinstance(detail, dict) and isinstance(detail.get("media"), dict) else None
            if media is None or "isOnLive" not in media:
                return False
            return media.get("isOnLive") is False

        return _verify

    def _start_recording(self, fc: dict, card: dict, url: str) -> None:
        cid = str(card.get("id"))
        with self._lock:
            cur = self.recorders.get(cid)
            if cur and cur.is_alive():
                return
            # The DB is the durable guard: in-process state is lost on restart,
            # while a completed/recording row means this card is already handled.
            try:
                if self.db.live_already_recorded(cid):
                    log.info("card %s already recorded, skipping", cid)
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("already-recorded check failed for %s: %s", cid, redact_text(e))
            try:
                rec = LiveRecorder(
                    self.cfg,
                    self.db,
                    fanclub_id=fc["id"],
                    card_id=cid,
                    title=live_title_of(card),
                    url=url,
                    cancel=self.cancel,
                    started_at_broadcast_open=self._is_broadcast_open(card),
                    end_verifier=self._make_end_verifier(int(fc["id"]), cid),
                )
                rec.start()
            except LiveError as e:
                safe_e = redact_text(e)
                log.error("auto-record disabled (%s)", safe_e)
                self.auto_record = False
                self._emit(type="live_error", card_id=cid, error=safe_e)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("record start failed card=%s: %s", cid, redact_text(e))
                return
            self.recorders[cid] = rec

    def stop_finished(self) -> None:
        """Drop dead recorders and let their cards be detected again.

        The seen-set must not outlive the recorder it guards. A stream that dies
        from a network blip keeps the same card id when it comes back, so
        retaining the id would make every later poll skip it -- one hiccup would
        permanently abandon that broadcast until the process restarts.
        """
        with self._lock:
            for cid, rec in list(self.recorders.items()):
                if not rec.is_alive():
                    self.recorders.pop(cid, None)
                    st = rec.status_of_last_run
                    rec_inner = getattr(rec, "rec", None)
                    reason = getattr(rec_inner, "stop_reason", "") if rec_inner is not None else ""
                    if reason == "manual_stop":
                        # Suppression follows the stop reason, not the
                        # persisted status: a manual stop whose merge
                        # failed persists as "partial" (parts kept) but
                        # must still not be re-recorded by the watcher.
                        self._manually_stopped.add(cid)
                        self._seen_live.add(cid)
                    elif st == "completed":
                        self._seen_live.add(cid)
                        self._retry_counts.pop(cid, None)
                    elif st == "stopped":
                        self._manually_stopped.add(cid)
                        self._seen_live.add(cid)
                    elif reason in {"limit_seconds", "limit_bytes"}:
                        self._limit_reached.add(cid)
                        self._seen_live.add(cid)
                    else:
                        n_retry = self._retry_counts.get(cid, 0) + 1
                        self._retry_counts[cid] = n_retry
                        if n_retry <= self._max_reconnect_attempts:
                            self._seen_live.discard(cid)
                        else:
                            log.warning("max reconnect attempts (%s) reached for card=%s", self._max_reconnect_attempts, cid)
                            self._seen_live.add(cid)

    def run(self) -> None:
        log.info("watch start | poll=%ss auto_record=%s", self.poll_seconds, self.auto_record)
        fanclubs = self.fanclubs()
        log.info("watching %s community(ies)", len(fanclubs))
        if not fanclubs:
            # An empty list is usually a failed API call or an account that has
            # not joined anything yet; spinning silently looks like a hang.
            log.warning("no communities to watch: join one on fanicon.net or check the login")
            self._emit(type="watch_empty")
        self._emit(type="watch_start", fanclubs=[f["name"] for f in fanclubs])
        # Re-read the join list now and then: a community joined while the
        # watcher is running used to stay invisible until a restart.
        refresh_every = max(1, int(600 / max(1, self.poll_seconds)))
        empty_refresh_every = max(1, int(60 / max(1, self.poll_seconds)))
        cycle = 0
        try:
            while not self.cancel.is_cancelled():
                try:
                    self.poll_once(fanclubs)
                    self.stop_finished()
                except InterruptedError:
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("poll cycle error: %s", redact_text(e))
                cycle += 1
                due_refresh = (not fanclubs and cycle % empty_refresh_every == 0) or (
                    cycle % refresh_every == 0
                )
                if due_refresh:
                    fresh = self.fanclubs()
                    if fresh and [f["id"] for f in fresh] != [f["id"] for f in fanclubs]:
                        log.info("community list changed: %s -> %s", len(fanclubs), len(fresh))
                        fanclubs = fresh
                        self._emit(type="watch_start", fanclubs=[f["name"] for f in fanclubs])
                wait_sec = self.poll_seconds
                if self._consec_auth_errors >= 2:
                    wait_sec = min(self.poll_seconds * (2 ** min(self._consec_auth_errors - 1, 4)), 900)
                if self.cancel.wait(wait_sec):
                    break
        finally:
            with self._lock:
                active = list(self.recorders.values())
            for rec in active:
                try:
                    rec.stop()
                except Exception:  # noqa: BLE001
                    pass
            log.info("watch stopped")
