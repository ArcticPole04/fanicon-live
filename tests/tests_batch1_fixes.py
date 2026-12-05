"""Regression tests for Batch 1 code-review fixes (P0-1..3, P1-1..4, P1-6).

Run either way:
    python tests_batch1_fixes.py
    python -m unittest tests_batch1_fixes -v
"""

from __future__ import annotations

import http.server
import inspect
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import requests

TESTS_DIR = Path(__file__).resolve().parent.parent / "tests"
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive.cancel import CancelToken
from fanicon_archive.client import FaniconClient
from fanicon_archive.config import _simple_yaml_load_v2, _strip_comment, load_config, save_config
from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer
from fanicon_archive.util import MIN_MP4_BYTES


class TestBatch1Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_b1_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- P0-1 --------------------------------------------------------------
    def test_p0_1_interrupted_live_is_retryable(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            rec_id = db.start_live_recording(
                fanclub_id=1, card_id="101", title="live", url="http://x/a.m3u8", url_fp="fp1"
            )
            self.assertTrue(db.live_already_recorded("101"))
            fixed = db.mark_live_interrupted()
            self.assertEqual(fixed, 1)
            # Interrupted -> 'partial' must NOT block re-recording.
            self.assertFalse(db.live_already_recorded("101"))

            # A completed recording still blocks duplicates.
            rec_id2 = db.start_live_recording(
                fanclub_id=1, card_id="102", title="done", url="http://x/b.m3u8", url_fp="fp2"
            )
            db.finish_live_recording(rec_id2, status="completed", bytes=123456)
            self.assertTrue(db.live_already_recorded("102"))
            self.assertGreater(rec_id, 0)
        finally:
            db.close()

    # -- P0-2 --------------------------------------------------------------
    def test_p0_2_zero_max_mb_and_rate_limit_preserved(self) -> None:
        cfg_path = self._tmp / "config.yaml"
        cfg_path.write_text(
            "logging:\n  keep_sessions: 12\n  max_mb: 0\nrate_limit_sec: 0\n",
            encoding="utf-8",
        )
        loaded = load_config(cfg_path, root=self._tmp)
        self.assertEqual(loaded["logging"]["keep_sessions"], 12)
        self.assertEqual(loaded["logging"]["max_mb"], 0)
        self.assertEqual(loaded["rate_limit_sec"], 0.0)
        self.assertEqual(FaniconClient(loaded).rate, 0.0)

        save_config(loaded, cfg_path)
        text = cfg_path.read_text(encoding="utf-8")
        self.assertIn("max_mb: 0", text)
        self.assertIn("rate_limit_sec: 0.0", text)

        reloaded = load_config(cfg_path, root=self._tmp)
        self.assertEqual(reloaded["logging"]["max_mb"], 0)
        self.assertEqual(reloaded["rate_limit_sec"], 0.0)

        # Negative values still clamp to 0; missing values still get defaults.
        cfg_path.write_text("logging:\n  max_mb: -3\n", encoding="utf-8")
        clamped = load_config(cfg_path, root=self._tmp)
        self.assertEqual(clamped["logging"]["max_mb"], 0)
        self.assertEqual(clamped["rate_limit_sec"], 0.35)

    # -- P0-3 --------------------------------------------------------------
    def test_p0_3_login_ok_defers_communities_until_worker_finished(self) -> None:
        from gui.main_window import MainWindow

        src_ok = inspect.getsource(MainWindow._on_login_ok)
        src_bind = inspect.getsource(MainWindow._bind_worker)
        self.assertNotIn("self.on_refresh_communities()", src_ok)
        self.assertIn("self._next_after_worker = self.on_refresh_communities", src_ok)
        self.assertIn("self._next_after_worker", src_bind)

    # -- P1-1 --------------------------------------------------------------
    def test_p1_1_short_mp4_threshold_consistent(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {},
                "proxy": {},
            }
            store = MediaStore(cfg, db, requests.Session())
            mp4 = self._tmp / "media" / "short.mp4"
            mp4.parent.mkdir(parents=True, exist_ok=True)
            mp4.write_bytes(b"\x00" * (MIN_MP4_BYTES + 1000))
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="9",
                url="http://x/a.m3u8",
                url_fp="fp9",
                media_kind="live",
                local_path="media/short.mp4",
                status="ok",
            )
            self.assertTrue(store._is_complete_file(mp4))
            self.assertTrue(db.media_done("fp9", "timeline", "9"))

            tiny = self._tmp / "media" / "tiny.mp4"
            tiny.write_bytes(b"\x00" * (MIN_MP4_BYTES - 1))
            self.assertFalse(store._is_complete_file(tiny))
        finally:
            db.close()

    # -- P1-2 --------------------------------------------------------------
    def test_p1_2_http_206_mismatched_start_offset_restarts_cleanly(self) -> None:
        payload = b"0123456789ABCDEF" * 64  # 1024 bytes
        calls: list[str] = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                rng = self.headers.get("Range")
                calls.append(rng or "FULL")
                if rng:
                    # Broken server: returns 206 with start=0 instead of requested offset!
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes 0-{len(payload) - 1}/{len(payload)}")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"timeout_sec": 10, "max_retries": 1},
                "proxy": {},
            }
            store = MediaStore(cfg, db, requests.Session())
            dest = self._tmp / "media" / "file.bin"
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".bin.part")
            part.write_bytes(payload[:200])

            url = f"http://127.0.0.1:{srv.server_address[1]}/file.bin"
            out = store._download_http(url, dest, use_proxy=False)
            self.assertEqual(out.read_bytes(), payload)
            self.assertEqual(calls, ["bytes=200-", "FULL"])
        finally:
            srv.shutdown()
            srv.server_close()
            db.close()

    # -- P1-3 --------------------------------------------------------------
    def test_p1_3_cancel_stops_group_chat_and_talk_mid_scan(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cancel = CancelToken()
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "sync": {}, "download": {}}
            store = MediaStore(cfg, db, requests.Session(), cancel=cancel)

            class _FakeClient:
                def iter_group_chat(self, fid, **kw):
                    yield {"id": "1", "type": 0}
                    cancel.cancel()
                    yield {"id": "2", "type": 0}

                def find_talk_thread(self, fid, oid):
                    return {"id": "t1"}

                def iter_talk_messages(self, mid, **kw):
                    yield {"id": "10", "type": 0}
                    cancel.cancel()
                    yield {"id": "11", "type": 0}

            syncer = Syncer(cfg, _FakeClient(), db, store, cancel=cancel)
            fc = {"id": 1, "name": "fc1", "owners": [{"id": 7}]}

            with self.assertRaises(InterruptedError):
                syncer._sync_group_chat(fc)

            cancel2 = CancelToken()
            store2 = MediaStore(cfg, db, requests.Session(), cancel=cancel2)
            client2 = _FakeClient()

            def _talk_iter(mid, **kw):
                yield {"id": "10", "type": 0}
                cancel2.cancel()
                yield {"id": "11", "type": 0}

            client2.iter_talk_messages = _talk_iter  # type: ignore[assignment]
            syncer2 = Syncer(cfg, client2, db, store2, cancel=cancel2)
            with self.assertRaises(InterruptedError):
                syncer2._sync_talk(fc)
        finally:
            db.close()

    # -- P1-4 --------------------------------------------------------------
    def test_p1_4_ffprobe_uses_hidden_kwargs(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "download": {}, "proxy": {}}
            store = MediaStore(cfg, db, requests.Session())
            sample = self._tmp / "sample.mp4"
            sample.write_bytes(b"fake")

            captured_kw: dict = {}

            def _fake_run(cmd, **kw):
                captured_kw.update(kw)
                return mock.Mock(returncode=0, stdout="12.3\n", stderr="")

            with mock.patch.object(store, "_ffprobe_path", return_value="ffprobe"), mock.patch(
                "fanicon_archive.media.subprocess.run", side_effect=_fake_run
            ):
                ok, _ = store.decodes_cleanly(sample)
            self.assertTrue(ok)
            if sys.platform.startswith("win"):
                self.assertIn("creationflags", captured_kw)
        finally:
            db.close()

    # -- P1-6 --------------------------------------------------------------
    def test_p1_6_fallback_yaml_escaped_quotes_and_hash(self) -> None:
        raw = 'password: "abc\\" # not a comment" # trailing comment'
        self.assertEqual(_strip_comment(raw).rstrip(), 'password: "abc\\" # not a comment"')

        parsed = _simple_yaml_load_v2(
            'password: "abc\\" # not a comment" # real comment\n'
            'path: "C:\\\\dir\\\\file"\n'
            "sq: 'it''s # fine' # trailing\n"
        )
        self.assertEqual(parsed["password"], 'abc" # not a comment')
        self.assertEqual(parsed["path"], r"C:\dir\file")
        self.assertEqual(parsed["sq"], "it's # fine")


if __name__ == "__main__":
    unittest.main()
