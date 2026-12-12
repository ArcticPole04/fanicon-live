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
  E. manual_stop with a failed/cancelled merge persists "partial" (parts
     stay manually mergeable); with a successful merge it stays "stopped".
     eof + failed merge stays "partial" (unchanged). The watcher suppresses
     a manually stopped card by stop reason, decoupled from persisted status.
  F. A merge failure reason leads the persisted error column, ahead of the
     record-phase error.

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


def _fake_concat_none(seen: dict):
    def fake(ffmpeg, parts, parts_dir, out, *, min_bytes=200 * 1024, cancel=None):
        seen["cancel"] = cancel
        return None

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


def _finalize_manual_stop_case(label: str, *, cancelled: bool, merge_fails: bool, rec_error: str = "") -> None:
    print(label)
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_livemanual_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        token = CancelToken()
        if cancelled:
            token.cancel()
        _cfg_, rec_obj, rec, parts = _make_recorder(tmp, db, token, part_size=150_000)
        rec.stop_reason = "manual_stop"
        rec.error = rec_error
        state = _install_finish_spy(db, parts)
        seen: dict = {}
        fake = _fake_concat_none(seen) if merge_fails else _fake_concat(seen, raise_when_cancelled=True)
        raised = None
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=fake):
            try:
                rec_obj._finalize(rec)
            except BaseException as e:  # noqa: BLE001
                raised = e
        check(raised is None, f"{label}: _finalize does not raise (got {raised!r})")
        check(len(state["calls"]) == 1, f"{label}: finish_live_recording called once")
        merged_ok = not merge_fails and not cancelled
        if state["calls"]:
            call = state["calls"][0]
            want = "stopped" if merged_ok else "partial"
            check(call.get("status") == want, f"{label}: status {want} (got {call.get('status')!r})")
            check(all(p.exists() for p in parts) is (merge_fails or cancelled),
                  f"{label}: parts kept={merge_fails or cancelled}")
        row = db.list_live_recordings()[0]
        want = "stopped" if merged_ok else "partial"
        check(row["status"] == want, f"{label}: DB status {want} (got {row['status']!r})")
    finally:
        db.close()


def test_manual_stop_merge_none_is_partial() -> None:
    _finalize_manual_stop_case("test_manual_stop_merge_none_is_partial", cancelled=False, merge_fails=True)


def test_manual_stop_merge_cancelled_is_partial() -> None:
    _finalize_manual_stop_case("test_manual_stop_merge_cancelled_is_partial", cancelled=True, merge_fails=False)


def test_manual_stop_merge_success_is_stopped() -> None:
    _finalize_manual_stop_case("test_manual_stop_merge_success_is_stopped", cancelled=False, merge_fails=False)


def test_merge_failure_error_leads_persisted_error() -> None:
    print("test_merge_failure_error_leads_persisted_error")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_liveerr_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        _cfg_, rec_obj, rec, parts = _make_recorder(tmp, db, None, part_size=150_000)
        rec.stop_reason = "error_exit"
        rec.error = "recording boom 404"
        seen: dict = {}
        with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat_none(seen)):
            rec_obj._finalize(rec)
        row = db.list_live_recordings()[0]
        check(row["status"] == "partial", f"merge-failed eof/error row partial (got {row['status']!r})")
        err = str(row["error"] or "")
        check(err.startswith("merge failed:"), f"persisted error starts with merge failure (got {err!r})")
        check("recording boom 404" in err, f"recording-phase error still present (got {err!r})")
        check("merge failed:" in err and err.index("merge failed:") < err.index("recording boom 404"),
              "merge failure precedes recording error")
    finally:
        db.close()


def test_watcher_manual_stop_partial_not_rerecorded() -> None:
    print("test_watcher_manual_stop_partial_not_rerecorded")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_livewatch_"))
    db = Database(tmp / "test.db", tool_root=tmp)
    try:
        cfg = _cfg(tmp)
        watcher = L.LiveWatcher(cfg, mock.Mock(), db)

        class _FakeRec:
            def __init__(self, status: str, reason: str):
                self.status_of_last_run = status
                self.rec = type("R", (), {"stop_reason": reason})()

            def is_alive(self):
                return False

        # manual_stop persisted partial (merge failed): watcher must suppress
        # by reason, not retry/re-record the card.
        watcher._seen_live.add("card-manual")
        watcher.recorders["card-manual"] = _FakeRec("partial", "manual_stop")  # type: ignore[assignment]
        watcher.stop_finished()
        check("card-manual" in watcher._manually_stopped, "manual_stop partial is suppressed (_manually_stopped)")
        check("card-manual" in watcher._seen_live, "manual_stop partial stays seen (no re-record)")
        check("card-manual" not in watcher.recorders, "manual_stop recorder dropped")

        # eof + partial: unchanged retry path (seen released for reconnect).
        watcher._seen_live.add("card-eof")
        watcher.recorders["card-eof"] = _FakeRec("partial", "eof")  # type: ignore[assignment]
        watcher.stop_finished()
        check("card-eof" not in watcher._seen_live, "eof partial releases seen for retry")
        check("card-eof" not in watcher._manually_stopped, "eof partial not manually suppressed")
    finally:
        db.close()


def main() -> int:
    test_recorder_finalize_cancel_keeps_parts()
    test_recorder_finalize_records_before_deleting_parts()
    test_merge_live_parts_records_before_deleting_parts()
    test_merge_live_parts_cancelled_keeps_parts()
    test_manual_stop_merge_none_is_partial()
    test_manual_stop_merge_cancelled_is_partial()
    test_manual_stop_merge_success_is_stopped()
    test_merge_failure_error_leads_persisted_error()
    test_watcher_manual_stop_partial_not_rerecorded()
    print(f"\nPASS={PASS} FAIL={FAIL}")
    if FAILED:
        print("  failed: " + "; ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
