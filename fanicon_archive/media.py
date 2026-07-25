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
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import requests

from .cancel import CancelToken
from .db import Database
from .util import (
    ensure_dir,
    ext_from_url,
    filename_from_url,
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
        candidates.append(Path(raw))
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(Path(which))
    candidates.extend(
        [
            Path(r"C:\驱动\ffmpeg-master-latest-win64-gpl-shared\bin\ffmpeg.exe"),
            Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
            Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        ]
    )
    for p in candidates:
        try:
            if p and p.exists():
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
        self.http_workers = max(1, int(dl.get("workers") or 8))
        self.live_workers = max(1, int(dl.get("live_workers") or 3))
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

    def _http(self) -> requests.Session:
        """Per-thread session (requests.Session is not fully thread-safe)."""
        s = getattr(self._local, "session", None)
        if s is not None:
            return s
        s = requests.Session()
        s.headers.update(dict(self.session.headers))
        try:
            s.cookies.update(self.session.cookies)
        except Exception:
            pass
        if self.media_via_proxy:
            p = (self.cfg.get("proxy") or {}).get("url") or ""
            if p:
                s.proxies.update({"http": p, "https": p})
        else:
            # 明确直连，避免继承环境变量里的代理
            s.trust_env = False
            s.proxies.clear()
        self._local.session = s
        return s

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
        parts = [safe_name(str(ref_id), 40), stem[:40]]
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
        if path.suffix.lower() == ".mp4" and path.stat().st_size < 50_000:
            return False
        return True

    def _emit_progress(self, **payload: Any) -> None:
        if not self.on_progress:
            return
        try:
            self.on_progress(payload)
        except Exception:
            pass

    def _track_partial(self, path: Path) -> None:
        with self._partials_lock:
            self._partials.add(Path(path))

    def _untrack_partial(self, path: Path) -> None:
        with self._partials_lock:
            self._partials.discard(Path(path))

    def cleanup_incomplete(self) -> int:
        """Delete in-progress .part / .part.mp4 files (cancel or crash mid-download)."""
        removed = 0
        with self._partials_lock:
            tracked = list(self._partials)
            self._partials.clear()
        candidates = set(tracked)
        try:
            if self.root.exists():
                for pat in ("**/*.part", "**/*.part.mp4", "**/*.part.tmp"):
                    for p in self.root.glob(pat):
                        candidates.add(p)
        except Exception:
            pass
        for p in candidates:
            try:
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
    ) -> Path | None:
        self.cancel.check()
        if not url or not str(url).startswith("http"):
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
            log.info("skip expired live playbackUrl: %s", url[:120])
            return None

        fp = url_fingerprint(url)
        hls = is_hls_url(url)

        if not force and self.skip_existing and self.db.media_done(fp, source, str(ref_id)):
            # double-check local completeness for HLS-as-mp4
            row_ok = True
            # if previously marked ok but only m3u8, redo
            # media_done already checks path; still
            log.info("skip existing media: %s", url)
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
        for attempt in range(1, self.retries + 1):
            try:
                self.cancel.check()
                if hls:
                    out = self._download_hls(url, dest)
                else:
                    out = self._download_http(url, dest)
                self.db.mark_media(fp, source, str(ref_id), status="ok", local_path=self._store_path(out))
                log.info("download media: %s -> %s (%s bytes)", url, out, out.stat().st_size)
                return out
            except InterruptedError:
                self.db.mark_media(fp, source, str(ref_id), status="skip", error="用户取消")
                raise
            except Exception as e:
                last_err = str(e)
                log.warning("download fail attempt=%s %s: %s", attempt, url, e)
        self.db.mark_media(fp, source, str(ref_id), status="fail", error=last_err[:500])
        log.error("download give up: %s (%s)", url, last_err)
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
            ex = ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix=tag)
            try:
                futs = []
                for job in batch:
                    if self.cancel.is_cancelled():
                        break
                    futs.append(ex.submit(self.download, **job))
                for fut in as_completed(futs):
                    if self.cancel.is_cancelled():
                        # drop remaining quickly
                        break
                    try:
                        path = fut.result()
                        if path is None:
                            _bump("skip")
                        else:
                            _bump("ok")
                    except InterruptedError:
                        _bump("cancel")
                    except Exception as e:
                        _bump("fail")
                        log.warning("%s worker error: %s", tag, e)
            finally:
                try:
                    ex.shutdown(wait=False, cancel_futures=True)
                except TypeError:
                    ex.shutdown(wait=False)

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

    def _download_http(self, url: str, dest: Path) -> Path:
        with self._http().get(url, stream=True, timeout=self.timeout) as r:
            r.raise_for_status()
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if dest.suffix in {"", ".bin"} and ctype:
                guess = mimetypes.guess_extension(ctype) or ""
                if guess == ".jpe":
                    guess = ".jpg"
                if guess:
                    dest = dest.with_suffix(guess)
            # if server returned m3u8 body unexpectedly
            if "mpegurl" in ctype or url.lower().endswith(".m3u8"):
                # fall through to save then maybe user runs fix-live
                pass
            tmp = dest.with_suffix(dest.suffix + ".part")
            self._track_partial(tmp)
            size = 0
            try:
                with tmp.open("wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 128):
                        self.cancel.check()
                        if not chunk:
                            continue
                        f.write(chunk)
                        size += len(chunk)
                if size <= 0:
                    raise RuntimeError("empty body")
                # detect playlist saved as non-mp4
                if size < 20_000:
                    head = tmp.read_bytes()[:16]
                    if head.startswith(b"#EXTM3U"):
                        tmp.unlink(missing_ok=True)
                        raise RuntimeError("got m3u8 playlist via http path; use ffmpeg")
                tmp.replace(dest)
                self._untrack_partial(tmp)
            except InterruptedError:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                self._untrack_partial(tmp)
                raise
            except Exception:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                self._untrack_partial(tmp)
                raise
        return dest

    def _download_hls(self, url: str, dest: Path) -> Path:
        if not self.ffmpeg:
            raise RuntimeError(
                "HLS 回放需要 ffmpeg。请在 config.yaml 设置 ffmpeg_path，"
                r"例如 C:\驱动\ffmpeg-master-latest-win64-gpl-shared\bin\ffmpeg.exe"
            )
        dest = dest.with_suffix(".mp4")
        # ffmpeg 靠扩展名判断封装；不能用 .mp4.part
        tmp = dest.with_name(dest.stem + ".part.mp4")
        self._track_partial(tmp)

        proxy_cfg = self.cfg.get("proxy") or {}
        proxy_url = (proxy_cfg.get("url") or "").strip() if proxy_cfg.get("enabled") else ""

        # 默认只直连（省梯子流量）。仅 for_live=true 时走代理，失败可再试直连
        modes: list[bool] = []
        if self.live_via_proxy and proxy_url:
            modes = [True, False]
        else:
            modes = [False]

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
                "-timeout",
                "30000000",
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
                url,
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
            try:
                assert proc.stderr is not None
                # ffmpeg stats use \r; read char-buffered chunks
                buf = ""
                while True:
                    if self.cancel.is_cancelled():
                        self.cancel._kill_proc(proc)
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
                                f"time={last_time_pos}" if last_time_pos else line[:120],
                            )
                            last_log = now
                rc = proc.wait()
            finally:
                self.cancel.unregister(proc)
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

        def ok_out() -> bool:
            return tmp.exists() and tmp.stat().st_size >= 50_000

        for use_proxy in modes:
            for args in (copy_args, aac_args):
                try:
                    rc, err_text = run_ffmpeg(args, use_proxy=use_proxy)
                except InterruptedError:
                    try:
                        if tmp.exists():
                            tmp.unlink(missing_ok=True)
                    except Exception:
                        pass
                    self._untrack_partial(tmp)
                    raise
                except Exception as e:
                    last_err = f"ffmpeg exec failed: {e}"
                    continue
                if rc == 0 and ok_out():
                    tmp.replace(dest)
                    self._untrack_partial(tmp)
                    log.info("ffmpeg saved: %s (%.1fMB)", dest, dest.stat().st_size / (1024 * 1024))
                    return dest
                last_err = (err_text or "").strip()[-800:] or "unknown"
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
            f"可把 live_workers 降到 1~2，或 proxy.for_live=false。详情: {last_err or 'unknown'}"
        )
