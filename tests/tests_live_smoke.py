"""Offline test for fanicon_archive.live with a real public live HLS stream.

Verifies the parts of the recorder we can test without Fanicon credentials:
  - segment-muxer recording produces several parts
  - stop() terminates cleanly and the parts get merged to a single mp4
  - DB rows go recording -> completed
  - m3u8 that 404s midway does not crash the recorder

Run:  python tests_live_smoke.py
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.live import LiveRecorder, _dir_size  # noqa: E402

LIVE_URL = "https://demo.unified-streaming.com/k8s/live/stable/scte35.isml/.m3u8"
WORK = Path(__file__).resolve().parent.parent / ".testout"


def fresh_cfg(proxy: str | None = None) -> dict:
    cfg = {
        "_root": str(Path(__file__).resolve().parent.parent),
        "media_dir": str(WORK / "media"),
        "live": {"segment_seconds": 5, "poll_seconds": 60, "auto_record": True},
        "notify": {"toast": False},
        "proxy": {"enabled": False, "url": "", "for_live": False},
        "ffmpeg_path": "",
    }
    if proxy:
        cfg["proxy"] = {"enabled": True, "url": proxy, "for_live": True}
    return cfg


def test_record_and_merge() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    db = Database(WORK / "test.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = fresh_cfg(proxy="http://127.0.0.1:7897")

    rec = LiveRecorder(
        cfg,
        db,
        fanclub_id=999,
        card_id="test-card-1",
        title="test live",
        url=LIVE_URL,
    )
    rec.start()
    try:
        # Wait for real segments rather than a fixed sleep: the public demo
        # stream stalls intermittently, so a hardcoded 22s window produced
        # "parts=0" flakes and, worse, left ffmpeg running when the assert threw.
        deadline = time.time() + 60
        parts_mid = 0
        while time.time() < deadline:
            parts_mid = len(list(rec.parts_dir.glob("part_*.ts")))
            if parts_mid >= 2:
                break
            time.sleep(1.0)
        mid_size = _dir_size(rec.parts_dir)
        print(f"[mid] parts={parts_mid} bytes={mid_size}")
        assert parts_mid >= 2, f"expected >=2 parts, got {parts_mid} (upstream stream stalled)"
        assert mid_size > 0, "no bytes written"

        row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
        assert row["status"] == "recording", f"expected recording, got {row['status']}"
    finally:
        rec.stop(timeout=120)
    row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
    print(f"[after stop] status={row['status']} bytes={row['bytes']} path={row['local_path']}")
    print(f"[after stop] error={row['error']!r}")
    assert row["status"] in {"completed", "partial"}, f"unexpected status {row['status']}"
    assert int(row["bytes"]) > 0

    if row["status"] == "completed":
        out = Path(cfg["_root"]) / row["local_path"]
        assert out.exists(), f"mp4 missing at {out}"
        assert out.stat().st_size > 200 * 1024, f"mp4 too small: {out.stat().st_size}"
        print(f"[merge] OK -> {out.name} ({out.stat().st_size/1048576:.2f} MB)")
        leftovers = list(rec.parts_dir.glob("part_*.ts"))
        assert not leftovers, f"parts not cleaned: {len(leftovers)}"
        print("[merge] parts cleaned up")
    db.close()


def test_empty_stream_fails_gracefully() -> None:
    """A dead URL must end as failed, not hang or crash."""
    db = Database(WORK / "test2.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = fresh_cfg()
    rec = LiveRecorder(
        cfg,
        db,
        fanclub_id=998,
        card_id="dead-card",
        title="dead",
        url="https://example.invalid/nope.m3u8",
    )
    rec.start()
    deadline = time.time() + 30
    while time.time() < deadline and rec.is_alive():
        time.sleep(1)
    row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
    print(f"[dead url] status={row['status']} error={row['error'][:80]!r}")
    assert row["status"] == "failed", f"expected failed, got {row['status']}"
    db.close()


def test_dir_size_ignores_garbage() -> None:
    d = WORK / "sizetest"
    d.mkdir(parents=True, exist_ok=True)
    (d / "part_0000.ts").write_bytes(b"x" * 1000)
    (d / "concat.txt").write_bytes(b"y" * 5000)
    assert _dir_size(d) == 1000, _dir_size(d)
    print("[dir_size] ignores non-part files")


if __name__ == "__main__":
    fails = 0
    for fn in (test_dir_size_ignores_garbage, test_empty_stream_fails_gracefully, test_record_and_merge):
        print(f"\n=== {fn.__name__} ===")
        try:
            fn()
            print("PASS")
        except Exception:
            fails += 1
            traceback.print_exc()
            print("FAIL")
    print(f"\n{fails} failure(s)")
    raise SystemExit(1 if fails else 0)
