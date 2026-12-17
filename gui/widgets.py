"""Shared Qt widget builders and OS path helpers for the desktop GUI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPalette, QColor
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QSplitter,
    QSplitterHandle,
    QStyledItemDelegate,
    QSizePolicy,
    QWidget,
)


from .icons import ui_icon
from .motion import Motion
from .styles import tokens_for


class _PanelHandle(QSplitterHandle):
    """Native tracking and hit testing; paint a slim, theme-safe grip."""

    def __init__(self, splitter: QSplitter) -> None:
        super().__init__(splitter.orientation(), splitter)
        self._drag = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setContextMenuPolicy(Qt.ActionsContextMenu)
        self.setToolTip("拖动调整 · 方向键微调 · 双击或 Home 恢复默认 · 右键更多")
        self.setAccessibleName(splitter.accessibleName() + "调节柄")
        horizontal = self.orientation() == Qt.Horizontal
        for label, delta in (("向左" if horizontal else "向上", -16),
                             ("向右" if horizontal else "向下", 16), ("恢复默认尺寸", 0)):
            self.addAction(label, lambda checked=False, step=delta: self._adjust(step))

    def _adjust(self, delta: int) -> None:
        if not delta:
            self.splitter().resetRequested.emit()
        else:
            self.moveSplitter(self.splitter().sizes()[0] + delta)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        minus, plus = ((Qt.Key_Left, Qt.Key_Right) if self.orientation() == Qt.Horizontal
                       else (Qt.Key_Up, Qt.Key_Down))
        if event.key() in (minus, plus, Qt.Key_Home):
            self._adjust({minus: -16, plus: 16}.get(event.key(), 0))
            event.accept()
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._adjust(0)
        else:
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._drag = event.button() == Qt.LeftButton
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        colors = tokens_for(getattr(self.window(), "theme", "dark"))
        active = self.isEnabled() and (self.underMouse() or self.hasFocus() or self._drag)
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(colors["stage"]))
            if not self.isEnabled():
                return
            across = self.orientation() == Qt.Horizontal
            span = self.height() if across else self.width()
            if not across:
                painter.rotate(90)
                painter.translate(0, -self.height())
            x = (self.width() if across else self.height()) // 2
            line = "accent" if self._drag else "accent_border" if active else "border"
            painter.fillRect(x - 1, 0, 2 if active else 1, span, QColor(colors[line]))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["accent" if active else "scroll_thumb"]))
            painter.drawRoundedRect(x - 2, span // 2 - 18, 4, 36, 2, 2)


class PanelSplitter(QSplitter):
    resetRequested = Signal()

    def __init__(self, orientation, label: str) -> None:
        super().__init__(orientation)
        self.setAccessibleName(label)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(8)
        self.setOpaqueResize(True)

    def createHandle(self):  # noqa: N802
        return _PanelHandle(self)


class PanelButton(QPushButton):
    """A local accent on panel commands; geometry changes only once."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._progress = 1.0
        self._motion = Motion(self, "panel", self._step)
        self.clicked.connect(self._motion.play)

    def _step(self, progress: float) -> None:
        self._progress = progress
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._progress < 1.0:
            colors = tokens_for(getattr(self.window(), "theme", "dark"))
            accent = QColor(colors["accent_border"])
            accent.setAlphaF(1 - self._progress)
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(accent)
                width = round((self.width() - 8) * (0.4 + 0.6 * self._progress))
                painter.drawRoundedRect((self.width() - width) // 2, self.height() - 5, width, 3, 1, 1)


class ElidedLabel(QLabel):
    """Keep the original text available to Qt/accessibility, even on tiny rails."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event) -> None:  # noqa: N802
        cr = self.contentsRect()
        fm = self.fontMetrics()
        if fm.horizontalAdvance(self.text()) <= cr.width():
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.WindowText))
        painter.drawText(cr, int(self.alignment()), fm.elidedText(self.text(), Qt.ElideRight, cr.width()))
        painter.end()


class StatusDelegate(QStyledItemDelegate):
    """Add shape + color to status columns without per-row widgets or model changes."""

    def __init__(self, table, owner, statuses: dict[str, tuple[str, str]]) -> None:
        super().__init__(table)
        self.owner = owner
        self.statuses = statuses
        self._theme = None
        self._tokens: dict[str, str] = {}

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        entry = self.statuses.get(option.text)
        if not entry:
            return
        theme = getattr(self.owner, "theme", "dark")
        if theme != self._theme:
            self._theme = theme
            self._tokens = tokens_for(theme)
        icon, tone = entry
        color = self._tokens[tone]
        option.icon = ui_icon(icon, color, 14)
        option.features |= option.ViewItemFeature.HasDecoration
        option.palette.setColor(QPalette.Text, QColor(color))
        option.palette.setColor(QPalette.HighlightedText, QColor(color))


def open_path(path: Path) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def open_file(path: Path) -> bool:
    """Open an existing file with the OS default viewer/player."""
    p = Path(path)
    try:
        if not p.is_file():
            return False
        if sys.platform.startswith("win"):
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return True
    except OSError:
        return False


def reveal_in_explorer(path: Path) -> bool:
    """Open the containing directory and highlight the file when supported."""
    p = Path(path)
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    try:
        if resolved.exists() and resolved.is_file():
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", str(resolved)])
                return True
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(resolved)])
                return True
            subprocess.Popen(["xdg-open", str(resolved.parent)])
            return True
        # File missing/moved: fall back to nearest existing parent folder.
        cand = resolved if resolved.is_dir() else resolved.parent
        while not cand.exists() and cand.parent != cand:
            cand = cand.parent
        if not cand.exists():
            return False
        open_path(cand)
        return True
    except OSError:
        return False


def make_card() -> QFrame:
    f = QFrame()
    f.setObjectName("SettingsCard")
    return f


def make_hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("FieldHint")
    lab.setWordWrap(True)
    return lab


def make_section_title(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("SectionTitle")
    return lab


def step_label(number: int) -> QLabel:
    tag = QLabel(f"{number:02d}")
    tag.setObjectName("StepNumber")
    tag.setAccessibleName(f"第 {number} 步")
    return tag


def make_stepper(spin: QSpinBox) -> QWidget:
    """SpinBox + 明确的 - / + 文字按钮（大号加粗，避免显示成小点）。

    注意：这里**不能**用 ``setButtonSymbols(NoButtons)``。QSS 里只要给
    ``QSpinBox`` 加了 ``padding`` / ``border-(radius)``，Qt 就把内部
    ``QLineEdit`` 的可用宽度算成 1px，数字直接画不出来（实测
    ``le.geometry() == (0, 9, 1, 24)``，而没在 QSS 里写 QSpinBox 规则时
    是正常的 ``(3, 3, 94, 34)``）。把上下按钮的宽度压成 0 同样能达到
    "只留 - / + 两个外置按钮" 的效果，且不触发这个尺寸计算缺陷。
    """
    spin.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
    spin.setAlignment(Qt.AlignCenter)
    spin.setMinimumHeight(40)
    f = QFont(spin.font())
    f.setPixelSize(16)
    f.setWeight(QFont.DemiBold)
    sample = f"{spin.prefix()}{spin.maximum()}{spin.suffix()}"
    needed = QFontMetrics(f).horizontalAdvance(sample) + 36
    has_affix = bool(spin.prefix() or spin.suffix())
    spin.setMinimumWidth(max(80, needed) if has_affix else 80)
    spin.setMaximumWidth(max(100, needed))
    spin.setStyleSheet(
        "QSpinBox {"
        "  font-size: 16px;"
        "  font-weight: 600;"
        "  padding: 4px 6px;"
        "}"
        "QSpinBox::up-button, QSpinBox::down-button {"
        "  width: 0px;"
        "  height: 0px;"
        "  border: none;"
        "  background: transparent;"
        "}"
        "QSpinBox::up-arrow, QSpinBox::down-arrow {"
        "  width: 0px;"
        "  height: 0px;"
        "  image: none;"
        "  border: none;"
        "}"
    )

    wrap = QWidget()
    h = QHBoxLayout(wrap)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)

    def _mk_btn(text: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("GhostBtn")
        b.setFixedSize(40, 40)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        # 强制大号 ASCII，不用特殊 Unicode 减号（部分字体只显示成点）
        b.setStyleSheet(
            "QPushButton#GhostBtn {"
            "  font-family: 'Segoe UI','Microsoft YaHei UI',sans-serif;"
            "  font-size: 22px;"
            "  font-weight: 700;"
            "  padding: 0px;"
            "  min-width: 40px;"
            "  min-height: 40px;"
            "}"
        )
        return b

    btn_minus = _mk_btn("-", "减少")
    btn_minus.clicked.connect(spin.stepDown)
    btn_plus = _mk_btn("+", "增加")
    btn_plus.clicked.connect(spin.stepUp)

    h.addWidget(btn_minus)
    h.addWidget(spin)
    h.addWidget(btn_plus)
    h.addStretch(1)
    return wrap
