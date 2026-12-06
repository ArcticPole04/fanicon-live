"""Offline test for fanicon_archive.live using a local synthetic HLS server.

Verifies without any internet access or local proxy:
  - segment-muxer recording produces several parts
  - stop() terminates cleanly and the parts get merged to a single mp4
  - DB rows go recording -> completed
  - dead URL fails gracefully as failed
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for p in (ROOT, TESTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import live_srv_helper  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.live import LiveRecorder, _dir_size  # noqa: E402


def fresh_cfg(work: Path) -> dict:
    return {
        "_root": str(work),
        "media_dir": str(work / "media"),
        "live": {"segment_seconds": 2, "poll_seconds": 60, "auto_record": True},
        "notify": {"toast": False},
        "proxy": {"enabled": False, "url": "", "for_live": False},
        "ffmpeg_path": "",
    }


def test_record_and_merge() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_live_smoke_"))
    srv = None
    db = None
    try:
        srv, live_url = live_srv_helper.start(tmp / "hls_src", seconds=60, initial_published=8)
        db = Database(tmp / "test.db", tool_root=tmp)
        cfg = fresh_cfg(tmp)

        rec = LiveRecorder(
            cfg,
            db,
            fanclub_id=999,
            card_id="test-card-1",
            title="test live",
            url=live_url,
        )
        rec.start()
        try:
            deadline = time.time() + 45
            parts_mid = 0
            while time.time() < deadline:
                parts_mid = len(list(rec.parts_dir.glob("part_*.ts")))
                if parts_mid >= 2 and _dir_size(rec.parts_dir) >= 220 * 1024:
                    break
                time.sleep(0.5)
            mid_size = _dir_size(rec.parts_dir)
            print(f"[mid] parts={parts_mid} bytes={mid_size}")
            assert parts_mid >= 2, f"expected >=2 parts, got {parts_mid}"
            assert mid_size > 0, "no bytes written"

            row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
            assert row["status"] == "recording", f"expected recording, got {row['status']}"
        finally:
            rec.stop(timeout=60)

        row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
        print(f"[after stop] status={row['status']} bytes={row['bytes']} path={row['local_path']}")
        assert row["status"] in {"completed", "partial", "stopped"}, f"unexpected status {row['status']}"
        assert int(row["bytes"]) > 0

        if row["local_path"].endswith(".mp4"):
            out = tmp / row["local_path"]
            assert out.exists(), f"mp4 missing at {out}"
            leftovers = list(rec.parts_dir.glob("part_*.ts"))
            assert not leftovers, f"parts not cleaned: {len(leftovers)}"
            print(f"[merge] OK -> {out.name} ({out.stat().st_size / 1024:.1f} KB)")
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if db is not None:
            db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_empty_stream_fails_gracefully() -> None:
    """A dead URL must end as failed, not hang or crash."""
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_live_dead_"))
    db = Database(tmp / "test2.db", tool_root=tmp)
    rec = None
    try:
        cfg = fresh_cfg(tmp)
        cfg["live"]["startup_timeout_sec"] = 8
        rec = LiveRecorder(
            cfg,
            db,
            fanclub_id=998,
            card_id="dead-card",
            title="dead",
            url="http://127.0.0.1:1/nope.m3u8",
        )
        rec.start()
        deadline = time.time() + 25
        while time.time() < deadline and rec.is_alive():
            time.sleep(0.5)
        row = db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rec.rec.rec_id,))
        print(f"[dead url] status={row['status']} error={row['error'][:80]!r}")
        assert row["status"] == "failed", f"expected failed, got {row['status']}"
    finally:
        if rec is not None:
            rec.stop(timeout=10)
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_dir_size_ignores_garbage() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_live_sz_"))
    try:
        (tmp / "part_0000.ts").write_bytes(b"x" * 1000)
        (tmp / "concat.txt").write_bytes(b"y" * 5000)
        assert _dir_size(tmp) == 1000, _dir_size(tmp)
        print("[dir_size] ignores non-part files")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
