"""System tray icon, dynamic status badge, and context menu controller."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .paths import app_root, bundle_root

log = logging.getLogger("fanicon.gui")

_VALID_STATES = ("idle", "watching", "syncing", "recording", "alert")
_STATE_BADGE_COLORS = {
    "watching": "#f59e0b",   # amber
    "syncing": "#10b981",    # emerald/cyan
    "recording": "#ef4444",  # vivid red
    "alert": "#dc2626",      # alert red
}
_ICON_CACHE: dict[str, QIcon] = {}
_BASE_PIXMAP: QPixmap | None = None


def _find_app_icon_path() -> Path | None:
    rel = Path("gui") / "assets" / "fanicon_app.png"
    for base in (bundle_root(), app_root()):
        cand = base / rel
        if cand.is_file():
            return cand
    local = Path(__file__).resolve().parent / "assets" / "fanicon_app.png"
    return local if local.is_file() else None


def _base_app_pixmap() -> QPixmap | None:
    global _BASE_PIXMAP
    if _BASE_PIXMAP is not None and not _BASE_PIXMAP.isNull():
        return _BASE_PIXMAP
    path = _find_app_icon_path()
    if path is None:
        return None
    pm = QPixmap(str(path))
    if pm.isNull():
        return None
    _BASE_PIXMAP = pm
    return pm


def _render_pixmap(size: int, state: str) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    pad = max(1.0, size * 0.06)
    rect = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)

    base = _base_app_pixmap()
    if base is not None:
        p.drawPixmap(rect.toRect(), base)
    else:
        radius = size * 0.22
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2b64e8"))
        p.drawRoundedRect(rect, radius, radius)

        font = QFont("Segoe UI", max(8, int(size * 0.56)), QFont.Bold)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        p.drawText(rect.adjusted(0, -size * 0.02, 0, 0), Qt.AlignCenter, "F")

    dot_hex = _STATE_BADGE_COLORS.get(state)
    if dot_hex:
        d = size * 0.36
        cx = size - d * 0.5 - pad * 0.6
        cy = size - d * 0.5 - pad * 0.6
        dot_rect = QRectF(cx - d / 2, cy - d / 2, d, d)
        p.setBrush(QColor(dot_hex))
        p.setPen(QPen(QColor("#0f1218"), max(1.5, size * 0.06)))
        p.drawEllipse(dot_rect)
        if state == "alert":
            p.setPen(QColor("#ffffff"))
            af = QFont("Segoe UI", max(6, int(d * 0.7)), QFont.Bold)
            p.setFont(af)
            p.drawText(dot_rect, Qt.AlignCenter, "!")

    p.end()
    return pm


def make_app_icon(state: str = "idle") -> QIcon:
    """Return a cached multi-resolution QIcon for the app and tray."""
    key = state if state in _VALID_STATES else "idle"
    cached = _ICON_CACHE.get(key)
    if cached is not None and not cached.isNull():
        return cached
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(_render_pixmap(sz, key))
    _ICON_CACHE[key] = icon
    return icon


def format_tooltip(status_line: str, next_sync_line: str = "") -> str:
    """Format tray tooltip strictly within Windows' 127-char limit."""
    lines = ["Fanicon Archive", status_line.strip() or "状态：空闲"]
    if next_sync_line.strip():
        lines.append(next_sync_line.strip())
    text = "\n".join(lines)
    if len(text) > 120:
        text = text[:119] + "…"
    return text


