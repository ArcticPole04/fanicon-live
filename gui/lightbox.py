"""Independent image lightbox dialog with zoom, drag-pan, EXIF auto-transform, and keyboard navigation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImageReader, QMovie, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .motion import Motion
from .styles import tokens_for
from .widgets import ElidedLabel, open_file as _open_file_os, reveal_in_explorer as _open_dir_select


def _fmt_size(n: int) -> str:
    if n <= 0:
        return "—"
    b = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024 or u == "GB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024
    return f"{b:.1f} GB"


class _LightboxCanvas(QWidget):
    """Zoomable and pannable image/animation canvas."""

    zoomChanged = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._movie: QMovie | None = None
        self._fit_mode: bool = True
        self._zoom: float = 1.0
        self._offset: QPoint = QPoint(0, 0)
        self._dragging: bool = False
        self._last_pos: QPoint = QPoint(0, 0)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self._colors = tokens_for("dark")  # A stable viewing surround in both themes.
        self._reveal = 1.0
        self._opening = Motion(self, "panel", self._reveal_frame)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._pixmap is not None and not self._pixmap.isNull():
            self._opening.play()

    def _image_rect(self, size: QSize) -> QRect:
        w = max(1, round(size.width() * self._zoom))
        h = max(1, round(size.height() * self._zoom))
        return QRect((self.width() - w) // 2 + self._offset.x(),
                     (self.height() - h) // 2 + self._offset.y(), w, h)

    def _reveal_frame(self, value: float) -> None:
        # Only the image gets an entrance transition. No window opacity,
        # new decode, layout animation, or delayed close/navigation.
        self._reveal = value
        self.update(self._image_rect(self._current_size()).intersected(self.rect()))

    def clear_media(self) -> None:
        self._opening.finish()
        self._dragging = False
        if self._movie is not None:
            try:
                self._movie.stop()
                self._movie.deleteLater()
            except Exception:  # noqa: BLE001
                pass
            self._movie = None
        self._pixmap = None
        self._offset = QPoint(0, 0)
        self.update()

    def load_image(self, path: Path) -> tuple[int, int]:
        self.clear_media()
        self._fit_mode = True
        self._offset = QPoint(0, 0)

        ext = path.suffix.lower()
        if ext in (".gif", ".webp"):
            mov = QMovie(str(path))
            if mov.isValid():
                mov.frameChanged.connect(self.update)
                mov.jumpToFrame(0)
                mov.start()
                self._movie = mov
                sz = mov.currentPixmap().size()
                self._recompute_fit_zoom(sz)
                self.update()
                return sz.width(), sz.height()
            mov.deleteLater()

        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        img = reader.read()
        if img.isNull():
            self._pixmap = QPixmap()
            self.update()
            return 0, 0
        self._pixmap = QPixmap.fromImage(img)
        self._recompute_fit_zoom(self._pixmap.size())
        self._sync_cursor()
        self.update()
        return self._pixmap.width(), self._pixmap.height()

    def _current_size(self) -> QSize:
        if self._movie is not None:
            return self._movie.currentPixmap().size()
        if self._pixmap is not None:
            return self._pixmap.size()
        return QSize(0, 0)

    def _fit_scale(self, sz: QSize) -> float:
        # A tall concert poster may need less than 10% zoom to show in full.
        if sz.isEmpty() or min(self.width(), self.height()) <= 24:
            return 1.0
        return min(1.0, (self.width() - 24) / sz.width(), (self.height() - 24) / sz.height())

    def _recompute_fit_zoom(self, sz: QSize) -> None:
        self._zoom = self._fit_scale(sz)
        self.zoomChanged.emit(self._zoom)

    def reset_fit(self) -> None:
        self._fit_mode = True
        self._offset = QPoint(0, 0)
        self._recompute_fit_zoom(self._current_size())
        self._sync_cursor()
        self.update()

    def set_zoom(self, factor: float) -> None:
        self._opening.finish()
        self._fit_mode = False
        floor = min(0.1, self._fit_scale(self._current_size()))
        self._zoom = max(floor, min(8.0, float(factor)))
        if self._zoom <= self._fit_scale(self._current_size()):
            self._offset = QPoint()
        self.zoomChanged.emit(self._zoom)
        self._sync_cursor()
        self.update()

    def zoom_factor(self) -> float:
        return self._zoom

    def _sync_cursor(self) -> None:
        sz = self._current_size()
        dw = int(sz.width() * self._zoom)
        dh = int(sz.height() * self._zoom)
        if dw > self.width() or dh > self.height():
            self.setCursor(Qt.ClosedHandCursor if self._dragging else Qt.OpenHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._fit_mode:
            self._recompute_fit_zoom(self._current_size())
        self._sync_cursor()

    def wheelEvent(self, event) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy == 0:
            return
        factor = 1.15 if dy > 0 else (1.0 / 1.15)
        self.set_zoom(self._zoom * factor)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            if self._fit_mode:
                self.set_zoom(1.0)
            else:
                self.reset_fit()
            event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._last_pos = event.position().toPoint()
            self._sync_cursor()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            cur = event.position().toPoint()
            self._offset += cur - self._last_pos
            self._last_pos = cur
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._sync_cursor()
            event.accept()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._colors["canvas"]))
        pm = self._movie.currentPixmap() if self._movie is not None else self._pixmap
        if pm is None or pm.isNull():
            p.setPen(QColor(self._colors["ink_muted"]))
            p.drawText(self.rect(), Qt.AlignCenter, "无法加载图片")
            p.end()
            return

        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setOpacity(0.42 + 0.58 * self._reveal)
        p.drawPixmap(self._image_rect(pm.size()), pm)
        p.end()


class ImageLightboxDialog(QDialog):
    """Immersive image viewer supporting wheel zoom, pan, and arrow-key navigation."""

    def __init__(self, items: list[dict[str, Any]], start_index: int = 0, parent=None) -> None:
        super().__init__(parent)
        self._items = [it for it in items if it.get("path") is not None]
        self._idx = max(0, min(len(self._items) - 1, int(start_index))) if self._items else 0
        self._dims: tuple[int, int] = (0, 0)

        self.setWindowTitle("灯箱看图")
        self.setModal(True)
        scr = parent.screen() if parent is not None else QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.resize(min(1180, int(g.width() * 0.85)), min(820, int(g.height() * 0.85)))
        else:
            self.resize(1024, 720)
        self.setObjectName("ImageLightbox")
        # Keep a dark viewing surround even when the library is in light mode.

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("LbBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 10, 16, 10)
        bl.setSpacing(8)

        self.lbl_info = ElidedLabel()
        self.lbl_info.setObjectName("LightboxInfo")
        bl.addWidget(self.lbl_info, 1)

        self.btn_prev = QPushButton("‹ 上一张")
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next = QPushButton("下一张 ›")
        self.btn_next.clicked.connect(lambda: self.step(1))

        self.btn_zoom_out = QPushButton("-")
        self.btn_zoom_out.clicked.connect(lambda: self.set_zoom(self.zoom_factor() / 1.25))
        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.clicked.connect(lambda: self.set_zoom(self.zoom_factor() * 1.25))
        self.btn_fit = QPushButton("适应窗口")
        self.btn_fit.clicked.connect(self.reset_fit)
        self.btn_orig = QPushButton("1:1")
        self.btn_orig.clicked.connect(lambda: self.set_zoom(1.0))

        self.btn_sys_open = QPushButton("系统打开")
        self.btn_sys_open.clicked.connect(self._open_current_os)
        self.btn_reveal = QPushButton("定位目录")
        self.btn_reveal.clicked.connect(self._reveal_current)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        btn_close.setToolTip("关闭灯箱 (Esc)")
        self.btn_prev.setToolTip("上一张 (←)")
        self.btn_next.setToolTip("下一张 (→)")
        self.btn_zoom_out.setToolTip("缩小 (−)")
        self.btn_zoom_in.setToolTip("放大 (+)")
        self.btn_zoom_out.setAccessibleName("缩小")
        self.btn_zoom_in.setAccessibleName("放大")
        self.btn_fit.setToolTip("适应窗口 (0)")
        self.btn_orig.setToolTip("以原始大小查看；双击切换适应窗口")

        for b in (
            self.btn_prev,
            self.btn_next,
            self.btn_zoom_out,
            self.btn_zoom_in,
            self.btn_fit,
            self.btn_orig,
            self.btn_sys_open,
            self.btn_reveal,
            btn_close,
        ):
            bl.addWidget(b)
        lay.addWidget(bar)

        self.canvas = _LightboxCanvas(self)
        self.canvas.setAccessibleName("图片预览，滚轮缩放，拖动平移，双击切换原图与适应窗口")
        self.canvas.zoomChanged.connect(lambda _z: self._update_info())
        lay.addWidget(self.canvas, 1)

        self._load_current()

    def current_index(self) -> int:
        return self._idx

    def zoom_factor(self) -> float:
        return self.canvas.zoom_factor()

    def set_zoom(self, factor: float) -> None:
        self.canvas.set_zoom(factor)

    def reset_fit(self) -> None:
        self.canvas.reset_fit()

    def step(self, delta: int) -> None:
        if len(self._items) <= 1:
            return
        self._idx = (self._idx + delta) % len(self._items)
        self._load_current()

    def _load_current(self) -> None:
        multi = len(self._items) > 1
        self.btn_prev.setEnabled(multi)
        self.btn_next.setEnabled(multi)
        if not self._items:
            self.canvas.clear_media()
            self._dims = (0, 0)
            self._update_info()
            return
        it = self._items[self._idx]
        p = Path(it["path"])
        self._dims = self.canvas.load_image(p)
        self._update_info()

    def _update_info(self) -> None:
        if not self._items:
            self.lbl_info.setText("没有可预览的图片")
            return
        it = self._items[self._idx]
        fname = str(it.get("filename") or Path(it["path"]).name)
        sz = _fmt_size(int(it.get("size") or 0))
        w, h = self._dims
        dim_str = f"{w}×{h}" if w > 0 and h > 0 else "—"
        scale = self.canvas.zoom_factor() * 100
        pct = f"{scale:.1f}" if scale < 10 else f"{scale:.0f}"
        self.lbl_info.setText(
            f"{self._idx + 1} / {len(self._items)}  ·  {pct}%  ·  {fname}  ·  {dim_str}  ·  {sz}"
        )

    def _open_current_os(self) -> None:
        if self._items:
            _open_file_os(Path(self._items[self._idx]["path"]))

    def _reveal_current(self) -> None:
        if self._items:
            _open_dir_select(Path(self._items[self._idx]["path"]))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        k = event.key()
        if k == Qt.Key_Left:
            self.step(-1)
        elif k == Qt.Key_Right:
            self.step(1)
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.set_zoom(self.zoom_factor() * 1.25)
        elif k == Qt.Key_Minus:
            self.set_zoom(self.zoom_factor() / 1.25)
        elif k == Qt.Key_0:
            self.reset_fit()
        elif k == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.canvas.clear_media()
        super().closeEvent(event)
