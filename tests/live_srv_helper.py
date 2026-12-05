"""Serve a synthetic SLIDING-WINDOW live HLS playlist that never ends.

The public demo streams used by the other suites are flaky (the same command
sometimes yields 40 s and sometimes 2.5 s), so GUI-level tests that need a
predictable "still live" source use this instead. Segments are rendered once
with lavfi, then published to clients one by one in real time, mimicking a
live manifest whose window keeps advancing.

Usage:
    import live_srv_helper
    srv, url = live_srv_helper.start(Path(".live_src"))
    ...
    srv.shutdown()
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FFMPEG = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg") or "ffmpeg"


def build_source(directory: pathlib.Path, seconds: int = 60) -> list[pathlib.Path]:
    """Render `seconds` of test pattern into 2-second HLS segments."""
    directory.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=25:duration={seconds}",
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

    segments: list[pathlib.Path] = []
    base: pathlib.Path = pathlib.Path(".")
    started: float = 0.0
    window: int = 3
    segment_seconds: int = 2

    def log_message(self, *args) -> None:  # noqa: D102
        pass

    def _published(self) -> int:
        elapsed = time.time() - type(self).started
        return min(len(type(self).segments), int(elapsed / self.segment_seconds) + 1)

    def do_GET(self) -> None:  # noqa: N802
        published = self._published()
        if self.path.endswith(".m3u8"):
            first = max(0, published - self.window)
            lines = [
                "#EXTM3U",
                "#EXT-X-VERSION:3",
                f"#EXT-X-TARGETDURATION:{self.segment_seconds}",
                f"#EXT-X-MEDIA-SEQUENCE:{first}",
            ]
            for i in range(first, published):
                lines.append(f"#EXTINF:{self.segment_seconds}.0,")
                lines.append(self.segments[i].name)
            if published >= len(self.segments):
                lines.append("#EXT-X-PLAYLIST-TYPE:EVENT")
            self._send("\n".join(lines) + "\n", "application/vnd.apple.mpegurl")
        elif self.path.endswith(".ts"):
            path = self.base / pathlib.Path(self.path).name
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


def start(base: pathlib.Path, port: int = 0, *, rebuild: bool = True):
    """Serve a live-looking HLS stream from `base`; returns (server, url)."""
    base = pathlib.Path(base)
    if rebuild:
        shutil.rmtree(base, ignore_errors=True)
    LiveHandler.segments = build_source(base)
    LiveHandler.base = base
    LiveHandler.started = time.time()
    server = ThreadingHTTPServer(("127.0.0.1", port), LiveHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/all.m3u8"
