"""Regression tests for the timeline endpoint migration (2026-11-22).

Context: fanicon.net retired ``/api/fan/cards``. Logged-in, that route now
answers with exactly one hardcoded placeholder card (id 999999999) whose body
tells the reader to update the app -- no real posts come back, for any UA,
header or query parameter we tried. The live route is
``/v2/timeline/fan/cards``, and it sits at the *site root*, not under /api.

These tests are offline: they stub the HTTP layer, so they pin the request
shape rather than the server's current contents.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fanicon_archive.client import BASE, FaniconClient, PaginationError

PLACEHOLDER_ID = 999999999
checks: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    checks.append((bool(ok), label))
    print(("  ok   " if ok else "  FAIL ") + label)


class FakeResp:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


def make_client(pages: dict, calls: list[tuple[str, str]]) -> FaniconClient:
    """A client whose HTTP layer returns canned pages keyed by (path, maxId)."""
    cfg = {
        "session_path": "unused.json",
        "_root": ".",
        "media_dir": "media",
        "download": {"max_retries": 1},
    }
    cl = FaniconClient(cfg)
    cl.csrf_token = "x" * 32

    def fake_request(method, url, **kw):
        calls.append((method, url))
        max_id = None
        if "maxId=" in url:
            max_id = int(url.rsplit("maxId=", 1)[1].split("&")[0])
        return FakeResp(pages.get(max_id, {"cards": []}))

    cl.session = mock.Mock()
    cl.session.request = fake_request
    return cl


def test_request_base_path() -> None:
    """v2 timeline routes must resolve to BASE (no /api prefix)."""
    calls: list[tuple[str, str]] = []
    cl = make_client({}, calls)
    cl.get_timeline(1001)
    url = calls[0][1]
    check(url.startswith(BASE + "/v2/timeline/fan/cards"), f"v2 route uses site root: {url.split('?')[0]}")
    check("/api/v2/" not in url, "v2 route must not be prefixed with /api")
    # legacy routes keep the /api prefix
    calls.clear()
    cl.get("/fan/users/me")
    check("/api/fan/users/me" in calls[0][1], "legacy routes keep the /api prefix")


def test_pagination_uses_maxid() -> None:
    calls: list[tuple[str, str]] = []
    page1 = {"cards": [{"id": 300}, {"id": 200}]}
    page2 = {"cards": [{"id": 100}, {"id": 50}]}
    cl = make_client({None: page1, 200: page2}, calls)
    ids = [c["id"] for c in cl.iter_cards(1001)]
    check(ids == [300, 200, 100, 50], f"iter_cards walks pages newest-first: {ids}")
    check(any("maxId=200" in u for _, u in calls), "second page requests maxId=<last id of page 1>")


def test_placeholder_is_skipped() -> None:
    calls: list[tuple[str, str]] = []
    cl = make_client({None: {"cards": [{"id": PLACEHOLDER_ID}, {"id": 300}]}}, calls)
    ids = [c["id"] for c in cl.iter_cards(1001)]
    check(PLACEHOLDER_ID not in ids, "the app-upgrade placeholder is never yielded")
    check(ids == [300], f"real cards still come through: {ids}")


def test_stop_at_id_still_works() -> None:
    calls: list[tuple[str, str]] = []
    cl = make_client({None: {"cards": [{"id": 300}, {"id": 200}, {"id": 100}]}}, calls)
    ids = [c["id"] for c in cl.iter_cards(1001, stop_at_id=200)]
    check(ids == [300], f"incremental stop_at_id drops the watermark and older: {ids}")


def test_get_card_uses_v2_detail() -> None:
    calls: list[tuple[str, str]] = []
    cl = make_client({}, calls)
    cl.session.request = lambda method, url, **kw: (
        calls.append((method, url)) or FakeResp({"card": {"id": 1939359}})
    )
    card = cl.get_card(1939359, 1001)
    check(card.get("id") == 1939359, "get_card returns the card payload")
    url = calls[0][1]
    check("/v2/timeline/fan/cards/1939359" in url, f"detail uses the v2 route: {url.split('?')[0]}")
    check("fanclubId=1001" in url, "detail passes fanclubId (required; without it: HTTP 400)")


def test_watermark_ignores_placeholder() -> None:
    """A DB poisoned by a gated sync must not stall incremental sync forever."""
    import tempfile

    from fanicon_archive.db import Database

    with tempfile.TemporaryDirectory() as td:
        db = Database(str(Path(td) / "t.db"))
        try:
            db.upsert_card({"id": PLACEHOLDER_ID, "mediaType": 0, "createdAt": "2026-01-01T00:00:00.000Z"}, 1001)
            check(db.max_card_id(1001) is None, "placeholder alone leaves the watermark empty")
            db.upsert_card({"id": 300, "mediaType": 2, "createdAt": "2026-11-20T10:00:00.000Z"}, 1001)
            check(db.max_card_id(1001) == 300, f"real card becomes the watermark: {db.max_card_id(1001)}")
        finally:
            # Windows refuses to delete a sqlite file that still has an open handle.
            db.close()


def _make_paged_client(pages_by_key: dict, calls: list[tuple[str, str]], list_key: str) -> FaniconClient:
    """Client whose session.request returns newest-first pages keyed by cursor.

    ``pages_by_key`` maps None (first page) or an integer cursor (maxId /
    sinceId value) to the raw page dict. Missing keys answer an empty page.
    """

    def fake_request(method, url, **kw):
        calls.append((method, url))
        key = None
        for param in ("maxId=", "sinceId="):
            if param in url:
                raw = url.rsplit(param, 1)[1].split("&")[0]
                try:
                    key = int(raw)
                except ValueError:
                    key = raw
                break
        return FakeResp(pages_by_key.get(key, {list_key: []}))

    cfg = {"session_path": "unused.json", "_root": ".", "media_dir": "media", "download": {"max_retries": 1}}
    cl = FaniconClient(cfg)
    cl.csrf_token = "x" * 32
    cl.session = mock.Mock()
    cl.session.request = fake_request
    return cl


def test_talk_full_pagination_walks_all_pages() -> None:
    """iter_talk_messages full mode must page by oldest id, not batch[0]."""
    calls: list[tuple[str, str]] = []
    pages = {
        None: {"messages": [{"id": 300}, {"id": 200}]},
        200: {"messages": [{"id": 150}, {"id": 100}]},
        100: {"messages": [{"id": 50}]},
    }
    cl = _make_paged_client(pages, calls, "messages")
    ids = [m["id"] for m in cl.iter_talk_messages(7)]
    check(ids == [300, 200, 150, 100, 50], f"talk full pagination walks all pages: {ids}")
    check(any("comments?maxId=200" in u for _, u in calls), "talk second page uses maxId=<oldest of page 1>")
    check(any("maxId=100" in u for _, u in calls), "talk third page uses maxId=<oldest of page 2>")


def test_group_chat_full_pagination_and_stall_guard() -> None:
    """iter_group_chat full mode walks pages; only a repeated boundary is a clean end."""
    calls: list[tuple[str, str]] = []
    pages = {
        None: {"chatMessages": [{"id": "300"}, {"id": "200"}]},
        200: {"chatMessages": [{"id": "150"}, {"id": "100"}]},
    }
    cl = _make_paged_client(pages, calls, "chatMessages")
    ids = [m["id"] for m in cl.iter_group_chat(1001)]
    check(ids == ["300", "200", "150", "100"], f"group_chat full pagination walks pages: {ids}")

    calls2: list[tuple[str, str]] = []
    stuck = {
        None: {"chatMessages": [{"id": "300"}, {"id": "200"}]},
        200: {"chatMessages": [{"id": "300"}, {"id": "200"}]},  # server ignores maxId
    }
    cl2 = _make_paged_client(stuck, calls2, "chatMessages")
    try:
        list(cl2.iter_group_chat(1001))
    except PaginationError:
        check(len(calls2) == 2, "group_chat rejects a repeated page without looping")
    else:
        check(False, "group_chat must reject a repeated page")
    stuck[200] = {"chatMessages": [{"id": "200"}]}
    cl3 = _make_paged_client(stuck, [], "chatMessages")
    check([m["id"] for m in cl3.iter_group_chat(1001)] == ["300", "200"], "inclusive boundary ends cleanly")


def test_incremental_non_numeric_ids_do_not_crash() -> None:
    """Incremental cursors accept only numeric ids; others are skipped, not fatal."""
    calls: list[tuple[str, str]] = []
    pages = {
        100: {"messages": [{"id": "abc"}, {"id": 150}]},
        150: {"messages": [{"id": 200}]},
    }
    cl = _make_paged_client(pages, calls, "messages")
    ids = [str(m["id"]) for m in cl.iter_talk_messages(7, since_id=100)]
    check(ids == ["abc", "150", "200"], f"talk incremental tolerates non-numeric ids: {ids}")

    calls2: list[tuple[str, str]] = []
    pages2 = {
        100: {"chatMessages": [{"id": "xyz"}, {"id": "150"}]},
        150: {"chatMessages": [{"id": "200"}]},
    }
    cl2 = _make_paged_client(pages2, calls2, "chatMessages")
    ids2 = [m["id"] for m in cl2.iter_group_chat(1001, since_id=100)]
    check(ids2 == ["xyz", "150", "200"], f"group_chat incremental tolerates non-numeric ids: {ids2}")


def test_cards_cursor_is_oldest_numeric_id() -> None:
    """iter_cards next maxId is the page minimum, even if order is shuffled."""
    calls: list[tuple[str, str]] = []
    page1 = {"cards": [{"id": 200}, {"id": 300}, {"id": 250}]}
    page2 = {"cards": [{"id": 100}]}
    cl = make_client({None: page1, 200: page2}, calls)
    ids = [c["id"] for c in cl.iter_cards(1001)]
    check(ids == [200, 300, 250, 100], f"iter_cards shuffled page walks on: {ids}")
    check(any("maxId=200" in u for _, u in calls), "iter_cards second page uses maxId=<page minimum>")


def main() -> int:
    print("timeline v2 migration")
    test_request_base_path()
    test_pagination_uses_maxid()
    test_placeholder_is_skipped()
    test_stop_at_id_still_works()
    test_get_card_uses_v2_detail()
    test_watermark_ignores_placeholder()
    test_talk_full_pagination_walks_all_pages()
    test_group_chat_full_pagination_and_stall_guard()
    test_incremental_non_numeric_ids_do_not_crash()
    test_cards_cursor_is_oldest_numeric_id()
    failed = [label for ok, label in checks if not ok]
    print(f"\nPASS={len(checks) - len(failed)} FAIL={len(failed)}")
    if failed:
        for label in failed:
            print("  failed:", label)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
