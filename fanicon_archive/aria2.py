"""Optional aria2c accelerator backend for non-live HTTP media downloads.

Security & reliability invariants:
  - URLs, headers, cookies, and proxy URLs are passed exclusively via
    ``--input-file=-`` on ``stdin`` (never on the OS command line).
  - Session cookies are strictly domain-matched against the target host so
    ``fanicon.net`` auth cookies are never leaked to third-party CDNs.
  - Non-HTTP protocols (BitTorrent / Metalink / DHT / LPD / PEX) and global
    user ``aria2.conf`` / ``.netrc`` files are explicitly disabled.
  - Direct mode clears inherited proxy environment variables.
  - Proxy mode clamps per-file split/connection counts to avoid saturating
    local proxies.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from .cancel import CancelToken
from .util import redact_url

log = logging.getLogger("fanicon.aria2")

ProgressCb = Callable[[dict[str, Any]], None]

_SIZE_RE = re.compile(r"^(\d+)([KMGkmg])?$")
_URL_IN_TEXT_RE = re.compile(r"[a-z][a-z0-9+.-]*://[^\s'\"<>|]+", re.IGNORECASE)
# Match only 4xx/5xx error status codes so normal HTTP 200/206 lines never mask failures.
_STATUS_RE = re.compile(r"status=([45]\d{2})\b|HTTP(?:/\d(?:\.\d)?)?\s+([45]\d{2})\b", re.IGNORECASE)
_PROGRESS_RE = re.compile(
    r"\[#[^\s]+\s+([\d.]+(?:B|KiB|MiB|GiB))/([\d.]+(?:B|KiB|MiB|GiB))\((\d+)%\).*?DL:([\d.]+(?:B|KiB|MiB|GiB))",
    re.IGNORECASE,
)

_MIN_SPLIT_BYTES = 1024 * 1024          # aria2c hard lower bound: 1M
_MAX_SPLIT_BYTES = 1024 * 1024 * 1024   # aria2c hard upper bound: 1G

# File extensions that benefit most from multi-connection split downloads.
LARGE_MEDIA_EXTS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".zip", ".rar", ".7z"})


class Aria2Error(RuntimeError):
    """Structured error from an aria2c download attempt."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int = -1,
        http_status: int | None = None,
        permanent: bool = False,
    ) -> None:
        super().__init__(message)
        self.exit_code = int(exit_code)
        self.http_status = http_status
        self.permanent = bool(permanent)


def _hidden_kwargs() -> dict[str, Any]:
    """Hide console window for aria2c on Windows."""
    kw: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kw["startupinfo"] = si
        except Exception:
            pass
    return kw


def _clean_single_line(val: str) -> str:
    """Strip CR/LF to prevent --input-file directive injection."""
    return str(val or "").replace("\r", "").replace("\n", "").strip()


def _parse_size_bytes(val: Any) -> int | None:
    s = _clean_single_line(str(val or ""))
    m = _SIZE_RE.match(s)
    if not m:
        return None
    n = int(m.group(1))
    unit = (m.group(2) or "").upper()
    mult = {"": 1, "K": 1024, "M": 1024 * 1024, "G": 1024 * 1024 * 1024}[unit]
    return n * mult


def normalize_min_split_size(val: Any) -> str:
    """Normalize --min-split-size into aria2c's accepted [1M, 1G] range (avoids rc=28)."""
    raw_bytes = _parse_size_bytes(val)
    if raw_bytes is None:
        return "1M"
    clamped = max(_MIN_SPLIT_BYTES, min(_MAX_SPLIT_BYTES, raw_bytes))
    if clamped % (1024 * 1024) == 0:
        return f"{clamped // (1024 * 1024)}M"
    return str(clamped)


