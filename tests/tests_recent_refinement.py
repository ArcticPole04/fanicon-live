"""Offline interaction checks for the media inspector and its native Qt views."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QMovie, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QVBoxLayout, QWidget

from gui import recent_tab as recent
from gui.styles import stylesheet_for
from gui.motion import finish_motion


def _row(mid, status="ok", kind="image"):
    ext = {"image": "jpg", "voice": "m4a", "video": "mp4", "live": "mp4"}[kind]
    name = f"写真_日本語 · {mid}.{ext}"
    return dict(
        id=mid, ref_id=mid, status=status, media_kind=kind, source="timeline",
        _cat="fail" if status == "fail" else kind, fanclub_id=1 + mid % 2,
        fanclub_name="星空" if mid % 2 == 0 else "昨日",
        _filename=name, _abs_path=Path("mock-media") / name,
        _size=18432, _exists=status == "ok", url=f"https://example.invalid/{mid}",
    )


class TestRecentRefinement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def setUp(self):
        self.win = win = QWidget()
        win.setAttribute(Qt.WA_DontShowOnScreen)
        win.setStyleSheet(stylesheet_for("dark"))
        win.theme, win.cfg, win._busy = "dark", {}, False
        win.on_retry_failed = Mock()
        win._set_status = Mock()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        guard = patch.object(recent, "find_ffmpeg", return_value=None)
        guard.start()
        self.addCleanup(guard.stop)
        self.tab = t = recent.RecentSyncTab(win)
        self.addCleanup(t.shutdown)
        # No project DB, network, shell or background file I/O.
        t._ensure_db = Mock(return_value=None)
        self.pm = QPixmap(240, 135)
        self.pm.fill(Qt.white)
        t._thumb_loader.request = Mock(return_value=self.pm)
        layout = QVBoxLayout(win)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(t)
        win.resize(1100, 630)
        win.show()
        self.settle()

    def show_rows(self, rows):
        t = self.tab
        t._rows = rows
        t._sync_fanclub_combo(rows)
        t._apply_filter_and_render()
        self.settle()

    def test_stable_id_and_viewport_through_filters_view_and_refresh(self):
        t = self.tab
        self.show_rows([_row(i) for i in range(100, 200)])
        t.grid.setCurrentRow(24)
        self.settle()
        t.cmb_fanclub.setCurrentIndex(t.cmb_fanclub.findData(1))
        self.settle()
        self.assertEqual((t._selected["id"], t.grid.currentRow()), (124, 12))
        t.btn_view_list.click()
        self.assertEqual(t.tbl.currentRow(), 12)
        t.ed_keyword.setText("no-result")
        t._apply_keyword_now()
        self.assertTrue(t.btn_clear_filters.isVisible())
        self.assertFalse(t.btn_open_file.isEnabled())
        t.btn_clear_filters.click()
        self.assertEqual(t._selected["id"], 124)
        self.show_rows([_row(i) for i in reversed(range(100, 200))])
        self.assertEqual((t._selected["id"], t.tbl.currentRow()), (124, 75))
        t.btn_view_grid.click()
        self.settle()
        t.grid.verticalScrollBar().setValue(180)
        self.settle()
        anchor = t._visible_anchor()
        self.assertIsNotNone(anchor)
        self.assertNotEqual(anchor[0], 124)
        t._apply_filter_and_render()
        self.settle()
        self.assertEqual(t._visible_anchor(), anchor)
        self.assertEqual(t._selected["id"], 124)

    def test_bulk_retry_is_global_single_retry_is_scoped_and_busy_blocks_each_route(self):
        t = self.tab
        db = Mock()
        db.get_meta.return_value = None
        db.list_recent_media.return_value = [_row(i, "fail") for i in (4001, 4002)]
        db.fetchone.return_value = (23,)
        t._ensure_db.return_value = db
        t.refresh()
        t.cmb_fanclub.setCurrentIndex(t.cmb_fanclub.findData(1))
        self.settle()
        self.assertEqual(t.grid.count(), 1)
        self.assertIn("全库", t.btn_retry_failed.text())
        self.assertIn("23", t.btn_retry_failed.text())
        t.btn_open_file.click()
        t.btn_retry_failed.click()
        self.assertEqual(self.win.on_retry_failed.call_args_list, [call([4002]), call(None)])
        seen = []

        class InspectMenu(QMenu):
            def exec(self, _pos):
                retry = next(a for a in self.actions() if a.text() == "重试下载")
                seen.append(retry.isEnabled())
                retry.trigger()

        self.win.on_retry_failed.reset_mock()
        t.set_busy(True)
        point = t.grid.visualItemRect(t.grid.item(0)).center()
        QTest.mouseClick(t.grid.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseDClick(t.grid.viewport(), Qt.LeftButton, pos=point)
        t.btn_retry_failed.click()
        t._on_retry_all_failed()
        t._on_preview_double_clicked()
        with patch.object(recent, "QMenu", InspectMenu):
            t._on_grid_context_menu(point)
            self.win.on_retry_failed.assert_not_called()
            t.set_busy(False)
            t._on_grid_context_menu(point)
        self.assertEqual(seen, [False, True])
        self.win.on_retry_failed.assert_called_once_with([4002])

    def test_open_lightbox_copy_and_reveal_use_current_media_not_stale_selection(self):
        t = self.tab
        rows = [_row(18), _row(91, kind="voice"), _row(52)]
        self.show_rows(rows)
        t.btn_view_list.click()
        self.settle()
        point = t.tbl.visualItemRect(t.tbl.item(2, 3)).center()
        with patch.object(recent, "open_file", return_value=True) as opened, \
                patch.object(recent, "ImageLightboxDialog") as dialog, \
                patch.object(recent, "reveal_in_explorer", return_value=True) as reveal, \
                patch.object(recent, "QGuiApplication") as gui:
            QTest.mouseClick(t.tbl.viewport(), Qt.LeftButton, pos=point)
            QTest.mouseDClick(t.tbl.viewport(), Qt.LeftButton, pos=point)
            opened.assert_called_once_with(rows[2]["_abs_path"])
            t.btn_reveal_dir.click()
            reveal.assert_called_once_with(rows[2]["_abs_path"])
            t.btn_copy_url.click()
            gui.clipboard.return_value.setText.assert_called_once_with(rows[2]["url"])
            t.btn_lightbox.click()
            self.assertEqual(dialog.call_args.kwargs["start_index"], 1)
            self.assertEqual([i["path"] for i in dialog.call_args.args[0]],
                             [rows[0]["_abs_path"], rows[2]["_abs_path"]])
            t.lbl_preview.doubleClicked.emit()
            self.assertEqual(dialog.return_value.exec.call_count, 2)

    def test_placeholder_failure_is_not_download_failure_and_stale_jobs_are_ignored(self):
        t = self.tab
        t._thumb_loader.request.return_value = None
        self.show_rows([_row(7), _row(8, "fail"), dict(_row(9), _exists=False), _row(10, kind="voice")])
        loader = t._thumb_loader
        self.assertEqual(t._preview_placeholder, "loading")
        self.assertEqual(t.grid.item(0).data(recent._ROLE_META)["badge"], "")
        loader._on_worker_ready(loader.generation - 1, "grid:0", QImage())
        self.assertEqual(t.grid.item(0).data(recent._ROLE_PLACEHOLDER), "loading")
        loader._on_worker_ready(loader.generation, "grid:0", QImage())
        self.assertEqual(t.grid.item(0).data(recent._ROLE_PLACEHOLDER), "unavailable")
        loader.unavailable.emit("preview:0")
        self.assertEqual(t._preview_placeholder, "unavailable")
        self.assertEqual(t.btn_open_file.text(), "打开文件")
        self.assertTrue(t.btn_open_file.isEnabled())
        t.grid.setCurrentRow(1)
        loader.ready.emit("preview:0", self.pm)
        self.assertEqual(t._preview_placeholder, "fail")
        t.grid.setCurrentRow(2)
        self.assertEqual(t.tbl.item(2, 5).text(), "本地缺失")
        self.assertFalse(t.btn_open_file.isEnabled())
        t.grid.setCurrentRow(3)
        self.assertEqual(t.lbl_meta_badge.text(), "语音")
        self.assertFalse(t.btn_lightbox.isEnabled())

    def test_animation_refits_after_a_portrait_selection_and_window_resize(self):
        self.show_rows([_row(7)])
        preview = self.tab.lbl_preview
        movie = QMovie(self.tab)
        preview.set_animation(movie, QSize(600, 1200))
        self.settle()
        initial = movie.scaledSize()
        self.win.resize(1000, 485)
        self.settle()
        reduced = movie.scaledSize()
        self.assertGreater(initial.height(), reduced.height())
        self.assertLessEqual(reduced.height(), preview.height())
        self.assertLessEqual(abs(reduced.height() - 2 * reduced.width()), 1)
        self.win.resize(1100, 630)
        self.settle()
        self.assertEqual(movie.scaledSize(), initial)

    def test_inspector_wraps_long_unbroken_text_and_restores_an_adjusted_width(self):
        t = self.tab
        diagnostic = "未能下载：" + "A" * 1200 + "<b>不可解析为 HTML</b>"
        self.show_rows([dict(_row(87, "fail"), error=diagnostic), _row(88)])
        notes = t.lbl_meta_detail
        bar = t._preview_scroll.verticalScrollBar()
        self.assertIn(diagnostic, notes.text())
        self.assertGreater(notes.heightForWidth(notes.width()), 0)
        self.assertGreaterEqual(notes.height(), notes.heightForWidth(notes.width()))
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(notes.horizontalScrollBar().maximum(), 0)
        self.assertEqual(notes.verticalScrollBar().maximum(), 0)
        bar.setValue(bar.maximum())
        self.assertTrue(t.btn_open_file.isVisible())
        t.grid.setCurrentRow(1)
        self.settle()
        self.assertEqual(bar.value(), 0)
        t.splitter.moveSplitter(t.splitter.width() - 398, 1)
        self.settle()
        width = t._inspector.width()
        self.assertGreater(width, 340)
        t.btn_details.click()
        self.assertEqual(t.layout_state(), {"preview_hidden": True, "preview_width": width, "density": "standard"})
        t.restore_layout({"preview_width": width, "preview_hidden": False})
        self.win.resize(800, 560)
        self.settle()
        self.assertFalse(t._inspector.isVisible())
        self.assertFalse(t.layout_state()["preview_hidden"])
        t.btn_details.click()
        self.settle()
        self.assertTrue(t._inspector.isVisible())
        finish_motion(self.win)
        self.assertEqual(t._drawer.geometry(), t.splitter.geometry())
        self.assertGreaterEqual(t._inspector.width(), 260)
        self.assertEqual(t.layout_state()["preview_width"], width)
        self.win.resize(1100, 630)
        self.settle()
        self.assertEqual(t._inspector.width(), width)
        self.assertLess(t.lbl_preview.height(), t.lbl_preview.width())
        self.assertEqual(t._selected["id"], 88)
