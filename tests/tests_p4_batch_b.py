"""Offline regression tests for P4 Batch B (TASK-022, TASK-024)."""

from __future__ import annotations

import os
import shutil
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

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

import gui.main_window as mw  # noqa: E402
import gui.paths as gp  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from gui.config_bridge import collect_cfg_from_window, collect_job_sync_flags  # noqa: E402
from gui.live_tab import LiveTab  # noqa: E402
from gui.recent_tab import RecentSyncTab  # noqa: E402


class _DummyOwner(QWidget):
    def __init__(self, root: Path, cfg: dict) -> None:
        super().__init__()
        self.root = root
        self.cfg = cfg
        self._busy = False

    def _set_status(self, _msg: str) -> None:
        pass


class TestP4BatchB(unittest.TestCase):
    def test_live_tab_has_active_recording_no_db_query(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4b_live_"))
        try:
            app = QApplication.instance() or QApplication([])
            _ = app
            owner = _DummyOwner(tmp, {"db_path": str(tmp / "sqlite.db"), "media_dir": str(tmp / "media")})
            tab = LiveTab(owner)
            try:
                fake_watcher = mock.MagicMock()
                fake_watcher.isRunning.return_value = True
                tab.watcher = fake_watcher
                tab._active_rec_flag = False
                tab._has_recording_rows = False
                with mock.patch.object(tab, "_ensure_db", side_effect=AssertionError("must not query DB")):
                    self.assertFalse(tab.has_active_recording())
                    tab._has_recording_rows = True
                    self.assertTrue(tab.has_active_recording())
            finally:
                tab.watcher = None
                tab.shutdown()
                tab.deleteLater()
                owner.deleteLater()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_live_tab_async_poll_populates_table(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4b_async_"))
        try:
            db_path = tmp / "sqlite.db"
            db = Database(db_path, tool_root=tmp)
            db.upsert_fanclub(10, "Star Club", "{}")
            db.start_live_recording(
                fanclub_id=10,
                card_id="c-async",
                title="Async Test Live",
                url="https://example.invalid/live.m3u8",
                url_fp="fp-c-async",
            )
            db.close()

            app = QApplication.instance() or QApplication([])
            owner = _DummyOwner(tmp, {"db_path": str(db_path), "media_dir": str(tmp / "media")})
            tab = LiveTab(owner)
            try:
                tab.tbl.setRowCount(0)
                tab._last_table_sig = None
                tab.refresh_table_async(force=True)
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and tab.tbl.rowCount() == 0:
                    app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(tab.tbl.rowCount(), 1)
                self.assertTrue(tab._has_recording_rows)
            finally:
                tab.shutdown()
                tab.deleteLater()
                owner.deleteLater()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_recent_tab_keyword_debounce(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4b_recent_"))
        try:
            app = QApplication.instance() or QApplication([])
            owner = _DummyOwner(tmp, {"db_path": str(tmp / "sqlite.db")})
            tab = RecentSyncTab(owner)
            try:
                tab._keyword_timer.setInterval(40)
                calls: list[str] = []
                orig = tab._apply_filter_and_render

                def _spy() -> None:
                    calls.append(tab._keyword_filter)
                    orig()

                tab._apply_filter_and_render = _spy  # type: ignore[method-assign]
                tab._keyword_timer.timeout.disconnect()
                tab._keyword_timer.timeout.connect(_spy)

                for txt in ("a", "ab", "abc", "abcd"):
                    tab._on_keyword_edited(txt)
                # Not called synchronously on each keystroke
                self.assertEqual(calls, [])

                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not calls:
                    app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(calls, ["abcd"])
            finally:
                tab.shutdown()
                tab.deleteLater()
                owner.deleteLater()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_main_window_progress_throttles_tray_refresh(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4b_prog_"))
        orig_mw = mw.app_root
        orig_gp = gp.app_root
        try:
            (tmp / "media").mkdir(parents=True)
            (tmp / "config.yaml").write_text(
                (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            app = QApplication.instance() or QApplication([])
            _ = app
            mw.app_root = lambda: tmp
            gp.app_root = lambda: tmp

            win = mw.MainWindow()
            try:
                win._busy = True
                win._last_progress_pct = 0
                win._last_tray_refresh_mono = 0.0
                with mock.patch.object(win, "_refresh_tray_state") as m_tray:
                    # 5 rapid ticks at the same percentage -> only 1 tray refresh
                    for i in range(5):
                        win._on_worker_progress(25, f"downloading {i}", {"job_done": i, "job_total": 10})
                    self.assertEqual(m_tray.call_count, 1)
                    # Percentage change -> triggers refresh
                    win._on_worker_progress(26, "downloading 5", {"job_done": 5, "job_total": 10})
                    self.assertEqual(m_tray.call_count, 2)
            finally:
                win._busy = False
                win.close()
                win.deleteLater()
        finally:
            mw.app_root = orig_mw
            gp.app_root = orig_gp
            shutil.rmtree(tmp, ignore_errors=True)

    def test_config_bridge_roundtrip(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_p4b_cfg_"))
        orig_mw = mw.app_root
        orig_gp = gp.app_root
        try:
            (tmp / "media").mkdir(parents=True)
            (tmp / "config.yaml").write_text(
                (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            app = QApplication.instance() or QApplication([])
            _ = app
            mw.app_root = lambda: tmp
            gp.app_root = lambda: tmp

            win = mw.MainWindow()
            try:
                win.ed_id.setText("user42")
                win.chk_def_tl_other.setChecked(False)
                win.chk_px_media.setChecked(True)
                collected = collect_cfg_from_window(win, dict(win.cfg))
                self.assertEqual(collected["fanicon_id"], "user42")
                self.assertFalse(collected["sync"]["timeline_other"])
                self.assertTrue(collected["proxy"]["for_media"])

                job_flags = collect_job_sync_flags(win)
                self.assertFalse(job_flags["timeline_other"])
            finally:
                win.close()
                win.deleteLater()
        finally:
            mw.app_root = orig_mw
            gp.app_root = orig_gp
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