def normalize_speed_limit(val: Any) -> str:
    """Normalize --max-overall-download-limit into aria2c's accepted units (0 / K / M / bytes).

    aria2c rejects 'G' suffix on --max-overall-download-limit with rc=28, so values
    like '1G' are converted to '1024M'.
    """
    raw_bytes = _parse_size_bytes(val)
    if raw_bytes is None or raw_bytes <= 0:
        return "0"
    if raw_bytes % (1024 * 1024) == 0:
        return f"{raw_bytes // (1024 * 1024)}M"
    if raw_bytes % 1024 == 0:
        return f"{raw_bytes // 1024}K"
    return str(raw_bytes)


def _redact_text(text: str) -> str:
    """Redact any HTTP(S) URLs (credentials/query tokens) embedded in aria2 output."""
    return _URL_IN_TEXT_RE.sub(lambda m: redact_url(m.group(0)), text)


def find_aria2(cfg: dict[str, Any] | None = None) -> str | None:
    """Locate aria2c binary (config -> bundled bin/ -> PATH -> common Windows paths)."""
    cfg = cfg or {}
    dl = cfg.get("download") or {}
    a2 = dl.get("aria2") if isinstance(dl, dict) else {}
    raw = str((a2 or {}).get("path") or "").strip() if isinstance(a2, dict) else ""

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

    exe_names = ("aria2c.exe", "aria2c") if sys.platform.startswith("win") else ("aria2c",)
    seen_bases: set[Path] = set()
    for base in base_dirs:
        if base in seen_bases:
            continue
        seen_bases.add(base)
        for name in exe_names:
            candidates.append(base / name)
            candidates.append(base / "bin" / name)

    which = shutil.which("aria2c")
    if which:
        candidates.append(Path(which))

    if sys.platform.startswith("win"):
        candidates.extend(
            [
                Path(r"C:\Program Files\aria2\aria2c.exe"),
                Path(r"C:\aria2\aria2c.exe"),
            ]
        )

    for p in candidates:
        try:
            if p and p.is_file():
                return str(p)
        except OSError:
            continue
    return None


def cookies_for_url(session: requests.Session | None, url: str) -> str:
    """Return a Cookie header strictly domain/scheme/path-matched for ``url``."""
    if session is None:
        return ""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    scheme = (parsed.scheme or "").lower()
    req_path = parsed.path or "/"

    pairs: list[str] = []
    try:
        jar = session.cookies
        for c in jar:
            dom = (getattr(c, "domain", "") or "").lower().lstrip(".")
            if not dom:
                continue
            if host != dom and not host.endswith("." + dom):
                continue
            if getattr(c, "secure", False) and scheme != "https":
                continue
            is_exp = getattr(c, "is_expired", None)
            if callable(is_exp) and is_exp():
                continue
            cpath = getattr(c, "path", "/") or "/"
            cpath_norm = cpath.rstrip("/")
            if cpath != "/" and req_path != cpath_norm and not req_path.startswith(cpath_norm + "/"):
                continue
            name = _clean_single_line(getattr(c, "name", "") or "")
            val = _clean_single_line(getattr(c, "value", "") or "")
            if name:
                pairs.append(f"{name}={val}")
    except Exception:  # noqa: BLE001
        return ""
    return "; ".join(pairs)