class TrayController(QObject):
    """Manage QSystemTrayIcon lifecycle, dynamic menu, and notifications."""

    def __init__(self, owner: Any) -> None:
        super().__init__(owner)
        self.owner = owner
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._state: str = "idle"
        self._status_line: str = "状态：空闲"
        self._next_sync_line: str = ""
        self._enabled: bool = False

        # Menu actions (created lazily when tray is built)
        self._act_toggle: QAction | None = None
        self._act_status: QAction | None = None
        self._act_next_sync: QAction | None = None
        self._act_sync_now: QAction | None = None
        self._act_watch: QAction | None = None
        self._act_auto_sync: QAction | None = None
        self._act_open_media: QAction | None = None
        self._act_quit: QAction | None = None

    @staticmethod
    def is_available() -> bool:
        try:
            return bool(QSystemTrayIcon.isSystemTrayAvailable())
        except Exception:  # noqa: BLE001
            return False

    def setup(self, enabled: bool) -> bool:
        self._enabled = bool(enabled)
        if not self._enabled or not self.is_available():
            if self._tray is not None:
                try:
                    self._tray.hide()
                except Exception:  # noqa: BLE001
                    pass
            return False

        if self._tray is None:
            tray = QSystemTrayIcon(make_app_icon(self._state), self)
            menu = QMenu(self.owner)
            menu.aboutToShow.connect(self._refresh_menu)

            self._act_toggle = QAction("显示主窗口", menu)
            f = self._act_toggle.font()
            f.setBold(True)
            self._act_toggle.setFont(f)
            self._act_toggle.triggered.connect(self._on_toggle_window)
            menu.addAction(self._act_toggle)

            menu.addSeparator()

            self._act_status = QAction(self._status_line, menu)
            self._act_status.setEnabled(False)
            menu.addAction(self._act_status)

            self._act_next_sync = QAction("", menu)
            self._act_next_sync.setEnabled(False)
            self._act_next_sync.setVisible(False)
            menu.addAction(self._act_next_sync)

            menu.addSeparator()

            self._act_sync_now = QAction("立即增量同步", menu)
            self._act_sync_now.triggered.connect(self._on_sync_now)
            menu.addAction(self._act_sync_now)

            self._act_watch = QAction("启动直播守望", menu)
            self._act_watch.triggered.connect(self._on_toggle_watch)
            menu.addAction(self._act_watch)

            self._act_auto_sync = QAction("定时自动同步", menu)
            self._act_auto_sync.setCheckable(True)
            self._act_auto_sync.triggered.connect(self._on_toggle_auto_sync)
            menu.addAction(self._act_auto_sync)

            menu.addSeparator()

            self._act_open_media = QAction("打开媒体目录", menu)
            self._act_open_media.triggered.connect(self.owner.on_open_media)
            menu.addAction(self._act_open_media)

            self._act_quit = QAction("彻底退出", menu)
            self._act_quit.triggered.connect(self.owner.request_quit)
            menu.addAction(self._act_quit)

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_activated)
            self._menu = menu
            self._tray = tray

        self._tray.setIcon(make_app_icon(self._state))
        self._tray.setToolTip(format_tooltip(self._status_line, self._next_sync_line))
        self._tray.show()
        return self.is_visible()

    def is_visible(self) -> bool:
        if self._tray is None:
            return False
        try:
            return bool(self._tray.isVisible())
        except RuntimeError:
            return False

    def update_state(self, state: str, status_line: str, next_sync_line: str = "") -> None:
        norm_state = state if state in _VALID_STATES else "idle"
        self._state = norm_state
        self._status_line = status_line or "状态：空闲"
        self._next_sync_line = next_sync_line or ""
        if self._tray is not None:
            try:
                self._tray.setIcon(make_app_icon(norm_state))
                self._tray.setToolTip(format_tooltip(self._status_line, self._next_sync_line))
            except RuntimeError:
                pass

    def _refresh_menu(self) -> None:
        if self._act_toggle is not None:
            visible = bool(self.owner.isVisible() and not self.owner.isMinimized())
            self._act_toggle.setText("隐藏到托盘" if visible else "显示主窗口")
        if self._act_status is not None:
            self._act_status.setText(self._status_line)
        if self._act_next_sync is not None:
            has_next = bool(self._next_sync_line.strip())
            self._act_next_sync.setVisible(has_next)
            if has_next:
                self._act_next_sync.setText(self._next_sync_line.strip())
        if self._act_sync_now is not None:
            busy = bool(getattr(self.owner, "_busy", False))
            self._act_sync_now.setEnabled(not busy)
        if self._act_watch is not None:
            lt = getattr(self.owner, "live_tab", None)
            if lt is not None and lt._alive(getattr(lt, "recorder", None)):
                self._act_watch.setText("停止当前录制")
            elif lt is not None and lt.is_watching():
                self._act_watch.setText("停止直播守望")
            else:
                self._act_watch.setText("启动直播守望")
        if self._act_auto_sync is not None:
            sched = getattr(self.owner, "scheduler", None)
            self._act_auto_sync.setChecked(bool(sched and sched.enabled))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.owner.restore_from_tray()

    def _on_toggle_window(self) -> None:
        if self.owner.isVisible() and not self.owner.isMinimized():
            self.owner.hide_to_tray(show_tip=False)
        else:
            self.owner.restore_from_tray()

    def _on_sync_now(self) -> None:
        # When hidden in tray, run silently like an unattended sync unless user
        # explicitly opens the window; when visible, run standard manual sync.
        silent = not (self.owner.isVisible() and not self.owner.isMinimized())
        self.owner.on_sync(full=False, auto=silent)

    def _on_toggle_watch(self) -> None:
        lt = getattr(self.owner, "live_tab", None)
        if lt is None:
            return
        if lt._running():
            lt.on_stop()
        else:
            lt.on_start_watch()

    def _on_toggle_auto_sync(self, checked: bool) -> None:
        self.owner.toggle_auto_sync_from_tray(bool(checked))

    def notify(
        self,
        title: str,
        message: str,
        *,
        warning: bool = False,
        duration_ms: int = 5000,
    ) -> bool:
        if not self.is_visible():
            return False
        try:
            if not QSystemTrayIcon.supportsMessages():
                return False
            icon = (
                QSystemTrayIcon.MessageIcon.Warning
                if warning
                else QSystemTrayIcon.MessageIcon.Information
            )
            self._tray.showMessage(title, message, icon, int(duration_ms))  # type: ignore[union-attr]
            return True
        except Exception as e:  # noqa: BLE001
            log.debug("tray notify failed: %s", e)
            return False

    def shutdown(self) -> None:
        tray = self._tray
        self._tray = None
        if tray is not None:
            try:
                tray.hide()
                tray.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        if self._menu is not None:
            try:
                self._menu.deleteLater()
            except Exception:  # noqa: BLE001
                pass
            self._menu = None
