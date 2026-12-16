"""Offline regression tests for Phase 2 structured error codes and redacted diagnostics."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget  # noqa: E402

import main as cli_main  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.doctor import (  # noqa: E402
    build_diagnostic_summary,
    export_diagnostic_report,
    scan_archive_health,
)
from fanicon_archive.errors import classify_error, error_meta  # noqa: E402
from gui.doctor_panel import DoctorPanel  # noqa: E402


class TestStructuredErrorsAndDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p2_diag_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_classify_error_separates_auth_expired_url_network_probe_mux_disk(self) -> None:
        # 401 vs 403/404/410 must never be conflated (including "HTTP 403 Unauthorized")
        self.assertEqual(classify_error("HTTP 401 Unauthorized"), "auth_expired")
        self.assertEqual(classify_error("未登录或会话失效"), "auth_expired")
        self.assertEqual(classify_error("ログインしてください"), "auth_expired")
        self.assertEqual(classify_error("anything", status_code=401), "auth_expired")

        self.assertEqual(classify_error("403 Client Error: Forbidden for url: https://cdn/a.mp4"), "url_expired")
        self.assertEqual(classify_error("HTTP 403 Unauthorized"), "url_expired")
        self.assertEqual(classify_error("status=404 Not Found"), "url_expired")
        self.assertEqual(classify_error("HTTP 410 Gone"), "url_expired")
        self.assertEqual(classify_error("anything", status_code=403), "url_expired")

        # Network/proxy errors inside ffmpeg/non-json wrappers must classify as network_proxy
        self.assertEqual(
            classify_error("ffmpeg failed (proxy/network?). 详情: Connection timed out"),
            "network_proxy",
        )
        self.assertEqual(classify_error("non-json response HTTP 502: Bad Gateway"), "network_proxy")
        self.assertEqual(classify_error("", stop_reason="stall_timeout"), "network_proxy")
        self.assertEqual(classify_error("HTTP 503 Service Unavailable"), "network_proxy")

        # Explicit error message takes precedence over stop_reason (e.g. merge/disk failure on manual_stop)
        self.assertEqual(classify_error("merge failed, parts kept", stop_reason="manual_stop"), "mux_failed")
        self.assertEqual(classify_error("[Errno 28] No space left on device", stop_reason="stall_timeout"), "disk_error")
        self.assertEqual(classify_error("", stop_reason="limit_seconds"), "cancelled")
        self.assertEqual(classify_error("", stop_reason="limit_bytes"), "cancelled")
        self.assertEqual(classify_error("", stop_reason="manual_merge"), "cancelled")
        self.assertEqual(classify_error("", stop_reason="error_exit"), "mux_failed")

        # Local mux failures
        self.assertEqual(classify_error("merge failed, parts kept"), "mux_failed")
        self.assertEqual(classify_error("找不到 ffmpeg"), "mux_failed")

        # Probe / content validation
        self.assertEqual(classify_error("ffprobe rejected product: corrupt moov"), "probe_failed")
        self.assertEqual(classify_error("got HTML/XML error page instead of .mp4 media"), "probe_failed")
        self.assertEqual(classify_error("non-json response HTTP 200"), "probe_failed")

        # Disk / filesystem
        self.assertEqual(classify_error("[Errno 28] No space left on device"), "disk_error")
        self.assertEqual(classify_error("本地文件缺失（体检标记待补拉）"), "disk_error")

        # Cancelled / interrupted
        self.assertEqual(classify_error("用户取消"), "cancelled")
        self.assertEqual(classify_error("", stop_reason="manual_stop"), "cancelled")
        self.assertEqual(classify_error("interrupted (app closed mid-recording)"), "cancelled")

        # Plain numbers containing 404/403 must not falsely match url_expired
        self.assertEqual(classify_error("downloaded 4040 bytes unexpectedly"), "unknown_error")

        meta = error_meta("url_expired")
        self.assertEqual(meta["code"], "url_expired")
        self.assertTrue(meta["label"])
        self.assertTrue(meta["hint"])
        self.assertEqual(error_meta("nonexistent")["code"], "unknown_error")

    def test_diagnostic_summary_and_export_redact_all_secrets_and_exclude_sensitive_data(self) -> None:
        db_path = self._tmp / "sqlite.db"
        sess_path = self._tmp / "session.json"
        sess_path.write_text('{"cookies":{"sid":"SUPER_SECRET_SESSION_COOKIE"}}', encoding="utf-8")

        db = Database(db_path, tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "TestClub", {"id": 1, "name": "TestClub"})
            db.upsert_message(
                "m1",
                "talk",
                1,
                "t1",
                0,
                {"id": "m1", "body": "PRIVATE_TALK_MESSAGE_BODY_XYZ"},
            )
            # Media failure with signed URL and proxy credentials in error text
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="101",
                url="https://cdn.example.net/vid.mp4?Signature=RAW_MEDIA_SIG_999&Policy=RAW_POL_888",
                url_fp="fp101",
                media_kind="video",
                status="fail",
                error="403 Client Error via http://puser:PROXY_PASS_777@127.0.0.1:7890 for https://cdn.example.net/vid.mp4?Signature=RAW_MEDIA_SIG_999",
            )
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="102",
                url="https://cdn.example.net/img.jpg",
                url_fp="fp102",
                media_kind="image",
                status="cancelled",
                error="用户取消",
            )
            # Live partial + failed rows
            rid1 = db.start_live_recording(
                fanclub_id=1,
                card_id="501",
                title="SECRET_PRIVATE_LIVE_TITLE",
                url="https://playback.live-video.net/live.m3u8?token=LIVE_SECRET_TOK",
                url_fp="lfp1",
            )
            db.finish_live_recording(
                rid1,
                status="partial",
                stop_reason="stall_timeout",
                bytes=500_000,
                error="stream stalled via http://puser:PROXY_PASS_777@127.0.0.1:7890",
                coverage="partial",
                segments_count=5,
                media_duration_sec=50.0,
            )
            rid2 = db.start_live_recording(
                fanclub_id=1,
                card_id="502",
                title="PROVEN_LIVE_TITLE",
                url="https://playback.live-video.net/live2.m3u8",
                url_fp="lfp2",
            )
            db.finish_live_recording(
                rid2,
                status="completed",
                stop_reason="eof",
                bytes=900_000,
                coverage="proven",
                segments_count=10,
                media_duration_sec=100.0,
            )

            # >300-char error: breakdown and recent_media must agree on error_code,
            # and OS user home paths must be stripped
            long_err = (
                "[WinError 5] Access is denied: 'C:\\Users\\alice_secret\\media\\x.mp4' "
                + ("x" * 320)
                + " HTTP 404 Not Found"
            )
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="103",
                url="https://cdn.example.net/long.mp4",
                url_fp="fp103",
                media_kind="video",
                status="fail",
                error=long_err,
            )
            # Inject non-finite duration & empty coverage directly to test strict JSON + coverage sum
            rid3 = db.start_live_recording(
                fanclub_id=1,
                card_id="503",
                title="NAN_LIVE",
                url="https://playback.live-video.net/live3.m3u8",
                url_fp="lfp3",
            )
            db.conn.execute(
                "UPDATE live_recordings SET status='partial', coverage='', media_duration_sec=?, error=? WHERE id=?",
                (float("inf"), "PermissionError: /home/bob_secret/archive/a.ts\r\nline2", rid3),
            )
            db.conn.commit()

            cfg = {
                "_root": str(self._tmp),
                "db_path": str(db_path),
                "media_dir": str(self._tmp / "media"),
                "session_path": str(sess_path),
                "fanicon_id": "SECRET_ACCOUNT_EMAIL@example.com",
                "password": "SECRET_ACCOUNT_PASSWORD_123",
                "cookies_path": str(self._tmp / "cookies.txt"),
                "proxy": {
                    "enabled": True,
                    "url": "http://puser:PROXY_PASS_777@127.0.0.1:7890",
                    "for_api": True,
                    "for_media": False,
                    "for_live": False,
                },
                "notify": {
                    "toast": True,
                    "webhook_url": "https://discord.com/api/webhooks/111/SECRET_WEBHOOK_TOK",
                    "webhook_token": "SECRET_BOT_TOKEN_456",
                    "webhook_chat_id": "SECRET_CHAT_ID_999",
                },
                "download": {
                    "workers": 4,
                    "live_workers": 2,
                    "max_retries": 0,
                    "aria2": {"enabled": True, "mode": "auto", "split": "bad", "max_concurrent": 2},
                },
                "live": {"poll_seconds": 30, "auto_record": True, "max_reconnect_attempts": 0},
            }

            # Check scan_archive_health includes structured error_counts
            rep = scan_archive_health(db, cfg)
            self.assertEqual(rep.error_counts.get("url_expired"), 2)
            self.assertEqual(rep.error_counts.get("cancelled"), 1)
            self.assertEqual(rep.error_counts.get("network_proxy"), 1)
            self.assertEqual(rep.error_counts.get("disk_error"), 1)

            summary = build_diagnostic_summary(db, cfg, limit=20)
            self.assertEqual(summary["schema"], "fanicon-live-diagnostic-v1")
            self.assertEqual(summary["config_snapshot"]["proxy"]["scheme_host"], "http://127.0.0.1:7890")
            self.assertEqual(summary["config_snapshot"]["download"]["max_retries"], 0)
            self.assertEqual(summary["config_snapshot"]["download"]["aria2_split"], 4)
            self.assertEqual(summary["config_snapshot"]["live"]["max_reconnect_attempts"], 0)
            self.assertTrue(summary["config_snapshot"]["notify"]["webhook_configured"])
            self.assertTrue(summary["config_snapshot"]["auth"]["session_file_exists"])
            self.assertEqual(summary["live_coverage"]["proven"], 1)
            self.assertEqual(summary["live_coverage"]["partial"], 1)
            self.assertEqual(summary["live_coverage"]["unknown"], 1)
            self.assertIn("raw_logs", summary["exclusions"])

            # Verify >300-char media error matches breakdown code
            long_entry = next(m for m in summary["recent_media_failures"] if m["id"] > 0 and "Access is denied" in m["error"])
            self.assertEqual(long_entry["error_code"], "url_expired")
            self.assertIn("<HOME>", long_entry["error"])

            json_out = export_diagnostic_report(db, cfg, self._tmp / "exports" / "diag.json")
            md_out = export_diagnostic_report(db, cfg, self._tmp / "exports" / "diag.md")
            json_text = json_out.read_text(encoding="utf-8")
            md_text = md_out.read_text(encoding="utf-8")

            # Valid strict JSON round-trip (no NaN/Infinity)
            parsed = json.loads(json_text)
            self.assertEqual(parsed["error_breakdown"]["media"]["url_expired"], 2)
            self.assertEqual(parsed["error_breakdown"]["live"]["network_proxy"], 1)
            self.assertEqual(parsed["error_breakdown"]["live"]["disk_error"], 1)
            self.assertNotIn("\r", md_text)

            # Positive redaction assertions
            self.assertIn("***@127.0.0.1:7890", json_text)
            self.assertIn("Signature=***", json_text)
            self.assertIn("<HOME>", json_text)
            self.assertIn("`url_expired`", md_text)
            self.assertIn("`network_proxy`", md_text)

            # Strict privacy exclusions: ZERO secrets or private content in either format
            forbidden = (
                "SECRET_ACCOUNT_EMAIL",
                "SECRET_ACCOUNT_PASSWORD_123",
                "PROXY_PASS_777",
                "SECRET_WEBHOOK_TOK",
                "SECRET_BOT_TOKEN_456",
                "SECRET_CHAT_ID_999",
                "SUPER_SECRET_SESSION_COOKIE",
                "RAW_MEDIA_SIG_999",
                "RAW_POL_888",
                "LIVE_SECRET_TOK",
                "PRIVATE_TALK_MESSAGE_BODY_XYZ",
                "SECRET_PRIVATE_LIVE_TITLE",
                "alice_secret",
                "bob_secret",
            )
            for secret in forbidden:
                self.assertNotIn(secret, json_text, f"leaked {secret} in JSON diagnostic")
                self.assertNotIn(secret, md_text, f"leaked {secret} in Markdown diagnostic")

            # Malformed proxy URL must not crash build_diagnostic_summary
            cfg_bad_px = dict(cfg, proxy={"enabled": True, "url": "http://badhost:notaport"})
            bad_sum = build_diagnostic_summary(db, cfg_bad_px, limit=5)
            self.assertEqual(bad_sum["config_snapshot"]["proxy"]["scheme_host"], "")
        finally:
            db.close()

    def test_cli_doctor_export_diag_and_gui_doctor_panel(self) -> None:
        cfg_p = self._tmp / "config.yaml"
        cfg_p.write_text("fanicon_id: u\npassword: p\n", encoding="utf-8")
        db_path = self._tmp / "sqlite.db"
        db = Database(db_path, tool_root=self._tmp)
        try:
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="201",
                url="https://cdn.example.net/a.mp4",
                url_fp="fp201",
                media_kind="video",
                status="fail",
                error="HTTP 404 Not Found",
            )
        finally:
            db.close()

        md_target = self._tmp / "out_diag.md"
        rc = cli_main.main(["-c", str(cfg_p), "doctor", "--export-diag", str(md_target)])
        self.assertEqual(rc, 0)
        self.assertTrue(md_target.is_file())
        self.assertIn("url_expired", md_target.read_text(encoding="utf-8"))

        # Default --export-diag (no path arg) writes under exports/diagnostic_*.json
        rc_def = cli_main.main(["-c", str(cfg_p), "doctor", "--export-diag"])
        self.assertEqual(rc_def, 0)
        default_files = list((self._tmp / "exports").glob("diagnostic_*.json"))
        self.assertEqual(len(default_files), 1)

        # GUI DoctorPanel export button + Markdown filter + error handling + error_counts rendering
        _app = QApplication.instance() or QApplication([])

        class _Owner(QWidget):
            def __init__(self, root: Path, cfg: dict) -> None:
                super().__init__()
                self.root = root
                self.cfg = cfg

        owner = _Owner(self._tmp, {"_root": str(self._tmp), "db_path": str(db_path), "media_dir": str(self._tmp / "media")})
        panel = DoctorPanel(owner)
        try:
            gui_out = self._tmp / "gui_diag.json"
            with (
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(gui_out), "JSON (*.json)")),
                mock.patch.object(QMessageBox, "information"),
            ):
                panel.on_export_diagnostic()
            self.assertTrue(gui_out.is_file())
            parsed = json.loads(gui_out.read_text(encoding="utf-8"))
            self.assertEqual(parsed["error_breakdown"]["total"]["url_expired"], 1)

            # Markdown filter without extension appends .md and writes Markdown
            gui_md_stem = self._tmp / "gui_diag_noext"
            with (
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(gui_md_stem), "Markdown 诊断报告 (*.md)")),
                mock.patch.object(QMessageBox, "information"),
            ):
                panel.on_export_diagnostic()
            self.assertTrue((self._tmp / "gui_diag_noext.md").is_file())
            self.assertIn("# fanicon-live 脱敏诊断摘要", (self._tmp / "gui_diag_noext.md").read_text(encoding="utf-8"))

            # DB open error is caught cleanly with QMessageBox.warning
            with (
                mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(gui_out), "JSON (*.json)")),
                mock.patch("gui.doctor_panel.Database", side_effect=OSError("db locked")),
                mock.patch.object(QMessageBox, "warning") as m_warn,
            ):
                panel.on_export_diagnostic()
            m_warn.assert_called_once()

            db2 = Database(db_path, tool_root=self._tmp)
            try:
                rep = scan_archive_health(db2, owner.cfg)
            finally:
                db2.close()
            panel._on_scan_done(rep)
            self.assertIn("异常分布", panel.lbl_summary.text())
            self.assertIn("链接过期或无权访问", panel.lbl_summary.text())
        finally:
            panel.shutdown()


if __name__ == "__main__":
    unittest.main()
