"""Regression tests for Batch 3 fixes (P2-1, P2-4, P2-6, P3 cleanups).

Run either way:
    python tests_batch3_fixes.py
    python -m unittest tests_batch3_fixes -v
"""

from __future__ import annotations

import inspect
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive.cancel import CancelToken
from fanicon_archive.db import Database
from fanicon_archive import live as L
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import MEDIA, Syncer


class TestBatch3Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_b3_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- P2-1 --------------------------------------------------------------
    def test_p2_1_sync_batches_db_commits_and_flushes_on_cancel(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cancel = CancelToken()
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "sync": {}, "download": {}}
            store = MediaStore(cfg, db, requests.Session(), cancel=cancel)

            class _Client:
                def iter_cards(self, fid, **kw):
                    for i in range(1, 36):
                        yield {"id": i, "mediaType": MEDIA["Text"], "media": {}}

                def iter_group_chat(self, fid, **kw):
                    for i in range(1, 16):
                        if i == 11:
                            cancel.cancel()
                        yield {"id": str(i), "type": 0}

            syncer = Syncer(cfg, _Client(), db, store, cancel=cancel)
            syncer._defer_download = True
            fc = {"id": 1, "name": "fc"}

            with mock.patch.object(db, "commit", wraps=db.commit) as mcommit:
                syncer._sync_timeline(fc)
                # 35 cards -> 1 commit at n=20 + 1 commit in finally = 2 commits (not 35!)
                self.assertEqual(mcommit.call_count, 2)

            cnt = db.fetchone("SELECT COUNT(*) FROM cards")[0]
            self.assertEqual(cnt, 35)

            # Cancelled mid-group-chat still commits the 10 scanned messages in finally.
            with self.assertRaises(InterruptedError):
                syncer._sync_group_chat(fc)
            msg_cnt = db.fetchone("SELECT COUNT(*) FROM messages WHERE source='group_chat'")[0]
            self.assertEqual(msg_cnt, 10)
        finally:
            db.close()

    # -- P2-6 --------------------------------------------------------------
    def test_p2_6_live_card_skips_redundant_get_card_when_fileurl_present(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "sync": {}, "download": {}}
            store = MediaStore(cfg, db, requests.Session())
            calls: list[int] = []

            class _Client:
                def get_card(self, cid, fid):
                    calls.append(cid)
                    return {"id": cid, "media": {"fileUrl": "https://cdn.example/detail.m3u8"}}

            syncer = Syncer(cfg, _Client(), db, store)
            fc = {"id": 1, "name": "fc"}

            # Has fileUrl -> should NOT call get_card.
            syncer._download_card_media(
                fc,
                {"id": 10, "mediaType": MEDIA["Live"], "media": {"fileUrl": "https://cdn.example/list.m3u8"}},
            )
            self.assertEqual(calls, [])

            # Missing fileUrl -> SHOULD call get_card fallback.
            syncer._download_card_media(
                fc,
                {"id": 11, "mediaType": MEDIA["Live"], "media": {"playbackUrl": "https://playback.live-video.net/x.m3u8"}},
            )
            self.assertEqual(calls, [11])
        finally:
            db.close()

    # -- P3 logging_bridge -------------------------------------------------
    def test_p3_prune_deletes_rotated_backups_and_protects_current_on_clock_skew(self) -> None:
        from gui.logging_bridge import prune_session_logs

        logs = self._tmp / "logs"
        logs.mkdir(parents=True, exist_ok=True)

        old = logs / "session_20260101_000000_100.log"
        old.write_text("x" * 2048, encoding="utf-8")
        old_b1 = logs / "session_20260101_000000_100.log.1"
        old_b1.write_text("backup1", encoding="utf-8")
        old_b2 = logs / "session_20260101_000000_100.log.2"
        old_b2.write_text("backup2", encoding="utf-8")

        # Current session has an *older* timestamp (simulating clock skew)
        cur = logs / "session_20250101_000000_200.log"
        cur.write_text("x" * 2048, encoding="utf-8")

        newer = logs / "session_20261201_000000_300.log"
        newer.write_text("x" * 2048, encoding="utf-8")

        prune_session_logs(self._tmp, keep=2, current=cur)
        self.assertTrue(cur.exists(), "current session must survive even with older timestamp")
        self.assertTrue(newer.exists())
        self.assertFalse(old.exists())
        self.assertFalse(old_b1.exists(), "rotated backup .1 must be pruned")
        self.assertFalse(old_b2.exists(), "rotated backup .2 must be pruned")

    # -- P3 styles shim ----------------------------------------------------
    def test_p3_styles_is_clean_reexport(self) -> None:
        from gui import fluent_styles, styles

        self.assertIs(styles.stylesheet_for, fluent_styles.stylesheet_for)
        self.assertIs(styles.LOG_COLORS, fluent_styles.LOG_COLORS)
        self.assertIs(styles.APP_STYLE, fluent_styles.APP_STYLE)
        self.assertIs(styles._qss_file_url, fluent_styles._qss_file_url)
        lines = Path(styles.__file__).read_text(encoding="utf-8").splitlines()
        self.assertLess(len(lines), 30)

    # -- P2-4 log_view -----------------------------------------------------
    def test_p2_4_log_view_uses_qplaintextedit_and_smart_scroll(self) -> None:
        from gui.main_window import MainWindow

        src_build = inspect.getsource(MainWindow._build_ui)
        src_append = inspect.getsource(MainWindow._append_log)
        self.assertIn("QPlainTextEdit()", src_build)
        self.assertIn("appendHtml", src_append)
        self.assertIn("at_bottom", src_append)

    # -- P3 live merge cleanup & quote escape ------------------------------
    def test_p3_live_finalize_cleans_parts_dir_and_records_mp4_size(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "ffmpeg_path": sys.executable,
                "proxy": {},
            }
            r = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="7", title="it's live", url="http://x/a.m3u8")
            rec = r._register()
            r.parts_dir.mkdir(parents=True, exist_ok=True)
            p0 = r.parts_dir / "part_0000.ts"
            p0.write_bytes(b"x" * (250 * 1024))
            (r.parts_dir / "concat.txt").write_text("dummy", encoding="utf-8")

            merged_out = r.live_root / "merged.mp4"
            merged_out.write_bytes(b"m" * (210 * 1024))

            with mock.patch.object(r, "_merge", return_value=merged_out):
                r._finalize(rec)

            self.assertFalse(r.parts_dir.exists(), "empty parts_dir should be removed after merge")
            rows = db.list_live_recordings()
            self.assertEqual(rows[0]["status"], "completed")
            self.assertEqual(rows[0]["bytes"], 210 * 1024)
        finally:
            db.close()

    def test_p3_live_merge_escapes_single_quotes_in_concat_txt(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            quoted_media = self._tmp / "o'connor" / "media"
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(quoted_media),
                "ffmpeg_path": sys.executable,
                "proxy": {},
            }
            r = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="8", title="live", url="http://x/a.m3u8")
            r.parts_dir.mkdir(parents=True, exist_ok=True)
            p0 = r.parts_dir / "part_0000.ts"
            p0.write_bytes(b"ts")
            out = r.live_root / "out.mp4"

            fake_proc = mock.Mock()
            fake_proc.poll.return_value = 1
            fake_proc.returncode = 1
            fake_proc.wait.return_value = 1
            fake_proc.stderr = mock.Mock()
            fake_proc.stderr.read.return_value = b""
            with mock.patch.object(L.subprocess, "Popen", return_value=fake_proc):
                r._merge([p0], out)

            txt = (r.parts_dir / "concat.txt").read_text(encoding="utf-8")
            self.assertIn("o'\\''connor", txt)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
