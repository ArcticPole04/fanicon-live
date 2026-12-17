"""Static album art and a small navigation marker. No media overlays."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from .motion import Motion
from .styles import tokens_for


def _shine(p: QPainter, x: float, y: float, r: float) -> None:
    mark = QPainterPath()
    mark.moveTo(x, y - r)
    for a, b in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        mark.quadTo(x, y, x + a * r, y + b * r)
    p.drawPath(mark)


def _wash(rect: QRectF, tok: dict[str, str]) -> QLinearGradient:
    fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
    for position, key in ((0.0, "brand_first"), (0.45, "brand_mid"), (1.0, "brand_last")):
        fill.setColorAt(position, QColor(tok[key]))
    return fill


def album_mark(theme: str, size: int) -> QPixmap:
    """One tilted sleeve, a record and the glint of a polished edge."""
    tok = tokens_for(theme)
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2)
    with QPainter(pm) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 40, size / 40)
        p.setPen(Qt.NoPen)
        p.setBrush(_wash(QRectF(9, 3, 30, 34), tok))
        p.drawEllipse(QRectF(9, 3, 30, 30))
        p.setBrush(QColor(tok["sleeve"]))
        p.drawEllipse(QRectF(19, 13, 10, 10))
        p.translate(15, 24)
        p.rotate(-10)
        p.setPen(QPen(QColor(tok["sleeve"]), 1.6))
        p.setBrush(_wash(QRectF(-12, -12, 24, 24), tok))
        p.drawRoundedRect(QRectF(-12, -12, 24, 24), 5, 5)
        p.setBrush(QColor(tok["sleeve"]))
        p.setPen(Qt.NoPen)
        _shine(p, 0, 0, 8.0)
        _shine(p, 6, -6, 2)
    return pm


class VinylArt(QWidget):
    """Quiet, finite artwork that only uses unoccupied space in the rail."""

    def __init__(self, owner) -> None:
        super().__init__()
        self._owner = owner
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.height() < 85 or self.width() < 112:
            return
        tok = tokens_for(self._owner.theme)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            extent = min(self.height() - 8, self.width(), 180)
            p.translate((self.width() - extent) / 2, self.height() - extent - 4)
            p.scale(extent / 180, extent / 180)
            fill = _wash(QRectF(0, 0, 175, 175), tok)
            p.setOpacity(0.34)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(fill, 1.2))
            for edge in (61, 54, 51, 48, 45, 25):
                p.drawEllipse(QPointF(90, 90), edge, edge)
            p.translate(90, 90)
            p.rotate(-28)
            p.drawEllipse(QRectF(-95, -28, 190, 56))
            p.setPen(Qt.NoPen)
            p.setOpacity(0.76)
            p.setBrush(fill)
            p.rotate(28)
            _shine(p, 0, 0, 18)
            _shine(p, 54, -33, 9)
            _shine(p, -63, 7, 6)


class NavigationButton(QPushButton):
    """The selected state and focus appear before the glint finishes."""

    def __init__(self, title: str, owner) -> None:
        super().__init__(title)
        self._owner = owner
        self._position = 1.0
        self.marker = Motion(self, "navigation", self._advance)
        self.toggled.connect(self._highlight)

    def _highlight(self, checked: bool) -> None:
        if checked:
            self.marker.play()
        else:
            self.marker.stop()

    def _advance(self, fraction: float) -> None:
        self._position = fraction
        self.update(2, 2, 7, self.height() - 4)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self.isChecked():
            return
        tok = tokens_for(self._owner.theme)
        height = self.height()
        length = 6 + (height - 19) * self._position
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(tok["seg_active_border"]))
            p.drawRoundedRect(QRectF(4, (height - length) / 2, 3, length), 1.5, 1.5)
