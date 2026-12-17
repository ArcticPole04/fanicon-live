"""R2.1: exercise the moved commands on real Qt controls with offline workers."""

from __future__ import annotations

from unittest.mock import Mock, patch

from tests.tests_modern_qt_ui import WorkspaceCase, mw

from PySide6.QtCore import QAbstractAnimation, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from gui.motion import Motion
from gui.styles import tokens_for


class TestBrandWorkspace(WorkspaceCase):
    def test_moved_commands_keep_selection_and_confirm_full_scan(self):
        w = self.win
        cfg = {"sync": {}, "session_path": w.root / "missing"}
        with (
            patch.object(w, "_persist_cfg", return_value=cfg),
            patch.object(w, "_cfg_for_job", return_value=cfg),
            patch.object(w, "_save_background_config"),
            patch.object(w, "_bind_worker") as bind,
            patch.object(mw, "CommunitiesWorker") as fetch,
            patch.object(mw, "SyncWorker") as sync,
            patch.object(mw, "LoginWorker") as login,
            patch.object(QMessageBox, "information") as info,
            patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask,
        ):
            w._focus_tab("最近同步")
            self.assertFalse(w.btn_sync_full.isVisible() or w.btn_refresh_fc.isVisible())
            self.assertTrue(w.btn_sync.isVisible())
            w.act_login.trigger()
            self.assertEqual(w._page_title.text(), "账号登录")
            self.assertIn("登录", info.call_args.args[1])
            login.assert_not_called()
            cfg.update(fanicon_id="demo", password="offline")
            w.act_login.trigger()
            login.assert_called_once_with(cfg, force=False)
            self.assertIs(bind.call_args.args[0], login.return_value)
            w._focus_tab("同步")
            w.btn_refresh_fc.click()
            fetch.assert_called_once_with(cfg)
            w._fill_communities([dict(id=17, name="A"), dict(id=71, name="B")])
            w.tbl.setCurrentCell(1, 0)
            QTest.keyClick(w.tbl, Qt.Key_Space)
            self.assertEqual(w._selected_fanclub_ids(), [17])
            w.btn_sync.click()
            sync.assert_called_once_with(cfg, full=False, fanclub_ids=[17])
            w.btn_sync_full.click()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
            self.assertEqual(sync.call_count, 1)
            ask.return_value = QMessageBox.Yes
            w.btn_sync_full.click()
            self.assertEqual(sync.call_count, 2)
            sync.assert_called_with(cfg, full=True, fanclub_ids=[17])
            w._select_all_fc(False)
            w.btn_sync.click()
            self.assertEqual(sync.call_count, 2)
            self.assertIn("勾选", info.call_args.args[2])

    def test_busy_state_and_stop_are_immediate_not_a_cosmetic_progress_timer(self):
        w = self.win
        w._set_busy(True)
        self.addCleanup(w._set_busy, False)
        self.assertEqual((w.progress.minimum(), w.progress.maximum()), (0, 0))
        self.assertNotIn("%", w.lbl_busy.text())
        self.assertFalse(any(c.isEnabled() for c in (
            w.act_login, w.btn_login, w.btn_refresh_fc, w.btn_sync, w.btn_sync_full, w.btn_save_cfg,
        )))
        self.assertTrue(w.btn_stop.isEnabled())
        w._on_worker_progress(61, "示例", {"job_done": 61, "job_total": 100})
        self.assertEqual((w.progress.maximum(), w.progress.value()), (100, 61))
        self.assertIn("61%", w.lbl_busy.text())
        worker = Mock()
        with patch.object(w, "_worker", worker), patch.object(w, "_worker_running", return_value=True):
            w.btn_stop.click()
            w.btn_stop.click()
            worker.request_cancel.assert_called_once_with()
            self.assertFalse(w.btn_stop.isEnabled())
            self.assertIn("正在停止", w.lbl_busy.text())
        w._set_busy(False)
        self.assertTrue(w.btn_sync.isEnabled() and w.act_login.isEnabled())

    def test_cookie_paste_field_is_visible_even_before_focus(self):
        # A later QAbstractScrollArea rule used to erase this QTextEdit border.
        w = self.win
        w.resize(1536, 960)
        w._focus_tab("账号登录")
        self.app.setActiveWindow(w)
        edit = w.ed_cookie_paste
        for theme in ("dark", "light"):
            w._apply_theme(theme, persist=False)
            for target, edge in ((w.ed_cookies, "input_border"), (edit, "focus_ring")):
                target.setFocus(Qt.TabFocusReason)
                self.settle()
                self.assertTrue(target.hasFocus())
                image = edit.grab().toImage()
                y = image.height() // 2
                self.assertEqual(image.pixelColor(0, y).name(), tokens_for(theme)[edge].lower())
                self.assertEqual(image.pixelColor(8, y).name(), tokens_for(theme)["input_bg"].lower())

    def test_archive_scope_and_nonempty_destination_confirmation(self):
        w = self.win
        w._focus_tab("归档与导出")
        t = w.archive_tab
        t.cmb_export_fc.addItem("A", 17)
        t.cmb_export_fc.setCurrentIndex(1)
        t.btn_fmt_md.click()
        t.chk_exp_group.setChecked(False)
        t.ed_export_dir.setText("Archive")
        existing = w.root / "Archive"
        existing.mkdir()
        (existing / "previous.md").write_text("demo", encoding="utf-8")
        with patch.object(w, "on_export_archive") as send, \
                patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            t.btn_export.click()
            send.assert_not_called()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
            ask.return_value = QMessageBox.Yes
            t.btn_export.click()
            send.assert_called_once_with(dict(
                out_dir="Archive", fmt="md", fanclub_ids=[17], include_timeline=True,
                include_group_chat=False, include_talk=True, include_topic=False,
                include_live=True, icon_only=False,
            ))

    def test_navigation_interrupt_reduced_motion_and_bidirectional_density(self):
        w = self.win
        stopped = QAbstractAnimation.Stopped
        with patch("gui.motion.system_motion_enabled", return_value=True):
            n = w._nav.button(1)
            n.click()
            self.assertEqual(w.tabs.currentIndex(), 1)
            self.assertNotEqual(n.marker.state(), stopped)
            w._nav.button(2).click()
            self.assertEqual(n.marker.state(), stopped)
            w.act_reduce_motion.trigger()
            self.assertTrue(w.chk_reduce_motion.isChecked())
            self.assertTrue(all(m.state() == stopped for m in w.findChildren(Motion)))
            n.click()
            self.assertEqual((n.marker.state(), n._position), (stopped, 1.0))
            w.btn_appearance.menu().actions()[-1].trigger()
            self.assertEqual(w._page_title.text(), "设置")
            w.cmb_media_density.setCurrentIndex(w.cmb_media_density.findData("large"))
            self.assertEqual(w.recent_tab.layout_state()["density"], "large")
            w.recent_tab.set_density("compact")
            self.assertEqual(w.cmb_media_density.currentData(), "compact")
            w._save_workspace()
            prefs = mw.load_prefs(w.root)
            self.assertTrue(prefs["reduce_motion"])
            self.assertEqual(prefs["workspace_layout"]["density"], "compact")
            w.chk_reduce_motion.click()
            self.assertFalse(w.act_reduce_motion.isChecked())
            n.click()
            w._theme_actions["light"].trigger()
            self.assertEqual(n.marker.state(), stopped)
            self.assertEqual(w.theme, "light")
            self.assertTrue(w.btn_set_light.isChecked())
        with patch("gui.motion.system_motion_enabled", return_value=False):
            nav = w._nav.button(3)
            nav.click()
            self.assertEqual((nav.marker.state(), nav._position), (stopped, 1.0))
