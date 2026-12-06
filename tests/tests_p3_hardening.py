"""Regression tests for P3 Batch A (TASK-015, TASK-016, TASK-017, TASK-021):
  - FaniconClient direct sets session.trust_env=False & 429 Retry-After clamping
  - LiveWatcher reloads session.json on 401 and retries empty fanclubs on 60s cadence
  - Atomic config write & numeric password leading-zero round-trip preservation
  - Safe force-relogin preserves existing session.json when new login fails
  - HTTP resume sends If-Range/ETag validator and target_path disambiguates >40-char stems
  - Doctor flags 0-byte media_files 'ok' rows and missing/0-byte completed live_recordings MP4s
  - config.example.yaml aligns with config.py proxy defaults & LiveTab syncs from cfg

Run either way:
    python tests/tests_p3_hardening.py
    python -m unittest tests_p3_hardening -v
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QWidget

from fanicon_archive.cancel import CancelToken
from fanicon_archive.client import ApiError, FaniconClient
from fanicon_archive.config import load_config, save_config
from fanicon_archive.db import Database
from fanicon_archive.doctor import scan_archive_health
from fanicon_archive.live import LiveWatcher
from fanicon_archive.media import MediaStore
from fanicon_archive.util import url_fingerprint
from gui.live_tab import LiveTab


class _EtagHandler(BaseHTTPRequestHandler):
    etag_value = '"v1"'
    payload = b"0123456789ABCDEF"
    seen_if_range: list[str | None] = []

    def do_GET(self) -> None:  # noqa: N802
        rng = self.headers.get("Range")
        ifr = self.headers.get("If-Range")
        self.seen_if_range.append(ifr)
        if rng and ifr == self.etag_value and rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0] or 0)
            part = self.payload[start:]
            self.send_response(206)
            self.send_header("ETag", self.etag_value)
            self.send_header("Content-Range", f"bytes {start}-{len(self.payload) - 1}/{len(self.payload)}")
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            self.wfile.write(part)
            return
        self.send_response(200)
        self.send_header("ETag", self.etag_value)
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


class TestP3Hardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p3a_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_client_direct_sets_trust_env_false_and_429_respects_retry_after(self) -> None:
        cl = FaniconClient({"proxy": {"enabled": False}, "download": {"max_retries": 2}, "rate_limit_sec": 0})
        self.assertFalse(cl.session.trust_env)

        r429 = mock.Mock(status_code=429, headers={"Retry-After": "7"}, text="rate limited")
        r200 = mock.Mock(status_code=200, headers={}, text='{"ok": 1}')
        r200.json.return_value = {"ok": 1}

        slept: list[float] = []
        tok = CancelToken()

        def _fake_wait(t: float) -> bool:
            slept.append(t)
            return False

        cl.cancel = tok
        with (
            mock.patch.object(cl.session, "request", side_effect=[r429, r200]),
            mock.patch.object(tok, "wait", side_effect=_fake_wait),
        ):
            res = cl.get("/fan/users/me")
        self.assertEqual(res["ok"], 1)
        self.assertEqual(slept, [7.0])

    def test_watcher_401_reloads_session_and_empty_fanclubs_retries_60s(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            sess_path = self._tmp / "session.json"
            sess_path.write_text('{"cookies":{"sid":"new"},"csrf_token":"tok"}', encoding="utf-8")
            client = FaniconClient({"session_path": str(sess_path), "proxy": {"enabled": False}})
            w = LiveWatcher(
                {"session_path": str(sess_path), "live": {"poll_seconds": 30}, "notify": {"toast": False}},
                client,
                db,
            )
            with mock.patch.object(client, "load_session", wraps=client.load_session) as spy_load:
                w._record_api_error(ApiError("unauthorized", code=401))
                spy_load.assert_called_once_with(sess_path)
            self.assertEqual(w._consec_auth_errors, 1)

            # Empty fanclubs list should trigger refresh around 60s (cycle 2 for 30s poll)
            calls = {"n": 0}

            def _fake_fanclubs():
                calls["n"] += 1
                if calls["n"] >= 3:
                    w.cancel.cancel()
                    return [{"id": 1, "name": "FC1"}]
                return []

            with (
                mock.patch.object(w, "fanclubs", side_effect=_fake_fanclubs),
                mock.patch.object(w.cancel, "wait", return_value=False),
            ):
                w.run()
            self.assertGreaterEqual(calls["n"], 3)
        finally:
            db.close()

    def test_config_atomic_write_and_numeric_password_preserves_leading_zeros(self) -> None:
        cfg_path = self._tmp / "config.yaml"
        cfg = {
            "_config_path": cfg_path,
            "_root": self._tmp,
            "fanicon_id": "00789",
            "password": "001234",
            "proxy": {"enabled": False, "url": "", "for_api": True, "for_media": False, "for_live": False},
        }
        save_config(cfg, cfg_path)
        loaded = load_config(cfg_path, root=self._tmp)
        self.assertEqual(loaded["fanicon_id"], "00789")
        self.assertEqual(loaded["password"], "001234")
        self.assertIsInstance(loaded["password"], str)

    def test_force_login_failure_preserves_existing_session_json(self) -> None:
        sess_path = self._tmp / "session.json"
        original = {"cookies": {"sid": "valid-old"}, "csrf_token": "old-csrf"}
        sess_path.write_text(json.dumps(original), encoding="utf-8")

        cl = FaniconClient({"session_path": str(sess_path), "fanicon_id": "u", "password": "bad"})
        with mock.patch.object(cl, "login_with_password", side_effect=ApiError("bad credentials", code=401)):
            with self.assertRaises(ApiError):
                cl.ensure_login(ignore_saved_session=True)
        self.assertTrue(sess_path.exists())
        self.assertEqual(json.loads(sess_path.read_text(encoding="utf-8")), original)

    def test_http_resume_if_range_restarts_on_etag_change_and_long_stem_disambiguates(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        _EtagHandler.seen_if_range.clear()
        _EtagHandler.etag_value = '"v1"'
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _EtagHandler)
        import threading

        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        port = srv.server_address[1]
        try:
            store = MediaStore({"media_dir": str(self._tmp / "media"), "_root": str(self._tmp)}, db, requests.Session())
            # Long stem (>40 chars) disambiguation
            p1 = store.target_path(
                fanclub_name="fc",
                bucket="timeline",
                created_at=None,
                url="https://cdn.example.invalid/a/" + ("x" * 50) + ".jpg?v=1",
                ref_id="1",
            )
            p2 = store.target_path(
                fanclub_name="fc",
                bucket="timeline",
                created_at=None,
                url="https://cdn.example.invalid/b/" + ("x" * 50) + ".jpg?v=2",
                ref_id="1",
            )
            self.assertNotEqual(p1, p2)

            # Seed stale .part + .etag ("v0") while server now serves "v1"
            dest = self._tmp / "media" / "fc" / "timeline" / "2026" / "12" / "item.bin"
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(".bin.part")
            part.write_bytes(b"OLD_")
            part.with_name(part.name + ".etag").write_text('"v0"', encoding="utf-8")

            out = store._download_http(f"http://127.0.0.1:{port}/item.bin", dest, use_proxy=False)
            self.assertEqual(out.read_bytes(), _EtagHandler.payload)
            self.assertIn('"v0"', _EtagHandler.seen_if_range)
            self.assertFalse(part.with_name(part.name + ".etag").exists())
        finally:
            srv.shutdown()
            srv.server_close()
            db.close()

    def test_doctor_flags_zero_byte_media_and_missing_completed_live_mp4(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            media_dir = self._tmp / "media"
            zero_file = media_dir / "fc" / "timeline" / "zero.jpg"
            zero_file.parent.mkdir(parents=True, exist_ok=True)
            zero_file.write_bytes(b"")
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="10",
                url="https://example.invalid/zero.jpg",
                url_fp=url_fingerprint("https://example.invalid/zero.jpg"),
                media_kind="image",
                local_path="media/fc/timeline/zero.jpg",
                status="ok",
            )
            rid = db.start_live_recording(
                fanclub_id=1,
                card_id="live-9",
                title="Missing MP4",
                url="https://example.invalid/live.m3u8",
                url_fp="fp-l9",
            )
            db.finish_live_recording(rid, status="completed", local_path="media/_live/missing.mp4", bytes=1024)

            rep = scan_archive_health(db, {"_root": str(self._tmp), "media_dir": str(media_dir)})
            self.assertEqual(len(rep.missing), 1)
            self.assertEqual(rep.missing[0].local_path, "media/fc/timeline/zero.jpg")
            self.assertEqual(len(rep.missing_live), 1)
            self.assertEqual(rep.missing_live[0]["local_path"], "media/_live/missing.mp4")
        finally:
            db.close()

    def test_config_example_aligns_with_config_defaults_and_live_tab_sync(self) -> None:
        ex_path = ROOT / "config.example.yaml"
        ex_cfg = load_config(ex_path, root=ROOT)
        self.assertFalse(ex_cfg["proxy"]["for_media"])
        self.assertFalse(ex_cfg["proxy"]["for_live"])

        class _Owner(QWidget):
            def __init__(self, root: Path) -> None:
                super().__init__()
                self.root = root
                self.cfg = {"db_path": root / "sqlite.db"}

            def _set_status(self, s):
                return None

        owner = _Owner(self._tmp)
        tab = LiveTab(owner)
        try:
            tab.sync_from_cfg({"live": {"poll_seconds": 45, "auto_record": False}, "notify": {"toast": False}})
            self.assertEqual(tab.sp_interval.value(), 45)
            self.assertFalse(tab.chk_auto_record.isChecked())
            self.assertFalse(tab.chk_toast.isChecked())
        finally:
            tab.shutdown()
            owner.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
