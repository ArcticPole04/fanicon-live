"""Crash-resilience test: kill ffmpeg mid-recording, verify data survives.

This is the whole reason for the segment muxer instead of writing one mp4
directly — a hard kill must not lose everything recorded so far.

Note on timing: when ffmpeg dies, the recorder thread notices within ~1s,
finalises and merges the surviving parts. So the assertion is on the END state
(bytes recovered > 0, merged mp4 valid), not on parts still sitting on disk.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.live import LiveRecorder, _dir_size  # noqa: E402

LIVE_URL = "https://demo.unified-streaming.com/k8s/live/stable/scte35.isml/.m3u8"
WORK = Path(__file__).resolve().parent.parent / ".testout" / "crash2"


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    db = Database(WORK / "crash.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = {
        "_root": str(Path(__file__).resolve().parent.parent),
        "media_dir": str(WORK / "media"),
        "live": {"segment_seconds": 4},
        "notify": {"toast": False},
        "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_live": True},
    }
    rec = LiveRecorder(
        cfg, db, fanclub_id=1, card_id="crash-1", title="crash test", url=LIVE_URL
    )
    rec.start()
    deadline = time.time() + 60
    while time.time() < deadline:
        if len(list(rec.parts_dir.glob("part_*.ts"))) >= 3:
            break
        time.sleep(0.5)
    before = len(list(rec.parts_dir.glob("part_*.ts")))
    before_bytes = _dir_size(rec.parts_dir)
    print(f"parts before kill: {before}  bytes={before_bytes}")
    if before < 3:
        print("FAIL: never got 3 parts")
        return 1

    # hard kill: no graceful terminate, no chance to flush
    proc = rec.rec.proc
    print(f"killing ffmpeg pid={proc.pid} with taskkill /F")
    subprocess.run(
        ["taskkill", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20
    )

    # wait for the recorder thread to notice the death and finalise
    waited = 0.0
    while rec.is_alive() and waited < 90:
        time.sleep(1)
        waited += 1
    print(f"recorder finished {waited:.0f}s after the kill")

    row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
    print(f"status={row['status']} bytes={row['bytes']} path={row['local_path']}")
    print(f"error={row['error']!r}")

    if int(row["bytes"]) <= 0:
        print("FAIL: lost everything on crash")
        return 1
    if row["status"] not in {"completed", "partial"}:
        print(f"FAIL: unexpected status {row['status']}")
        return 1

    recovered = int(row["bytes"])
    if recovered < before_bytes * 0.5:
        pct = recovered / before_bytes if before_bytes else 0
        print(f"WARN: recovered only {pct:.0%} of pre-kill bytes")

    out = Path(cfg["_root"]) / row["local_path"]
    if row["status"] == "completed":
        if not out.exists() or out.stat().st_size < 200 * 1024:
            print(f"FAIL: merged mp4 missing/too small: {out}")
            return 1
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1", str(out)],
            capture_output=True, text=True, timeout=60,
        )
        print(f"merged: {out.name} ({out.stat().st_size/1048576:.2f} MB)")
        print(f"ffprobe: {probe.stdout.strip().replace(chr(10), ' ')}")
        if "duration" not in probe.stdout:
            print("FAIL: merged file is not readable video")
            return 1
    else:
        parts = sorted(rec.parts_dir.glob("part_*.ts"))
        print(f"parts kept for manual recovery: {len(parts)}")
        if not parts:
            print("FAIL: partial but no parts kept")
            return 1

    print(f"\nPASS: recovered {recovered} bytes ({recovered/1048576:.2f} MB) after hard kill")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
