"""Bounded Qt feedback. No state transition waits for a paint or a timer."""

from __future__ import annotations

import sys
from collections.abc import Callable

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QVariantAnimation
from PySide6.QtWidgets import QWidget

DURATIONS = {"card": 130, "navigation": 150, "panel": 180, "thumb": 120}


def system_motion_enabled() -> bool | None:
    """Read Windows' client-area animation switch. Unknown is not a veto."""
    if sys.platform == "win32":
        import ctypes

        enabled = ctypes.c_int()
        try:
            # SPI_GETCLIENTAREAANIMATION; query only, never set.
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                return bool(enabled.value)
        except (OSError, AttributeError):
            pass
    return None


def motion_enabled(widget: QWidget) -> bool:
    # A modeless tool or lightbox may have a separate window but the same owner.
    owner = widget
    while owner is not None:
        if owner.property("reduceMotion") is True:
            return False
        owner = owner.parentWidget()
    return system_motion_enabled() is not False


def finish_motion(root: QWidget) -> None:
    for effect in root.findChildren(Motion):
        effect.finish()


class Motion(QVariantAnimation):
    """One finite, reusable transition per control, not one per item."""

    def __init__(self, widget: QWidget, kind: str, step: Callable[[float], None]) -> None:
        super().__init__(widget)
        self.setObjectName("Feedback/" + kind)
        self.setStartValue(0.0)
        self.setEndValue(1.0)
        self.setEasingCurve(QEasingCurve.OutCubic)
        self.setDuration(DURATIONS[kind])
        self._step = step
        self.valueChanged.connect(step)
        widget.installEventFilter(self)

    def play(self) -> None:
        self.stop()
        target = self.parent()
        if not target.isVisible() or not motion_enabled(target):
            self._step(1.0)
            return
        # start() rewinds; when already at zero Qt emits no valueChanged.
        if self.currentTime() == 0:
            self._step(0.0)
        self.start()

    def finish(self) -> None:
        if self.state() != QAbstractAnimation.Stopped:
            self.stop()
            self.setCurrentTime(self.duration())

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Hide, QEvent.Close):
            self.finish()
        return False
