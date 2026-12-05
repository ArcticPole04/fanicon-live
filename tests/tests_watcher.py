"""Watcher tests with a fake client: no network, no credentials needed.

Covers the parts that matter for "notice a stream going on air":
  - a card with media.isOnLive=True is detected as on air
  - a card that is offline is ignored
  - the same stream is not re-notified on every poll cycle
  - auto_record=False notifies without spawning ffmpeg
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.live import LiveWatcher, live_title_of, live_url_of  # noqa: E402

WORK = Path(__file__).resolve().parent.parent / ".testout"


def make_card(cid: int, on_air: bool, title: str = "test stream") -> dict:
    return {
        "id": cid,
        "media": {
            "isOnLive": on_air,
            "playbackUrl": f"https://playback.live-video.net/chan{cid}/index.m3u8" if on_air else "",
            "title": title,
        },
    }


class FakeClient:
    """Mimics FaniconClient's fanclub + cards surface."""

    def __init__(self, cards: list[dict]):
        self.cards = cards
        self.card_calls = 0

    def list_my_fanclubs(self) -> list[dict]:
        return [{"fanclub": {"id": 111, "name": "TestClub"}}]

    def iter_cards(self, fanclub_id: int, *, page_limit: int | None = None, stop_at_id=None):
        self.card_calls += 1
        for c in self.cards:
            yield c


def cfg_no_toast() -> dict:
    return {
        "_root": str(Path(__file__).resolve().parent.parent),
        "media_dir": str(WORK / "media"),
        "live": {"poll_seconds": 20, "auto_record": False, "page_limit": 1},
        "notify": {"toast": False},
        "proxy": {"enabled": False},
    }


def test_live_url_detection() -> None:
    assert live_url_of(make_card(1, True)) is not None
    assert live_url_of(make_card(2, False)) is None
    # missing media entirely
    assert live_url_of({"id": 3}) is None
    # isOnLive but no playbackUrl
    assert live_url_of({"id": 4, "media": {"isOnLive": True, "playbackUrl": ""}}) is None
    print("[detect] on-air/offline/broken cards classified correctly")


def test_title_fallback() -> None:
    assert live_title_of(make_card(1, True, "My Live")) == "My Live"
    t = live_title_of(make_card(77, True, ""))
    assert t == "live-77", t
    print(f"[title] falls back to {t!r}")


def test_poll_cycle_and_dedup() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    db = Database(WORK / "watch.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = cfg_no_toast()
    client = FakeClient([make_card(500, True, "Goes live"), make_card(501, False)])
    events: list[dict] = []
    w = LiveWatcher(cfg, client, db, on_event=events.append)

    fanclubs = w.fanclubs()
    assert len(fanclubs) == 1 and fanclubs[0]["id"] == 111, fanclubs
    print(f"[fanclubs] {fanclubs}")

    found = w.poll_once(fanclubs)
    assert len(found) == 1, f"expected 1 on-air, got {len(found)}"
    assert found[0]["card_id"] == "500", found[0]
    assert len(events) == 1 and events[0]["type"] == "live_start", events
    print(f"[poll] detected card 500, event={events[0]['type']}")

    # second cycle: same stream must NOT re-notify
    events.clear()
    found2 = w.poll_once(fanclubs)
    assert len(found2) == 1, "stream still reported as on air"
    assert events == [], f"should not re-notify, got {events}"
    print("[dedup] same stream not re-notified")

    # a NEW stream does notify
    client.cards = [make_card(502, True, "Second live")]
    events.clear()
    w.poll_once(fanclubs)
    assert len(events) == 1 and events[0]["card_id"] == "502", events
    print("[dedup] new stream notifies")
    db.close()


def test_no_record_mode_spawns_nothing() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    db = Database(WORK / "watch2.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = cfg_no_toast()
    client = FakeClient([make_card(600, True, "No rec")])
    w = LiveWatcher(cfg, client, db)
    w.poll_once(w.fanclubs())
    assert not w.recorders, f"should not record, got {list(w.recorders)}"
    print("[auto_record=False] no recorder spawned")
    db.close()


def test_watch_loop_stops_on_cancel() -> None:
    from fanicon_archive.cancel import CancelToken

    WORK.mkdir(parents=True, exist_ok=True)
    db = Database(WORK / "watch3.db", tool_root=Path(__file__).resolve().parent.parent)
    cfg = cfg_no_toast()
    cfg["live"]["poll_seconds"] = 20
    client = FakeClient([make_card(700, False)])
    cancel = CancelToken()
    w = LiveWatcher(cfg, client, db, cancel=cancel)
    w.poll_seconds = 1  # keep the test fast

    import threading

    t = threading.Thread(target=w.run, daemon=True)
    t.start()
    time.sleep(2.5)
    cancel.cancel()
    t.join(timeout=10)
    assert not t.is_alive(), "watch loop did not exit after cancel"
    assert client.card_calls >= 2, f"expected repeat polling, got {client.card_calls}"
    print(f"[loop] polled {client.card_calls}x then exited on cancel")
    db.close()


if __name__ == "__main__":
    import traceback

    fails = 0
    for fn in (
        test_live_url_detection,
        test_title_fallback,
        test_poll_cycle_and_dedup,
        test_no_record_mode_spawns_nothing,
        test_watch_loop_stops_on_cancel,
    ):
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
