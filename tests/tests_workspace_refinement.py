"""Bounded workspace geometry and failure feedback: real Qt, synthetic media."""
from __future__ import annotations

from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QDialog

from gui import main_window as mw
from gui.prefs import load_prefs, save_prefs
from gui.thumbnails import ThumbnailLoader
from tests.tests_modern_qt_ui import WorkspaceCase


class TestWorkspaceRefinement(WorkspaceCase):
    def reopen(self, size=(1536, 960)):
        self.win.close()
        self.settle()
        self.win = w = mw.MainWindow()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w.setAttribute(Qt.WA_DontShowOnScreen, True)
        w.resize(*size)
        w.show()
        w._focus_tab("最近同步")
        self.settle()
        return w

    def test_drag_values_survive_fold_resize_reopen_and_corrupt_state(self):
        w = self.win
        w.resize(1536, 960)
        w._focus_tab("最近同步")
        self.settle()
        self.assertFalse(w._nav_compact)
        self.assertTrue(w._log_collapsed)
        w.btn_toggle_log.click()
        self.settle()
        w._rail_splitter.moveSplitter(225, 1)
        split = w.workspace_splitter
        split.moveSplitter(split.height() - split.handleWidth() - 210, 1)
        inspector = w.recent_tab.splitter
        inspector.moveSplitter(inspector.width() - inspector.handleWidth() - 380, 1)
        self.settle()
        self.assertEqual([w._nav_width, w._log_height, w.recent_tab.layout_state()["preview_width"]], [225, 210, 380])
        w.btn_nav_toggle.click()
        w.recent_tab.btn_details.click()
        self.settle()
        w = self.reopen()
        self.assertTrue(w._nav_compact)
        self.assertFalse(w.recent_tab._inspector.isVisible())
        self.assertTrue(w.log_view.isVisible())
        self.assertEqual(w.workspace_splitter.sizes()[1], 210)
        w.recent_tab.btn_details.click()
        w.btn_nav_toggle.click()
        self.settle()
        self.assertEqual(w._sidebar.width(), 225)
        self.assertEqual(w.recent_tab.splitter.sizes()[1], 380)
        w.resize(1024, 768)
        self.settle()
        self.assertTrue(w._nav_compact)
        w.resize(1536, 960)
        self.settle()
        self.assertFalse(w._nav_compact)
        self.assertEqual(w._sidebar.width(), 225)
        w.close()
        save_prefs(w.root, {"workspace_layout": {
            "nav_width": -1, "log_height": 99999999, "nav_compact": "false",
            "log_collapsed": False, "preview_hidden": 1, "preview_width": "1",
        }, "unrelated": "unchanged"})
        w = self.reopen((1024, 768))
        self.assertFalse(w.recent_tab._inspector.isVisible())
        self.assertIs(w.recent_tab.layout_state()["preview_hidden"], False)
        w.recent_tab.btn_details.click()
        self.settle()
        self.assertTrue(w.recent_tab._inspector.isVisible())
        self.assertLessEqual(w._log_wrap.height(), int(w.workspace_splitter.height() * .35))
        self.assertGreater(w.recent_tab.grid.width(), 0)
        self.assertEqual(load_prefs(w.root)["unrelated"], "unchanged")

    def test_compact_area_includes_live_inspector_and_preserves_routes(self):
        w = self.win
        w.resize(1536, 960)
        w._focus_tab("最近同步")
        rt = w.recent_tab
        rt._rows = [dict(id=i, _filename=f"长标题_{i}.png", _cat="fail", status="fail", media_kind="image",
                         _exists=False, error="连接中断") for i in range(120)]
        rt._apply_filter_and_render()
        self.settle()
        w.btn_nav_toggle.click()
        self.settle()
        self.assertTrue(w._nav_compact)
        self.assertTrue(rt.grid.isVisible() and rt._inspector.isVisible())
        self.assertFalse(w.log_view.isVisible())
        vp = rt.grid.viewport()
        self.assertEqual(w.size(), QSize(1536, 960))
        self.assertGreaterEqual(100 * vp.width() * vp.height(), 55 * w.width() * w.height())
        for index in range(7):
            button = w._nav.button(index)
            self.assertEqual(button.accessibleName(), w.tabs.tabText(index))
            self.assertTrue(button.text().strip())
            self.assertEqual(button.shortcut().toString(), f"Ctrl+{index + 1}")
            button.click()
            self.assertEqual(w.tabs.currentIndex(), index)
        w._overview.setAttribute(Qt.WA_DontShowOnScreen, True)
        w.btn_overview.click()
        self.settle()
        self.assertIsInstance(w._overview, QDialog)
        self.assertTrue(w._overview.isVisible())
        self.assertTrue(all(x.isVisible() for x in w.stat_labels.values()))
        w._overview.reject()

    def test_diagnostics_do_not_steal_focus_and_progress_does_not_force_width(self):
        w = self.win
        w._focus_tab("最近同步")
        self.settle()
        before = self.app.focusWidget()
        for level in ("INFO", "WARNING", "ERROR", "CRITICAL"):
            w._append_log(level, level + " <&>")
        self.assertIs(self.app.focusWidget(), before)
        self.assertEqual((w._unread_errors, w._unread_warnings), (2, 1))
        self.assertIn("2 错误", w.btn_toggle_log.text())
        self.assertIn("1 警告", w.btn_toggle_log.text())
        self.assertTrue(w._log_collapsed)
        w.btn_toggle_log.click()
        self.settle()
        self.assertIn("CRITICAL <&>", w.log_view.toPlainText())
        self.assertEqual((w._unread_errors, w._unread_warnings), (0, 0))
        w.btn_clear_log.click()
        self.assertEqual(w.log_view.toPlainText(), "")
        w.btn_toggle_log.click()
        w._set_busy(True, "正在同步")
        worker = Mock()
        worker.isRunning.return_value = True
        w._worker = worker
        try:
            w._on_worker_progress(34, "处理中" * 300, {"job_done": 34, "job_total": 100})
            self.settle()
            self.assertTrue(w.btn_stop.isVisible() and w.btn_stop.isEnabled())
            self.assertTrue(w.rect().contains(w.btn_stop.mapTo(w, w.btn_stop.rect().bottomRight())))
            self.assertEqual(w.progress.value(), 34)
            self.assertIn("34%", w.lbl_busy.text())
            w.btn_stop.click()
            worker.request_cancel.assert_called_once_with()
            w._on_worker_progress(40, "后台仍在收尾", {})
            self.assertIn("正在停止", w.lbl_busy.text())
            self.assertTrue(w._busy)
            self.assertFalse(w.btn_stop.isEnabled())
        finally:
            w._worker = None
            w._set_busy(False)

    def test_tab_and_backtab_can_enter_and_leave_the_hidden_tab_stack(self):
        w = self.win
        w._focus_tab("最近同步")
        self.app.setActiveWindow(w)
        self.settle()
        w.btn_appearance.setFocus()
        self.assertIs(self.app.focusWidget(), w.btn_appearance)
        QTest.keyClick(w.btn_appearance, Qt.Key_Tab)
        self.settle()
        self.assertIs(self.app.focusWidget(), w.recent_tab.cmb_fanclub)
        QTest.keyClick(w.recent_tab.cmb_fanclub, Qt.Key_Tab)
        self.assertIs(self.app.focusWidget(), w.recent_tab.ed_keyword)
        QTest.keyClick(w.recent_tab.ed_keyword, Qt.Key_Backtab)
        QTest.keyClick(w.recent_tab.cmb_fanclub, Qt.Key_Backtab)
        self.assertIs(self.app.focusWidget(), w.btn_appearance)
        # A button accelerator schedules animateClick(). Await the actual
        # page transition, not a fixed delay subject to desktop/CI load.
        changed = QSignalSpy(w.tabs.currentChanged)
        QTest.keyClick(w.btn_appearance, Qt.Key_3, Qt.ControlModifier)
        if not changed.count():
            self.assertTrue(changed.wait(1500), "Ctrl+3 did not activate the Live page")
        self.assertEqual(changed.count(), 1)
        self.assertEqual(w.tabs.currentIndex(), 2)
        for page, target in ((1, w.recent_tab.ed_keyword), (2, w.live_tab.tbl), (1, w.btn_nav_toggle)):
            w.tabs.setCurrentIndex(page)
            self.settle()
            target.setFocus()
            self.assertIs(self.app.focusWidget(), target)
            QTest.keyClick(target, Qt.Key_Tab, Qt.ControlModifier)
            self.settle()
            self.assertEqual(w.tabs.currentIndex(), page + 1)
            QTest.keyClick(self.app.focusWidget() or w, Qt.Key_Tab, Qt.ControlModifier | Qt.ShiftModifier)
            self.settle()
            self.assertEqual(w.tabs.currentIndex(), page)

    def test_failed_thumbnail_completes_and_same_key_can_retry(self):
        loader = ThumbnailLoader(parent=self.win)
        self.addCleanup(loader.shutdown)
        errors, ready = [], []
        loader.unavailable.connect(errors.append)
        loader.ready.connect(lambda key, image: ready.append(key))
        stale_gen = loader.generation
        loader.bump_generation()
        loader._on_worker_ready(stale_gen, "k", QImage())
        self.assertEqual(errors, [])
        image = QImage(2, 2, QImage.Format_RGB32)
        image.fill(Qt.red)
        with patch("gui.thumbnails.extract_thumbnail_sync", side_effect=[None, OSError("bad file"), image]):
            for _ in range(3):
                loader.request("k", self.win.root / "unavailable.png", QSize(4, 4))
                self.assertTrue(loader._pool.waitForDone(2000))
                self.settle()
                self.assertFalse(loader._inflight)
                self.assertNotIn("k", loader._key_meta)
        self.assertEqual(errors, ["k", "k"])
        self.assertEqual(ready, ["k"])
