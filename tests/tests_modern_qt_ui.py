"""Real widget integration, with no network, tray, account, or persistent settings."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QFrame

import gui.main_window as mw
from gui.fluent_styles import tokens_for
from gui.live_tab import _LiveProbeConfirmDialog
from gui.motion import finish_motion


class WorkspaceCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setQuitOnLastWindowClosed, self.app.quitOnLastWindowClosed())
        for owner, name, value in (
            (mw, "app_root", Path(tmp.name)),
            (mw.MainWindow, "_setup_logging", None),
            (mw.MainWindow, "refresh_local_status", None),
            (mw.WakeServer, "start", None),
            (mw.TrayController, "is_available", False),
            (mw.logging, "shutdown", None),
        ):
            guard = patch.object(owner, name, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)
        self.win = mw.MainWindow()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.win.resize(1000, 680)
        self.win.show()
        self.settle()

    def settle(self):
        for _ in range(4):
            self.app.processEvents()


class TestWorkspace(WorkspaceCase):
    def test_navigation_and_global_commands_keep_the_existing_routes(self):
        w = self.win
        self.assertEqual(w.tabs.count(), 7)
        for i in range(7):
            button = w._nav.button(i)
            self.assertEqual(button.shortcut().toString(), f"Ctrl+{i + 1}")
            button.click()
            self.assertEqual(w.tabs.currentIndex(), i)
            self.assertEqual(w._page_title.text(), w.tabs.tabText(i))
        self.assertTrue(w._focus_tab("最近同步"))
        self.assertEqual(w._nav.checkedId(), 1)
        with patch.object(w, "on_sync") as sync:
            w.btn_sync.click()
            w.btn_sync_full.click()
            w._set_busy(True)
            w.btn_sync.click()
            w.btn_sync_full.click()
            self.assertTrue(w.btn_stop.isEnabled())
            w._set_busy(False)
            self.assertFalse(w.btn_stop.isEnabled())
            self.assertEqual(sync.call_args_list, [call(full=False), call(full=True)])

    def test_inspector_and_view_changes_preserve_items_and_selection(self):
        w = self.win
        w._focus_tab("最近同步")
        t = w.recent_tab
        self.settle()
        self.assertFalse(t._inspector.isVisible())
        t.btn_details.click()
        self.settle()
        self.assertTrue(t._inspector.isVisible())
        t._rows = [
            dict(id=i, _filename=f"{i}.png", _cat="fail", status="fail",
                 error="missing file " * 80, media_kind="image", _exists=False)
            for i in range(32)
        ]
        t._apply_filter_and_render()
        t.grid.setCurrentRow(12)
        self.settle()
        details = t.lbl_meta_detail
        self.assertGreaterEqual(details.height(), details.heightForWidth(details.width()))
        bar = t._preview_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertGreater(bar.value(), 0)
        t.grid.setCurrentRow(13)
        self.settle()
        self.assertEqual(bar.value(), 0)
        t.grid.setCurrentRow(12)
        item = t.grid.currentItem()
        with patch.object(t._thumb_loader, "request") as request, \
                patch.object(t._thumb_loader, "bump_generation") as reset:
            t.btn_view_list.click()
            self.assertEqual(t.tbl.currentRow(), 12)
            t.btn_view_grid.click()
            t.btn_details.click()
            finish_motion(w)
            self.settle()
            self.assertFalse(t._inspector.isVisible())
            width = t.grid.viewport().width()
            t.btn_details.click()
            finish_motion(w)
            self.settle()
            self.assertTrue(t._drawer.isVisible())
            self.assertEqual(t.grid.viewport().width(), width)
            for theme in ("light", "dark"):
                w._apply_theme(theme, persist=False)
                self.settle()
                self.assertEqual(t._preview_placeholder, "fail")
                self.assertIsNotNone(t._preview_raw)
                body = t.findChild(QFrame, "InspectorBody")
                self.assertEqual(body.grab().toImage().pixelColor(3, 3), QColor(tokens_for(theme)["stage"]))
                for btn in (t.btn_open_file, t.btn_lightbox, t.btn_reveal_dir, t.btn_copy_url):
                    self.assertTrue(btn.isVisible())
                    self.assertTrue(w.rect().contains(btn.mapTo(w, btn.rect().bottomRight())))
            self.assertIs(t.grid.currentItem(), item)
            self.assertEqual(t._selected_idx, 12)
            reset.assert_not_called()
            request.assert_not_called()

    def test_preflight_cannot_start_with_an_empty_target_list(self):
        dialog = _LiveProbeConfirmDialog([{"card_id": 12}, {"card_id": 13}], self.win)
        self.addCleanup(dialog.deleteLater)
        dialog.list_widget.item(1).setCheckState(Qt.Unchecked)
        self.assertEqual(dialog.selected_targets(), [{"card_id": 12}])
        self.assertTrue(dialog.btn_ok.isEnabled())
        dialog.list_widget.item(0).setCheckState(Qt.Unchecked)
        self.assertFalse(dialog.btn_ok.isEnabled())
        self.assertEqual(dialog.selected_targets(), [])
        self.assertIn("0 / 2", dialog.lbl_selected.text())
