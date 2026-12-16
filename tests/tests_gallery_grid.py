"""Offline geometry checks for the gallery; run with QT_SCALE_FACTOR=1.25 too."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QStyledItemDelegate

from gui.gallery_grid import GalleryGrid


class _CellDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802
        return self.parent().gridSize()


class TestGalleryGrid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.grid = GalleryGrid()
        self.grid.setItemDelegate(_CellDelegate(self.grid))
        self.grid.resize(680, 380)
        self.grid.show()
        self.addCleanup(self.grid.deleteLater)
        self.addCleanup(self.grid.close)
        self._settle()
        self.frame = self.grid.width() - self.grid.viewport().width()

    def _settle(self):
        # Allow the resize callback and Qt's posted icon layout to finish.
        for _ in range(4):
            self.app.processEvents()

    def _resize_view(self, width):
        self.grid.resize(width + self.frame, 380)
        self._settle()

    def test_full_rows_use_the_viewport_including_exact_multiples(self):
        grid = self.grid
        grid.addItems([str(i) for i in range(502)])
        columns_seen = set()
        for width in (120, 240, 241, 242, 299, 316, 474, 475, 476, 570, 900, 1000, 1199, 1200, 1800, 1900, 2000, 474):
            with self.subTest(width=width):
                self._resize_view(width)
                viewport = grid.viewport().width()
                # Test actual IconMode wrapping, not just the column formula:
                # on some Qt versions the last exact-fit item wraps early.
                first = grid.visualItemRect(grid.item(0))
                self.assertEqual(first.size(), grid.gridSize())
                self.assertEqual(first.left(), 0)
                self.assertLessEqual(first.width(), 240)
                if viewport >= 317:
                    self.assertGreaterEqual(first.width(), 158)
                cells = [first]
                for row in range(1, 20):
                    rect = grid.visualItemRect(grid.item(row))
                    if rect.top() != first.top():
                        break
                    self.assertEqual(rect.left(), cells[-1].right() + 1)
                    cells.append(rect)
                columns_seen.add(len(cells))
                self.assertEqual(rect.left(), 0)
                remaining = viewport - cells[-1].right() - 1
                self.assertTrue(0 <= remaining <= len(cells), (viewport, remaining, cells))
                self.assertEqual(grid.horizontalScrollBar().maximum(), 0)
        self.assertTrue({1, 2, 3, 5, 10} <= columns_seen)

    def test_equal_cell_size_but_changed_column_count_keeps_selection_in_view(self):
        grid = self.grid
        grid.addItems([str(i) for i in range(200)])
        for before, after in ((570, 760), (761, 571), (1200, 400)):
            with self.subTest(before=before, after=after):
                self._resize_view(before)
                grid.setCurrentRow(128)
                item = grid.currentItem()
                grid.scrollToItem(item)
                self._settle()
                size = grid.gridSize()
                self.assertTrue(grid.visualItemRect(item).intersects(grid.viewport().rect()))
                self._resize_view(after)
                self.assertEqual(grid.gridSize(), size)
                self.assertIs(grid.currentItem(), item)
                self.assertTrue(grid.visualItemRect(item).intersects(grid.viewport().rect()))

    def test_selection_changed_before_queued_reflow_supersedes_old_anchor(self):
        grid = self.grid
        grid.addItems([str(i) for i in range(200)])
        grid.setCurrentRow(0)
        self._settle()
        grid.resize(900, 380)
        grid.setCurrentRow(128)
        grid.scrollToItem(grid.currentItem())
        self._settle()
        self.assertEqual(grid.currentRow(), 128)
        self.assertTrue(grid.visualItemRect(grid.currentItem()).intersects(grid.viewport().rect()))

    def test_asymmetric_style_padding_does_not_lose_a_column(self):
        grid = self.grid
        grid.setStyleSheet("QListWidget { border: none; padding: 4px 2px; } QScrollBar:vertical { width: 11px; }")
        grid.addItems([str(i) for i in range(40)])
        self._settle()
        self.frame = grid.width() - grid.viewport().width()
        for width, columns in ((570, 3), (760, 4), (900, 5)):
            with self.subTest(width=width):
                self._resize_view(width)
                rightmost = grid.visualItemRect(grid.item(columns - 1))
                self.assertEqual(rightmost.top(), grid.visualItemRect(grid.item(0)).top())
                self.assertTrue(0 <= grid.viewport().width() - rightmost.right() - 1 <= columns + 4)

    def test_short_row_keeps_cell_width_and_empty_transitions_do_not_oscillate(self):
        grid = self.grid
        self._resize_view(955)
        size = grid.gridSize()
        grid.addItem("only")
        self._settle()
        self.assertEqual(grid.visualItemRect(grid.item(0)).size(), size)
        self.assertLess(size.width(), grid.viewport().width() // 2)
        grid.addItems([str(i) for i in range(40)])
        self._settle()
        self.assertGreater(grid.verticalScrollBar().maximum(), 0)
        self.assertEqual(grid.gridSize(), size)
        grid.resize(450, 380)
        grid.clear()  # Drop the captured scroll anchor before queued reflow.
        self._settle()
        self.assertEqual(grid.verticalScrollBar().maximum(), 0)
        self.assertEqual(grid.count(), 0)

    def test_resize_burst_preserves_items_selection_and_scroll_without_model_churn(self):
        grid = self.grid
        grid.addItems([str(i) for i in range(502)])
        grid.setCurrentRow(247)
        item = grid.currentItem()
        grid.scrollToItem(item)
        self._settle()
        model = grid.model()
        changes = [QSignalSpy(signal) for signal in (
            model.dataChanged, model.rowsInserted, model.rowsRemoved, model.modelReset, grid.currentRowChanged,
        )]
        reflows = QSignalSpy(grid._resize_timer.timeout)
        for width in (902, 1105, 1180, 490, 1260):
            grid.resize(width, 380)
        self._settle()
        self.assertEqual(reflows.count(), 1)
        self.assertIs(grid.currentItem(), item)
        self.assertEqual(grid.selectedItems(), [item])
        self.assertTrue(grid.visualItemRect(item).intersects(grid.viewport().rect()))
        # Scrolling away from the selection must not pull it back on resize.
        grid.verticalScrollBar().setValue(500)
        self._settle()
        anchor = grid.itemAt(QPoint(1, 1))
        self.assertIsNotNone(anchor)
        for width in (485, 1400, 830, 1140, 670):
            self._resize_view(width)
            self.assertTrue(grid.visualItemRect(anchor).intersects(grid.viewport().rect()))
        self.assertTrue(all(spy.count() == 0 for spy in changes))
        QTest.keyClick(grid, Qt.Key_Right)
        self.assertEqual(grid.currentRow(), 248)


if __name__ == "__main__":
    unittest.main()
