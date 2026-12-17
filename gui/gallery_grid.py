"""Resize uniform Qt icon cells in logical pixels, without rebuilding the model."""

from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QListWidget, QWidget

from .motion import Motion

CAPTION_HEIGHT = 44  # Opaque, two lines; never overprint the artwork.
DENSITIES = {"compact": 160, "standard": 190, "large": 260}
_GUTTER = 8  # The gallery delegate paints 4 DIP inside each edge.


def column_count(viewport_width: int, target: int) -> int:
    # IconMode can wrap a cell that touches the exact right boundary. Leave a
    # single logical pixel, then divide the rest; never multiply by screen DPR.
    usable = max(1, viewport_width - 1)
    columns = max(1, (usable + target // 2) // target)
    if columns == 1 and usable > max(240, target + 50):
        columns = 2
    # Keep the compact caption legible even near a column transition.
    if target == DENSITIES["compact"]:
        columns = min(columns, max(1, usable // 138))
    return columns


def _cell_size(viewport_width: int, target: int = DENSITIES["standard"]) -> QSize:
    width = max(1, viewport_width - 1) // column_count(viewport_width, target)
    return QSize(width, round((width - _GUTTER) * 9 / 16) + CAPTION_HEIGHT + _GUTTER)


class GalleryGrid(QListWidget):
    """Use with a delegate returning gridSize() as its size hint."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._density = "standard"
        self._anchor = QPersistentModelIndex()
        self._anchor_y = 0
        self._current_before_resize = QPersistentModelIndex()
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._fit_cells)
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        # Adjust wraps the OLD size before the coalesced fit, briefly losing
        # a column on every shrink. Own the one grid layout per visible size.
        self.setResizeMode(QListWidget.Fixed)
        self._columns = 0
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Reserve the same strip even at a row-count transition. A scrollbar
        # appearing/disappearing must not keep changing the column count.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setGridSize(_cell_size(self.viewport().width()))

        # Only one in-flight accent for the entire view. A model reset
        # invalidates the index, even if the new item has the same row number.
        self._feedback = QPersistentModelIndex()
        self._progress = 1.0
        self._last_scroll = QElapsedTimer()
        self._card_motion = Motion(self, "card", self._paint_feedback)
        self.entered.connect(self._start_feedback)
        self.currentRowChanged.connect(self._selection_feedback)
        self.viewportEntered.connect(self._card_motion.finish)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.model().modelAboutToBeReset.connect(self._card_motion.finish)

    def _scrolled(self, _value: int) -> None:
        self._last_scroll.start()
        self._card_motion.finish()

    def _selection_feedback(self, row: int) -> None:
        if row >= 0:
            self._start_feedback(self.model().index(row, 0))

    def _start_feedback(self, index: QModelIndex) -> None:
        if self._last_scroll.isValid() and self._last_scroll.elapsed() < self._card_motion.duration():
            return
        if not self.visualRect(index).intersects(self.viewport().rect()):
            return
        self._card_motion.finish()
        self._feedback = QPersistentModelIndex(index)
        self._card_motion.play()

    def _paint_feedback(self, value: float) -> None:
        self._progress = value
        if self._feedback.isValid():
            self.viewport().update(self.visualRect(QModelIndex(self._feedback)))

    def feedback_progress(self, index: QModelIndex) -> float:
        return self._progress if self._feedback == index else 1.0

    def set_density(self, density: str) -> None:
        if density not in DENSITIES or density == self._density:
            return
        self._density = density
        self._queue_reflow(self.viewport().rect())

    def resizeEvent(self, event) -> None:  # noqa: N802
        if event.size().width() != event.oldSize().width():
            self._queue_reflow(QRect(QPoint(0, 0), event.oldSize()))
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        # Windows may paint synchronously inside WM_SIZING, before Qt timers.
        # Fit to the most recent viewport before that paint, not one frame later.
        if self._resize_timer.isActive():
            self._resize_timer.stop()
            self._fit_cells()
        super().paintEvent(event)

    def _queue_reflow(self, old_view: QRect) -> None:
        if self._resize_timer.isActive():
            return
        self._card_motion.finish()
        self._current_before_resize = QPersistentModelIndex(self.currentIndex())
        # Preserve the visible selection, or the place the user scrolled
        # to, rather than jumping back to a selection that was off-screen.
        if self.count() and old_view.isValid():
            index = self.currentIndex()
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

    def restore_anchor(self, index: QModelIndex, offset: int) -> None:
        # Returning from a list or refreshing results supersedes the stale
        # position of a hidden viewport, including any coalesced resize.
        self._anchor = QPersistentModelIndex(index)
        self._anchor_y = offset
        self._current_before_resize = QPersistentModelIndex(self.currentIndex())
        self._resize_timer.stop()
        self._fit_cells()

    def _fit_cells(self) -> None:
        anchor = QModelIndex(self._anchor)
        # A stylesheet with asymmetric padding can make Qt's icon layout
        # narrower than the viewport visible to the user.
        available = min(self.viewport().width(), self.maximumViewportSize().width())
        target = DENSITIES[self._density]
        size = _cell_size(available, target)
        columns = column_count(available, target)
        if size != self.gridSize():
            self.setGridSize(size)
        elif self._columns != columns:
            self.doItemsLayout()
        self._columns = columns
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
