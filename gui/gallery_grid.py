"""Resize a uniform Qt icon grid in logical pixels, without rebuilding its items."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QListWidget, QWidget

CAPTION_HEIGHT = 44  # Opaque, two lines; never overprint the artwork.
_TARGET_WIDTH = 190
_MAX_WIDTH = 240
_GUTTER = 8  # The gallery delegate paints 4 DIP inside each edge.


def _cell_size(viewport_width: int) -> QSize:
    # IconMode can wrap a cell that touches the exact right boundary. Leave a
    # single logical pixel, then divide the rest; never multiply by screen DPR.
    usable = max(1, viewport_width - 1)
    columns = max(1, (usable + _TARGET_WIDTH // 2) // _TARGET_WIDTH)
    if columns == 1 and usable > _MAX_WIDTH:
        columns = 2  # A narrow splitter pane can still fit two compact cards.
    width = usable // columns
    return QSize(width, round((width - _GUTTER) * 9 / 16) + CAPTION_HEIGHT + _GUTTER)


class GalleryGrid(QListWidget):
    """Use with a delegate returning gridSize() as its size hint."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._anchor = QPersistentModelIndex()
        self._anchor_y = 0
        self._current_before_resize = QPersistentModelIndex()
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._fit_cells)
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setResizeMode(QListWidget.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Reserve the same strip even at a row-count transition. A scrollbar
        # appearing/disappearing must not keep changing the column count.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setGridSize(_cell_size(self.viewport().width()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        if event.size().width() != event.oldSize().width() and not self._resize_timer.isActive():
            self._current_before_resize = QPersistentModelIndex(self.currentIndex())
            # Preserve the visible selection, or the place the user scrolled
            # to, rather than jumping back to a selection that was off-screen.
            if self.count() and event.oldSize().isValid():
                index = self.currentIndex()
                old_view = QRect(QPoint(0, 0), event.oldSize())
                if not self.visualRect(index).intersects(old_view):
                    # Keep the same item in the first row across successive
                    # column changes; blindly choosing column zero drifts.
                    index = QModelIndex(self._anchor)
                    rect = self.visualRect(index)
                    if not rect.top() <= 0 <= rect.bottom():
                        index = self.indexAt(QPoint(0, 0))
                self._anchor = QPersistentModelIndex(index)
                self._anchor_y = self.visualRect(index).top()
            self._resize_timer.start(0)
        super().resizeEvent(event)

    def _fit_cells(self) -> None:
        anchor = QModelIndex(self._anchor)
        # A stylesheet with asymmetric padding can make Qt's icon layout
        # narrower than the viewport visible to the user.
        available = min(self.viewport().width(), self.maximumViewportSize().width())
        size = _cell_size(available)
        if size != self.gridSize():
            self.setGridSize(size)
        # Even if cell size is unchanged, e.g. 570 -> 760 DIP, the number
        # of columns and therefore the selected item's row may have changed.
        current = self.currentIndex()
        if current.isValid() and current != self._current_before_resize:
            # A newer explicit selection (or filter result) wins over the
            # position captured when the coalesced resize was queued.
            self.scrollTo(current)
        elif anchor.isValid():
            bar = self.verticalScrollBar()
            rect = self.visualRect(anchor)
            y = min(self._anchor_y, max(0, self.viewport().height() - rect.height()))
            bar.setValue(bar.value() + rect.top() - max(y, 1 - rect.height()))