def build_input_manifest(
    *,
    url: str,
    dest_dir: Path,
    out_name: str,
    split: int,
    max_conn: int,
    min_split_size: str,
    headers: dict[str, str] | None = None,
    proxy_url: str = "",
) -> str:
    """Build an aria2 ``--input-file=-`` manifest with newline-injection protection."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise Aria2Error(f"unsupported URL scheme for aria2: {parsed.scheme!r}", permanent=True)
    if "\r" in url or "\n" in url or "\t" in url or url != url.strip():
        raise Aria2Error("invalid control or whitespace character in URL", permanent=True)

    safe_dir = _clean_single_line(str(dest_dir))
    safe_out = _clean_single_line(out_name)
    if not safe_dir or not safe_out:
        raise Aria2Error("empty output path for aria2", permanent=True)
    if "/" in safe_out or "\\" in safe_out or safe_out in {".", ".."} or Path(safe_out).name != safe_out:
        raise Aria2Error(f"unsafe output filename for aria2: {safe_out!r}", permanent=True)

    eff_split = max(1, min(16, int(split)))
    eff_conn = max(1, min(16, int(max_conn)))
    eff_min_split = normalize_min_split_size(min_split_size)

    lines = [
        url,
        f"  dir={safe_dir}",
        f"  out={safe_out}",
        f"  split={eff_split}",
        f"  max-connection-per-server={eff_conn}",
        f"  min-split-size={eff_min_split}",
    ]
    for k, v in (headers or {}).items():
        ck = _clean_single_line(k)
        cv = _clean_single_line(v)
        if ck and cv:
            lines.append(f"  header={ck}: {cv}")
    safe_proxy = _clean_single_line(proxy_url)
    if safe_proxy:
        lines.append(f"  all-proxy={safe_proxy}")
    return "\n".join(lines) + "\n"


def aria2_control_path(part_path: Path) -> Path:
    """Return the sidecar ``.aria2`` control file path for a ``.part`` target."""
    return part_path.with_name(part_path.name + ".aria2")


class Aria2Downloader:
    """Single-file aria2c CLI runner using stdin manifest + CancelToken."""

    def __init__(
        self,
        binary: str,
        *,
        split: int = 4,
        max_connection_per_server: int = 4,
        min_split_size: str = "1M",
        max_overall_download_limit: str = "0",
        timeout_sec: int = 60,
    ) -> None:
        self.binary = str(binary)
        try:
            self.split = max(1, min(16, int(split or 4)))
        except (TypeError, ValueError):
            self.split = 4
        try:
            self.max_connection_per_server = max(1, min(16, int(max_connection_per_server or 4)))
        except (TypeError, ValueError):
            self.max_connection_per_server = 4
        self.min_split_size = normalize_min_split_size(min_split_size)
        self.max_overall_download_limit = normalize_speed_limit(max_overall_download_limit)
        try:
            self.timeout_sec = max(10, min(600, int(timeout_sec or 60)))
        except (TypeError, ValueError):
            self.timeout_sec = 60

    def download_to_part(
        self,
        url: str,
        part_path: Path,
        *,
        session: requests.Session | None = None,
        use_proxy: bool = False,
        proxy_url: str = "",
        cancel: CancelToken | None = None,
        on_progress: ProgressCb | None = None,
        display_name: str = "",
    ) -> Path:
        """Download ``url`` into ``part_path`` using aria2c via stdin manifest."""
        if cancel is not None:
            cancel.check()

        eff_proxy = _clean_single_line(proxy_url) if use_proxy else ""
        # Clamp per-file connections when traversing a local proxy to avoid TLS resets.
        eff_split = min(self.split, 2) if eff_proxy else self.split
        eff_conn = min(self.max_connection_per_server, 2) if eff_proxy else self.max_connection_per_server

        headers: dict[str, str] = {}
        if session is not None:
            for hkey in ("User-Agent", "Referer", "Origin", "Accept", "Accept-Language"):
                hv = session.headers.get(hkey)
                if hv:
                    headers[hkey] = str(hv)
            cookie_hdr = cookies_for_url(session, url)
            if cookie_hdr:
                headers["Cookie"] = cookie_hdr

        manifest = build_input_manifest(
            url=url,
            dest_dir=part_path.parent,
            out_name=part_path.name,
            split=eff_split,
            max_conn=eff_conn,
            min_split_size=self.min_split_size,
            headers=headers,
            proxy_url=eff_proxy,
        )

        connect_to = max(5, min(15, self.timeout_sec))
        cmd = [
            self.binary,
            "--no-conf=true",
            "--no-netrc=true",
            "--input-file=-",
            "--continue=true",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--file-allocation=none",
            "--follow-metalink=false",
            "--follow-torrent=false",
            "--enable-dht=false",
            "--enable-dht6=false",
            "--bt-enable-lpd=false",
            "--enable-peer-exchange=false",
            "--summary-interval=2",
            "--console-log-level=notice",
            f"--timeout={self.timeout_sec}",
            f"--connect-timeout={connect_to}",
            "--max-tries=2",
            "--retry-wait=1",
        ]
        if self.max_overall_download_limit not in ("", "0"):
            cmd.append(f"--max-overall-download-limit={self.max_overall_download_limit}")

        env = os.environ.copy()
        # Never inherit ambient proxy env vars; routing is controlled solely by manifest.
        for k in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env.pop(k, None)

        label = display_name or part_path.name
        log.info(
            "aria2 start (%s, x%s) %s -> %s",
            "proxy" if eff_proxy else "direct",
            eff_split,
            redact_url(url),
            label,
        )

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            bufsize=1,
            **_hidden_kwargs(),
        )
        registered = False
        output_tail: list[str] = []
        http_status_holder: list[int | None] = [None]
        last_log = time.monotonic()

        def _read_output() -> None:
            nonlocal last_log
            if proc.stdout is None:
                return
            try:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    output_tail.append(line)
                    if len(output_tail) > 40:
                        del output_tail[:-40]
                    sm = _STATUS_RE.search(line)
                    if sm:
                        code_s = sm.group(1) or sm.group(2)
                        if code_s and code_s.isdigit():
                            http_status_holder[0] = int(code_s)
                    pm = _PROGRESS_RE.search(line)
                    if pm:
                        now = time.monotonic()
                        if now - last_log >= 5.0:
                            log.info(
                                "aria2 progress %s | %s/%s (%s%%) DL:%s",
                                label,
                                pm.group(1),
                                pm.group(2),
                                pm.group(3),
                                pm.group(4),
                            )
                            last_log = now
                            if on_progress is not None:
                                try:
                                    on_progress(
                                        {
                                            "url": url,
                                            "dest": str(part_path),
                                            "percent_item": int(pm.group(3)),
                                            "speed": pm.group(4),
                                        }
                                    )
                                except Exception:
                                    pass
            except (OSError, ValueError):
                pass

        t_out = threading.Thread(target=_read_output, daemon=True)
        t_out_started = False
        try:
            if cancel is not None:
                cancel.register(proc)
                registered = True
            t_out.start()
            t_out_started = True
            if proc.stdin is not None:
                try:
                    proc.stdin.write(manifest)
                    proc.stdin.flush()
                except OSError:
                    # aria2c may have exited immediately or been killed on cancel;
                    # let the post-exit check report InterruptedError or Aria2Error.
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

            while proc.poll() is None:
                if cancel is not None:
                    if cancel.wait(0.15):
                        cancel.kill_child(proc)
                        raise InterruptedError("用户取消")
                else:
                    time.sleep(0.15)
            rc = proc.returncode
        finally:
            if registered and cancel is not None:
                cancel.unregister(proc)
            if proc.poll() is None:
                if cancel is not None:
                    cancel.kill_child(proc)
                else:
                    try:
                        proc.terminate()
                        proc.wait(timeout=3)
                    except Exception:
                        try:
                            proc.kill()
                            proc.wait(timeout=1.0)
                        except Exception:
                            pass
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass
            # Drain reader thread BEFORE closing stdout so buffered error/status lines
            # printed right before fast exit are never truncated by ValueError.
            if t_out_started:
                t_out.join(timeout=2.0)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except (OSError, ValueError):
                    pass

        if cancel is not None and cancel.is_cancelled():
            raise InterruptedError("用户取消")

        ctrl = aria2_control_path(part_path)
        if rc == 0 and part_path.exists() and part_path.stat().st_size > 0 and not ctrl.exists():
            return part_path

        http_status = http_status_holder[0]
        if http_status is None and rc == 3:
            http_status = 404
        permanent = http_status in {403, 404, 410}
        tail_msg = _redact_text(" | ".join(output_tail[-4:]))[:400]
        raise Aria2Error(
            f"aria2c failed rc={rc}"
            + (f" http={http_status}" if http_status else "")
            + (f": {tail_msg}" if tail_msg else ""),
            exit_code=rc if rc is not None else -1,
            http_status=http_status,
            permanent=permanent,
        )
