"""Offline regression guard tests for Phase 1 safety, redaction, and live coverage.

Covers:
  1. Unified URL/text redaction across live/media/client/aria2 (proxy credentials
     including '@' in userinfo, Discord/Slack/Telegram webhooks, signed CDN/IVS
     query params, auth headers, UTF-8 ffmpeg stderr) with positive assertions.
  2. Cross-origin isolation: MediaStore downloads never forward fanicon.net cookies
     or auth headers (Authorization / X-CSRF-Token / Cookie) to third-party hosts.
  3. Session preservation: failed login (including guest cookies from /web/signin),
     invalid cookies.txt, or empty cookie jars never clobber existing session.json
     files (including unreadable DPAPI files) or create empty session files.
  4. Orthogonal live coverage (UNKNOWN / PARTIAL / PROVEN): playable MP4 or bare
     EOF never claims full-broadcast coverage without tight tz-aware start proof,
     end verification, first-attempt, contiguous parts, and positive finite duration;
     manual partial merge preserves stop_reason and marks coverage='partial'.
  5. Schema v1 -> v2 migration with WAL backup and LiveTab coverage column/tooltip UI.
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

import fanicon_archive.live as L  # noqa: E402
from fanicon_archive.aria2 import _redact_text as aria2_redact_text  # noqa: E402
from fanicon_archive.client import ApiError, FaniconClient, probe_connectivity  # noqa: E402
from fanicon_archive.db import CURRENT_SCHEMA_VERSION, Database  # noqa: E402
from fanicon_archive.media import MediaStore  # noqa: E402
from fanicon_archive.util import redact_text, redact_url  # noqa: E402
from gui.live_tab import LiveTab  # noqa: E402


class _DummyProc:
    def __init__(self, *, rc: int = 0, stderr_text: str = "", stderr_bytes: bytes | None = None):
        self.returncode: int | None = rc
        self.pid = 98765
        self.stdin = io.StringIO()
        self.stdout = None
        if stderr_bytes is not None:
            self.stderr = io.BytesIO(stderr_bytes)
        else:
            self.stderr = io.StringIO(stderr_text)

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return int(self.returncode or 0)

    def terminate(self) -> None:
        pass

    def kill(self) -> None:
        pass


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class TestLiveSafetyAndCoverage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p1_safety_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _base_cfg(self) -> dict:
        return {
            "_root": str(self._tmp),
            "db_path": str(self._tmp / "sqlite.db"),
            "session_path": str(self._tmp / "session.json"),
            "media_dir": str(self._tmp / "media"),
            "ffmpeg_path": sys.executable,
            "live": {"segment_seconds": 5, "poll_seconds": 30, "auto_record": True},
            "notify": {"toast": False},
            "proxy": {"enabled": False, "url": ""},
            "download": {"max_retries": 1, "timeout_sec": 5},
        }

    def test_redaction_covers_proxy_email_userinfo_webhooks_signed_urls_and_headers(self) -> None:
        raw_url = (
            "https://alice@gmail.com:Top@Secret99@cdn.example.net/live/master.m3u8"
            "?Policy=eyJzdGF0ZW1lbnQiOiIxIn0&Signature=AbCdEf123456&Key-Pair-Id=APKAIEXAMPLE"
            "&X-Amz-Signature=deadbeef&X-Amz-Security-Token=tok999"
        )
        red = redact_url(raw_url)
        for secret in (
            "alice@gmail.com",
            "Top@Secret99",
            "eyJzdGF0ZW1lbnQiOiIxIn0",
            "AbCdEf123456",
            "APKAIEXAMPLE",
            "deadbeef",
            "tok999",
        ):
            self.assertNotIn(secret, red)
        self.assertIn("https://***@cdn.example.net/live/master.m3u8", red)
        self.assertIn("Signature=***", red)

        discord = redact_url("https://discord.com/api/webhooks/123456789/DISCORD_SECRET_TOK?wait=true")
        self.assertNotIn("DISCORD_SECRET_TOK", discord)
        self.assertIn("/api/webhooks/123456789/***", discord)

        slack = redact_url("https://hooks.slack.com/services/T00000000/B00000000/SLACK_SECRET_TOK")
        self.assertNotIn("SLACK_SECRET_TOK", slack)
        self.assertIn("/services/T00000000/B00000000/***", slack)

        raw_txt = (
            "Error opening input ('https://bob@corp.jp:pw42@proxy.local:7890/stream?Signature=SigSecret77')\n"
            "Authorization: Bearer SuperSecretJWT\n"
            "Cookie: _fanicon_session=CookieSecret88\n"
            "X-CSRF-Token: CsrfSecret66"
        )
        red_txt = redact_text(raw_txt)
        for secret in ("bob@corp.jp", "pw42", "SigSecret77", "SuperSecretJWT", "CookieSecret88", "CsrfSecret66"):
            self.assertNotIn(secret, red_txt)
        self.assertIn("https://***@proxy.local:7890/stream?Signature=***')", red_txt)
        self.assertIn("Authorization: ***", red_txt)
        self.assertIn("Cookie: ***", red_txt)
        self.assertIn("X-CSRF-Token: ***", red_txt)
        self.assertEqual(aria2_redact_text(raw_txt), red_txt)

    def test_live_ffmpeg_stderr_concat_webhook_and_watcher_errors_redacted(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        cap = _LogCapture()
        live_logger = logging.getLogger("fanicon.live")
        live_logger.addHandler(cap)
        old_level = live_logger.level
        live_logger.setLevel(logging.DEBUG)
        try:
            cfg = self._base_cfg()
            rec = L.LiveRecorder(
                cfg,
                db,
                fanclub_id=1,
                card_id="redact-1",
                title="Redact Live",
                url="https://playback.live-video.net/api/video/v1/live.m3u8?token=LIVE_TOK_123&Signature=SIG_XYZ_999",
            )
            r_obj = rec._register()
            leaky_stderr = (
                "Error opening https://proxyuser:ProxyPass88@127.0.0.1:7890 -> "
                "https://playback.live-video.net/live.m3u8?token=LIVE_TOK_123&Signature=SIG_XYZ_999 failed\n"
            )
            with mock.patch.object(
                L.subprocess, "Popen", side_effect=lambda *a, **kw: _DummyProc(rc=1, stderr_text=leaky_stderr)
            ):
                rec._run(r_obj)

            row = db.fetchone("SELECT error, status, coverage FROM live_recordings WHERE id=?", (r_obj.rec_id,))
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["coverage"], "unknown")
            # Positive assertions: redacted error actually persisted and logged
            self.assertIn("***@127.0.0.1:7890", row["error"])
            self.assertIn("token=***", row["error"])
            self.assertTrue(any("***@127.0.0.1:7890" in m for m in cap.messages))
            for secret in ("proxyuser:ProxyPass88", "LIVE_TOK_123", "SIG_XYZ_999"):
                self.assertNotIn(secret, row["error"])
                self.assertFalse(any(secret in m for m in cap.messages), f"leaked {secret} in live logs")

            # Watcher auth_expired event + logs must also redact embedded URLs/tokens
            events: list[dict] = []
            client = FaniconClient({"session_path": str(self._tmp / "session.json"), "proxy": {"enabled": False}})
            w = L.LiveWatcher(cfg, client, db, on_event=events.append)
            leaky_err = ApiError(
                "未登录: https://user:Pass77@proxy.local:8080/api?access_token=ACC_SECRET",
                code=401,
            )
            w._record_api_error(leaky_err)
            w._record_api_error(leaky_err)
            auth_events = [e for e in events if e.get("type") == "auth_expired"]
            self.assertEqual(len(auth_events), 1)
            self.assertIn("***@proxy.local:8080", auth_events[0]["error"])
            self.assertIn("access_token=***", auth_events[0]["error"])
            for secret in ("user:Pass77", "ACC_SECRET"):
                self.assertNotIn(secret, auth_events[0]["error"])
                self.assertFalse(any(secret in m for m in cap.messages))

            # _concat_ts_to_mp4 stderr bytes must decode cleanly as UTF-8 and redact secrets
            pdir = self._tmp / "parts_utf8"
            pdir.mkdir(parents=True, exist_ok=True)
            p0 = pdir / "part_0000.ts"
            p0.write_bytes(b"T" * 1024)
            raw_bytes = b"merge error https://u:MergePass55@h/x?Signature=MergeSig66 \xff\xfe"
            with mock.patch.object(
                L.subprocess, "Popen", side_effect=lambda *a, **kw: _DummyProc(rc=1, stderr_bytes=raw_bytes)
            ):
                out = L._concat_ts_to_mp4(sys.executable, [p0], pdir, self._tmp / "out.mp4")
            self.assertIsNone(out)
            self.assertTrue(
                any("merge error https://***@h/x?Signature=***" in m for m in cap.messages),
                f"expected decoded redacted merge error in logs, got {cap.messages!r}",
            )
            for secret in ("u:MergePass55", "MergeSig66"):
                self.assertFalse(any(secret in m for m in cap.messages))
            self.assertFalse(any("b'merge error" in m for m in cap.messages))

            # Discord webhook error must redact path token and headers
            wh_cfg = {
                "notify": {"webhook_url": "https://discord.com/api/webhooks/42/DISCORD_SECRET_999"},
                "proxy": {"enabled": False},
            }
            with mock.patch.object(
                L.requests,
                "post",
                side_effect=requests.ConnectionError(
                    "POST https://discord.com/api/webhooks/42/DISCORD_SECRET_999 Authorization: Bearer WH_BEARER"
                ),
            ):
                ok = L._webhook_notify(wh_cfg, "t", "m")
            self.assertFalse(ok)
            self.assertTrue(any("/api/webhooks/42/***" in m for m in cap.messages))
            for secret in ("DISCORD_SECRET_999", "WH_BEARER"):
                self.assertFalse(any(secret in m for m in cap.messages))
        finally:
            live_logger.removeHandler(cap)
            live_logger.setLevel(old_level)
            db.close()

    def test_media_http_hls_and_client_request_errors_redacted(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        cap = _LogCapture()
        media_logger = logging.getLogger("fanicon.media")
        client_logger = logging.getLogger("fanicon.client")
        media_logger.addHandler(cap)
        client_logger.addHandler(cap)
        try:
            cfg = self._base_cfg()
            sess = requests.Session()
            store = MediaStore(cfg, db, sess)
            signed_url = "https://cdn.example.invalid/media/clip.mp4?Signature=MediaSig44&Policy=Pol88"

            class _Resp:
                status_code = 403

            err = requests.HTTPError(
                f"403 Client Error: Forbidden for url: {signed_url} via http://puser:PPass99@127.0.0.1:7890",
                response=_Resp(),
            )
            with mock.patch.object(store, "_download_http", side_effect=err):
                out = store.download(
                    url=signed_url,
                    fanclub_id=1,
                    fanclub_name="FC",
                    source="timeline",
                    ref_id="901",
                    media_kind="video",
                    bucket="video",
                )
            self.assertIsNone(out)
            row = db.fetchone("SELECT status, error FROM media_files WHERE ref_id='901'")
            self.assertEqual(row["status"], "fail")
            self.assertIn("Signature=***", row["error"])
            self.assertIn("***@127.0.0.1:7890", row["error"])
            for secret in ("MediaSig44", "Pol88", "puser:PPass99"):
                self.assertNotIn(secret, row["error"])
                self.assertFalse(any(secret in m for m in cap.messages))

            # MediaStore._download_hls stderr must be redacted in raised RuntimeError and logs
            hls_url = "https://cdn.example.invalid/live/master.m3u8?Signature=HlsSig77&Key-Pair-Id=KPI99"
            hls_stderr = (
                f"http error via http://huser:HPass88@127.0.0.1:7890 opening {hls_url}\n"
            )
            with mock.patch.object(
                subprocess_mod := __import__("fanicon_archive.media", fromlist=["subprocess"]).subprocess,
                "Popen",
                side_effect=lambda *a, **kw: _DummyProc(rc=1, stderr_text=hls_stderr),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    store._download_hls(hls_url, self._tmp / "media" / "hls_test.mp4")
            hls_msg = str(ctx.exception)
            self.assertIn("***@127.0.0.1:7890", hls_msg)
            self.assertIn("Signature=***", hls_msg)
            for secret in ("huser:HPass88", "HlsSig77", "KPI99"):
                self.assertNotIn(secret, hls_msg)
                self.assertFalse(any(secret in m for m in cap.messages))

            # FaniconClient.request() retry exception must redact proxy credentials
            client = FaniconClient(cfg)
            with mock.patch.object(
                client.session,
                "request",
                side_effect=requests.ConnectionError("ProxyError http://cuser:CPass66@127.0.0.1:7890"),
            ):
                with self.assertRaises(ApiError) as api_ctx:
                    client.get("/fan/users/me")
            self.assertIn("***@127.0.0.1:7890", str(api_ctx.exception))
            self.assertNotIn("cuser:CPass66", str(api_ctx.exception))
            self.assertFalse(any("cuser:CPass66" in m for m in cap.messages))

            # probe_connectivity must redact proxy credentials in both proxy_url and error
            with mock.patch.object(
                requests.Session,
                "get",
                side_effect=requests.ConnectionError("Cannot connect to http://puser:PPass99@127.0.0.1:7890"),
            ):
                res = probe_connectivity(
                    {"proxy": {"enabled": True, "url": "http://puser:PPass99@127.0.0.1:7890", "for_api": True}},
                    timeout=1.0,
                )
            self.assertIn("***@127.0.0.1:7890", res["proxy_url"])
            self.assertIn("***@127.0.0.1:7890", res["error"])
            self.assertNotIn("puser:PPass99", res["proxy_url"])
            self.assertNotIn("puser:PPass99", res["error"])
        finally:
            media_logger.removeHandler(cap)
            client_logger.removeHandler(cap)
            db.close()

    def test_cross_origin_requests_strip_auth_headers_and_cookies(self) -> None:
        received_headers: list[dict[str, str]] = []
        payload = b"IMAGE_BYTES" * 200

        class _CdnHandler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                received_headers.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _CdnHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        host, port = srv.server_address
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            client = FaniconClient(cfg)
            client.session.cookies.set("_fanicon_session", "SECRET_FANICON_COOKIE", domain="fanicon.net")
            client.session.headers["Authorization"] = "Bearer SECRET_AUTH_HEADER"
            client.session.headers["X-CSRF-Token"] = "SECRET_CSRF_HEADER"
            client.session.headers["Cookie"] = "manual=SECRET_MANUAL_COOKIE"

            store = MediaStore(cfg, db, client.session)
            out = store.download(
                url=f"http://{host}:{port}/thirdparty/photo.jpg",
                fanclub_id=1,
                fanclub_name="FC",
                source="timeline",
                ref_id="801",
                media_kind="image",
                bucket="timeline",
            )
            self.assertIsNotNone(out)
            self.assertTrue(out.exists())
            self.assertEqual(len(received_headers), 1)
            hdrs = received_headers[0]
            self.assertNotIn("cookie", hdrs)
            self.assertNotIn("authorization", hdrs)
            self.assertNotIn("x-csrf-token", hdrs)
        finally:
            srv.shutdown()
            srv.server_close()
            db.close()

    def test_failed_login_and_bad_session_never_clobber_valid_session(self) -> None:
        cfg = self._base_cfg()
        sess_path = Path(cfg["session_path"])
        bad_cookies = self._tmp / "cookies.txt"
        bad_cookies.write_text("# Netscape HTTP Cookie File\n.fanicon.net\tTRUE\t/\tTRUE\t0\tsid\tEXPIRED_COOKIE\n", encoding="utf-8")

        # Seed a valid saved session on disk
        c_seed = FaniconClient(cfg)
        c_seed.session.cookies.set("sid", "VALID_SAVED_COOKIE", domain="fanicon.net")
        c_seed.csrf_token = "VALID_CSRF"
        c_seed.save_session(sess_path)
        original_disk_text = sess_path.read_text(encoding="utf-8")

        # Case A: cookies.txt is expired, saved session.json is valid -> falls back without clobbering
        cfg_a = dict(cfg, cookies_path=str(bad_cookies))
        c_a = FaniconClient(cfg_a)

        def _fake_get_me_a():
            if c_a.session.cookies.get_dict().get("sid") == "VALID_SAVED_COOKIE":
                return {"id": 42, "name": "ValidUser"}
            raise ApiError("未登录或会话失效", code=-401)

        with (
            mock.patch.object(c_a, "refresh_csrf", return_value="CSRF2"),
            mock.patch.object(c_a, "get_me", side_effect=_fake_get_me_a),
        ):
            me = c_a.ensure_login()
        self.assertEqual(me["id"], 42)
        self.assertEqual(sess_path.read_text(encoding="utf-8"), original_disk_text)

        # Case B: login_with_password fails AFTER refresh_csrf populates guest cookie ->
        # guest cookie is cleared so a finally: save_session() cannot clobber session.json
        c_pw = FaniconClient(cfg)

        def _fake_csrf_sets_guest():
            c_pw.session.cookies.set("_guest_csrf", "UNAUTH_GUEST", domain="fanicon.net")
            c_pw.csrf_token = "GUEST_TOK"
            return "GUEST_TOK"

        with (
            mock.patch.object(c_pw, "refresh_csrf", side_effect=_fake_csrf_sets_guest),
            mock.patch.object(c_pw, "post", side_effect=ApiError("wrong password", code=401)),
        ):
            with self.assertRaises(ApiError):
                c_pw.login_with_password("user@example.com", "badpass")
        self.assertEqual(c_pw.session.cookies.get_dict(), {})
        self.assertIsNone(c_pw.csrf_token)
        c_pw.save_session(sess_path)
        self.assertEqual(sess_path.read_text(encoding="utf-8"), original_disk_text)

        # Case C: empty cookie jar never creates a new empty session file and never clobbers foreign DPAPI file
        fresh_sess = self._tmp / "never_created.json"
        c_empty = FaniconClient(cfg)
        c_empty.save_session(fresh_sess)
        self.assertFalse(fresh_sess.exists())

        foreign_dpapi = self._tmp / "foreign_session.json"
        foreign_dpapi.write_text('{"enc": "dpapi:v1:AAAA"}', encoding="utf-8")
        c_empty.save_session(foreign_dpapi)
        self.assertEqual(foreign_dpapi.read_text(encoding="utf-8"), '{"enc": "dpapi:v1:AAAA"}')

        # Case D: load_session with empty cookies or corrupt JSON preserves existing in-memory session
        c_verify = FaniconClient(cfg)
        self.assertTrue(c_verify.load_session(sess_path))
        empty_sess = self._tmp / "empty_session.json"
        empty_sess.write_text('{"cookies": {}, "csrf_token": null}', encoding="utf-8")
        self.assertFalse(c_verify.load_session(empty_sess))
        self.assertEqual(c_verify.session.cookies.get_dict().get("sid"), "VALID_SAVED_COOKIE")
        self.assertEqual(c_verify.csrf_token, "VALID_CSRF")

        corrupt_sess = self._tmp / "corrupt_session.json"
        corrupt_sess.write_text("{not valid json", encoding="utf-8")
        self.assertFalse(c_verify.load_session(corrupt_sess))
        self.assertEqual(c_verify.session.cookies.get_dict().get("sid"), "VALID_SAVED_COOKIE")

    def test_parse_card_ts_broadcast_open_and_end_verifier_guards(self) -> None:
        now = time.time()
        # _parse_card_ts boundaries
        self.assertIsNone(L._parse_card_ts(None))
        self.assertIsNone(L._parse_card_ts(""))
        self.assertIsNone(L._parse_card_ts(True))
        self.assertIsNone(L._parse_card_ts(False))
        self.assertIsNone(L._parse_card_ts(0))
        self.assertIsNone(L._parse_card_ts("0"))
        self.assertIsNone(L._parse_card_ts("²"))
        self.assertIsNone(L._parse_card_ts(float("inf")))
        self.assertIsNone(L._parse_card_ts("2026-12-16T22:00:00"))  # timezone-naive rejected
        self.assertAlmostEqual(L._parse_card_ts(int(now)), int(now), delta=1.0)
        self.assertAlmostEqual(L._parse_card_ts(int(now * 1000)), now, delta=1.0)
        self.assertAlmostEqual(L._parse_card_ts(str(int(now))), int(now), delta=1.0)
        utc_iso = dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
        self.assertAlmostEqual(L._parse_card_ts(utc_iso), now, delta=1.0)
        jst_tz = dt.timezone(dt.timedelta(hours=9))
        jst_iso = dt.datetime.fromtimestamp(now, tz=jst_tz).isoformat()
        self.assertAlmostEqual(L._parse_card_ts(jst_iso), now, delta=1.0)

        # _is_broadcast_open caps window at <= 90s even when poll_seconds=600
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            cfg["live"]["poll_seconds"] = 600
            client = mock.Mock()
            w = L.LiveWatcher(cfg, client, db)

            just_started = dt.datetime.fromtimestamp(now - 20, tz=dt.timezone.utc).isoformat()
            late_5min = dt.datetime.fromtimestamp(now - 300, tz=dt.timezone.utc).isoformat()
            future_2min = dt.datetime.fromtimestamp(now + 120, tz=dt.timezone.utc).isoformat()
            naive_now = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

            self.assertTrue(w._is_broadcast_open({"createdAt": just_started}))
            self.assertFalse(w._is_broadcast_open({"createdAt": late_5min}))
            self.assertFalse(w._is_broadcast_open({"createdAt": future_2min}))
            self.assertFalse(w._is_broadcast_open({"createdAt": naive_now}))

            # _make_end_verifier branches
            verify = w._make_end_verifier(1, "100")
            client.get_card.return_value = {"media": {"isOnLive": False}}
            self.assertTrue(verify())
            client.get_card.return_value = {"media": {"isOnLive": True}}
            self.assertFalse(verify())
            client.get_card.return_value = {"media": {}}
            self.assertFalse(verify())
            client.get_card.side_effect = ApiError("network", code=500)
            self.assertFalse(verify())
        finally:
            db.close()

    def test_live_coverage_never_marks_playable_partial_or_eof_only_as_proven(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()

            def _fake_merge_ok(parts, out):
                out.write_bytes(b"M" * (220 * 1024))
                L._store_probed_duration(out, 185.5)
                return out

            # 1) Bare EOF + playable MP4 WITHOUT broadcast start/end proof -> status='completed', coverage='unknown'
            rec1 = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="cov-eof-only", title="EOF Only", url="http://x/1.m3u8")
            r1 = rec1._register()
            r1.stop_reason = "eof"
            rec1.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec1.parts_dir / "part_0000.ts").write_bytes(b"A" * (120 * 1024))
            (rec1.parts_dir / "part_0001.ts").write_bytes(b"B" * (120 * 1024))
            with mock.patch.object(rec1, "_merge", side_effect=_fake_merge_ok):
                rec1._finalize(r1)
            row1 = db.fetchone("SELECT status, coverage, segments_count, media_duration_sec FROM live_recordings WHERE id=?", (r1.rec_id,))
            self.assertEqual(row1["status"], "completed")
            self.assertEqual(row1["coverage"], "unknown")
            self.assertEqual(int(row1["segments_count"]), 2)
            self.assertAlmostEqual(float(row1["media_duration_sec"]), 185.5, places=1)

            # 2) All proofs present -> coverage='proven'
            rec2 = L.LiveRecorder(
                cfg,
                db,
                fanclub_id=1,
                card_id="cov-proven",
                title="Proven",
                url="http://x/2.m3u8",
                started_at_broadcast_open=True,
                end_verifier=lambda: True,
            )
            r2 = rec2._register()
            r2.stop_reason = "eof"
            rec2.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec2.parts_dir / "part_0000.ts").write_bytes(b"A" * (120 * 1024))
            (rec2.parts_dir / "part_0001.ts").write_bytes(b"B" * (120 * 1024))
            with mock.patch.object(rec2, "_merge", side_effect=_fake_merge_ok):
                rec2._finalize(r2)
            row2 = db.fetchone("SELECT status, coverage FROM live_recordings WHERE id=?", (r2.rec_id,))
            self.assertEqual(row2["status"], "completed")
            self.assertEqual(row2["coverage"], "proven")

            # 3) Missing sequence gap (part_0000, part_0002) even with start/end proof -> coverage='partial'
            rec3 = L.LiveRecorder(
                cfg,
                db,
                fanclub_id=1,
                card_id="cov-gap",
                title="Gap",
                url="http://x/3.m3u8",
                started_at_broadcast_open=True,
                end_verifier=lambda: True,
            )
            r3 = rec3._register()
            r3.stop_reason = "eof"
            rec3.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec3.parts_dir / "part_0000.ts").write_bytes(b"A" * (120 * 1024))
            (rec3.parts_dir / "part_0002.ts").write_bytes(b"C" * (120 * 1024))
            with mock.patch.object(rec3, "_merge", side_effect=_fake_merge_ok):
                rec3._finalize(r3)
            row3 = db.fetchone("SELECT status, coverage FROM live_recordings WHERE id=?", (r3.rec_id,))
            self.assertEqual(row3["status"], "completed")
            self.assertEqual(row3["coverage"], "partial")

            # 4) Reconnect attempt (attempt_seq == 2) -> coverage='partial' even if EOF + start/end
            db.start_live_recording(fanclub_id=1, card_id="cov-reconn", title="R1", url="http://x/4.m3u8", url_fp="fp4")
            rec4 = L.LiveRecorder(
                cfg,
                db,
                fanclub_id=1,
                card_id="cov-reconn",
                title="R2",
                url="http://x/4.m3u8",
                started_at_broadcast_open=True,
                end_verifier=lambda: True,
            )
            r4 = rec4._register()
            self.assertEqual(r4.attempt_seq, 2)
            r4.stop_reason = "eof"
            rec4.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec4.parts_dir / "part_0000.ts").write_bytes(b"A" * (220 * 1024))
            with mock.patch.object(rec4, "_merge", side_effect=_fake_merge_ok):
                rec4._finalize(r4)
            row4 = db.fetchone("SELECT status, coverage, attempt_seq FROM live_recordings WHERE id=?", (r4.rec_id,))
            self.assertEqual(row4["status"], "completed")
            self.assertEqual(row4["coverage"], "partial")
            self.assertEqual(int(row4["attempt_seq"]), 2)

            # 5) Route fallback (proxy -> direct) drops broadcast-open proof & wipes tiny stale parts
            cfg_px = self._base_cfg()
            cfg_px["proxy"] = {"enabled": True, "url": "http://127.0.0.1:7890", "for_live": True}
            rec_fb = L.LiveRecorder(
                cfg_px,
                db,
                fanclub_id=1,
                card_id="cov-route-fb",
                title="RouteFallback",
                url="http://x/fb.m3u8",
                started_at_broadcast_open=True,
                end_verifier=lambda: True,
            )
            rfb = rec_fb._register()
            calls = {"n": 0}

            def _fake_attempt(rec_arg, *, use_proxy: bool) -> int:
                calls["n"] += 1
                if calls["n"] == 1:
                    (rec_fb.parts_dir / "part_0000.ts").write_bytes(b"S" * 1024)
                    rec_arg.stop_reason = "error_exit"
                    return 1024
                # Stale tiny part from failed route 0 must already be gone before route 1
                self.assertEqual(list(rec_fb.parts_dir.glob("part_*.ts")), [])
                (rec_fb.parts_dir / "part_0000.ts").write_bytes(b"N" * (220 * 1024))
                rec_arg.stop_reason = "eof"
                return 220 * 1024

            with (
                mock.patch.object(rec_fb, "_attempt", side_effect=_fake_attempt),
                mock.patch.object(rec_fb, "_merge", side_effect=_fake_merge_ok),
            ):
                rec_fb._run(rfb)
            row_fb = db.fetchone("SELECT status, coverage FROM live_recordings WHERE id=?", (rfb.rec_id,))
            self.assertEqual(row_fb["status"], "completed")
            self.assertEqual(row_fb["coverage"], "unknown")

            # 6) Non-finite / non-positive ffprobe duration is rejected cleanly
            dummy_mp4 = self._tmp / "inf.mp4"
            dummy_mp4.write_bytes(b"M" * 4096)
            for bad_out in ("inf\n", "nan\n", "0.0\n", "-5.0\n"):
                fake_run = mock.Mock(returncode=0, stdout=bad_out, stderr="")
                with (
                    mock.patch.object(L, "_find_ffprobe_for", return_value="ffprobe"),
                    mock.patch.object(L.subprocess, "run", return_value=fake_run),
                ):
                    ok_p, _why = L._probe_mp4_clean("ffmpeg", dummy_mp4)
                self.assertFalse(ok_p, f"ffprobe must reject duration {bad_out!r}")

            # 7) Manual merge of interrupted partial recording -> status='completed', coverage='partial', stop_reason preserved
            rec5 = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="cov-merge", title="Interrupted", url="http://x/5.m3u8")
            r5 = rec5._register()
            rec5.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec5.parts_dir / "part_0000.ts").write_bytes(b"A" * 20000)
            (rec5.parts_dir / "part_0001.ts").write_bytes(b"B" * 20000)
            db.conn.execute("UPDATE live_recordings SET owner_pid=999999, owner_token='dead' WHERE id=?", (r5.rec_id,))
            db.conn.commit()
            db.mark_live_interrupted()
            row5_before = dict(db.fetchone("SELECT * FROM live_recordings WHERE id=?", (r5.rec_id,)))
            self.assertEqual(row5_before["status"], "partial")
            self.assertEqual(row5_before["coverage"], "partial")
            self.assertEqual(row5_before["stop_reason"], "interrupted")

            def _fake_concat(ffmpeg, parts, parts_dir, out, *, min_bytes=200 * 1024, cancel=None):
                out.write_bytes(b"M" * 35000)
                L._store_probed_duration(out, 42.0)
                return out

            with mock.patch.object(L, "_concat_ts_to_mp4", side_effect=_fake_concat):
                merged5 = L.merge_live_parts(cfg, db, row5_before)
            self.assertTrue(merged5.exists())
            row5_after = db.fetchone(
                "SELECT status, coverage, stop_reason, segments_count, media_duration_sec FROM live_recordings WHERE id=?",
                (r5.rec_id,),
            )
            self.assertEqual(row5_after["status"], "completed")
            self.assertEqual(row5_after["coverage"], "partial")
            self.assertEqual(row5_after["stop_reason"], "interrupted")
            self.assertEqual(int(row5_after["segments_count"]), 2)
            self.assertAlmostEqual(float(row5_after["media_duration_sec"]), 42.0, places=1)
        finally:
            db.close()

    def test_schema_v1_to_v2_migration_preserves_history_and_backups(self) -> None:
        db_path = self._tmp / "v1_legacy.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE fanclubs (fanclub_id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', raw_json TEXT NOT NULL DEFAULT '', synced_at INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE cards (id INTEGER PRIMARY KEY, fanclub_id INTEGER NOT NULL, media_type INTEGER, created_at TEXT, is_locked INTEGER NOT NULL DEFAULT 0, raw_json TEXT NOT NULL DEFAULT '', synced_at INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE messages (id TEXT NOT NULL, source TEXT NOT NULL, fanclub_id INTEGER NOT NULL, thread_id TEXT NOT NULL DEFAULT '', msg_type INTEGER, created_at TEXT, raw_json TEXT NOT NULL DEFAULT '', synced_at INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (source, fanclub_id, id));
            CREATE TABLE media_files (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, fanclub_id INTEGER NOT NULL, ref_id TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, url_fp TEXT NOT NULL, local_path TEXT NOT NULL DEFAULT '', media_kind TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL DEFAULT 0, UNIQUE(url_fp, source, ref_id));
            CREATE TABLE live_recordings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fanclub_id INTEGER NOT NULL,
                card_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                url_fp TEXT NOT NULL DEFAULT '',
                local_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'recording',
                error TEXT NOT NULL DEFAULT '',
                bytes INTEGER NOT NULL DEFAULT 0,
                started_at INTEGER NOT NULL DEFAULT 0,
                finished_at INTEGER NOT NULL DEFAULT 0,
                owner_pid INTEGER NOT NULL DEFAULT 0,
                owner_token TEXT NOT NULL DEFAULT '',
                stop_reason TEXT NOT NULL DEFAULT '',
                attempt_seq INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO live_recordings(fanclub_id, card_id, title, status, stop_reason, attempt_seq, bytes)
            VALUES
                (1, 'c1', 'OldCompleted', 'completed', 'eof', 1, 500000),
                (1, 'c2', 'OldStopped', 'stopped', 'manual_stop', 1, 300000),
                (1, 'c3', 'OldReconnect', 'completed', 'eof', 2, 400000),
                (1, 'c4', 'OldFailedEmpty', 'failed', 'error_exit', 1, 0),
                (1, 'c5', 'OldFailedWithBytes', 'failed', 'error_exit', 1, 50000);
            PRAGMA user_version = 1;
            """
        )
        conn.commit()
        conn.close()

        db = Database(db_path, tool_root=self._tmp)
        try:
            ver = int(db.fetchone("PRAGMA user_version")[0])
            self.assertEqual(ver, CURRENT_SCHEMA_VERSION)
            backups = list((self._tmp / "backups").glob("v1_legacy_pre_v2_*.db"))
            self.assertEqual(len(backups), 1)
            by_card = {
                r["card_id"]: r["coverage"]
                for r in db.fetchall("SELECT card_id, coverage FROM live_recordings")
            }
            self.assertEqual(by_card["c1"], "unknown")
            self.assertEqual(by_card["c2"], "partial")
            self.assertEqual(by_card["c3"], "partial")
            self.assertEqual(by_card["c4"], "unknown")
            self.assertEqual(by_card["c5"], "partial")
        finally:
            db.close()

    def test_live_tab_displays_coverage_column_and_tooltip(self) -> None:
        _app = QApplication.instance() or QApplication([])
        db_path = self._tmp / "sqlite.db"
        db = Database(db_path, tool_root=self._tmp)
        try:
            rid1 = db.start_live_recording(fanclub_id=1, card_id="g1", title="ProvenShow", url="http://x/1.m3u8", url_fp="fp1")
            db.finish_live_recording(
                rid1,
                status="completed",
                local_path="media/_live/p.mp4",
                bytes=1024 * 1024,
                stop_reason="eof",
                coverage="proven",
                segments_count=12,
                media_duration_sec=125.0,
            )
            rid2 = db.start_live_recording(fanclub_id=1, card_id="g2", title="PartialShow", url="http://x/2.m3u8", url_fp="fp2")
            db.finish_live_recording(
                rid2,
                status="completed",
                local_path="media/_live/part.mp4",
                bytes=512 * 1024,
                stop_reason="interrupted",
                coverage="partial",
                segments_count=4,
                media_duration_sec=float("inf"),  # sanitized to 0.0 without OverflowError
            )
            rid3 = db.start_live_recording(fanclub_id=1, card_id="g3", title="UnknownShow", url="http://x/3.m3u8", url_fp="fp3")
            db.finish_live_recording(
                rid3,
                status="completed",
                local_path="media/_live/u.mp4",
                bytes=256 * 1024,
                stop_reason="eof",
                coverage="unknown",
                segments_count=3,
                media_duration_sec=30.0,
            )
            db.start_live_recording(fanclub_id=1, card_id="g4", title="ActiveShow", url="http://x/4.m3u8", url_fp="fp4")
        finally:
            db.close()

        class _Owner(QWidget):
            def __init__(self, root: Path, cfg: dict) -> None:
                super().__init__()
                self.root = root
                self.cfg = cfg
                self._busy = False

            def _set_status(self, _s: str) -> None:
                pass

        owner = _Owner(self._tmp, {"db_path": str(db_path), "media_dir": str(self._tmp / "media")})
        tab = LiveTab(owner)
        try:
            tab.refresh_table(force=True)
            self.assertEqual(tab.tbl.columnCount(), 7)
            self.assertEqual(tab.tbl.rowCount(), 4)
            # Rows newest-first: g4 (row 0), g3 (row 1), g2 (row 2), g1 (row 3)
            self.assertEqual(tab.tbl.item(0, 6).text(), "—")
            self.assertIn("录制进行中", tab.tbl.item(0, 6).toolTip())
            self.assertIn("256.0 KB", tab.tbl.item(1, 3).text())
            self.assertEqual(tab.tbl.item(1, 6).text(), "未证实")
            self.assertEqual(tab.tbl.item(2, 6).text(), "部分片段")
            self.assertEqual(tab.tbl.item(3, 6).text(), "已证实完整")
            tip_proven = tab.tbl.item(3, 6).toolTip()
            self.assertIn("PROVEN", tip_proven)
            self.assertIn("12 个 TS 分片", tip_proven)
            self.assertIn("2 分 5 秒", tip_proven)
        finally:
            tab.shutdown()


if __name__ == "__main__":
    unittest.main()
