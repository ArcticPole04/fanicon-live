"""Periodic auto-sync scheduler with sleep-wake grace, recording defer, and auth circuit-breaker."""

from __future__ import annotations

import datetime as dt
import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

HEARTBEAT_MS = 15_000
MIN_INTERVAL_MIN = 15
MAX_INTERVAL_MIN = 1440
DEFER_SEC = 300.0
WAKE_GRACE_SEC = 30.0
SLEEP_JUMP_SEC = 90.0


class AutoSyncScheduler(QObject):
    """Heartbeat-driven scheduler for unattended incremental sync."""

    trigger_sync = Signal()
    state_changed = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        is_busy_fn: Callable[[], bool] | None = None,
        is_recording_fn: Callable[[], bool] | None = None,
        mono_fn: Callable[[], float] = time.monotonic,
        wall_fn: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(parent)
        self._is_busy = is_busy_fn or (lambda: False)
        self._is_recording = is_recording_fn or (lambda: False)
        self._mono = mono_fn
        self._wall = wall_fn

        self.enabled: bool = False
        self.interval_minutes: int = 120
        self.pause_when_recording: bool = True
        self.notify_on_new: bool = True

        self.state: str = "disabled"  # disabled | waiting | deferred | paused_auth
        self.defer_reason: str = ""
        self._next_due_mono: float | None = None
        self._next_due_wall: float | None = None
        self._last_tick_wall: float | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(self.tick)

    def configure(
        self,
        *,
        enabled: bool,
        interval_minutes: int = 120,
        pause_when_recording: bool = True,
        notify_on_new: bool = True,
    ) -> None:
        was_enabled = self.enabled
        prev_interval = self.interval_minutes

        self.enabled = bool(enabled)
        self.interval_minutes = max(MIN_INTERVAL_MIN, min(MAX_INTERVAL_MIN, int(interval_minutes or 120)))
        self.pause_when_recording = bool(pause_when_recording)
        self.notify_on_new = bool(notify_on_new)

        if not self.enabled:
            self._timer.stop()
            self.state = "disabled"
            self.defer_reason = ""
            self._next_due_mono = None
            self._next_due_wall = None
            self._last_tick_wall = None
            self.state_changed.emit()
            return

        if self.state == "paused_auth" and was_enabled:
            # Keep auth circuit-breaker active until re-login / manual sync or re-enable.
            if not self._timer.isActive():
                self._timer.start()
            self.state_changed.emit()
            return

        if not was_enabled or self.interval_minutes != prev_interval or self._next_due_mono is None:
            self._schedule_next(self.interval_minutes * 60.0)
            self.state = "waiting"
            self.defer_reason = ""
        self._last_tick_wall = self._wall()
        if not self._timer.isActive():
            self._timer.start()
        self.state_changed.emit()

    def _schedule_next(self, delay_sec: float) -> None:
        now_m = self._mono()
        now_w = self._wall()
        self._next_due_mono = now_m + max(1.0, float(delay_sec))
        self._next_due_wall = now_w + max(1.0, float(delay_sec))

    def note_sync_completed(self) -> None:
        """Reset countdown after any successful sync and clear auth circuit-breaker."""
        if not self.enabled:
            return
        self.state = "waiting"
        self.defer_reason = ""
        self._schedule_next(self.interval_minutes * 60.0)
        self._last_tick_wall = self._wall()
        if not self._timer.isActive():
            self._timer.start()
        self.state_changed.emit()

    def note_auth_recovered(self) -> None:
        """Resume scheduling after re-login."""
        if not self.enabled or self.state != "paused_auth":
            return
        self.state = "waiting"
        self.defer_reason = ""
        self._schedule_next(self.interval_minutes * 60.0)
        self._last_tick_wall = self._wall()
        self.state_changed.emit()

    def pause_for_auth(self) -> bool:
        """Trip circuit-breaker on auth error. Returns True on fresh transition."""
        if not self.enabled:
            return False
        fresh = self.state != "paused_auth"
        self.state = "paused_auth"
        self.defer_reason = "会话过期"
        self._next_due_mono = None
        self._next_due_wall = None
        self.state_changed.emit()
        return fresh

    def tick(self) -> str:
        """Evaluate schedule on heartbeat; returns outcome tag for diagnostics/tests."""
        if not self.enabled or self.state == "paused_auth":
            return "noop"

        now_m = self._mono()
        now_w = self._wall()

        # Detect OS sleep/hibernate jump: give network stack 30s grace if already due.
        if (
            self._last_tick_wall is not None
            and (now_w - self._last_tick_wall) > SLEEP_JUMP_SEC
            and self._next_due_mono is not None
            and now_m >= self._next_due_mono
        ):
            self._last_tick_wall = now_w
            self._schedule_next(WAKE_GRACE_SEC)
            self.state = "deferred"
            self.defer_reason = "唤醒缓冲"
            self.state_changed.emit()
            return "wake_grace"

        self._last_tick_wall = now_w

        if self._next_due_mono is None:
            self._schedule_next(self.interval_minutes * 60.0)
            self.state = "waiting"
            self.state_changed.emit()
            return "waiting"

        if now_m < self._next_due_mono:
            self.state_changed.emit()
            return "waiting"

        if self._is_busy():
            self._schedule_next(DEFER_SEC)
            self.state = "deferred"
            self.defer_reason = "任务忙碌"
            self.state_changed.emit()
            return "deferred_busy"

        if self.pause_when_recording and self._is_recording():
            self._schedule_next(DEFER_SEC)
            self.state = "deferred"
            self.defer_reason = "录播中"
            self.state_changed.emit()
            return "deferred_recording"

        # Due and clear to run: push next regular slot and emit trigger.
        self._schedule_next(self.interval_minutes * 60.0)
        self.state = "waiting"
        self.defer_reason = ""
        self.state_changed.emit()
        self.trigger_sync.emit()
        return "triggered"

    def status_text(self, *, compact: bool = False) -> str:
        if not self.enabled or self.state == "disabled":
            return "" if compact else "未启用"
        if self.state == "paused_auth":
            return "自动同步: 已暂停(会话过期)" if compact else "已暂停（登录会话已过期，请重新登录）"
        if self._next_due_mono is None or self._next_due_wall is None:
            return "自动同步: 准备中" if compact else "准备中"

        rem_sec = max(0.0, self._next_due_mono - self._mono())
        rem_min = max(1, int((rem_sec + 59) // 60)) if rem_sec > 0 else 0
        try:
            hhmm = dt.datetime.fromtimestamp(self._next_due_wall).strftime("%H:%M")
        except (OSError, ValueError, OverflowError):
            hhmm = "--:--"

        if self.state == "deferred" and self.defer_reason:
            if compact:
                return f"自动同步: {self.defer_reason}顺延({rem_min}分后)"
            return f"因{self.defer_reason}顺延，预计 {hhmm} 重试（约 {rem_min} 分钟后）"

        if compact:
            return f"自动同步: {hhmm} ({rem_min}分后)"
        return f"下次自动同步：{hhmm}（约 {rem_min} 分钟后）"

    def stop(self) -> None:
        try:
            self._timer.stop()
        except Exception:  # noqa: BLE001
            pass
