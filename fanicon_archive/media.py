from __future__ import annotations

import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter

from .aria2 import (
    LARGE_MEDIA_EXTS,
    Aria2Downloader,
    Aria2Error,
    aria2_control_path,
    cookies_for_url,
    find_aria2,
)
from .cancel import CancelToken
from .db import Database
from .util import (
    MIN_MP4_BYTES,
    ensure_dir,
    ext_from_url,
    filename_from_url,
    redact_text,
    redact_url,
    resolve_under_root,
    safe_name,
    to_rel_under_root,
    url_fingerprint,
    ym_from_ts,
)

log = logging.getLogger("fanicon.media")

ProgressCb = Callable[[dict[str, Any]], None]


def _subprocess_hidden_kwargs() -> dict[str, Any]:
    """Hide console window for ffmpeg on Windows."""
    kw: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        # CREATE_NO_WINDOW = 0x08000000
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kw["startupinfo"] = si
        except Exception:
            pass
    return kw

# realtime IVS channel URLs expire after stream ends
SKIP_HOST_PARTS = (
    "playback.live-video.net",
)


def is_realtime_playback_url(url: str) -> bool:
    u = (url or "").lower()
    return any(h in u for h in SKIP_HOST_PARTS)


def is_hls_url(url: str) -> bool:
    u = (url or "").lower()
    if ".m3u8" in u:
        return True
    if "/media/hls/" in u:
        return True
    return False


