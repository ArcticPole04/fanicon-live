"""Offline regression tests for P4 Batch A (TASK-023, TASK-025, TASK-026)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import gui.main_window as mw  # noqa: E402
import gui.paths as gp  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.exporter import ArchiveExporter, ExportOptions  # noqa: E402
from fanicon_archive.live import _terminate  # noqa: E402
from fanicon_archive.search import SearchQuery, search_archive  # noqa: E402


class TestP4BatchA(unittest.TestCase):
    def test_search_20k_early_stop_performance(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4_search_"))
        try:
            db = Database(tmp / "bench.db", tool_root=tmp)
            db.upsert_fanclub(1, "Test Club", "{}")
            cur = db.conn.cursor()
            cards = [
                (
                    i + 1,
                    1,
                    1700000000 + i,
                    json.dumps({"id": i + 1, "title": f"Card {i}", "content": f"Body {i} common_kw"}),
                )
                for i in range(5000)
            ]
            cur.executemany(
                "INSERT INTO cards(id, fanclub_id, created_at, raw_json) VALUES (?,?,?,?)",
                cards,
            )
            msgs = [
                (
                    f"m{i}",
                    "group_chat",
                    1,
                    1700000000 + i,
                    json.dumps(
                        {
                            "id": f"m{i}",
                            "body": f"Chat {i} common_kw",
                            "sender": {"name": "Icon", "isIcon": True},
                        }
                    ),
                )
                for i in range(15000)
            ]
            cur.executemany(
                "INSERT INTO messages(id, source, fanclub_id, created_at, raw_json) VALUES (?,?,?,?,?)",
                msgs,
            )
            db.conn.commit()

            t0 = time.perf_counter()
            hits, trunc = search_archive(
                db, SearchQuery(keyword="common_kw", limit=200), tool_root=tmp
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(len(hits), 200)
            self.assertTrue(trunc)
            self.assertLess(elapsed_ms, 1000.0)
            self.assertGreaterEqual(hits[0].created_ts, hits[-1].created_ts)
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_terminate_sends_q_before_kill(self) -> None:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; line = sys.stdin.readline(); sys.exit(0 if line.strip() == 'q' else 9)",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        _terminate(proc)
        self.assertEqual(proc.poll(), 0)

    def test_terminate_sends_q_binary_stdin(self) -> None:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; line = sys.stdin.buffer.readline(); sys.exit(0 if line.strip() == b'q' else 9)",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _terminate(proc)
        self.assertEqual(proc.poll(), 0)

    def test_commit_data_request_bypasses_tray_and_prompt(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4_commit_"))
        orig_app_root_mw = mw.app_root
        orig_app_root_gp = gp.app_root
        try:
            (tmp / "media").mkdir(parents=True)
            (tmp / "config.yaml").write_text(
                (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (tmp / "gui_prefs.json").write_text(
                json.dumps({"close_to_tray": True, "auto_focus_recent": False}),
                encoding="utf-8",
            )
            app = QApplication.instance() or QApplication([])
            _ = app
            mw.app_root = lambda: tmp
            gp.app_root = lambda: tmp

            win = mw.MainWindow()
            try:
                fake_worker = mock.MagicMock()
                fake_worker.isRunning.return_value = True
                fake_worker.wait.return_value = True
                win._worker = fake_worker

                with mock.patch.object(
                    mw.QMessageBox, "question", side_effect=AssertionError("must not prompt")
                ):
                    win.on_session_commit_data()
                    self.assertTrue(win.close())
                fake_worker.request_cancel.assert_called()
            finally:
                win.deleteLater()
        finally:
            mw.app_root = orig_app_root_mw
            gp.app_root = orig_app_root_gp
            shutil.rmtree(tmp, ignore_errors=True)

    def test_exporter_special_dir_and_md_xss(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4_export_"))
        try:
            db = Database(tmp / "exp.db", tool_root=tmp)
            db.upsert_fanclub(42, "Club #1? 100% <script>", "{}")
            db.upsert_card(
                {
                    "id": 1001,
                    "title": "<script>alert(1)</script>",
                    "content": "hello <script>evil()</script>",
                    "createdAt": "2026-12-01T10:00:00Z",
                    "author": {"name": "Star <img onerror=x>"},
                },
                fanclub_id=42,
            )
            media_file = tmp / "media" / "pic [1] #a.jpg"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            media_file.write_bytes(b"fakejpg")
            db.upsert_media(
                fanclub_id=42,
                source="timeline",
                ref_id="1001",
                media_kind="image",
                url="https://example.invalid/a.jpg",
                url_fp="fp-a-jpg",
                local_path="media/pic [1] #a.jpg",
                status="ok",
            )

            from fanicon_archive.exporter import _quote_rel_path

            self.assertEqual(_quote_rel_path("Club #1? 100%/index.html"), "Club%20%231%3F%20100%25/index.html")

            exporter = ArchiveExporter(db, tmp)
            html_out = tmp / "out_html"
            exporter.export(ExportOptions(out_dir=html_out, fmt="html"))
            root_html = (html_out / "index.html").read_text(encoding="utf-8")
            self.assertIn("%23", root_html)
            self.assertIn("%25", root_html)
            self.assertNotIn("<script>alert(1)</script>", root_html)

            md_out = tmp / "out_md"
            exporter.export(ExportOptions(out_dir=md_out, fmt="md"))
            root_md = (md_out / "README.md").read_text(encoding="utf-8")
            self.assertIn("%23", root_md)
            self.assertIn("%25", root_md)
            self.assertNotIn("<script>", root_md)

            tl_md_files = list((md_out).glob("**/timeline/*.md"))
            self.assertEqual(len(tl_md_files), 1)
            tl_md = tl_md_files[0].read_text(encoding="utf-8")
            self.assertNotIn("<script>", tl_md)
            self.assertIn("&lt;script&gt;", tl_md)
            self.assertIn(r"pic \[1\]", tl_md)
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_archive_tab_overwrite_confirm(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4_arch_"))
        try:
            non_empty = tmp / "exports"
            non_empty.mkdir(parents=True)
            (non_empty / "existing.txt").write_text("keep", encoding="utf-8")

            app = QApplication.instance() or QApplication([])
            _ = app
            from gui.archive_tab import ArchiveTab

            owner = mock.MagicMock()
            owner.root = tmp
            owner.cfg = {"db_path": str(tmp / "sqlite.db")}
            tab = ArchiveTab(owner)
            try:
                tab.ed_export_dir.setText(str(non_empty))
                with mock.patch("gui.archive_tab.QMessageBox.question", return_value=QMessageBox.No):
                    tab.on_start_export()
                owner.on_export_archive.assert_not_called()

                with mock.patch("gui.archive_tab.QMessageBox.question", return_value=QMessageBox.Yes):
                    tab.on_start_export()
                owner.on_export_archive.assert_called_once()
            finally:
                tab.deleteLater()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_sync_ok_does_not_steal_focus_from_other_tab(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4_focus_"))
        orig_app_root_mw = mw.app_root
        orig_app_root_gp = gp.app_root
        try:
            (tmp / "media").mkdir(parents=True)
            (tmp / "config.yaml").write_text(
                (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (tmp / "gui_prefs.json").write_text(
                json.dumps({"auto_focus_recent": False}),
                encoding="utf-8",
            )
            app = QApplication.instance() or QApplication([])
            _ = app
            mw.app_root = lambda: tmp
            gp.app_root = lambda: tmp

            win = mw.MainWindow()
            try:
                # Switch to a non-0 tab (e.g. Archive / Settings)
                target_idx = win.tabs.count() - 1
                win.tabs.setCurrentIndex(target_idx)
                win._on_sync_ok({"_summary": {"new_cards": 1}})
                self.assertEqual(win.tabs.currentIndex(), target_idx)
            finally:
                win.close()
                win.deleteLater()
        finally:
            mw.app_root = orig_app_root_mw
            gp.app_root = orig_app_root_gp
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
