"""Live merge ordering + cancel wiring (audit P0 batch 5).

Invariants under test:
  A. LiveRecorder._finalize passes its CancelToken to the merge step; a
     cancelled merge keeps the TS parts and records the run as partial
     (no exception escapes _finalize).
  B. LiveRecorder._finalize writes the DB row (finish_live_recording)
     BEFORE deleting the TS parts, so a crash between the two steps can
     never leave a "completed" row whose source parts are gone while the
     DB still points at the parts dir / or vice versa lose the only copy
     before the outcome is durable.
  C. merge_live_parts (manual merge) follows the same record-first order.
  D. A cancelled manual merge keeps parts and leaves the row partial.

Run: python tests/tests_live_merge_order.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive import live as L
from fanicon_archive.cancel import CancelToken
from fanicon_archive.db import Database

PASS = 0
FAIL = 0
FAILED: list[str] = []


def check(cond: bool, label: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        print(f"  FAIL {label}")


def _cfg(tmp: Path) -> dict:
    return {
        "_root": str(tmp),
        "media_dir": str(tmp / "media"),
        "ffmpeg_path": sys.executable,
        "proxy": {},
    }


def _make_recorder(tmp: Path, db: Database, token: CancelToken | None, *, part_size: int):
    """Register a recorder row and lay down two TS parts (>=200KB total when
    part_size=150_000 so _finalize's minimum-size gate passes)."""
    cfg = _cfg(tmp)
    rec_obj = L.LiveRecorder(
        cfg, db, fanclub_id=7, card_id="55", title="Live Show",
        url="http://x/a.m3u8", cancel=token,
    )
    rec = rec_obj._register()
    rec_obj.parts_dir.mkdir(parents=True, exist_ok=True)
    parts = []
    for i in range(2):
        p = rec_obj.parts_dir / f"part_000{i}.ts"
        p.write_bytes(b"T" * part_size)
        parts.append(p)
    return cfg, rec_obj, rec, parts


def _mark_partial(db: Database) -> dict:
    db.conn.execute("UPDATE live_recordings SET owner_pid=999999, owner_token='crashed-proc'")
    db.conn.commit()
    db.mark_live_interrupted()
    row = db.list_live_recordings()[0]
    assert row["status"] == "partial", row
    return row


def _install_finish_spy(db: Database, watch_paths: list[Path]) -> dict:
    """Wrap finish_live_recording; snapshot whether watched paths still
    exist at the moment the DB write happens, and record the kwargs."""
    orig = db.finish_live_recording
    state: dict = {"calls": [], "alive_at_finish": None}

    def spy(rec_id, **kw):  # type: ignore[no-untyped-def]
        state["calls"].append(dict(kw))
        state["alive_at_finish"] = [p.exists() for p in watch_paths]
        return orig(rec_id, **kw)

    db.finish_live_recording = spy  # type: ignore[method-assign]
    return state


def _fake_concat(seen: dict, *, raise_when_cancelled: bool):
    def fake(ffmpeg, parts, parts_dir, out, *, min_bytes=200 * 1024, cancel=None):
        seen["cancel"] = cancel
        seen["min_bytes"] = min_bytes
        if raise_when_cancelled and cancel is not None and cancel.is_cancelled():
            raise InterruptedError("用户取消")
        out.write_bytes(b"M" * 28000)
        return out

    return fake


def test_recorder_finalize_cancel_keeps_parts() -> None:
    print("test_recorder_finalize_cancel_keeps_parts")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_livecancel_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        token = CancelToken()
        token.cancel()
        _cfg_, rec_obj, rec, parts = _make_recorder(tmp, db, token, part_size=150_000)
        rec.stop_reason = "eof"
        state = _install_finish_spy(db, parts)
        seen: dict = {}
        raised = None
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat(seen, raise_when_cancelled=True)):
            try:
                rec_obj._finalize(rec)
            except BaseException as e:  # noqa: BLE001
                raised = e
        check(raised is None, f"cancelled merge does not escape _finalize (got {raised!r})")
        check(seen.get("cancel") is token, "recorder passes its CancelToken to merge")
        check(len(state["calls"]) == 1, "finish_live_recording called once")
        if state["calls"]:
            call = state["calls"][0]
            check(call.get("status") == "partial", f"cancelled run recorded partial (got {call.get('status')!r})")
            check("cancel" in str(call.get("error") or "").lower(), f"error mentions cancel (got {call.get('error')!r})")
        check(all(p.exists() for p in parts), "TS parts kept after cancelled merge")
        check(rec_obj.parts_dir.exists(), "parts dir kept after cancelled merge")
    finally:
        db.close()


