"""Regression tests for the "Invalid NAL unit size" archive corruption.

The bug: the Live branch of ``_sync_card_media`` enqueued ``media.fileUrl``
twice for one card (once from the list payload, once from the card detail).
Two jobs, one URL, therefore one destination -- and ``download_many`` ran both
at once in the HLS worker pool. Both ffmpeg processes opened the very same
``<name>.part.mp4`` and interleaved their muxers into it, yielding a ~600 MB
file whose video track will not demux::

    [h264] Invalid NAL unit size (0 > 46382).
    [h264] Error splitting the input into NAL units.

Atom inspection confirmed the fingerprint -- the corrupt file carried two
``moov`` boxes where the clean one had one::

    corrupt: ftyp(32) moov(3360220) moov(3360220) free(8) mdat
    clean  : ftyp(32) moov(3360220) free(8) mdat

Three guards are pinned here:

1. ``Syncer._enqueue`` dedupes on ``(url, source, ref_id)``.
2. ``MediaStore.download`` serialises writers per destination.
3. ``MediaStore.decodes_cleanly`` asks ffprobe for a duration, so a
   muxer-interleaved product is rejected instead of recorded as ``ok``.

No network access; ffmpeg is only used to synthesise one tiny good sample.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests

from fanicon_archive.config import load_config
from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


def _make_cfg(td: str) -> dict:
    """Load an isolated config in *td* without relying on repo-root config.yaml."""
    root = Path(td)
    root.mkdir(parents=True, exist_ok=True)
    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    cfg_path = root / "config.yaml"
    if example.exists():
        cfg_path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        cfg_path.write_text("media_dir: ./media\ndb_path: ./t.db\n", encoding="utf-8")
    cfg = load_config(cfg_path)
    cfg["media_dir"] = str(root / "media")
    cfg["db_path"] = str(root / "t.db")
    return cfg


# ---------------------------------------------------------------- guard 1


def test_enqueue_deduplicates_same_url() -> None:
    """One card must never enqueue the same file twice (the actual root cause)."""
    print(":: Syncer._enqueue dedupes (url, source, ref_id)")
    td = tempfile.mkdtemp()
    cfg = _make_cfg(td)
    db = Database(str(Path(td) / "t.db"))
    try:
        st = MediaStore(cfg, db, requests.Session())
        syncer = Syncer(cfg, client=None, db=db, store=st)
        job = dict(
            url="https://cdn.example/ivs/1/media/hls/master.m3u8",
            fanclub_id=1,
            fanclub_name="fc",
            source="timeline",
            ref_id="1939359",
            media_kind="live",
            bucket="live",
        )
        syncer._enqueue(**job)
        syncer._enqueue(**job)  # same triple: dropped
        check("duplicate job dropped", len(syncer._job_q) == 1, f"got {len(syncer._job_q)}")

        syncer._enqueue(**{**job, "ref_id": "1869296"})
        check("different ref_id kept", len(syncer._job_q) == 2, f"got {len(syncer._job_q)}")

        syncer._enqueue(**{**job, "source": "talk"})
        check("different source kept", len(syncer._job_q) == 3, f"got {len(syncer._job_q)}")
    finally:
        db.close()
        shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------- guard 2


def test_same_dest_never_has_two_writers() -> None:
    """Workers resolving to one destination must serialise, not interleave."""
    print(":: MediaStore serialises writers per destination")
    td = tempfile.mkdtemp()
    cfg = _make_cfg(td)
    db = Database(str(Path(td) / "t.db"))
    try:
        st = MediaStore(cfg, db, requests.Session())
        active = {"now": 0, "peak": 0}
        guard = threading.Lock()

        def fake_hls(url: str, dest: Path) -> Path:
            with guard:
                active["now"] += 1
                active["peak"] = max(active["peak"], active["now"])
            time.sleep(0.15)  # long enough for a second writer to overlap
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"x" * 4096)
            with guard:
                active["now"] -= 1
            return dest

        st._download_hls = fake_hls  # type: ignore[method-assign]
        st._is_complete_file = lambda p: False  # type: ignore[method-assign]
        st.decodes_cleanly = lambda p: (True, "")  # type: ignore[method-assign]
        st.retries = 1

        kwargs = dict(
            url="https://cdn.example/ivs/1/media/hls/master.m3u8",
            fanclub_id=1,
            fanclub_name="fc",
            source="timeline",
            ref_id="1939359",
            media_kind="live",
            bucket="live",
        )
        threads = [threading.Thread(target=st.download, kwargs=kwargs) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        check("peak concurrent writers == 1", active["peak"] == 1, f"peak={active['peak']}")
    finally:
        db.close()
        shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------- guard 3


def test_decodes_cleanly_rejects_interleaved() -> None:
    """A large file with a bogus box structure must be reported as bad."""
    print(":: decodes_cleanly rejects an interleaved product")
    td = tempfile.mkdtemp()
    cfg = _make_cfg(td)
    db = Database(str(Path(td) / "t.db"))
    try:
        st = MediaStore(cfg, db, requests.Session())
        if not st._ffprobe_path():
            print("  SKIP no ffprobe on this machine")
            return
        bad = Path(td) / "corrupt.mp4"
        ftyp = bytes([0, 0, 0, 32]) + b"ftypisom"
        zeros = bytes([0]) * 1000
        # Mirror the real damage: a well-formed header followed by bytes that
        # are neither valid boxes nor decodable media data.
        bad.write_bytes(ftyp + zeros + b"NOT-AN-MP4" * 40000)
        good, why = st.decodes_cleanly(bad)
        check("corrupt product rejected", good is False, f"good={good} why={why}")
        check("rejection carries a reason", bool(why), f"why={why!r}")
    finally:
        db.close()
        shutil.rmtree(td, ignore_errors=True)


def _tmpdir() -> str:
    """Temp dir ffmpeg can actually write to.

    ffmpeg runs at low integrity on this box and is denied Medium-IL paths such
    as %TEMP%, so the fixture lives under the project directory instead.
    """
    root = Path(__file__).resolve().parent.parent / ".testout"
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(dir=str(root))


def test_decodes_cleanly_accepts_genuine() -> None:
    """The probe must not reject a real file (no false positives)."""
    print(":: decodes_cleanly accepts a genuine product")
    td = _tmpdir()
    cfg = _make_cfg(td)
    db = Database(str(Path(td) / "t.db"))
    try:
        st = MediaStore(cfg, db, requests.Session())
        if not st.ffmpeg or not st._ffprobe_path():
            print("  SKIP no ffmpeg/ffprobe on this machine")
            return
        good_path = Path(td) / "genuine.mp4"
        r = subprocess.run(
            [
                st.ffmpeg, "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5:duration=2",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(good_path),
            ],
            capture_output=True,
            timeout=120,
        )
        if r.returncode != 0 or not good_path.exists():
            print(f"  SKIP could not synthesize sample: rc={r.returncode}")
            return
        ok, why = st.decodes_cleanly(good_path)
        check("genuine product accepted", ok is True, f"why={why}")
    finally:
        db.close()
        shutil.rmtree(td, ignore_errors=True)


def main() -> int:
    test_enqueue_deduplicates_same_url()
    test_same_dest_never_has_two_writers()
    test_decodes_cleanly_rejects_interleaved()
    test_decodes_cleanly_accepts_genuine()
    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}: {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
