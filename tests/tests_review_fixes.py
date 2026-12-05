"""Regression tests for the defects listed in 问题报告-代码审查.md.

Each test pins one fix so a later refactor cannot quietly reintroduce it:

  P0-2/P2-7  proxy -> direct *and* direct -> proxy fallback
  P0-3       _seen_live is released when a recording did not complete
  P0-4       output files never overwrite, DB guard skips already-recorded cards
  P2-8       detail endpoint fallback when the list payload lacks playbackUrl
  P2-9       -t runs on the output side
  P3-10      stale 'recording' rows are reconciled by the CLI path
  P3-11      `record --card-id` refuses a card that is not on air

Run:  python tests_review_fixes.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.util import url_fingerprint  # noqa: E402
from fanicon_archive.live import (  # noqa: E402
    LiveRecorder,
    LiveWatcher,
    live_url_from_detail,
    live_url_of,
)

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name} {detail}")
        FAILS.append(name)


def _cfg(tmp: Path, **proxy) -> dict:
    fake_ff = tmp / "ffmpeg.exe"
    fake_ff.parent.mkdir(parents=True, exist_ok=True)
    fake_ff.write_bytes(b"")
    return {
        "_root": str(tmp),
        "media_dir": str(tmp / "media"),
        "db_path": str(tmp / "db.sqlite"),
        "ffmpeg_path": str(fake_ff),
        "live": {"segment_seconds": 10, "poll_seconds": 30},
        "proxy": proxy,
    }


class _StubDb:
    """Minimal Database stand-in for LiveRecorder construction."""

    def start_live_recording(self, **kw):
        return 1

    def finish_live_recording(self, *a, **kw):
        return None


# -- P2-9 ------------------------------------------------------------------
def test_time_limit_is_output_side() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp, enabled=True, url="http://127.0.0.1:7897", for_live=True)
        cfg["live"]["max_record_seconds"] = 30
        r = LiveRecorder(
            cfg, _StubDb(), fanclub_id=1, card_id="9", title="t", url="http://x/a.m3u8"
        )
        cmd = r._cmd(r._register())
        i = cmd.index("-i")
        t = cmd.index("-t")
        check("P2-9 -t follows the input", t > i, f"cmd={cmd}")
        out = cmd[-1]
        check("P2-9 -t precedes the output", t < cmd.index(out), f"cmd={cmd}")
        check("P2-9 -t value", cmd[t + 1] == "30")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P0-2 / P2-7 -----------------------------------------------------------
def test_proxy_modes_both_directions() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        r = LiveRecorder(
            _cfg(tmp), _StubDb(), fanclub_id=1, card_id="1", title="t", url="u"
        )
        check("P2-7 no proxy configured -> direct only", r._proxy_modes() == [False])

        r_on = LiveRecorder(
            _cfg(tmp, enabled=True, url="http://p:1", for_live=True),
            _StubDb(),
            fanclub_id=1,
            card_id="1",
            title="t",
            url="u",
        )
        check("P0-2 for_live -> proxy then direct", r_on._proxy_modes() == [True, False])

        r_off = LiveRecorder(
            _cfg(tmp, enabled=True, url="http://p:1", for_live=False),
            _StubDb(),
            fanclub_id=1,
            card_id="1",
            title="t",
            url="u",
        )
        check(
            "P2-7 for_live=false -> direct then proxy",
            r_off._proxy_modes() == [False, True],
        )
        # An enabled proxy with no url is unusable; do not produce a bogus mode.
        r_blank = LiveRecorder(
            _cfg(tmp, enabled=True, url="  ", for_live=True),
            _StubDb(),
            fanclub_id=1,
            card_id="1",
            title="t",
            url="u",
        )
        check("P0-2 blank proxy url -> direct only", r_blank._proxy_modes() == [False])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P0-4 ------------------------------------------------------------------
def test_output_path_never_overwrites() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp)
        r = LiveRecorder(
            cfg, _StubDb(), fanclub_id=1, card_id="9", title="雑談", url="u"
        )
        first = r._unique_out_path()
        first.write_bytes(b"one")
        second = r._unique_out_path()
        second.write_bytes(b"two")
        third = r._unique_out_path()
        check("P0-4 three distinct paths", len({first, second, third}) == 3)
        check("P0-4 first file untouched", first.read_bytes() == b"one")
        check("P0-4 suffixes", third.stem.endswith("-3"), third.name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_db_guard_skips_recorded_card() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp)
        db = Database(Path(cfg["db_path"]), tool_root=tmp)
        try:
            db.start_live_recording(
                fanclub_id=1,
                card_id="77",
                title="done",
                url="http://x/a.m3u8",
                url_fp=url_fingerprint("http://x/a.m3u8"),
            )
            db.finish_live_recording(1, status="completed", bytes=999)
            check("P0-4 db reports the card as recorded", db.live_already_recorded("77"))
            check(
                "P0-4 unknown card is not recorded", not db.live_already_recorded("78")
            )
        finally:
            db.close()

        class _Client:
            def list_my_fanclubs(self):
                return [{"id": 1}]

            def iter_cards(self, fid, **kw):
                return [
                    {
                        "id": 77,
                        "title": "again",
                        "media": {
                            "isOnLive": True,
                            "playbackUrl": "http://x/a.m3u8",
                        },
                    }
                ]

        db2 = Database(Path(cfg["db_path"]), tool_root=tmp)
        try:
            w = LiveWatcher(cfg, _Client(), db2)
            w.auto_record = True
            w.poll_once(w.fanclubs())
            check("P0-4 watcher did not spawn for a recorded card", w.recorders == {})
        finally:
            db2.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P0-3 ------------------------------------------------------------------
def test_seen_live_released_on_failure() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp)

        class _Client:
            pass

        db = Database(Path(cfg["db_path"]), tool_root=tmp)
        try:
            w = LiveWatcher(cfg, _Client(), db)
            w.auto_record = False

            class _Dead:
                """Stand-in recorder that finished without completing."""

                status_of_last_run = "failed"

                def is_alive(self):
                    return False

                def stop(self):
                    pass

            cid = "42"
            w._seen_live.add(cid)
            w.recorders[cid] = _Dead()  # type: ignore[assignment]
            w.stop_finished()
            check("P0-3 failed recording releases the dedup key", cid not in w._seen_live)

            class _Ok(_Dead):
                status_of_last_run = "completed"

            w._seen_live.add(cid)
            w.recorders[cid] = _Ok()  # type: ignore[assignment]
            w.stop_finished()
            check("P0-3 completed recording keeps the dedup key", cid in w._seen_live)
        finally:
            db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P2-8 ------------------------------------------------------------------
def test_detail_fallback_recovers_url() -> None:
    urls: list[str] = []
    listing_card = {"id": 7, "media": {"isOnLive": True}}

    class _Client:
        def list_my_fanclubs(self):
            return [{"id": 1}]

        def iter_cards(self, fid, **kw):
            return [listing_card]

        def get_card(self, cid, fid):
            urls.append("detail")
            return {
                "id": cid,
                "media": {
                    "isOnLive": True,
                    "playbackUrl": "https://playback.live-video.net/a.m3u8",
                },
            }

    check("P2-8 live_url_of still returns None", live_url_of(listing_card) is None)
    got = live_url_from_detail(_Client(), listing_card, 1)
    check(
        "P2-8 detail recovers playbackUrl",
        got == "https://playback.live-video.net/a.m3u8",
        str(got),
    )
    check("P2-8 detail hit once", urls == ["detail"], str(urls))
    # Not on air: must not spend a request.
    urls.clear()
    check(
        "P2-8 off-air card skips the detail call",
        live_url_from_detail(_Client(), {"id": 8, "media": {"isOnLive": False}}, 1) is None,
    )
    check("P2-8 no request for off-air card", urls == [], str(urls))
    # isOnLive with no url in either payload -> None, still only one request.
    urls.clear()

    class _Bare(_Client):
        def get_card(self, cid, fid):
            urls.append("detail")
            return {"id": cid, "media": {"isOnLive": True}}

    check(
        "P2-8 missing in both payloads -> None",
        live_url_from_detail(_Bare(), listing_card, 1) is None,
    )


def test_poll_once_uses_detail_fallback() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp)
        calls: list[int] = []

        class _Client:
            def list_my_fanclubs(self):
                return [{"id": 1}]

            def iter_cards(self, fid, **kw):
                return [{"id": 7, "media": {"isOnLive": True}}]

            def get_card(self, cid, fid):
                calls.append(cid)
                return {
                    "id": cid,
                    "media": {
                        "isOnLive": True,
                        "playbackUrl": "https://playback.live-video.net/a.m3u8",
                    },
                }

        db = Database(Path(cfg["db_path"]), tool_root=tmp)
        try:
            w = LiveWatcher(cfg, _Client(), db)
            w.auto_record = False
            events: list[dict] = []
            w.on_event = events.append
            w.poll_once(w.fanclubs())
            check("P2-8 poll_once consulted the detail endpoint", calls == [7], str(calls))
            check(
                "P2-8 poll_once emitted live_start",
                any(e.get("type") == "live_start" for e in events),
                str(events),
            )
        finally:
            db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P3-10 -----------------------------------------------------------------
def test_cli_reconciles_stale_rows() -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = _cfg(tmp)
        db = Database(Path(cfg["db_path"]), tool_root=tmp)
        try:
            db.start_live_recording(
                fanclub_id=1,
                card_id="5",
                title="killed",
                url="http://x/a.m3u8",
                url_fp=url_fingerprint("http://x/a.m3u8"),
            )
            check(
                "P3-10 seed row blocks re-recording",
                db.live_already_recorded("5"),
            )
            fixed = db.mark_live_interrupted()
            check("P3-10 reconcile touched one row", fixed == 1, str(fixed))
        finally:
            db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# -- P3-11 -----------------------------------------------------------------
def test_record_refuses_off_air_card() -> None:
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    check(
        "P3-11 no direct playbackUrl fallback in record",
        'live_url_of(card) or (' not in src,
    )
    check(
        "P3-11 record reports the off-air reason",
        "该卡片当前不在直播中" in src,
    )
    check("P3-11 CLI calls mark_live_interrupted", src.count("mark_live_interrupted()") >= 2)


def main() -> int:
    for fn in (
        test_time_limit_is_output_side,
        test_proxy_modes_both_directions,
        test_output_path_never_overwrites,
        test_db_guard_skips_recorded_card,
        test_seen_live_released_on_failure,
        test_detail_fallback_recovers_url,
        test_poll_once_uses_detail_fallback,
        test_cli_reconciles_stale_rows,
        test_record_refuses_off_air_card,
    ):
        print(f"\n=== {fn.__name__} ===")
        fn()
    print(f"\n{len(FAILS)} failure(s)")
    if FAILS:
        print("FAILED:", ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
