"""Serve a synthetic SLIDING-WINDOW live HLS playlist for offline tests.

Supports fault-injection knobs per server instance (via ``server.live_cfg``):
  - ``fail_after_segments`` / ``fail_status``: return HTTP error on playlist once N segments are published
  - ``corrupt_segment_idx``: serve malformed bytes for a specific segment index
  - ``segment_delay_sec``: artificial delay before serving ``.ts`` segments
  - ``initial_published``: number of segments immediately visible at start
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

FFMPEG = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg") or "ffmpeg"


def build_source(directory: pathlib.Path, seconds: int = 60, size: str = "640x480") -> list[pathlib.Path]:
    """Render ``seconds`` of test pattern into 2-second HLS segments."""
    directory.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-g", "50",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
            "-hls_segment_filename", str(directory / "s_%03d.ts"),
            str(directory / "all.m3u8"),
        ],
        check=True,
    )
    return sorted(directory.glob("s_*.ts"))


class LiveHandler(BaseHTTPRequestHandler):
    """Publishes segments gradually and keeps only a trailing window visible."""

    def log_message(self, *args) -> None:  # noqa: D102
        pass

    def _cfg(self) -> dict[str, Any]:
        return getattr(self.server, "live_cfg", {})

    def _published(self, cfg: dict[str, Any]) -> int:
        segs = cfg["segments"]
        elapsed = time.time() - cfg["started"]
        init_pub = int(cfg.get("initial_published", 1))
        seg_sec = int(cfg.get("segment_seconds", 2))
        return min(len(segs), int(elapsed / seg_sec) + init_pub)

    def do_GET(self) -> None:  # noqa: N802
        cfg = self._cfg()
        segs: list[pathlib.Path] = cfg["segments"]
        published = self._published(cfg)
        fail_after = cfg.get("fail_after_segments")

        if self.path.endswith(".m3u8"):
            if fail_after is not None and published > int(fail_after):
                self.send_error(int(cfg.get("fail_status", 403)))
                return
            window = int(cfg.get("window", 5))
            seg_sec = int(cfg.get("segment_seconds", 2))
            first = max(0, published - window)
            lines = [
                "#EXTM3U",
                "#EXT-X-VERSION:3",
                f"#EXT-X-TARGETDURATION:{seg_sec}",
                f"#EXT-X-MEDIA-SEQUENCE:{first}",
            ]
            for i in range(first, published):
                lines.append(f"#EXTINF:{seg_sec}.0,")
                lines.append(segs[i].name)
            if published >= len(segs):
                lines.append("#EXT-X-ENDLIST")
            self._send("\n".join(lines) + "\n", "application/vnd.apple.mpegurl")
        elif self.path.endswith(".ts"):
            delay = float(cfg.get("segment_delay_sec", 0.0))
            if delay > 0:
                time.sleep(delay)
            name = pathlib.Path(self.path).name
            corrupt_idx = cfg.get("corrupt_segment_idx")
            if corrupt_idx is not None and name == f"s_{int(corrupt_idx):03d}.ts":
                self._send(b"CORRUPT-TS-DATA" * 64, "video/mp2t")
                return
            path = cfg["base"] / name
            if not path.exists():
                self.send_error(404)
                return
            self._send(path.read_bytes(), "video/mp2t")
        else:
            self.send_error(404)

    def _send(self, body, ctype: str) -> None:
        payload = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start(
    base: pathlib.Path,
    port: int = 0,
    *,
    rebuild: bool = True,
    seconds: int = 60,
    window: int = 5,
    initial_published: int = 4,
    fail_after_segments: int | None = None,
    fail_status: int = 403,
    corrupt_segment_idx: int | None = None,
    segment_delay_sec: float = 0.0,
):
    """Serve a live-looking HLS stream from ``base``; returns (server, url)."""
    base = pathlib.Path(base)
    if rebuild:
        shutil.rmtree(base, ignore_errors=True)
    segs = build_source(base, seconds=seconds)
    server = ThreadingHTTPServer(("127.0.0.1", port), LiveHandler)
    server.live_cfg = {  # type: ignore[attr-defined]
        "segments": segs,
        "base": base,
        "started": time.time(),
        "window": window,
        "segment_seconds": 2,
        "initial_published": initial_published,
        "fail_after_segments": fail_after_segments,
        "fail_status": fail_status,
        "corrupt_segment_idx": corrupt_segment_idx,
        "segment_delay_sec": segment_delay_sec,
    }
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/all.m3u8"