def find_ffmpeg(cfg: dict) -> str | None:
    raw = (cfg.get("ffmpeg_path") or "").strip()
    candidates: list[Path] = []
    if raw:
        p_raw = Path(raw)
        if not p_raw.is_absolute() and cfg.get("_root"):
            p_raw = Path(str(cfg["_root"])) / p_raw
        candidates.append(p_raw)

    base_dirs: list[Path] = []
    if cfg.get("_root"):
        base_dirs.append(Path(str(cfg["_root"])))
    if getattr(sys, "frozen", False):
        base_dirs.append(Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            base_dirs.append(Path(str(meipass)))
    else:
        base_dirs.append(Path(__file__).resolve().parent.parent)

    exe_names = ("ffmpeg.exe", "ffmpeg") if sys.platform.startswith("win") else ("ffmpeg",)
    seen_bases: set[Path] = set()
    for base in base_dirs:
        if base in seen_bases:
            continue
        seen_bases.add(base)
        for name in exe_names:
            candidates.append(base / name)
            candidates.append(base / "bin" / name)

    which = shutil.which("ffmpeg")
    if which:
        candidates.append(Path(which))
    candidates.extend(
        [
            Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
            Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        ]
    )
    for p in candidates:
        try:
            if p and p.is_file():
                return str(p)
        except OSError:
            continue
    return None


class MediaStore:
    def __init__(
        self,
        cfg: dict,
        db: Database,
        session: requests.Session,
        *,
        cancel: CancelToken | None = None,
        on_progress: ProgressCb | None = None,
    ):
        self.cfg = cfg
        self.db = db
        self.session = session
        self.cancel = cancel or CancelToken()
        self.on_progress = on_progress
        self._partials: set[Path] = set()
        self._partials_lock = threading.Lock()
        self._thread_state = threading.local()
        # Fixed-size striped locks keyed by destination path. Two workers that
        # resolve to the same .part.mp4 used to run two ffmpeg muxers into one
        # file ("Invalid NAL unit size"); striping keeps memory O(1) even on
        # tens of thousands of files.
        self._dest_locks: list[threading.Lock] = [threading.Lock() for _ in range(256)]
        self.tool_root = Path(cfg.get("_root") or Path(cfg["media_dir"]).parent).resolve()
        self.root = Path(cfg["media_dir"])
        if not self.root.is_absolute():
            self.root = (self.tool_root / self.root).resolve()
        else:
            self.root = self.root.resolve()
        ensure_dir(self.root)
        dl = cfg.get("download") or {}
        self.timeout = int(dl.get("timeout_sec") or 60)
        self.skip_existing = bool(dl.get("skip_existing", True))
        self.retries = int(dl.get("max_retries") or 3)
        self.http_workers = max(1, int(dl.get("workers") or 4))
        # Sum with http_workers is what matters: the proxy saturates around
        # four concurrent connections (measured 2026-11-22: n=4 -> 42.4 MB/s,
        # n=8 -> 25.2 MB/s with TLS resets), so the two pools must not add up
        # to something much larger than that.
        self.live_workers = max(1, int(dl.get("live_workers") or 2))
        px = cfg.get("proxy") or {}
        # 大流量默认直连，避免打光梯子流量
        self.media_via_proxy = bool(px.get("enabled") and px.get("url") and px.get("for_media", False))
        self.live_via_proxy = bool(
            px.get("enabled")
            and px.get("url")
            and (px.get("for_live", False) or dl.get("live_via_proxy", False))
        )
        self.ffmpeg = find_ffmpeg(cfg)
        self._local = threading.local()
        a2_cfg = dl.get("aria2") if isinstance(dl.get("aria2"), dict) else {}
        self.aria2_enabled = bool(a2_cfg.get("enabled", False))
        a2_mode = str(a2_cfg.get("mode") or "auto").strip().lower()
        self.aria2_mode = a2_mode if a2_mode in {"auto", "always", "off"} else "auto"
        self.aria2_bin: str | None = (
            find_aria2(cfg) if (self.aria2_enabled and self.aria2_mode != "off") else None
        )
        self._aria2: Aria2Downloader | None = None
        self._aria2_sem: threading.Semaphore | None = None
        if self.aria2_enabled and self.aria2_mode != "off":
            if self.aria2_bin:
                try:
                    a2_conc = max(1, min(8, int(a2_cfg.get("max_concurrent") or 2)))
                except (TypeError, ValueError):
                    a2_conc = 2
                self._aria2 = Aria2Downloader(
                    self.aria2_bin,
                    split=a2_cfg.get("split") or 4,
                    max_connection_per_server=a2_cfg.get("max_connection_per_server") or 4,
                    min_split_size=str(a2_cfg.get("min_split_size") or "1M"),
                    max_overall_download_limit=str(a2_cfg.get("max_overall_download_limit") or "0"),
                    timeout_sec=self.timeout,
                )
                self._aria2_sem = threading.Semaphore(a2_conc)
                log.info(
                    "aria2: %s | mode=%s split=%s max_conn=%s max_concurrent=%s",
                    self.aria2_bin,
                    self.aria2_mode,
                    self._aria2.split,
                    self._aria2.max_connection_per_server,
                    a2_conc,
                )
            else:
                log.warning("aria2 已启用但未找到 aria2c 可执行文件，自动回退内置 HTTP 下载器")
        if self.ffmpeg:
            log.info(
                "ffmpeg: %s | http_workers=%s live_workers=%s | media_proxy=%s live_proxy=%s",
                self.ffmpeg,
                self.http_workers,
                self.live_workers,
                self.media_via_proxy,
                self.live_via_proxy,
            )
        else:
            log.warning(
                "未找到 ffmpeg：HLS 直播回放只能存 m3u8 索引，无法合成 mp4 | http_workers=%s",
                self.http_workers,
            )

    def _http(self, use_proxy: bool | None = None) -> requests.Session:
        """Per-thread session (requests.Session is not fully thread-safe).

        ``use_proxy`` forces one routing or the other; ``None`` follows the
        ``proxy.for_media`` setting. Downloads pass it explicitly so they can
        retry the other way when the preferred route dies -- a proxy that is
        up but stale must not fail an entire sync.
        """
        want_proxy = self.media_via_proxy if use_proxy is None else bool(use_proxy)
        cache = getattr(self._local, "sessions", None)
        if cache is None:
            cache = {}
            self._local.sessions = cache
        s = cache.get(want_proxy)
        if s is not None:
            return s
        s = requests.Session()
        # Copy benign client headers (UA/Accept/Referer) but strip auth-bearing
        # headers so CDN/cross-origin media downloads never receive site tokens.
        for hk, hv in dict(self.session.headers).items():
            if hk.lower() in {"authorization", "cookie", "x-csrf-token"}:
                continue
            s.headers[hk] = hv
        try:
            s.cookies.update(self.session.cookies)
        except Exception:
            pass
        # Keep-alive pool sized to the worker count. Without an explicit
        # adapter urllib3 defaults to pool_maxsize=10 while also retrying on
        # its own, which fights download()'s retry loop and re-handshakes TLS
        # for every chunk of a new host. max_retries=0 makes this layer fail
        # fast and lets the single retry policy in download() own recovery.
        pool = max(4, self.http_workers + self.live_workers + 2)
        adapter = HTTPAdapter(pool_connections=pool, pool_maxsize=pool, max_retries=0)
        s.mount("http://", adapter)
        s.mount("https://", adapter)
        if want_proxy:
            p = (self.cfg.get("proxy") or {}).get("url") or ""
            if p:
                s.proxies.update({"http": p, "https": p})
        else:
            # 明确直连，避免继承环境变量里的代理
            s.trust_env = False
            s.proxies.clear()
        cache[want_proxy] = s
        return s

    def _http_modes(self) -> list[bool]:
        """Routing order for plain HTTP downloads.

        Mirrors ``_download_hls``: prefer whichever route the user configured,
        but always keep the other one as a fallback. Direct-only stays
        direct-only when no proxy is configured.
        """
        px = self.cfg.get("proxy") or {}
        if not (px.get("enabled") and (px.get("url") or "").strip()):
            return [False]
        return [True, False] if self.media_via_proxy else [False, True]

    def _store_path(self, abs_path: Path) -> str:
        """DB 里只存相对工具根目录的路径。"""
        return to_rel_under_root(abs_path, self.tool_root)

    def _abs_path(self, stored: str | Path | None) -> Path | None:
        return resolve_under_root(stored, self.tool_root)

    def target_path(
        self,
        *,
        fanclub_name: str,
        bucket: str,
        created_at,
        url: str,
        ref_id: str,
        index: int | None = None,
        force_ext: str | None = None,
    ) -> Path:
        y, m = ym_from_ts(created_at)
        base = filename_from_url(url)
        stem = Path(base).stem
        if force_ext:
            ext = force_ext if force_ext.startswith(".") else f".{force_ext}"
        else:
            ext = Path(base).suffix or ext_from_url(url)
        stem_part = f"{stem[:40]}_{url_fingerprint(url)[:6]}" if len(stem) > 40 else stem
        parts = [safe_name(str(ref_id), 40), stem_part]
        if index is not None:
            parts.append(str(index))
        # master.m3u8 -> nicer name for mp4
        if force_ext == ".mp4" and stem in {"master", "playlist", "index"}:
            parts = [safe_name(str(ref_id), 40), "archive"]
        name = "_".join(p for p in parts if p) + ext
        return self.root / safe_name(fanclub_name) / bucket / y / m / name

    def _is_complete_file(self, path: Path) -> bool:
        if not path.exists() or path.stat().st_size <= 0:
            return False
        # bare playlist is not a finished live archive
        if path.suffix.lower() == ".m3u8" and path.stat().st_size < 20_000:
            return False
        # tiny mp4 is suspicious
        if path.suffix.lower() == ".mp4" and path.stat().st_size < MIN_MP4_BYTES:
            return False
        return True

    def _emit_progress(self, **payload: Any) -> None:
        if not self.on_progress:
            return
        try:
            self.on_progress(payload)
        except Exception:
            pass

    def decodes_cleanly(self, path: Path) -> tuple[bool, str]:
        """Ask ffprobe to actually demux a finished product.

        Size alone proved too weak: a file written by two ffmpeg muxers at once
        was ~600 MB yet every frame failed with "Invalid NAL unit size".
        ffprobe is cheap (about 0.3 s for a 10-minute archive) and catches that
        class of corruption before the product is renamed into place.

        Returns ``(True, "")`` when the file is fine *or* when no probe binary
        is available -- refusing to ship every download because ffprobe is
        missing would be worse than the corruption it guards against.
        """
        probe = self._ffprobe_path()
        if not probe or not path.exists():
            return True, ""
        try:
            r = subprocess.run(
                [probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                **_subprocess_hidden_kwargs(),
            )
        except Exception as e:  # probe crashed or timed out: do not block the job
            return True, f"ffprobe unavailable: {e}"
        dur = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        if r.returncode != 0 or not dur or dur.startswith("N/A"):
            return False, err[:300] or f"ffprobe rc={r.returncode} no duration"
        # A demuxable file can still log stream warnings; only hard failures
        # (no duration) are treated as fatal, so keep the text for the log.
        return True, err[:300]

    def _ffprobe_path(self) -> str | None:
        """Locate ffprobe next to the configured ffmpeg.

        Bundled ffmpeg builds ship both binaries, so deriving the probe from the
        resolved ffmpeg path is more reliable than a second config key.
        """
        if not self.ffmpeg:
            return None
        try:
            p = Path(self.ffmpeg)
            cand = p.with_name("ffprobe" + p.suffix)
            if cand.exists():
                return str(cand)
            if p.suffix.lower() == ".exe":
                for alt in ("ffprobe.exe", "ffprobe"):
                    c2 = p.with_name(alt)
                    if c2.exists():
                        return str(c2)
        except OSError:
            pass
        return shutil.which("ffprobe")

    def _dest_lock(self, path: Path) -> threading.Lock:
        """Return a striped lock so one file never has two concurrent writers."""
        idx = zlib.crc32(str(path).lower().encode("utf-8")) % len(self._dest_locks)
        return self._dest_locks[idx]

    def _track_partial(self, path: Path) -> None:
        with self._partials_lock:
            self._partials.add(Path(path))

    def _untrack_partial(self, path: Path) -> None:
        with self._partials_lock:
            self._partials.discard(Path(path))

    def cleanup_incomplete(self) -> int:
        """Delete only tracked non-live .part / .part.mp4 files on cancel."""
        removed = 0
        with self._partials_lock:
            tracked = list(self._partials)
            self._partials.clear()
        live_root = (self.root / "_live").resolve()
        for p in tracked:
            try:
                rp = Path(p).resolve()
                if rp == live_root or live_root in rp.parents:
                    continue
                if p.exists():
                    p.unlink()
                    removed += 1
                    log.info("cleanup incomplete: %s", p)
            except Exception as e:
                log.debug("cleanup fail %s: %s", p, e)
        if removed:
            log.info("cleaned %s incomplete file(s)", removed)
        return removed

    def download(
        self,
        *,
        url: str,
        fanclub_id: int,
        fanclub_name: str,
        source: str,
        ref_id: str,
        media_kind: str,
        bucket: str,
        created_at=None,
        index: int | None = None,
        force: bool = False,
        cancel_status: str = "cancelled",
    ) -> Path | None:
        self.cancel.check()
        if not url or not str(url).startswith("http"):
            self._thread_state.last_outcome = "skip"
            return None
        url = str(url)

        # ended live realtime URLs always 404 — skip quietly
        if is_realtime_playback_url(url):
            fp = url_fingerprint(url)
            self.db.upsert_media(
                source=source,
                fanclub_id=fanclub_id,
                ref_id=str(ref_id),
                url=url,
                url_fp=fp,
                media_kind=media_kind,
                local_path="",
                status="skip",
                error="realtime IVS playbackUrl (expired after live)",
            )
            log.info("skip expired live playbackUrl: %s", redact_url(url)[:120])
            self._thread_state.last_outcome = "skip"
            return None

        fp = url_fingerprint(url)
        hls = is_hls_url(url)

        if not force and self.skip_existing and self.db.media_done(fp, source, str(ref_id)):
            log.info("skip existing media: %s", redact_url(url))
            self._thread_state.last_outcome = "skip"
            return None

        dest = self.target_path(
            fanclub_name=fanclub_name,
            bucket=bucket,
            created_at=created_at,
            url=url,
            ref_id=str(ref_id),
            index=index,
            force_ext=".mp4" if hls else None,
        )
        ensure_dir(dest.parent)

        if not force and self.skip_existing and self._is_complete_file(dest):
            self.db.upsert_media(
                source=source,
                fanclub_id=fanclub_id,
                ref_id=str(ref_id),
                url=url,
                url_fp=fp,
                media_kind=media_kind,
                local_path=self._store_path(dest),
                status="ok",
            )
            log.info("skip existing file: %s", dest)
            self._thread_state.last_outcome = "ok"
            return dest

        # also accept already-converted mp4 next to old m3u8
        if hls and not force:
            mp4_alt = dest if dest.suffix == ".mp4" else dest.with_suffix(".mp4")
            if self.skip_existing and self._is_complete_file(mp4_alt):
                self.db.upsert_media(
                    source=source,
                    fanclub_id=fanclub_id,
                    ref_id=str(ref_id),
                    url=url,
                    url_fp=fp,
                    media_kind=media_kind,
                    local_path=self._store_path(mp4_alt),
                    status="ok",
                )
                log.info("skip existing mp4: %s", mp4_alt)
                self._thread_state.last_outcome = "ok"
                return mp4_alt

        self.db.upsert_media(
            source=source,
            fanclub_id=fanclub_id,
            ref_id=str(ref_id),
            url=url,
            url_fp=fp,
            media_kind=media_kind,
            local_path="",
            status="pending",
        )

        last_err = ""
        with self._dest_lock(dest):
            # A worker that waited on this lock may find the file finished by
            # the worker ahead of it; re-check rather than re-download.
            if not force and self.skip_existing and self._is_complete_file(dest):
                log.info("skip existing file (raced): %s", dest)
                self.db.upsert_media(
                    source=source,
                    fanclub_id=fanclub_id,
                    ref_id=str(ref_id),
                    url=url,
                    url_fp=fp,
                    media_kind=media_kind,
                    local_path=self._store_path(dest),
                    status="ok",
                )
                self._thread_state.last_outcome = "ok"
                return dest
            modes = self._http_modes() if not hls else [None]
            use_aria2 = (not hls) and self._should_use_aria2(url, dest, media_kind)
            permanent_err = False
            for attempt in range(1, self.retries + 1):
                # Walk the routing modes before spending a retry: a proxy that
                # accepts connections but cannot reach the CDN would otherwise
                # burn every attempt and fail the job outright.
                for mode_i, use_proxy in enumerate(modes):
                    try:
                        self.cancel.check()
                        if hls:
                            out = self._download_hls(url, dest)
                        elif use_aria2:
                            out = self._download_aria2(url, dest, use_proxy=use_proxy)
                        else:
                            out = self._download_http(url, dest, use_proxy=use_proxy)
                        self.db.mark_media(fp, source, str(ref_id), status="ok", local_path=self._store_path(out))
                        log.info("download media: %s -> %s (%s bytes)", redact_url(url), out, out.stat().st_size)
                        self._thread_state.last_outcome = "ok"
                        return out
                    except InterruptedError:
                        self.db.mark_media(fp, source, str(ref_id), status=cancel_status, error="用户取消")
                        self._thread_state.last_outcome = "cancelled"
                        raise
                    except Aria2Error as e:
                        last_err = redact_text(e)
                        where = "proxy" if use_proxy else "direct"
                        log.warning("aria2 fail attempt=%s (%s) %s: %s", attempt, where, redact_url(url), last_err)
                        if e.permanent:
                            part = dest.with_suffix(dest.suffix + ".part")
                            ctrl = aria2_control_path(part)
                            part.unlink(missing_ok=True)
                            ctrl.unlink(missing_ok=True)
                            part.with_name(part.name + ".etag").unlink(missing_ok=True)
                            self._untrack_partial(part)
                            self._untrack_partial(ctrl)
                            permanent_err = True
                            break
                        if mode_i + 1 < len(modes):
                            log.info("switching route for %s: %s -> %s", dest.name, where,
                                     "proxy" if modes[mode_i + 1] else "direct")
                    except requests.HTTPError as e:
                        last_err = redact_text(e)
                        code = e.response.status_code if e.response is not None else None
                        where = "proxy" if use_proxy else "direct"
                        log.warning("download fail attempt=%s (%s) %s: %s", attempt, where, redact_url(url), last_err)
                        if code in {403, 404, 410}:
                            # Permanent client error: don't burn retries or leave an empty .part.
                            part = dest.with_suffix(dest.suffix + ".part")
                            part.unlink(missing_ok=True)
                            part.with_name(part.name + ".etag").unlink(missing_ok=True)
                            self._untrack_partial(part)
                            permanent_err = True
                            break
                        if mode_i + 1 < len(modes):
                            log.info("switching route for %s: %s -> %s", dest.name, where,
                                     "proxy" if modes[mode_i + 1] else "direct")
                    except Exception as e:
                        last_err = redact_text(e)
                        where = "proxy" if use_proxy else "direct"
                        log.warning("download fail attempt=%s (%s) %s: %s", attempt, where, redact_url(url), last_err)
                        if mode_i + 1 < len(modes):
                            log.info("switching route for %s: %s -> %s", dest.name, where,
                                     "proxy" if modes[mode_i + 1] else "direct")
                if permanent_err:
                    break
                if attempt < self.retries:
                    delay = min(1.5 * attempt, 5.0)
                    if self.cancel.wait(delay):
                        self.db.mark_media(fp, source, str(ref_id), status=cancel_status, error="用户取消")
                        self._thread_state.last_outcome = "cancelled"
                        self.cancel.check()
            # Graceful fallback: if aria2 failed due to a non-permanent error, try built-in HTTP once.
            if use_aria2 and not permanent_err and not self.cancel.is_cancelled():
                log.warning("aria2 failed for %s, falling back to built-in HTTP downloader", dest.name)
                # Always wipe aria2's partial + sidecar before linear HTTP fallback so
                # even a crash prior to .aria2 creation cannot leave a sparse .part.
                part = dest.with_suffix(dest.suffix + ".part")
                ctrl = aria2_control_path(part)
                part.unlink(missing_ok=True)
                ctrl.unlink(missing_ok=True)
                part.with_name(part.name + ".etag").unlink(missing_ok=True)
                self._untrack_partial(ctrl)
                for use_proxy in modes:
                    try:
                        self.cancel.check()
                        out = self._download_http(url, dest, use_proxy=use_proxy)
                        self.db.mark_media(fp, source, str(ref_id), status="ok", local_path=self._store_path(out))
                        log.info("download media (http fallback): %s -> %s (%s bytes)", redact_url(url), out, out.stat().st_size)
                        self._thread_state.last_outcome = "ok"
                        return out
                    except InterruptedError:
                        self.db.mark_media(fp, source, str(ref_id), status=cancel_status, error="用户取消")
                        self._thread_state.last_outcome = "cancelled"
                        raise
                    except requests.HTTPError as e:
                        last_err = redact_text(e)
                        code = e.response.status_code if e.response is not None else None
                        log.warning("http fallback fail %s: %s", dest.name, last_err)
                        if code in {403, 404, 410}:
                            part = dest.with_suffix(dest.suffix + ".part")
                            part.unlink(missing_ok=True)
                            part.with_name(part.name + ".etag").unlink(missing_ok=True)
                            self._untrack_partial(part)
                            break
                    except Exception as e:
                        last_err = redact_text(e)
                        log.warning("http fallback fail %s: %s", dest.name, last_err)
        self.db.mark_media(fp, source, str(ref_id), status="fail", error=redact_text(last_err)[:500])
        log.error("download give up: %s (%s)", redact_url(url), redact_text(last_err))
        self._thread_state.last_outcome = "fail"
        return None

    def download_many(self, jobs: list[dict[str, Any]], *, workers: int | None = None, label: str = "download") -> dict[str, int]:
        """Parallel download. Each job is kwargs for download()."""
        if not jobs:
            return {"total": 0, "ok": 0, "skip": 0, "fail": 0}

        self.cancel.check()

        # split HLS vs plain HTTP so live doesn't starve image workers
        hls_jobs: list[dict[str, Any]] = []
        http_jobs: list[dict[str, Any]] = []
        for j in jobs:
            u = str(j.get("url") or "")
            if is_hls_url(u) or (j.get("media_kind") == "live" and not is_realtime_playback_url(u) and (".m3u8" in u or "/hls/" in u or "/ivs/" in u)):
                hls_jobs.append(j)
            else:
                http_jobs.append(j)

        stats = {"total": len(jobs), "ok": 0, "skip": 0, "fail": 0, "cancel": 0}
        done_lock = threading.Lock()
        done_all = {"n": 0}

        def _bump(kind: str) -> None:
            with done_lock:
                stats[kind] = int(stats.get(kind) or 0) + 1
                done_all["n"] += 1
                d = done_all["n"]
                t = stats["total"]
            self._emit_progress(
                phase="download",
                label=label,
                job_done=d,
                job_total=t,
                message=f"{label} {d}/{t}",
            )
            if d % 10 == 0 or d == t:
                log.info(
                    "%s progress %s/%s (ok=%s skip=%s fail=%s)",
                    label,
                    d,
                    t,
                    stats["ok"],
                    stats["skip"],
                    stats["fail"],
                )

        def _run(batch: list[dict[str, Any]], n_workers: int, tag: str) -> None:
            if not batch:
                return
            if self.cancel.is_cancelled():
                return
            n_workers = max(1, min(n_workers, len(batch)))
            log.info("%s %s jobs with %s workers", tag, len(batch), n_workers)
            def _run_one(job_kw: dict[str, Any]) -> tuple[str, Path | None]:
                self._thread_state.last_outcome = None
                res_path = self.download(**job_kw)
                outcome = getattr(self._thread_state, "last_outcome", None) or ("ok" if res_path is not None else "fail")
                return outcome, res_path

            ex = ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix=tag)
            try:
                futs = []
                for job in batch:
                    if self.cancel.is_cancelled():
                        break
                    futs.append(ex.submit(_run_one, job))
                for fut in as_completed(futs):
                    if self.cancel.is_cancelled():
                        # drop remaining quickly
                        break
                    try:
                        outcome, _path = fut.result()
                        if outcome == "ok":
                            _bump("ok")
                        elif outcome == "skip":
                            _bump("skip")
                        elif outcome == "cancelled":
                            _bump("cancel")
                        else:
                            _bump("fail")
                    except InterruptedError:
                        _bump("cancel")
                    except Exception as e:
                        _bump("fail")
                        log.warning("%s worker error: %s", tag, redact_text(e))
            finally:
                try:
                    ex.shutdown(wait=True, cancel_futures=True)
                except TypeError:
                    ex.shutdown(wait=True)

        http_n = self.http_workers if workers is None else max(1, int(workers))
        live_n = self.live_workers if workers is None else max(1, int(workers))
        if http_jobs and hls_jobs and not self.cancel.is_cancelled():
            t_http = threading.Thread(target=_run, args=(http_jobs, http_n, f"{label}-http"), daemon=True)
            t_live = threading.Thread(target=_run, args=(hls_jobs, live_n, f"{label}-live"), daemon=True)
            t_http.start()
            t_live.start()
            t_http.join()
            t_live.join()
        elif http_jobs:
            _run(http_jobs, http_n, f"{label}-http")
        else:
            _run(hls_jobs, live_n, f"{label}-live")

        self.cancel.check()
        log.info("%s done: %s", label, stats)
        return stats

    def _should_use_aria2(self, url: str, dest: Path, media_kind: str) -> bool:
        """Smart routing: use aria2 for large/video HTTP files while keeping small files on requests."""
        if self._aria2 is None or self.aria2_mode == "off":
            return False
        suffix = dest.suffix.lower()
        # Extensionless / .bin files need response Content-Type sniffing in _download_http.
        if suffix in {"", ".bin"}:
            return False
        # Never pass URLs requiring session cookies to aria2c: aria2 forwards static
        # manifest headers verbatim across 302 redirects, which could leak fanicon.net
        # auth cookies to third-party CDNs. requests.Session strips cookies cross-domain.
        if cookies_for_url(self.session, url):
            return False
        # If a linear .part left by requests exists without an .aria2 control file,
        # let requests finish resuming it instead of discarding progress.
        tmp = dest.with_suffix(dest.suffix + ".part")
        ctrl = aria2_control_path(tmp)
        try:
            if tmp.exists() and tmp.stat().st_size > 0 and not ctrl.exists():
                return False
        except OSError:
            pass
        if self.aria2_mode == "always":
            return True
        kind = str(media_kind or "").lower()
        return kind == "video" or suffix in LARGE_MEDIA_EXTS

    def _download_aria2(self, url: str, dest: Path, *, use_proxy: bool | None = None) -> Path:
        assert self._aria2 is not None and self._aria2_sem is not None
        tmp = dest.with_suffix(dest.suffix + ".part")
        ctrl = aria2_control_path(tmp)
        etag_file = tmp.with_name(tmp.name + ".etag")
        self._track_partial(tmp)
        self._track_partial(ctrl)
        want_proxy = self.media_via_proxy if use_proxy is None else bool(use_proxy)
        proxy_url = str((self.cfg.get("proxy") or {}).get("url") or "").strip() if want_proxy else ""
        # Interruptible semaphore acquisition so waiting workers respond immediately to cancel.
        while not self._aria2_sem.acquire(timeout=0.2):
            self.cancel.check()
        try:
            self._aria2.download_to_part(
                url,
                tmp,
                session=self.session,
                use_proxy=want_proxy,
                proxy_url=proxy_url,
                cancel=self.cancel,
                on_progress=self.on_progress,
                display_name=dest.name,
            )
        finally:
            self._aria2_sem.release()
        size = tmp.stat().st_size if tmp.exists() else 0
        if size <= 0:
            raise RuntimeError("empty body from aria2")
        head = b""
        try:
            with tmp.open("rb") as fh:
                head = fh.read(64)
        except OSError:
            head = b""
        if size < 20_000 and head.startswith(b"#EXTM3U"):
            tmp.unlink(missing_ok=True)
            ctrl.unlink(missing_ok=True)
            self._untrack_partial(tmp)
            self._untrack_partial(ctrl)
            raise Aria2Error("got m3u8 playlist via http path; use ffmpeg", permanent=True)
        head_low = head.lstrip().lower()
        if dest.suffix.lower() in {
            ".mp4", ".mov", ".m4v", ".mkv", ".webm",
            ".jpg", ".jpeg", ".png", ".gif", ".webp",
            ".m4a", ".mp3", ".aac",
        } and (
            head_low.startswith(b"<!doctype html")
            or head_low.startswith(b"<html")
            or head_low.startswith(b"<?xml")
        ):
            tmp.unlink(missing_ok=True)
            ctrl.unlink(missing_ok=True)
            self._untrack_partial(tmp)
            self._untrack_partial(ctrl)
            raise RuntimeError(f"got HTML/XML error page instead of {dest.suffix} media")
        if dest.suffix.lower() == ".mp4" and size < MIN_MP4_BYTES:
            tmp.unlink(missing_ok=True)
            ctrl.unlink(missing_ok=True)
            self._untrack_partial(tmp)
            self._untrack_partial(ctrl)
            raise RuntimeError(f"mp4 too small from aria2 ({size} bytes)")
        tmp.replace(dest)
        etag_file.unlink(missing_ok=True)
        ctrl.unlink(missing_ok=True)
        self._untrack_partial(tmp)
        self._untrack_partial(ctrl)
        return dest

    def _download_http(self, url: str, dest: Path, *, use_proxy: bool | None = None) -> Path:
        """Stream one file to disk, resuming a previous partial if possible.

        ``IncompleteRead`` on a multi-hundred-MB upload is routine here (the
        CDN drops long-lived connections), and the original implementation
        deleted the ``.part`` file on every failure, so each retry restarted at
        byte 0 -- an 85 MB file that died at 99% cost the full download again.
        Google Storage answers ``Range`` with 206 and a byte-identical body
        (verified 2026-11-22), so keep the partial and continue from its size.

        Resume is only trusted when the server confirms the same total size;
        if the object changed underneath us the partial is discarded and the
        file is fetched once more from the start rather than spliced together.

        ``use_proxy`` selects the routing for this attempt; ``download()``
        walks ``_http_modes()`` so a dead proxy falls through to direct.
        """
        tmp = dest.with_suffix(dest.suffix + ".part")
        etag_file = tmp.with_name(tmp.name + ".etag")
        ctrl = aria2_control_path(tmp)
        if ctrl.exists():
            # An .aria2 sidecar means tmp was written sparsely in parallel chunks;
            # never append linearly via HTTP Range onto a sparse file.
            tmp.unlink(missing_ok=True)
            ctrl.unlink(missing_ok=True)
            etag_file.unlink(missing_ok=True)
            self._untrack_partial(ctrl)
        self._track_partial(tmp)
        session = self._http(use_proxy)
        restarted = False
        while True:
            offset = tmp.stat().st_size if tmp.exists() else 0
            headers: dict[str, str] = {}
            if offset > 0:
                headers["Range"] = f"bytes={offset}-"
                if etag_file.exists():
                    try:
                        val = etag_file.read_text(encoding="utf-8").strip()
                        if val:
                            headers["If-Range"] = val
                    except OSError:
                        pass
            self.cancel.check()
            req_timeout = (min(15.0, float(self.timeout)), float(self.timeout))
            with session.get(url, stream=True, timeout=req_timeout, headers=headers) as r:
                if offset > 0 and r.status_code == 206:
                    crange = r.headers.get("Content-Range") or ""
                    cm = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", crange, re.IGNORECASE)
                    if not cm or int(cm.group(1)) != offset:
                        log.warning(
                            "unexpected Content-Range %r for %s (offset=%s), restarting from 0",
                            crange,
                            dest.name,
                            offset,
                        )
                        tmp.unlink(missing_ok=True)
                        etag_file.unlink(missing_ok=True)
                        offset = 0
                        if restarted:
                            raise RuntimeError(f"invalid Content-Range: {crange!r}")
                        restarted = True
                        continue
                    log.info("resuming %s at %.1fMB", dest.name, offset / (1024 * 1024))
                elif offset > 0 and r.status_code == 416:
                    # The partial is at or past the end of the remote object, so
                    # the offset no longer means anything. Start over once; a
                    # second 416 from byte 0 is a genuine error.
                    log.info("range not satisfiable for %s (partial %.1fMB), restarting from 0",
                             dest.name, offset / (1024 * 1024))
                    tmp.unlink(missing_ok=True)
                    etag_file.unlink(missing_ok=True)
                    offset = 0
                    if restarted:
                        r.raise_for_status()
                    else:
                        restarted = True
                        continue
                elif offset > 0 and r.status_code == 200:
                    # Server ignored Range (or the object shrank): the partial
                    # cannot be trusted, so start over exactly once.
                    log.info("range not honoured for %s, restarting from 0", dest.name)
                    tmp.unlink(missing_ok=True)
                    etag_file.unlink(missing_ok=True)
                    offset = 0
                    if restarted:
                        r.raise_for_status()
                    else:
                        restarted = True
                        continue
                else:
                    r.raise_for_status()
                if offset == 0:
                    validator = (r.headers.get("ETag") or r.headers.get("Last-Modified") or "").strip()
                    if validator:
                        try:
                            etag_file.write_text(validator, encoding="utf-8")
                        except OSError:
                            pass
                ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if dest.suffix in {"", ".bin"} and ctype and offset == 0:
                    guess = mimetypes.guess_extension(ctype) or ""
                    if guess == ".jpe":
                        guess = ".jpg"
                    if guess:
                        self._untrack_partial(tmp)
                        dest = dest.with_suffix(guess)
                        tmp = dest.with_suffix(dest.suffix + ".part")
                        etag_file = tmp.with_name(tmp.name + ".etag")
                        self._track_partial(tmp)
                # Expected final size, from Content-Range when resuming.
                expected_total = 0
                crange = r.headers.get("Content-Range") or ""
                m = re.match(r"bytes\s+\d+-\d+/(\d+)", crange, re.IGNORECASE)
                if m:
                    expected_total = int(m.group(1))
                elif offset == 0:
                    raw_len = r.headers.get("Content-Length") or ""
                    if raw_len.isdigit():
                        expected_total = int(raw_len)
                size = offset
                last_log = time.monotonic()
                last_report = last_log
                with tmp.open("ab" if offset else "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 128):
                        self.cancel.check()
                        if not chunk:
                            continue
                        f.write(chunk)
                        size += len(chunk)
                        now = time.monotonic()
                        # Silent streaming is why an 85 MB file looked like a
                        # hang for 5-10 minutes in the GUI log view.
                        if now - last_log >= 5.0:
                            log.info(
                                "http progress %s | %.1fMB%s",
                                dest.name,
                                size / (1024 * 1024),
                                f" / {expected_total / (1024 * 1024):.1f}MB" if expected_total else "",
                            )
                            last_log = now
                        if expected_total and size >= expected_total:
                            break
                        if now - last_report >= 30.0:
                            self._emit_progress(
                                url=url,
                                bytes=size,
                                total=expected_total,
                                dest=str(dest),
                            )
                            last_report = now
                if size <= 0:
                    raise RuntimeError("empty body")
                # detect playlist saved as non-mp4
                if size < 20_000:
                    head = tmp.read_bytes()[:16] if tmp.exists() else b""
                    if head.startswith(b"#EXTM3U"):
                        tmp.unlink(missing_ok=True)
                        self._untrack_partial(tmp)
                        raise RuntimeError("got m3u8 playlist via http path; use ffmpeg")
                if expected_total and size != expected_total:
                    # A body that disagrees with its own advertised length is
                    # not trustworthy. Retry once from zero; if that also comes
                    # up short, fail loudly so download() records the reason.
                    log.warning(
                        "size mismatch for %s (got %s, expected %s)",
                        dest.name,
                        size,
                        expected_total,
                    )
                    tmp.unlink(missing_ok=True)
                    etag_file.unlink(missing_ok=True)
                    if restarted:
                        raise RuntimeError(f"truncated body ({size} of {expected_total} bytes)")
                    restarted = True
                    continue
                tmp.replace(dest)
                etag_file.unlink(missing_ok=True)
                self._untrack_partial(tmp)
                return dest

    def _download_hls(self, url: str, dest: Path) -> Path:
        if not self.ffmpeg:
            raise RuntimeError(
                "HLS 回放需要 ffmpeg。请在 config.yaml 设置 ffmpeg_path，"
                r"例如 C:\ffmpeg\bin\ffmpeg.exe"
            )
        dest = dest.with_suffix(".mp4")
        # ffmpeg 靠扩展名判断封装；不能用 .mp4.part
        tmp = dest.with_name(dest.stem + ".part.mp4")
        self._track_partial(tmp)

        proxy_cfg = self.cfg.get("proxy") or {}
        # 默认只直连（省梯子流量）。仅 for_live=true 时先代理，失败回退直连；
        # for_live=false 则先直连、失败再试代理——否则系统设了代理却「直连」
        # 反而回不去，而禁止系统代理时又完全没有退路。
        proxy_url = (proxy_cfg.get("url") or "").strip() if proxy_cfg.get("enabled") else ""
        prefer_proxy = bool(self.live_via_proxy and proxy_url)
        modes: list[bool] = [True, False] if prefer_proxy else ([False, True] if proxy_url else [False])

        copy_args = ["-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"]
        aac_args = ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"]
        last_err = ""

        def run_ffmpeg(extra_out_args: list[str], *, use_proxy: bool) -> tuple[int, str]:
            """Run ffmpeg with live progress logs (not silent capture)."""
            if tmp.exists():
                tmp.unlink()
            cmd = [
                self.ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-stats",
                "-reconnect",
                "1",
                "-reconnect_streamed",
                "1",
                "-reconnect_on_network_error",
                "1",
                "-reconnect_delay_max",
                "15",
                # Must be -rw_timeout (AVIO generic), not -timeout. `-timeout`
                # only resolves for the RTMP listener and for plain sockets;
                # as soon as -http_proxy is passed ffmpeg parses the option in
                # the HTTP protocol namespace and dies with
                # "Option timeout not found." -- which silently turned every
                # proxied HLS archive into a failure and fell back to the
                # rate-limited direct route. Verified 2026-11-22 against
                # ffmpeg N-123625: with -http_proxy, -rw_timeout returns rc=0
                # while -timeout exits before opening the input.
                "-rw_timeout",
                "30000000",
                "-protocol_whitelist",
                "file,http,https,tcp,tls,crypto",
            ]
            env = os.environ.copy()
            if use_proxy and proxy_url:
                cmd.extend(["-http_proxy", proxy_url])
                env["http_proxy"] = proxy_url
                env["https_proxy"] = proxy_url
                env["HTTP_PROXY"] = proxy_url
                env["HTTPS_PROXY"] = proxy_url
            else:
                for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
                    env.pop(k, None)
            cmd.extend(["-i", url, *extra_out_args, "-f", "mp4", str(tmp)])
            log.info(
                "ffmpeg HLS -> mp4 (%s) start: %s -> %s",
                "proxy" if use_proxy else "direct",
                redact_url(url),
                tmp.name,
            )
            # stderr=PIPE so we can parse -stats; hide console on Windows
            hide = _subprocess_hidden_kwargs()
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                bufsize=1,
                **hide,
            )
            self.cancel.register(proc)
            err_buf: list[str] = []
            last_log = 0.0
            last_time_pos = ""
            hls_max_sec = max(60, int((self.cfg.get("download") or {}).get("hls_timeout_sec") or 7200))
            timed_out = False

            def _on_hls_timeout() -> None:
                nonlocal timed_out
                timed_out = True
                log.warning("ffmpeg HLS wall-clock timeout after %ss: %s", hls_max_sec, redact_url(url))
                self.cancel.kill_child(proc)

            timer = threading.Timer(hls_max_sec, _on_hls_timeout)
            timer.daemon = True
            timer.start()
            try:
                assert proc.stderr is not None
                # ffmpeg stats use \r; read char-buffered chunks
                buf = ""
                while True:
                    if self.cancel.is_cancelled():
                        self.cancel.kill_child(proc)
                        raise InterruptedError("用户取消")
                    chunk = proc.stderr.read(256)
                    if not chunk:
                        break
                    buf += chunk
                    # split on CR/LF
                    while True:
                        m = re.search(r"[\r\n]", buf)
                        if not m:
                            break
                        line = buf[: m.start()].strip()
                        buf = buf[m.end() :]
                        if not line:
                            continue
                        err_buf.append(line)
                        if len(err_buf) > 40:
                            err_buf = err_buf[-40:]
                        # time=00:12:34.56 或 frame=
                        tm = re.search(r"time=(\d+:\d+:\d+\.\d+|\d+\.\d+)", line)
                        if tm:
                            last_time_pos = tm.group(1)
                        now = time.time()
                        if now - last_log >= 15.0:
                            sz = tmp.stat().st_size if tmp.exists() else 0
                            log.info(
                                "ffmpeg progress %s | out=%.1fMB | %s",
                                tmp.name,
                                sz / (1024 * 1024),
                                f"time={last_time_pos}" if last_time_pos else redact_text(line)[:120],
                            )
                            last_log = now
                rc = proc.wait()
            finally:
                timer.cancel()
                self.cancel.unregister(proc)
            if timed_out:
                return -1, f"ffmpeg HLS wall-clock timeout after {hls_max_sec}s"
            if self.cancel.is_cancelled():
                raise InterruptedError("用户取消")
            sz = tmp.stat().st_size if tmp.exists() else 0
            log.info(
                "ffmpeg finished %s rc=%s size=%.1fMB time=%s",
                tmp.name,
                rc,
                sz / (1024 * 1024),
                last_time_pos or "?",
            )
            return rc, "\n".join(err_buf[-15:])

        def ok_out(size: int) -> bool:
            """Accept a small-but-real file, not just >=50 KB.

            The old flat 50 KB cutoff deleted perfectly good captures of very
            short clips or a brief live snippet. A zero/tiny file is still
            rejected, and ffprobe remains the real arbiter downstream.
            """
            return size >= MIN_MP4_BYTES

        for use_proxy in modes:
            for args in (copy_args, aac_args):
                try:
                    rc, err_text = run_ffmpeg(args, use_proxy=use_proxy)
                    produced = tmp.stat().st_size if tmp.exists() else 0
                except InterruptedError:
                    try:
                        if tmp.exists():
                            tmp.unlink(missing_ok=True)
                    except Exception:
                        pass
                    self._untrack_partial(tmp)
                    raise
                except Exception as e:
                    last_err = redact_text(f"ffmpeg exec failed: {e}")
                    continue
                if rc == 0 and ok_out(produced):
                    good, why = self.decodes_cleanly(tmp)
                    if not good:
                        safe_why = redact_text(why)
                        last_err = f"ffprobe rejected product: {safe_why}"
                        log.warning("discarding corrupt capture %s: %s", tmp.name, safe_why)
                        try:
                            tmp.unlink(missing_ok=True)
                        except Exception:
                            pass
                        continue
                    tmp.replace(dest)
                    self._untrack_partial(tmp)
                    log.info("ffmpeg saved: %s (%.1fMB)", dest, dest.stat().st_size / (1024 * 1024))
                    return dest
                last_err = redact_text((err_text or "").strip())[-800:] or "unknown"
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
                    self._untrack_partial(tmp)
                low = last_err.lower()
                if use_proxy and any(
                    k in low
                    for k in (
                        "httpproxy",
                        "handshake",
                        "stream ends prematurely",
                        "i/o error",
                        "connection reset",
                        "timed out",
                        "proxy",
                    )
                ):
                    log.warning("ffmpeg proxy failed, will try direct if available: %s", last_err[:200])
                    break

        try:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        except Exception:
            pass
        self._untrack_partial(tmp)
        raise RuntimeError(
            f"ffmpeg failed (proxy/network?). "
            f"可把 live_workers 降到 1~2，或 proxy.for_live=false。详情: {redact_text(last_err) or 'unknown'}"
        )
