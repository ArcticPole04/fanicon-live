"""Crash-resilience test: kill ffmpeg mid-recording against a local HLS stream.

Verifies without any internet access or external proxy that a hard kill
preserves recorded segments and merges/recovers usable video.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for p in (ROOT, TESTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import live_srv_helper  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.live import LiveRecorder, _dir_size  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_crash_"))
    srv = None
    db = None
    try:
        srv, live_url = live_srv_helper.start(tmp / "hls_src", seconds=60, initial_published=8)
        db = Database(tmp / "crash.db", tool_root=tmp)
        cfg = {
            "_root": str(tmp),
            "media_dir": str(tmp / "media"),
            "live": {"segment_seconds": 2},
            "notify": {"toast": False},
            "proxy": {"enabled": False, "url": "", "for_live": False},
        }
        rec = LiveRecorder(
            cfg, db, fanclub_id=1, card_id="crash-1", title="crash test", url=live_url
        )
        rec.start()
        deadline = time.time() + 45
        while time.time() < deadline:
            if len(list(rec.parts_dir.glob("part_*.ts"))) >= 3 and _dir_size(rec.parts_dir) >= 220 * 1024:
                break
            time.sleep(0.5)
        before = len(list(rec.parts_dir.glob("part_*.ts")))
        before_bytes = _dir_size(rec.parts_dir)
        print(f"parts before kill: {before}  bytes={before_bytes}")
        if before < 3 or before_bytes < 220 * 1024:
            print("FAIL: never got enough parts/bytes before kill")
            return 1

        proc = rec.rec.proc
        if proc is None:
            print("FAIL: no ffmpeg process")
            return 1
        print(f"killing ffmpeg pid={proc.pid}")
        if sys.platform.startswith("win"):
            subprocess.run(
                ["taskkill", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20
            )
        else:
            proc.kill()

        waited = 0.0
        while rec.is_alive() and waited < 60:
            time.sleep(0.5)
            waited += 0.5
        print(f"recorder finished {waited:.1f}s after the kill")

        row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
        print(f"status={row['status']} bytes={row['bytes']} path={row['local_path']}")

        if int(row["bytes"]) <= 0:
            print("FAIL: lost everything on crash")
            return 1
        if row["status"] not in {"completed", "partial"}:
            print(f"FAIL: unexpected status {row['status']}")
            return 1

        recovered = int(row["bytes"])
        out = tmp / row["local_path"]
        if str(row["local_path"] or "").endswith(".mp4"):
            if not out.exists() or out.stat().st_size <= 0:
                print(f"FAIL: merged mp4 missing/empty: {out}")
                return 1
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1", str(out)],
                capture_output=True, text=True, timeout=60,
            )
            print(f"merged: {out.name} ({out.stat().st_size / 1024:.1f} KB)")
            if "duration" not in probe.stdout:
                print("FAIL: merged file is not readable video")
                return 1
        else:
            parts = sorted(rec.parts_dir.glob("part_*.ts"))
            print(f"parts kept for manual recovery: {len(parts)}")
            if not parts:
                print("FAIL: partial but no parts kept")
                return 1

        print(f"\nPASS: recovered {recovered} bytes after hard kill")
        return 0
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if db is not None:
            db.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
