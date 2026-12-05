"""Regression tests for Features 1 + 2 + 3:
  1. Failed media one-click retry (batch & single)
  2. Live partial recording one-click MP4 merge + realtime size/duration
  3. Proxy connectivity probe + LiveWatcher auth-expiry alerting

Run either way:
    python tests_features_123.py
    python -m unittest tests_features_123 -v
"""

from __future__ import annotations

import http.server
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from fanicon_archive.client import ApiError, is_auth_error, probe_connectivity
from fanicon_archive.db import Database
from fanicon_archive import live as L
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer, _bucket_for
from fanicon_archive.util import url_fingerprint


class TestFeatures123(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_f123_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- Feature 1: Failed media retry -------------------------------------
    def test_f1_retry_failed_media_end_to_end(self) -> None:
        body = b"\x89PNG\r\n\x1a\n" + b"A" * 4096

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/ok.png":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})
            db.upsert_card({"id": 900, "mediaType": 2, "createdAt": "2026-11-15T10:00:00Z"}, 1001)
            ok_url = f"{base}/ok.png"
            miss_url = f"{base}/missing.png"
            id_ok = db.upsert_media(
                source="timeline",
                fanclub_id=1001,
                ref_id="900",
                url=ok_url,
                url_fp=url_fingerprint(ok_url),
                media_kind="image",
                status="fail",
                error="timeout",
            )
            id_404 = db.upsert_media(
                source="timeline",
                fanclub_id=1001,
                ref_id="901",
                url=miss_url,
                url_fp=url_fingerprint(miss_url),
                media_kind="image",
                status="fail",
                error="404",
            )
            self.assertEqual(_bucket_for("timeline", "live"), "live")
            self.assertEqual(_bucket_for("group_chat", "image"), "group_chat")

            failed_single = db.list_failed_media(media_ids=[id_ok])
            self.assertEqual(len(failed_single), 1)
            self.assertEqual(failed_single[0]["fanclub_name"], "SampleClub")
            self.assertEqual(failed_single[0]["ref_created_at"], "2026-11-15T10:00:00Z")

            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"max_retries": 1, "timeout_sec": 5},
                "proxy": {},
            }
            store = MediaStore(cfg, db, requests.Session())
            syncer = Syncer(cfg, None, db, store)  # type: ignore[arg-type]

            # Batch retry both -> 1 succeeds (into 2026/11), 1 remains fail.
            res = syncer.retry_failed_media()
            self.assertEqual(res, {"total": 2, "ok": 1, "fail": 1, "skip": 0})
            row_ok = db.fetchone("SELECT status, local_path FROM media_files WHERE id=?", (id_ok,))
            self.assertEqual(row_ok["status"], "ok")
            self.assertIn("2026", row_ok["local_path"])
            self.assertIn("11", row_ok["local_path"])
            row_404 = db.fetchone("SELECT status FROM media_files WHERE id=?", (id_404,))
            self.assertEqual(row_404["status"], "fail")
        finally:
            srv.shutdown()
            srv.server_close()
            db.close()

    # -- Feature 2: Live partial merge & realtime recording stats ----------
    def test_f2_register_stores_parts_dir_and_merge_live_parts(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "ffmpeg_path": sys.executable,
                "proxy": {},
            }
            rec_obj = L.LiveRecorder(cfg, db, fanclub_id=7, card_id="55", title="Live Show", url="http://x/a.m3u8")
            rec = rec_obj._register()

            rows = db.list_live_recordings()
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0]["local_path"], "")

            # Create TS parts in parts_dir and mark interrupted -> 'partial'.
            rec_obj.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec_obj.parts_dir / "part_0000.ts").write_bytes(b"T" * 15000)
            (rec_obj.parts_dir / "part_0001.ts").write_bytes(b"S" * 15000)
            db.conn.execute("UPDATE live_recordings SET owner_pid=999999, owner_token='crashed-proc'")
            db.conn.commit()
            db.mark_live_interrupted()

            partial_row = db.list_live_recordings()[0]
            self.assertEqual(partial_row["status"], "partial")
            found = L.find_parts_dir_for_recording(cfg, partial_row)
            self.assertEqual(found, rec_obj.parts_dir.resolve())

            # Also verify legacy fallback when local_path is empty.
            legacy_row = dict(partial_row, local_path="")
            self.assertEqual(L.find_parts_dir_for_recording(cfg, legacy_row), rec_obj.parts_dir.resolve())

            def _fake_concat(ffmpeg, parts, parts_dir, out, *, min_bytes=200 * 1024, cancel=None):
                out.write_bytes(b"M" * 28000)
                return out

            with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat):
                merged = L.merge_live_parts(cfg, db, partial_row)

            self.assertTrue(merged.exists())
            self.assertFalse(rec_obj.parts_dir.exists(), "empty parts_dir removed after merge")
            after = db.list_live_recordings()[0]
            self.assertEqual(after["status"], "completed")
            self.assertEqual(after["bytes"], 28000)
            self.assertGreater(rec.rec_id, 0)
        finally:
            db.close()

    def test_f2_live_tab_shows_realtime_size_and_enables_merge_for_partial(self) -> None:
        from gui.live_tab import LiveTab

        db_path = self._tmp / "sqlite.db"
        db = Database(db_path, tool_root=self._tmp)
        try:
            parts_dir = self._tmp / "media" / "_live" / "1-10-20261205-010000"
            parts_dir.mkdir(parents=True, exist_ok=True)
            (parts_dir / "part_0000.ts").write_bytes(b"X" * (1024 * 50))
            db.start_live_recording(
                fanclub_id=1,
                card_id="10",
                title="on air",
                url="http://x/1.m3u8",
                url_fp="fp1",
                local_path="media/_live/1-10-20261205-010000",
            )
            rid2 = db.start_live_recording(
                fanclub_id=1,
                card_id="11",
                title="interrupted",
                url="http://x/2.m3u8",
                url_fp="fp2",
                local_path="media/_live/1-11-20261205-010000",
            )
            db.finish_live_recording(rid2, status="partial", local_path="media/_live/1-11-20261205-010000", bytes=4096)
        finally:
            db.close()

        class _Owner:
            root = self._tmp
            cfg = {"_root": str(self._tmp), "db_path": str(db_path), "media_dir": str(self._tmp / "media")}

            def _set_status(self, s: str) -> None:
                pass

        # Create a real QWidget owner so LiveTab(owner) accepts QWidget parent.
        from PySide6.QtWidgets import QWidget

        owner = QWidget()
        owner.root = self._tmp  # type: ignore[attr-defined]
        owner.cfg = _Owner.cfg  # type: ignore[attr-defined]
        owner._set_status = lambda s: None  # type: ignore[attr-defined]
        tab = LiveTab(owner)
        try:
            tab.refresh_table(force=True)
            # Row 0 is newest (id=2, partial); Row 1 is id=1 (recording).
            self.assertEqual(tab.tbl.rowCount(), 2)
            # Row 1 (recording) displays live 50.0 KB size from parts_dir.
            self.assertIn("50.0 KB", tab.tbl.item(1, 3).text())
            # Selecting partial row enables merge button; selecting recording disables it.
            tab.tbl.setCurrentCell(0, 0)
            tab._sync_merge_btn()
            self.assertTrue(tab.btn_merge_partial.isEnabled())
            tab.tbl.setCurrentCell(1, 0)
            tab._sync_merge_btn()
            self.assertFalse(tab.btn_merge_partial.isEnabled())
        finally:
            tab.shutdown()
            owner.close()
            owner.deleteLater()
            self._app.processEvents()

    # -- Feature 3: Auth-expiry alert & connectivity probe -----------------
    def test_f3_auth_error_detection_and_watcher_dedup_alert(self) -> None:
        self.assertTrue(is_auth_error(ApiError("未登录或会话失效", code="-401")))
        self.assertTrue(is_auth_error(ApiError("Authentication required", code=401)))
        self.assertFalse(is_auth_error(ApiError("HTTP 503: busy", code=503)))

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "notify": {"toast": False}}
            events: list[dict] = []
            mode = {"fail_auth": True}

            class _Client:
                def iter_cards(self, fid, **kw):
                    if mode["fail_auth"]:
                        raise ApiError("未登录或会话失效", code="-401")
                    return []

            w = L.LiveWatcher(cfg, _Client(), db, on_event=events.append)
            with mock.patch.object(L, "notify") as mnotify:
                # 1st auth error: tolerated (no alert yet)
                w.poll_once([{"id": 1, "name": "fc"}])
                self.assertEqual(mnotify.call_count, 0)
                # 2nd consecutive auth error: alerts ONCE
                w.poll_once([{"id": 1, "name": "fc"}])
                self.assertEqual(mnotify.call_count, 1)
                self.assertEqual(len([e for e in events if e.get("type") == "auth_expired"]), 1)
                # 3rd consecutive auth error: deduplicated, does NOT spam
                w.poll_once([{"id": 1, "name": "fc"}])
                self.assertEqual(mnotify.call_count, 1)
                # Recovery resets alert flag
                mode["fail_auth"] = False
                w.poll_once([{"id": 1, "name": "fc"}])
                self.assertFalse(w._auth_alerted)
                # Subsequent expiry can alert again
                mode["fail_auth"] = True
                w.poll_once([{"id": 1, "name": "fc"}])
                w.poll_once([{"id": 1, "name": "fc"}])
                self.assertEqual(mnotify.call_count, 2)
        finally:
            db.close()

    def test_f3_probe_connectivity_direct(self) -> None:
        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch("fanicon_archive.client.BASE", f"http://127.0.0.1:{srv.server_address[1]}"):
                res = probe_connectivity({"proxy": {"enabled": False}}, timeout=5.0)
            self.assertEqual(res["route"], "direct")
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], 200)
            self.assertIsNone(res["direct_ok"])

            # Cancelled probe short-circuits immediately
            ev = threading.Event()
            ev.set()
            res_c = probe_connectivity({"proxy": {"enabled": False}}, timeout=5.0, cancel_ev=ev)
            self.assertFalse(res_c["ok"])
            self.assertEqual(res_c["error"], "已取消")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_f2_dotted_title_and_safety_guards_on_merge(self) -> None:
        live_root = self._tmp / "media" / "_live"
        live_root.mkdir(parents=True, exist_ok=True)
        out = L._unique_live_out_path(live_root, "2026.12.05 Vol.2", "999")
        self.assertEqual(out.name, "2026.12.05 Vol.2-999.mp4")

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "ffmpeg_path": sys.executable,
                "proxy": {},
            }
            # Active 'recording' row must be refused by merge_live_parts
            pdir_active = live_root / "1-55-20261205-010000"
            pdir_active.mkdir(parents=True, exist_ok=True)
            (pdir_active / "part_0000.ts").write_bytes(b"A" * 5000)
            rid_active = db.start_live_recording(
                fanclub_id=1,
                card_id="55",
                title="live",
                url="http://x/1.m3u8",
                url_fp="fp1",
                local_path="media/_live/1-55-20261205-010000",
            )
            with self.assertRaises(L.LiveError):
                L.merge_live_parts(cfg, db, {"id": rid_active, "status": "partial"})

            # Legacy partial row (empty local_path) must NOT steal active recording's parts_dir
            rid_old = db.start_live_recording(
                fanclub_id=1, card_id="55", title="old", url="http://x/old.m3u8", url_fp="fp0", local_path=""
            )
            db.finish_live_recording(rid_old, status="partial", local_path="", bytes=0, finished_at=1_700_000_500)
            old_row = dict(db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rid_old,)))
            self.assertIsNone(L.find_parts_dir_for_recording(cfg, old_row, db=db))

            # Preserves original finished_at on successful partial merge
            pdir_part = live_root / "1-66-20261201-010000"
            pdir_part.mkdir(parents=True, exist_ok=True)
            (pdir_part / "part_0000.ts").write_bytes(b"B" * 5000)
            rid_p = db.start_live_recording(
                fanclub_id=1,
                card_id="66",
                title="Vol.1",
                url="http://x/2.m3u8",
                url_fp="fp2",
                local_path="media/_live/1-66-20261201-010000",
            )
            db.finish_live_recording(
                rid_p,
                status="partial",
                local_path="media/_live/1-66-20261201-010000",
                bytes=5000,
                finished_at=1_700_000_999,
            )
            row_p = dict(db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rid_p,)))

            def _fake_concat(ffmpeg, parts, parts_dir, out_p, *, min_bytes=200 * 1024, cancel=None):
                out_p.write_bytes(b"M" * 4000)
                return out_p

            with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat):
                merged = L.merge_live_parts(cfg, db, row_p)
            self.assertEqual(merged.name, "Vol.1-66.mp4")
            after = dict(db.fetchone("SELECT * FROM live_recordings WHERE id=?", (rid_p,)))
            self.assertEqual(after["finished_at"], 1_700_000_999)
        finally:
            db.close()

    def test_f1_cancel_retry_keeps_rows_failed(self) -> None:
        from fanicon_archive.cancel import CancelToken

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            url = "http://example.invalid/a.png"
            mid = db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="1",
                url=url,
                url_fp=url_fingerprint(url),
                media_kind="image",
                status="fail",
                error="net err",
            )
            cancel = CancelToken()
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "download": {}, "proxy": {}}
            store = MediaStore(cfg, db, requests.Session(), cancel=cancel)
            syncer = Syncer(cfg, None, db, store, cancel=cancel)  # type: ignore[arg-type]

            def _cancel_mid_download(*args, **kwargs):
                cancel.cancel()
                raise InterruptedError("用户取消")

            with mock.patch.object(store, "_download_http", side_effect=_cancel_mid_download):
                with self.assertRaises(InterruptedError):
                    syncer.retry_failed_media(media_ids=[mid])

            row = db.fetchone("SELECT status FROM media_files WHERE id=?", (mid,))
            self.assertEqual(row["status"], "fail", "cancelled retry must stay 'fail' so it remains retryable")
        finally:
            db.close()

    def test_f1_retry_avoids_overwriting_existing_ok_sibling(self) -> None:
        body = b"\x89PNG\r\n\x1a\n" + b"B" * 4096

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "SampleClub", {"id": 1, "name": "SampleClub"})
            db.upsert_card({"id": 901, "mediaType": 2, "createdAt": "2026-11-15T10:00:00Z"}, 1)
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"workers": 1, "max_retries": 1, "timeout_sec": 5},
                "proxy": {"enabled": False},
            }
            store = MediaStore(cfg, db, requests.Session())
            # Existing 'ok' row owns the base path 901_ok.png
            ok_url = f"http://127.0.0.1:{port}/a/ok.png"
            existing = store.target_path(
                fanclub_name="SampleClub",
                bucket="timeline",
                created_at="2026-11-15T10:00:00Z",
                url=ok_url,
                ref_id="901",
                index=None,
            )
            existing.parent.mkdir(parents=True, exist_ok=True)
            existing.write_bytes(b"KEEP_ME_ORIGINAL")
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="901",
                url=ok_url,
                url_fp=url_fingerprint(ok_url),
                media_kind="image",
                local_path=store._store_path(existing),
                status="ok",
            )
            # Failed sibling with a different URL path but the same basename ok.png
            fail_url = f"http://127.0.0.1:{port}/b/ok.png"
            mid_fail = db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="901",
                url=fail_url,
                url_fp=url_fingerprint(fail_url),
                media_kind="image",
                status="fail",
                error="timeout",
            )
            syncer = Syncer(cfg, None, db, store)  # type: ignore[arg-type]
            res = syncer.retry_failed_media(media_ids=[mid_fail])
            self.assertEqual(res["ok"], 1)
            # Original 'ok' file must remain untouched
            self.assertEqual(existing.read_bytes(), b"KEEP_ME_ORIGINAL")
            row_fail = db.fetchone("SELECT local_path, status FROM media_files WHERE id=?", (mid_fail,))
            self.assertEqual(row_fail["status"], "ok")
            self.assertNotEqual(store._abs_path(row_fail["local_path"]).resolve(), existing.resolve())
        finally:
            db.close()
            srv.shutdown()
            srv.server_close()

    def test_f2_concat_cancel_waits_before_unlink(self) -> None:
        from fanicon_archive.cancel import CancelToken

        pdir = self._tmp / "parts"
        pdir.mkdir(parents=True, exist_ok=True)
        part = pdir / "part_0000.ts"
        part.write_bytes(b"T" * 1024)
        out_p = self._tmp / "out.mp4"
        tmp_p = out_p.with_suffix(".part.mp4")

        events: list[str] = []
        spawned = [False]
        cancel = CancelToken()

        class _FakeProc:
            returncode = -15

            def __init__(self) -> None:
                self.stderr = None
                self._exited = False
                spawned[0] = True
                tmp_p.write_bytes(b"partial")

            def poll(self):
                if not self._exited:
                    cancel.cancel()
                    return None
                return self.returncode

            def terminate(self) -> None:
                events.append("terminate")

            def wait(self, timeout=None):
                events.append("wait")
                self._exited = True
                return self.returncode

            def kill(self) -> None:
                events.append("kill")

        orig_unlink = Path.unlink

        def _spy_unlink(self_path, *args, **kwargs):
            if spawned[0] and self_path == tmp_p:
                events.append("unlink")
            return orig_unlink(self_path, *args, **kwargs)

        with (
            mock.patch.object(L.subprocess, "Popen", side_effect=lambda *a, **kw: _FakeProc()),
            mock.patch.object(Path, "unlink", _spy_unlink),
        ):
            with self.assertRaises(InterruptedError):
                L._concat_ts_to_mp4("ffmpeg", [part], pdir, out_p, cancel=cancel)

        self.assertIn("wait", events)
        self.assertIn("unlink", events)
        self.assertLess(events.index("wait"), events.index("unlink"), "must wait for ffmpeg exit before unlinking tmp")

    def test_f3_proxy_worker_closes_late_session_on_cancel(self) -> None:
        from gui.workers import ProxyTestWorker

        w = ProxyTestWorker({"proxy": {"enabled": False}})
        w.request_cancel()
        closed = []

        class _DummySession:
            def close(self) -> None:
                closed.append(True)

        w._set_session(_DummySession())
        self.assertEqual(len(closed), 1)
        self.assertIsNone(w._active_session)


if __name__ == "__main__":
    unittest.main()