def test_recorder_finalize_records_before_deleting_parts() -> None:
    print("test_recorder_finalize_records_before_deleting_parts")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_liveorder_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        token = CancelToken()
        _cfg_, rec_obj, rec, parts = _make_recorder(tmp, db, token, part_size=150_000)
        rec.stop_reason = "eof"
        state = _install_finish_spy(db, parts)
        seen: dict = {}
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat(seen, raise_when_cancelled=True)):
            rec_obj._finalize(rec)
        check(seen.get("cancel") is token, "recorder passes its CancelToken to merge")
        check(state["alive_at_finish"] == [True, True],
              f"parts still on disk when DB row is written (got {state['alive_at_finish']})")
        check(not any(p.exists() for p in parts), "parts deleted after DB write")
        row = db.list_live_recordings()[0]
        check(row["status"] == "completed", f"row completed (got {row['status']!r})")
        check(int(row["bytes"]) == 28000, f"row bytes from merged file (got {row['bytes']!r})")
    finally:
        db.close()


def test_merge_live_parts_records_before_deleting_parts() -> None:
    print("test_merge_live_parts_records_before_deleting_parts")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_manualmerge_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        _cfg_, rec_obj, _rec, parts = _make_recorder(tmp, db, None, part_size=15_000)
        row = _mark_partial(db)
        state = _install_finish_spy(db, parts)
        seen: dict = {}
        token = CancelToken()
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat(seen, raise_when_cancelled=True)):
            merged = L.merge_live_parts(_cfg_, db, row, cancel=token)
        check(seen.get("cancel") is token, "manual merge forwards caller cancel token")
        check(state["alive_at_finish"] == [True, True],
              f"parts still on disk when DB row is written (got {state['alive_at_finish']})")
        check(not any(p.exists() for p in parts), "parts deleted after DB write")
        check(not rec_obj.parts_dir.exists(), "empty parts dir removed after merge")
        after = db.list_live_recordings()[0]
        check(after["status"] == "completed", f"row completed (got {after['status']!r})")
        check(int(after["bytes"]) == 28000, f"row bytes from merged file (got {after['bytes']!r})")
        check(merged.exists(), "merged mp4 exists")
    finally:
        db.close()


def test_merge_live_parts_cancelled_keeps_parts() -> None:
    print("test_merge_live_parts_cancelled_keeps_parts")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_manualcancel_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        _cfg_, rec_obj, _rec, parts = _make_recorder(tmp, db, None, part_size=15_000)
        row = _mark_partial(db)
        state = _install_finish_spy(db, parts)
        seen: dict = {}
        token = CancelToken()
        token.cancel()
        raised = None
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat(seen, raise_when_cancelled=True)):
            try:
                L.merge_live_parts(_cfg_, db, row, cancel=token)
            except BaseException as e:  # noqa: BLE001
                raised = e
        check(isinstance(raised, InterruptedError), f"cancelled manual merge raises InterruptedError (got {raised!r})")
        check(all(p.exists() for p in parts), "TS parts kept after cancelled manual merge")
        check(state["calls"] == [], "DB row not finished on cancelled manual merge")
        after = db.list_live_recordings()[0]
        check(after["status"] == "partial", f"row remains partial (got {after['status']!r})")
    finally:
        db.close()


def main() -> int:
    test_recorder_finalize_cancel_keeps_parts()
    test_recorder_finalize_records_before_deleting_parts()
    test_merge_live_parts_records_before_deleting_parts()
    test_merge_live_parts_cancelled_keeps_parts()
    print(f"\nPASS={PASS} FAIL={FAIL}")
    if FAILED:
        print("  failed: " + "; ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
