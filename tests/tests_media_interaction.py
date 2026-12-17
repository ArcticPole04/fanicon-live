"""R2.1: reading position is not the selected file; feedback must be optional."""

from __future__ import annotations

from unittest.mock import patch

from PySide6.QtCore import QAbstractAnimation, QPoint, Qt
from PySide6.QtGui import QImage, QMovie, QPixmap, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

from gui.lightbox import ImageLightboxDialog
from gui.motion import Motion, finish_motion
from gui.prefs import load_prefs
from tests.tests_modern_qt_ui import WorkspaceCase
from tests.tests_recent_refinement import _row


class TestMediaInteraction(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.win.resize(1536, 960)
        self.win._focus_tab("最近同步")
        t = self.tab = self.win.recent_tab
        self.settle()
        pm = QPixmap(240, 135)
        pm.fill(Qt.darkBlue)
        for guard in (patch("gui.recent_tab.find_ffmpeg", return_value=None),
                      patch.object(t._thumb_loader, "request", return_value=pm)):
            guard.start()
            self.addCleanup(guard.stop)
        t._rows = [_row(i) for i in range(1, 201)]
        t._apply_filter_and_render()
        self.settle()

    def test_offscreen_selection_does_not_steal_reading_position(self):
        t = self.tab
        t.grid.setCurrentRow(0)
        bar = t.grid.verticalScrollBar()
        bar.setValue(bar.maximum() // 2 + 61)
        self.settle()
        first = t.grid.indexAt(QPoint(0, 0)).row()
        self.assertGreater(first, 20)
        selected = t.grid.currentItem()
        for mode in ("list", "grid"):
            t._set_view_mode(mode)
            self.settle()
            view = t.stack.currentWidget()
            self.assertFalse(view.visualRect(view.currentIndex()).intersects(view.viewport().rect()))
            self.assertEqual(view.indexAt(QPoint(0, 0)).row(), first)
            self.assertEqual(t._selected["id"], 1)

        requests = t._thumb_loader.request.call_count
        widths = {}
        for density in ("compact", "standard", "large"):
            t.set_density(density)
            self.settle()
            self.assertIs(t.grid.currentItem(), selected)
            self.assertEqual(t._selected["id"], 1)
            widths[density] = t.grid.gridSize().width()
            self.assertEqual(t.grid.horizontalScrollBar().maximum(), 0)
            rect = t.grid.visualItemRect(t.grid.item(first))
            self.assertTrue(rect.top() <= 0 <= rect.bottom())
        self.assertLess(widths["compact"], widths["standard"])
        self.assertLess(widths["standard"], widths["large"])
        self.assertEqual(t._thumb_loader.request.call_count, requests)
        self.win.resize(1260, 780)
        self.settle()
        self.assertTrue(t.grid.visualItemRect(t.grid.item(first)).intersects(t.grid.viewport().rect()))
        old_anchor, _ = t._visible_anchor()
        t._rows = [row for row in t._rows if row["id"] != old_anchor]
        t._apply_filter_and_render()
        self.settle()
        self.assertEqual(t._visible_anchor()[0], 1)
        t.grid.setCurrentRow(175)
        self.settle()
        self.assertTrue(t.grid.visualRect(t.grid.currentIndex()).intersects(t.grid.viewport().rect()))
        self.assertEqual(t._selected, t._filtered[175])

    def test_density_and_wide_preference_survive_a_temporary_panel(self):
        w, t = self.win, self.tab
        t.cmb_density.setCurrentIndex(t.cmb_density.findData("large"))
        w.resize(1024, 768)
        self.settle()
        self.assertFalse(t._inspector.isVisible())
        self.assertFalse(t.layout_state()["preview_hidden"])
        self.assertEqual(t.layout_state()["density"], "large")
        width = t.grid.viewport().width()
        t.btn_details.click()
        self.settle()
        self.assertTrue(t._inspector.isVisible())
        self.assertLess(t.grid.viewport().width(), width)
        t.btn_details.click()
        w.resize(1536, 960)
        self.settle()
        self.assertTrue(t._inspector.isVisible())
        self.assertEqual(t.cmb_density.currentData(), "large")
        w.close()
        state = load_prefs(w.root)["workspace_layout"]
        self.assertEqual(state["density"], "large")
        self.assertFalse(state["preview_hidden"])
        t.set_density("compact")
        t.restore_layout(state)
        self.assertEqual(t.cmb_density.currentData(), "large")
        t.restore_layout({"density": []})
        self.assertEqual(t.cmb_density.currentData(), "standard")

    def test_long_community_and_portrait_with_log_and_busy_controls(self):
        w, t = self.win, self.tab
        community = "海辺のアトリエ · 星の便り" * 14
        name = "演唱会特典 · 夜空🎤" * 17 + ".jpg"
        t._rows = [dict(_row(15), fanclub_name=community, _filename=name)]
        t._sync_fanclub_combo(t._rows)
        t.cmb_fanclub.setCurrentIndex(1)
        self.assertEqual(t.cmb_fanclub.toolTip(), community)
        w.resize(1024, 768)
        self.settle()
        w.btn_toggle_log.click()
        w._set_busy(True, "正在同步")
        self.addCleanup(w._set_busy, False)
        t.btn_details.click()
        portrait = QPixmap(180, 580)
        portrait.fill(Qt.blue)
        t._set_preview_pixmap(portrait)
        self.settle()
        self.assertTrue(w.log_view.isVisible() and t._inspector.isVisible())
        self.assertEqual(t.lbl_meta_title.toolTip(), name)
        self.assertEqual(t._meta_fields["fanclub"].toolTip(), community)
        self.assertTrue(t.btn_open_file.isEnabled() and w.btn_stop.isEnabled())
        for widget in (t.cmb_fanclub, t.ed_keyword, t.cmb_density, t.btn_details, t.btn_view_list,
                       t.btn_open_file, t.btn_reveal_dir, t.btn_copy_url, t.btn_lightbox, w.btn_stop):
            self.assertTrue(widget.isVisible())
            self.assertTrue(QRegion(widget.rect()).subtracted(widget.visibleRegion()).isEmpty(),
                            widget.objectName())
            self.assertTrue(w.rect().contains(widget.mapTo(w, widget.rect().bottomRight())))
        combo = t.cmb_density
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        field = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
        for i in range(combo.count()):
            self.assertLessEqual(combo.fontMetrics().horizontalAdvance(combo.itemText(i)), field.width())
        self.assertEqual(t.grid.horizontalScrollBar().maximum(), 0)
        self.assertEqual(t._selected["id"], 15)

    def test_hidden_inspector_pauses_animated_media_and_resumes_on_show(self):
        # Two tiny 1x1 frames, each lasting a second. No decoder dependency.
        path = self.win.root / "frames.gif"
        path.write_bytes(bytes.fromhex(
            "47494638396101000100800000000000ffffff"
            "21f90400640000002c0000000001000100000202440100"
            "21f90400640000002c00000000010001000002024c01003b"
        ))
        t = self.tab
        t.btn_details.click()
        self.settle()
        movie = QMovie(str(path), parent=t)
        self.assertTrue(movie.jumpToFrame(0))
        t._movie = movie
        t.lbl_preview.set_animation(movie, movie.currentPixmap().size())
        self.assertEqual(movie.state(), QMovie.Paused)
        t.btn_details.click()
        self.assertEqual(movie.state(), QMovie.Running)
        t.btn_details.click()
        self.assertEqual(movie.state(), QMovie.Paused)
        t.grid.setCurrentRow(1)
        self.assertIsNone(t._movie)
        self.assertIsNone(t.lbl_preview.movie())
        path.rename(path.with_name("released.gif"))

    def test_one_card_clock_immediate_selection_and_motion_disabled(self):
        t = self.tab
        grid = t.grid
        self.assertEqual(len(grid.findChildren(Motion)), 1)
        with patch("gui.motion.system_motion_enabled", return_value=True):
            grid._last_scroll.invalidate()
            grid.setCurrentRow(2)
            effect = grid._card_motion
            self.assertEqual(t._selected["id"], 3)
            self.assertEqual(effect.state(), QAbstractAnimation.Running)
            effect.setCurrentTime(effect.duration() // 2)
            self.assertTrue(0 < grid.feedback_progress(grid.currentIndex()) < 1)
            grid.setCurrentRow(3)
            self.assertEqual(t._selected["id"], 4)
            finish_motion(t)
            self.assertEqual(effect.state(), QAbstractAnimation.Stopped)
            self.assertEqual(grid.feedback_progress(grid.currentIndex()), 1.0)
            self.win.setProperty("reduceMotion", True)
            grid.setCurrentRow(4)
            self.assertEqual(effect.state(), QAbstractAnimation.Stopped)
            self.assertEqual(grid.feedback_progress(grid.currentIndex()), 1.0)
            self.assertEqual(t._selected["id"], 5)
            self.assertEqual(len(grid.findChildren(Motion)), 1)

    def test_long_image_really_fits_and_loading_another_cancels_reveal(self):
        items = []
        for i, (width, height) in enumerate(((80, 10000), (240, 180))):
            path = self.win.root / f"{i}.png"
            img = QImage(width, height, QImage.Format_RGB32)
            img.fill(Qt.red)
            self.assertTrue(img.save(str(path)))
            items.append({"path": path})
        dlg = ImageLightboxDialog(items, parent=self.tab)
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.resize(880, 540)
        dlg.show()
        self.settle()
        canvas = dlg.canvas
        self.assertLess(dlg.zoom_factor(), 0.1)
        self.assertTrue(canvas.rect().contains(canvas._image_rect(canvas._current_size())))
        dlg.btn_zoom_in.click()
        dlg.btn_fit.click()
        self.assertTrue(canvas.rect().contains(canvas._image_rect(canvas._current_size())))
        QTest.keyClick(dlg, Qt.Key_Right)
        self.assertEqual(dlg.current_index(), 1)
        self.assertEqual(canvas._opening.state(), QAbstractAnimation.Stopped)
        self.assertEqual(canvas._reveal, 1.0)
        QTest.keyClick(dlg, Qt.Key_Escape)
        self.assertFalse(dlg.isVisible())
        self.assertTrue(canvas._current_size().isEmpty())
