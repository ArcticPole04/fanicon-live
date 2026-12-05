"""Regression tests for Batch 2 fixes (P1-5, P1-7, P1-8, P2-2, P2-3, P2-5).

Run either way:
    python tests_batch2_fixes.py
    python -m unittest tests_batch2_fixes -v
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive.cancel import CancelToken
from fanicon_archive.client import ApiError, FaniconClient
from fanicon_archive.db import Database
from fanicon_archive import live as L
from fanicon_archive.media import MediaStore


class TestBatch2Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_b2_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- P1-5 --------------------------------------------------------------
    def test_p1_5_webhook_async_and_respects_proxy(self) -> None:
        cfg = {
            "notify": {
                "toast": False,
                "webhook_url": "https://example.invalid/hook",
                "webhook_chat_id": "123",
            },
            "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_api": True},
        }
        called_event = threading.Event()
        seen_kwargs: dict = {}

        def _slow_post(url, **kw):
            seen_kwargs["url"] = url
            seen_kwargs.update(kw)
            time.sleep(0.15)
            called_event.set()
            return mock.Mock(raise_for_status=lambda: None)

        with mock.patch.object(L.requests, "post", side_effect=_slow_post):
            t0 = time.monotonic()
            L.notify(cfg, "title", "msg")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.1, "notify() must not block on webhook")
            self.assertTrue(called_event.wait(timeout=2.0))
            self.assertEqual(
                seen_kwargs.get("proxies"),
                {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"},
            )

    def test_p1_5_poll_once_starts_recording_before_notify(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "notify": {"toast": False}}
            order: list[str] = []

            class _Client:
                def iter_cards(self, fid, **kw):
                    return [{"id": 55, "media": {"isOnLive": True, "playbackUrl": "http://x/live.m3u8"}}]

            w = L.LiveWatcher(cfg, _Client(), db)
            w.auto_record = True
            with mock.patch.object(w, "_start_recording", side_effect=lambda *a: order.append("record")), mock.patch.object(
                L, "notify", side_effect=lambda *a: order.append("notify")
            ):
                w.poll_once([{"id": 1, "name": "fc"}])
            self.assertEqual(order, ["record", "notify"])
        finally:
            db.close()

    # -- P1-7 --------------------------------------------------------------
    def test_p1_7_cancelled_recorder_still_finalizes_db_row(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cancel = CancelToken()
            cancel.cancel()
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "ffmpeg_path": sys.executable,
                "proxy": {},
            }
            rec_obj = L.LiveRecorder(
                cfg, db, fanclub_id=1, card_id="88", title="t", url="http://x/a.m3u8", cancel=cancel
            )
            rec = rec_obj._register()

            fake_proc = mock.Mock()
            fake_proc.poll.return_value = 0
            fake_proc.wait.return_value = 0
            fake_proc.stderr = mock.Mock()
            fake_proc.stderr.__iter__ = lambda s: iter([])

            with mock.patch.object(L.subprocess, "Popen", return_value=fake_proc):
                rec_obj._run(rec)

            rows = db.list_live_recordings()
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0]["status"], "recording")
            fake_proc.stderr.close.assert_called()
        finally:
            db.close()

    def test_p1_7_watcher_disables_autorecord_on_missing_ffmpeg(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "notify": {"toast": False}}
            events: list[dict] = []

            class _Client:
                def iter_cards(self, fid, **kw):
                    return [{"id": 99, "media": {"isOnLive": True, "playbackUrl": "http://x/live.m3u8"}}]

            w = L.LiveWatcher(cfg, _Client(), db, on_event=events.append)
            w.auto_record = True
            with mock.patch.object(L, "find_ffmpeg", return_value=None):
                w.poll_once([{"id": 1, "name": "fc"}])
            self.assertFalse(w.auto_record)
            self.assertTrue(any(e.get("type") == "live_error" for e in events))
        finally:
            db.close()

    def test_p1_7_live_recorder_honors_legacy_live_via_proxy(self) -> None:
        cfg = {
            "_root": str(self._tmp),
            "media_dir": str(self._tmp / "media"),
            "ffmpeg_path": sys.executable,
            "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_live": False},
            "download": {"live_via_proxy": True},
        }
        r = L.LiveRecorder(cfg, None, fanclub_id=1, card_id="1", title="t", url="http://x/a.m3u8")
        self.assertEqual(r._proxy_modes(), [True, False])

    # -- P1-8 --------------------------------------------------------------
    def test_p1_8_corrupt_json_cookie_and_clear_on_fallback(self) -> None:
        cookie = self._tmp / "cookies.txt"
        cookie.write_text("{not valid json", encoding="utf-8")
        session_path = self._tmp / "session.json"
        cfg = {
            "cookies_path": str(cookie),
            "session_path": str(session_path),
            "fanicon_id": "u",
            "password": "p",
            "proxy": {},
            "download": {},
            "rate_limit_sec": 0,
        }
        client = FaniconClient(cfg)
        with self.assertRaises(ApiError):
            client.load_cookies_file(cookie)

        # Ensure stale cookies and csrf_token are cleared before falling back.
        client.session.cookies.set("stale", "1", domain="fanicon.net")
        client.csrf_token = "old-csrf"
        saw_clean_on_pw: list[bool] = []

        def _fake_pw(uid, pw):
            saw_clean_on_pw.append(len(client.session.cookies) == 0 and client.csrf_token is None)
            return {"id": 42, "name": "ok"}

        with mock.patch.object(client, "login_with_password", side_effect=_fake_pw):
            me = client.ensure_login()
        self.assertEqual(me["id"], 42)
        self.assertEqual(saw_clean_on_pw, [True])

    def test_p2_5_client_retries_transient_503(self) -> None:
        cfg = {"proxy": {}, "download": {"max_retries": 2}, "rate_limit_sec": 0}
        client = FaniconClient(cfg)
        r503 = mock.Mock(status_code=503, text="service unavailable")
        r200 = mock.Mock(status_code=200)
        r200.json.return_value = {"ok": 1, "user": {"id": 1}}

        with mock.patch.object(client.session, "request", side_effect=[r503, r200]) as mreq, mock.patch(
            "fanicon_archive.client.sleep_rate"
        ):
            out = client.get("/fan/users/me")
        self.assertEqual(out["user"]["id"], 1)
        self.assertEqual(mreq.call_count, 2)

    # -- P2-5 (media) ------------------------------------------------------
    def test_p2_5_media_striped_locks_and_404_fast_fail(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"max_retries": 3},
                "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_media": True},
            }
            store = MediaStore(cfg, db, requests.Session())
            for i in range(1000):
                store._dest_lock(self._tmp / f"f_{i}.jpg")
            self.assertEqual(len(store._dest_locks), 256)

            resp404 = requests.Response()
            resp404.status_code = 404
            err404 = requests.HTTPError("404 Not Found", response=resp404)

            with mock.patch.object(store, "_download_http", side_effect=err404) as mdl:
                res = store.download(
                    url="http://example.invalid/missing.jpg",
                    fanclub_id=1,
                    fanclub_name="fc",
                    source="timeline",
                    ref_id="1",
                    media_kind="image",
                    bucket="timeline",
                )
            self.assertIsNone(res)
            self.assertEqual(mdl.call_count, 1, "404 should fast-fail on first attempt")
        finally:
            db.close()

    def test_p2_5_cancel_during_retry_backoff_marks_skip(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cancel = CancelToken()
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"max_retries": 3},
                "proxy": {},
            }
            store = MediaStore(cfg, db, requests.Session(), cancel=cancel)

            def _fail_then_cancel(*args, **kwargs):
                threading.Timer(0.05, cancel.cancel).start()
                raise requests.ConnectionError("transient drop")

            with mock.patch.object(store, "_download_http", side_effect=_fail_then_cancel):
                with self.assertRaises(InterruptedError):
                    store.download(
                        url="http://example.invalid/retry.jpg",
                        fanclub_id=1,
                        fanclub_name="fc",
                        source="timeline",
                        ref_id="2",
                        media_kind="image",
                        bucket="timeline",
                    )
            row = db.fetchone("SELECT status, error FROM media_files WHERE ref_id='2'")
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "cancelled")
        finally:
            db.close()

    # -- P2-3 (icons cache) ------------------------------------------------
    def test_p2_3_theme_icons_cached_on_second_call(self) -> None:
        from gui.icons import ensure_theme_icons

        cache = self._tmp / "icons"
        first = ensure_theme_icons(cache, theme="dark")
        mtimes_before = {k: Path(v).stat().st_mtime_ns for k, v in first.items()}
        time.sleep(0.02)
        second = ensure_theme_icons(cache, theme="dark")
        mtimes_after = {k: Path(v).stat().st_mtime_ns for k, v in second.items()}
        self.assertEqual(first, second)
        self.assertEqual(mtimes_before, mtimes_after)


if __name__ == "__main__":
    unittest.main()
