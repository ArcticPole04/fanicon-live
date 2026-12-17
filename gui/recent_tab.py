"""Recent sync results tab with Windows-style thumbnail grid, list view, and preview."""

from __future__ import annotations

import datetime as dt
import logging
import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QMovie,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.media import find_ffmpeg
from fanicon_archive.util import resolve_under_root

from .gallery_grid import CAPTION_HEIGHT, DENSITIES, GalleryGrid, column_count
from .motion import Motion
from .icons import ui_icon
from .lightbox import ImageLightboxDialog
from .styles import tokens_for
from .thumbnails import (
    ThumbnailLoader,
    is_audio_path,
    is_image_path,
    is_video_path,
    make_placeholder_image,
)
from .widgets import ElidedLabel, PanelButton, PanelSplitter, StatusDelegate, make_card, open_file, reveal_in_explorer

log = logging.getLogger("fanicon.gui")

_THUMB_SIZE = QSize(320, 228)
_PREVIEW_SIZE = QSize(480, 340)

_ROLE_PIXMAP = Qt.UserRole + 1
_ROLE_META = Qt.UserRole + 2
_ROLE_IS_REAL_THUMB = Qt.UserRole + 3
_ROLE_PLACEHOLDER = Qt.UserRole + 4

_SOURCE_LABEL = {
    "timeline": "时间线",
    "group_chat": "群聊",
    "talk": "Talk",
    "profile": "头像/封面",
    "topic": "话题板",
}

_KIND_LABEL = {
    "image": "图片",
    "video": "视频",
    "live": "直播回放",
    "voice": "语音",
    "thumb": "缩略图",
    "profile": "资料图",
    "ogp": "链接图",
    "file": "文件",
}

_STATUS_LABEL = {
    "ok": "完成",
    "fail": "失败",
    "skip": "跳过",
    "pending": "待下载",
}


def _fmt_size(n: int) -> str:
    if n <= 0:
        return "—"
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} GB"


def _fmt_time(ts: Any) -> str:
    try:
        v = int(ts or 0)
    except (TypeError, ValueError):
        return "—"
    if v <= 0:
        return "—"
    try:
        return dt.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "—"


def _category_of(item: dict[str, Any]) -> str:
    """Map a media row to one of: fail | image | video | voice | other."""
    if item.get("status") == "fail":
        return "fail"
    if item.get("status") == "skip":
        return "other"
    kind = str(item.get("media_kind") or "").lower()
    p: Path | None = item.get("_abs_path")
    if kind in {"video", "live"} or is_video_path(p):
        return "video"
    if kind == "voice" or is_audio_path(p):
        return "voice"
    if kind in {"image", "thumb", "profile", "ogp"} or is_image_path(p):
        return "image"
    return "other"


def _fmt_short_time(ts: Any) -> str:
    try:
        v = int(ts or 0)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    try:
        return dt.datetime.fromtimestamp(v).strftime("%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return ""


# Text always sits on an opaque surface, independent of artwork brightness.
_CHIP_BG = "#151725"
_CHIP_INK = {
    "fail": "danger", "missing": "warning", "skip": "warning", "pending": "warning",
    "video": "ink", "live": "seg_active_fg", "voice": "success",
}
_PREVIEW_MIN = 260
_PREVIEW_DEFAULT = 312
_PREVIEW_MAX = 560
_DOCK_MIN = 976  # page width, independent of whether the inspector is visible
_DRAWER_FULL = 936


def _badge_for_item(item: dict[str, Any]) -> tuple[str, str]:
    """Describe an exception or non-obvious medium. Never label every image."""
    status = item.get("status")
    if status == "fail":
        return ("下载失败", "fail")
    if status == "skip":
        return ("已跳过", "skip")
    if status == "pending":
        return ("待下载", "pending")
    if status == "ok" and not item.get("_exists"):
        return ("本地缺失", "missing")
    if item.get("media_kind") == "live":
        return ("直播回放", "live")
    category = item.get("_cat")
    if category == "image":
        return ("", "image")
    if category == "video":
        return ("视频", "video")
    if category == "voice":
        return ("语音", "voice")
    return ("文件", "other")


def _round_pixmap(pm: QPixmap, radius: float = 10.0) -> QPixmap:
    if pm.isNull():
        return pm
    out = QPixmap(pm.size())
    out.setDevicePixelRatio(pm.devicePixelRatio())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    logical_w = pm.width() / max(1.0, pm.devicePixelRatio())
    logical_h = pm.height() / max(1.0, pm.devicePixelRatio())
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.0, 0.0, logical_w, logical_h), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


class _CinemaGalleryDelegate(QStyledItemDelegate):
    """Cached images above an opaque, accessible two-line caption."""

    def __init__(self, is_dark_fn, parent=None) -> None:
        super().__init__(parent)
        self._is_dark_fn = is_dark_fn
        self._palette = {k: tokens_for(k) for k in ("light", "dark")}

    def sizeHint(self, option, index) -> QSize:  # noqa: N802, ARG002
        return self.parent().gridSize()

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        dark = bool(self._is_dark_fn())
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        focused = bool(option.state & QStyle.State_HasFocus)
        colors = self._palette["dark" if dark else "light"]
        card = QRectF(option.rect.adjusted(4, 4, -4, -4))
        art = card.adjusted(0, 0, 0, -CAPTION_HEIGHT)
        clip = QPainterPath()
        clip.addRoundedRect(card, 9, 9)
        painter.setClipPath(clip)
        # The semantic ring, check and focus are immediate. Only the tint
        # beneath the caption and the selection medallion ease into place.
        amount = self.parent().feedback_progress(index) if selected or hovered else 1.0
        surface = "seg_active_bg" if selected else "hover" if hovered else "stage"
        if amount < 1:
            painter.fillRect(card, QColor(colors["stage"]))
            painter.setOpacity(amount)
        painter.fillRect(card, QColor(colors[surface]))
        painter.setOpacity(1.0)
        painter.fillRect(art, QColor(colors["preview_bg"]))

        pm = index.data(_ROLE_PIXMAP)
        is_real = bool(index.data(_ROLE_IS_REAL_THUMB))
        if isinstance(pm, QPixmap) and not pm.isNull() and art.isValid():
            # Show complete portraits/panoramas instead of cropping down to an
            # arbitrary strip. Ordinary landscape covers have a full inspector.
            pw, ph = pm.width(), pm.height()
            fit = max if is_real and 1.25 <= pw / ph <= 2.3 else min
            scale = fit(art.width() / pw, art.height() / ph)
            dest = QRectF(0, 0, pw * scale, ph * scale)
            dest.moveCenter(art.center())
            painter.save()
            painter.setClipRect(art, Qt.IntersectClip)
            painter.drawPixmap(dest, pm, QRectF(0, 0, pw, ph))
            painter.restore()

        meta = index.data(_ROLE_META) or {}
        badge = meta.get("badge", "")
        tone = meta.get("badge_kind", "other")
        font = QFont(option.font)
        font.setPixelSize(12)
        font.setWeight(QFont.DemiBold)
        if badge:
            chip = self._palette["dark"]
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(badge) + 14
            rect = QRectF(art.right() - width - 7, art.top() + 7, width, 21)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(_CHIP_BG))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor(chip[_CHIP_INK.get(tone, "ink")]))
            painter.drawText(rect, Qt.AlignCenter, badge)

        # FM works in logical pixels; elide the middle to keep the extension.
        width = max(1, int(card.width()) - 16)
        caption = QRectF(card.left() + 8, art.bottom() + 3, width, 19)
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor(colors["ink"]))
        name = painter.fontMetrics().elidedText(meta.get("filename", ""), Qt.ElideMiddle, width)
        painter.drawText(caption, Qt.AlignLeft | Qt.AlignVCenter, name)

        font.setPixelSize(12)
        font.setWeight(QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(colors["ink_muted"]))
        fm = painter.fontMetrics()
        sub = QRectF(caption.x(), caption.bottom(), width, 18)
        size = meta.get("size", "")
        date = meta.get("time", "")
        if size == "—":
            size = ""
        budget = width - (fm.horizontalAdvance(size) + 6 if size else 0)
        if fm.horizontalAdvance(date) > budget:
            date = date.split(" ")[0]
        if date and fm.horizontalAdvance(date) <= budget:
            painter.drawText(sub, Qt.AlignLeft | Qt.AlignVCenter, date)
        if size:
            painter.drawText(sub, Qt.AlignRight | Qt.AlignVCenter, fm.elidedText(size, Qt.ElideRight, width))

        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["accent"]))
            inset = (1.0 - amount) * 3.0
            dot = QRectF(card.left() + 7, card.top() + 7, 20, 20)
            painter.drawEllipse(dot.adjusted(-inset, -inset, inset, inset))
            painter.setPen(QPen(QColor(colors["ink_on_accent"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x, y = int(card.left()), int(card.top())
            painter.drawLine(x + 12, y + 17, x + 16, y + 21)
            painter.drawLine(x + 16, y + 21, x + 22, y + 14)
        painter.restore()
        if selected or hovered or focused:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(Qt.NoBrush)
            pen = QPen(QColor(colors["focus_ring"]), 2 if selected or focused else 1)
            if focused:
                pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawRoundedRect(card.adjusted(-1, -1, 1, 1), 10, 10)
            painter.restore()


class _ArchiveNotes(QTextEdit):
    """Wrap even unbroken paths, keep copying lossless and scroll with the inspector."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("FieldHint")
        self.setAccessibleName("文件路径与运行详情")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit_document)

    def text(self) -> str:
        return self.toPlainText()

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        doc = self.document()
        if width != self.width():
            doc = doc.clone()
            doc.setTextWidth(max(1, width - 2 * self.frameWidth()))
        return math.ceil(doc.size().height()) + 2 * self.frameWidth() + 1

    def _fit_document(self, size) -> None:
        # Use Qt's measured line breaks at the actual viewport width. A
        # QLabel with wordWrap still clips long URLs and Windows paths.
        height = math.ceil(size.height()) + 2 * self.frameWidth() + 1
        if height != self.minimumHeight():
            self.setFixedHeight(height)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()  # the surrounding metadata panel owns vertical scrolling


class _PreviewLabel(QLabel):
    """QLabel that rescales its stored pixmap on its own resizeEvent.

    Rescaling on the label's own resize (rather than the parent tab's) handles
    window resizing, splitter drags, *and* sibling metadata height changes, so
    the pixmap never overflows or overlaps the metadata labels below it.
    """

    doubleClicked = Signal()

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._raw_pixmap: QPixmap | None = None
        self._motion_size = QSize()
        self.setAlignment(Qt.AlignCenter)
        policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumSize(1, 96)
        self.setFrameShape(QFrame.NoFrame)
        self.setWordWrap(True)

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        pm = self._raw_pixmap
        source = pm.size() if pm is not None else self._motion_size
        ratio = source.height() / source.width() if not source.isEmpty() else 9 / 16
        # Leave small source files at their native logical size rather than
        # enlarging low-resolution artwork simply to fill the pane.
        extent = min(440, source.height() + 4) if not source.isEmpty() else 440
        return max(self.minimumHeight(), min(extent, round((width - 4) * ratio) + 4))

    def set_raw_pixmap(self, pm: QPixmap | None) -> None:
        self._motion_size = QSize()
        self._raw_pixmap = pm
        self.updateGeometry()
        if pm is None or pm.isNull():
            self.setPixmap(QPixmap())
            return
        self._rescale()

    def set_animation(self, movie: QMovie, original: QSize) -> None:
        self.set_raw_pixmap(None)
        self._motion_size = original
        self.setMovie(movie)
        self._fit_animation()
        self.updateGeometry()
        if movie.isValid():
            movie.start()
            if not self.isVisible():
                movie.setPaused(True)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        movie = self.movie()
        if movie is not None and movie.state() == QMovie.Paused:
            movie.setPaused(False)

    def hideEvent(self, event) -> None:  # noqa: N802
        movie = self.movie()
        if movie is not None and movie.state() == QMovie.Running:
            movie.setPaused(True)
        super().hideEvent(event)

    def _fit_animation(self) -> None:
        if self._motion_size.isEmpty() or self.movie() is None:
            return
        # Compute from the original frame, not the preceding selection or a
        # previously shrunken frame. QMovie takes logical sizes here.
        bounds = self.contentsRect().size() - QSize(4, 4)
        if not bounds.isEmpty():
            target = self._motion_size.scaled(bounds.boundedTo(self._motion_size), Qt.KeepAspectRatio)
            if target != self.movie().scaledSize():
                self.movie().setScaledSize(target)

    def _rescale(self) -> None:
        pm = self._raw_pixmap
        if pm is None or pm.isNull():
            return
        rect = self.contentsRect()
        w = min(pm.width(), max(16, rect.width() - 4))
        h = min(pm.height(), max(16, rect.height() - 4))
        dpr = max(1.0, float(self.devicePixelRatioF()))
        tw = max(16, int(round(w * dpr)))
        th = max(16, int(round(h * dpr)))
        shown = pm.scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        shown.setDevicePixelRatio(dpr)
        self.setPixmap(_round_pixmap(shown, radius=8.0))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._raw_pixmap is not None:
            self._rescale()
        else:
            self._fit_animation()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class RecentSyncTab(QWidget):
    """Display media items from the latest sync with thumbnail grid & preview."""

    def __init__(self, owner) -> None:
        super().__init__(owner)
        self.owner = owner
        self._db: Database | None = None
        self._db_path: Path | None = None
        self._rows: list[dict[str, Any]] = []
        self._filtered: list[dict[str, Any]] = []
        self._position_by_id: dict[int, int] = {}
        self._scope: str = "last"  # "last" | "all"
        self._filter: str = "all"  # "all" | "image" | "video" | "voice" | "fail"
        self._fanclub_filter: int | None = None
        self._keyword_filter: str = ""
        self._view_mode: str = "grid"  # "grid" | "list"
        self._selected: dict[str, Any] | None = None
        self._selected_idx: int = -1
        self._grid_items: dict[str, QListWidgetItem] = {}
        self._movie: QMovie | None = None
        self._preview_key: str = ""
        self._preview_raw: QPixmap | None = None
        self._preview_placeholder: str | None = None
        self._last_summary: dict[str, Any] = {}

        self._thumb_loader = ThumbnailLoader(max_cache=256, max_threads=3, parent=self)
        self._thumb_loader.ready.connect(self._on_thumb_ready)
        self._thumb_loader.unavailable.connect(self._on_thumb_unavailable)

        self._keyword_timer = QTimer(self)
        self._keyword_timer.setSingleShot(True)
        self._keyword_timer.setInterval(180)
        self._keyword_timer.timeout.connect(self._apply_filter_and_render)

        self._search_action = None
        self._preview_width = _PREVIEW_DEFAULT
        self._wide_details = True
        self._narrow_details = False
        self._narrow = False
        self._explicit_details = False
        self._temporary = False
        self._return_focus = None
        self._drawer_open = self._full = False
        self._slide = self._slide_from = 0.0
        self._busy = False
        self._last_selected_id: int | None = None
        self._build()
        self.refresh_theme_icons()
        search = QShortcut(QKeySequence.Find, self)
        search.setContext(Qt.WidgetWithChildrenShortcut)
        search.activated.connect(self.ed_keyword.setFocus)
        search.activated.connect(self.ed_keyword.selectAll)
        for view in (self.grid, self.tbl):
            view.setAccessibleDescription("单击选择，双击打开或重试失败项，右键查看文件操作")
            menu = QShortcut(QKeySequence("Shift+F10"), view)
            menu.setContext(Qt.WidgetShortcut)
            menu.activated.connect(self._keyboard_context)
            for key in (Qt.Key_Return, Qt.Key_Enter):
                activate = QShortcut(QKeySequence(key), view)
                activate.setContext(Qt.WidgetShortcut)
                activate.activated.connect(self._on_open_selected)

    def refresh_theme_icons(self) -> None:
        theme = "dark" if self._is_dark() else "light"
        tok = tokens_for(theme)
        ic14 = QSize(14, 14)
        if hasattr(self, "btn_view_grid"):
            self.btn_view_grid.setIcon(
                ui_icon("grid", tok["seg_active_fg"] if self.btn_view_grid.isChecked() else tok["ink_muted"], 14)
            )
            self.btn_view_grid.setIconSize(ic14)
        if hasattr(self, "btn_view_list"):
            self.btn_view_list.setIcon(
                ui_icon("list", tok["seg_active_fg"] if self.btn_view_list.isChecked() else tok["ink_muted"], 14)
            )
            self.btn_view_list.setIconSize(ic14)
        if hasattr(self, "btn_refresh"):
            self.btn_refresh.setIcon(ui_icon("refresh", tok["ink_muted"], 14))
            self.btn_refresh.setIconSize(ic14)
        if hasattr(self, "btn_details"):
            color = tok["seg_active_fg"] if self.btn_details.isChecked() else tok["ink_muted"]
            self.btn_details.setIcon(ui_icon("details", color, 15))
            self.btn_details.setIconSize(QSize(15, 15))
        if hasattr(self, "ed_keyword"):
            if self._search_action is not None:
                self.ed_keyword.removeAction(self._search_action)
                self._search_action.deleteLater()
            self._search_action = self.ed_keyword.addAction(
                ui_icon("search", tok["ink_dim"], 14), QLineEdit.LeadingPosition
            )
        if hasattr(self, "btn_open_file"):
            self._update_open_icon()
            self.btn_open_file.setIconSize(ic14)
        if hasattr(self, "btn_lightbox"):
            self.btn_lightbox.setIcon(ui_icon("lightbox", tok["ink_muted"], 14))
            self.btn_lightbox.setIconSize(ic14)
        if hasattr(self, "btn_reveal_dir"):
            self.btn_reveal_dir.setIcon(ui_icon("folder", tok["ink_muted"], 14))
            self.btn_reveal_dir.setIconSize(ic14)
        if hasattr(self, "btn_copy_url"):
            self.btn_copy_url.setIcon(ui_icon("link", tok["ink_muted"], 14))
            self.btn_copy_url.setIconSize(ic14)

    def _update_open_icon(self) -> None:
        color = tokens_for("dark" if self._is_dark() else "light")["ink_on_accent"]
        retry = self._selected and self._selected.get("status") == "fail"
        self.btn_open_file.setIcon(ui_icon("refresh" if retry else "external", color, 14))

    def refresh_palette(self) -> None:
        """Preserve selection, scroll, cache and in-flight jobs while switching themes."""
        placeholders: dict[str, QPixmap] = {}
        for item in self._grid_items.values():
            if item.data(_ROLE_IS_REAL_THUMB):
                continue
            kind = item.data(_ROLE_PLACEHOLDER)
            if kind not in placeholders:
                placeholders[kind] = self._placeholder_pixmap(kind, _THUMB_SIZE)
            item.setData(_ROLE_PIXMAP, placeholders[kind])
            item.setIcon(QIcon(placeholders[kind]))
        if self._preview_placeholder:
            self._show_placeholder(self._preview_placeholder)
        self.grid.viewport().update()
        self.tbl.viewport().update()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Keep global scope and local type filtering visually distinct.
        toolbar = QFrame()
        toolbar.setObjectName("GalleryToolbar")
        tl = QVBoxLayout(toolbar)
        tl.setContentsMargins(12, 0, 12, 4)
        tl.setSpacing(4)

        # Row 1: Community + search + segmented scope/view/refresh toggles
        row1 = QHBoxLayout()
        row1.setSpacing(6)

        self.cmb_fanclub = QComboBox()
        self.cmb_fanclub.setMinimumWidth(108)
        self.cmb_fanclub.setMaximumWidth(160)
        self.cmb_fanclub.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cmb_fanclub.setAccessibleName("筛选社区")
        self.cmb_fanclub.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_fanclub.currentTextChanged.connect(self.cmb_fanclub.setToolTip)
        self.cmb_fanclub.addItem("全部社区", None)
        self.cmb_fanclub.currentIndexChanged.connect(self._on_fanclub_changed)
        row1.addWidget(self.cmb_fanclub)

        self.ed_keyword = QLineEdit()
        self.ed_keyword.setPlaceholderText("搜索文件、社区或错误…")
        self.ed_keyword.setToolTip("搜索文件名、社区、来源或错误信息（Ctrl+F）")
        self.ed_keyword.setClearButtonEnabled(True)
        self.ed_keyword.setMinimumWidth(96)
        self.ed_keyword.setMaximumWidth(480)
        self.ed_keyword.setAccessibleName("搜索本地媒体")
        self.ed_keyword.textEdited.connect(self._on_keyword_edited)
        self.ed_keyword.textChanged.connect(self._on_keyword_changed)
        self.ed_keyword.returnPressed.connect(self._apply_keyword_now)
        row1.addWidget(self.ed_keyword, 2)
        row1.addStretch(1)

        seg_scope = QFrame()
        seg_scope.setObjectName("SegGroup")
        sc_l = QHBoxLayout(seg_scope)
        sc_l.setContentsMargins(3, 3, 3, 3)
        sc_l.setSpacing(2)
        self.btn_scope_last = QPushButton("仅本次")
        self.btn_scope_last.setObjectName("PillBtn")
        self.btn_scope_last.setToolTip("上次同步开始后的媒体，最多 200 条；没有起始时间时显示最近的媒体")
        self.btn_scope_last.setCheckable(True)
        self.btn_scope_last.setChecked(True)
        self.btn_scope_last.clicked.connect(lambda: self._set_scope("last"))
        self.btn_scope_all = QPushButton("最近 200 条")
        self.btn_scope_all.setObjectName("PillBtn")
        self.btn_scope_all.setToolTip("最近入库或更新的 200 条媒体，不限本次同步")
        self.btn_scope_all.setCheckable(True)
        self.btn_scope_all.clicked.connect(lambda: self._set_scope("all"))
        sc_l.addWidget(self.btn_scope_last)
        sc_l.addWidget(self.btn_scope_all)
        row1.addWidget(seg_scope)

        seg_view = QFrame()
        seg_view.setObjectName("SegGroup")
        sv_l = QHBoxLayout(seg_view)
        sv_l.setContentsMargins(3, 3, 3, 3)
        sv_l.setSpacing(2)
        self.btn_view_grid = QPushButton("缩略图")
        self.btn_view_grid.setObjectName("PillBtn")
        self.btn_view_grid.setCheckable(True)
        self.btn_view_grid.setChecked(True)
        self.btn_view_grid.clicked.connect(lambda: self._set_view_mode("grid"))
        self.btn_view_list = QPushButton("列表")
        self.btn_view_list.setObjectName("PillBtn")
        self.btn_view_list.setCheckable(True)
        self.btn_view_list.clicked.connect(lambda: self._set_view_mode("list"))
        sv_l.addWidget(self.btn_view_grid)
        sv_l.addWidget(self.btn_view_list)
        row1.addWidget(seg_view)

        self.cmb_density = QComboBox()
        self.cmb_density.setAccessibleName("缩略图显示密度")
        self.cmb_density.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_density.setFixedWidth(96)
        self.cmb_density.setToolTip("选择缩略图大小，独立于侧栏宽度；列表模式下保留设置")
        for key, label in (("compact", "紧凑"), ("standard", "标准"), ("large", "大图")):
            self.cmb_density.addItem(label, key)
        self.cmb_density.setCurrentIndex(self.cmb_density.findData("standard"))
        self.cmb_density.currentIndexChanged.connect(self._density_changed)
        row1.addWidget(self.cmb_density)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setToolTip("刷新媒体列表")
        self.btn_refresh.setAccessibleName("刷新媒体列表")
        self.btn_refresh.setObjectName("PillBtn")
        self.btn_refresh.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_refresh.clicked.connect(lambda: self.refresh(force=True))
        row1.addWidget(self.btn_refresh)
        self.btn_details = PanelButton("详情")
        self.btn_details.setObjectName("PillBtn")
        self.btn_details.setAccessibleName("显示媒体详情")
        self.btn_details.setToolTip("显示或隐藏媒体详情")
        self.btn_details.setCheckable(True)
        self.btn_details.setChecked(True)
        self.btn_details.toggled.connect(self._toggle_details)
        row1.addWidget(self.btn_details)
        tl.addLayout(row1)

        # Row 2: Segmented type filter track + sync summary + retry + count
        row2 = QHBoxLayout()
        row2.setSpacing(8)

        seg_type = QFrame()
        seg_type.setObjectName("SegGroup")
        st_l = QHBoxLayout(seg_type)
        st_l.setContentsMargins(3, 3, 3, 3)
        st_l.setSpacing(2)
        self._filter_btns: dict[str, QPushButton] = {}
        for key, title in (
            ("all", "全部"),
            ("image", "图片"),
            ("video", "视频"),
            ("voice", "语音"),
            ("fail", "失败"),
        ):
            b = QPushButton(title)
            b.setObjectName("PillBtn")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            b.clicked.connect(lambda checked=False, k=key: self._set_filter(k))
            self._filter_btns[key] = b
            st_l.addWidget(b)
        row2.addWidget(seg_type)

        self.lbl_summary = ElidedLabel("尚无同步记录")
        self.lbl_summary.setObjectName("PageHint")
        row2.addWidget(self.lbl_summary, 1)

        self.btn_retry_failed = QPushButton("重试全库失败")
        self.btn_retry_failed.setToolTip("重试整个媒体库的下载失败项，不受当前筛选和显示范围限制")
        self.btn_retry_failed.setObjectName("DangerBtn")
        self.btn_retry_failed.setVisible(False)
        self.btn_retry_failed.clicked.connect(self._on_retry_all_failed)
        row2.addWidget(self.btn_retry_failed)

        self.lbl_count_hint = QLabel("")
        self.lbl_count_hint.setObjectName("PageHint")
        self.lbl_count_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row2.addWidget(self.lbl_count_hint)
        tl.addLayout(row2)
        lay.addWidget(toolbar)

        # Main splitter: left (seamless gallery canvas) + right (full-bleed inspector)
        self.splitter = PanelSplitter(Qt.Horizontal, "媒体详情宽度")
        self.splitter.resetRequested.connect(self._reset_inspector)

        left_wrap = QWidget()
        ll = QVBoxLayout(left_wrap)
        ll.setContentsMargins(8, 4, 4, 4)
        ll.setSpacing(0)
        left_wrap.setMinimumWidth(240)

        self.stack = QStackedWidget()

        # Page 0: Cinema Darkroom media gallery grid (borderless on canvas)
        self.grid = GalleryGrid()
        self.grid.setObjectName("MediaGalleryGrid")
        self.grid.setAccessibleName("媒体缩略图")
        self.grid.setMouseTracking(True)
        self.grid.setIconSize(_THUMB_SIZE)
        self._gallery_delegate = _CinemaGalleryDelegate(self._is_dark, self.grid)
        self.grid.setItemDelegate(self._gallery_delegate)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.currentRowChanged.connect(self._on_grid_row_changed)
        self.grid.itemDoubleClicked.connect(self._on_open_selected)
        self.grid.customContextMenuRequested.connect(self._on_grid_context_menu)
        self.stack.addWidget(self.grid)

        # Page 1: Detail table
        self.tbl = QTableWidget(0, 6)
        self.tbl.setHorizontalHeaderLabels(["类型", "社区", "来源", "文件名", "大小", "状态"])
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        # A long community name must not squeeze the filename out of the table.
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.resizeSection(1, 116)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setItemDelegateForColumn(5, StatusDelegate(self.tbl, self.owner, {
            "完成": ("done", "success"), "失败": ("error", "danger"),
            "跳过": ("skip", "ink_muted"), "待下载": ("pending", "warning"),
            "本地缺失": ("info", "warning"),
        }))
        self.tbl.setAccessibleName("媒体列表")
        self.tbl.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tbl.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tbl.setIconSize(QSize(14, 14))
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setShowGrid(False)
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.currentCellChanged.connect(self._on_table_row_changed)
        self.tbl.doubleClicked.connect(self._on_open_selected)
        self.tbl.customContextMenuRequested.connect(self._on_table_context_menu)
        self.stack.addWidget(self.tbl)

        # Page 2: Empty placeholder with quick action
        empty = make_card()
        el = QVBoxLayout(empty)
        el.setAlignment(Qt.AlignCenter)
        el.setSpacing(10)
        self.lbl_empty = QLabel("最近一次同步没有新增媒体。")
        self.lbl_empty.setObjectName("PageHint")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.btn_clear_filters = QPushButton("清除筛选")
        self.btn_clear_filters.setObjectName("GhostBtn")
        self.btn_clear_filters.clicked.connect(self._clear_filters)
        self.btn_empty_show_all = QPushButton("查看最近 200 条已入库媒体")
        self.btn_empty_show_all.setObjectName("GhostBtn")
        self.btn_empty_show_all.clicked.connect(lambda: self._set_scope("all"))
        el.addWidget(self.lbl_empty)
        el.addWidget(self.btn_clear_filters, 0, Qt.AlignCenter)
        el.addWidget(self.btn_empty_show_all, 0, Qt.AlignCenter)
        self.stack.addWidget(empty)

        ll.addWidget(self.stack, 1)
        self.splitter.addWidget(left_wrap)

        # Resizable details pane, with a toggle for dense or narrow views.
        panel = QFrame()
        panel.setObjectName("InspectorPane")
        panel.setMinimumWidth(_PREVIEW_MIN)
        panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pl = self._panel_layout = QVBoxLayout(panel)
        pl.setContentsMargins(12, 9, 12, 4)
        pl.setSpacing(6)

        self.lbl_preview = _PreviewLabel("选择媒体后，在此查看预览")
        self.lbl_preview.setObjectName("PreviewStage")
        self.lbl_preview.setAccessibleName("媒体预览")
        self.lbl_preview.setToolTip("双击预览区可打开大图看图窗（图片项）")
        self.lbl_preview.doubleClicked.connect(self._on_preview_double_clicked)
        pl.addWidget(self.lbl_preview)
        self._preview_policy = self.lbl_preview.sizePolicy()
        # The full-width drawer has room for artwork and controls side by
        # side. The same metadata layout stays below the image when docked.
        pl = QVBoxLayout()
        pl.setSpacing(6)
        self._panel_layout.addLayout(pl, 1)

        self.lbl_meta_title = ElidedLabel()
        self.lbl_meta_title.setObjectName("MetaTitle")
        self.lbl_meta_title.setTextFormat(Qt.PlainText)
        self.lbl_meta_title.setMinimumWidth(0)
        self.lbl_meta_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_meta_title.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.lbl_meta_title.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lbl_meta_title.customContextMenuRequested.connect(
            lambda pt: self._show_context_menu(self.lbl_meta_title.mapToGlobal(pt))
        )
        pl.addWidget(self.lbl_meta_title, 0)

        # Quick identity and status above the supporting archive fields.
        identity = QHBoxLayout()
        identity.setSpacing(8)
        self.lbl_meta_badge = QLabel()
        self.lbl_meta_badge.setObjectName("MetaBadge")
        self.lbl_meta_badge.setTextFormat(Qt.PlainText)
        self.lbl_meta_badge.hide()
        identity.addWidget(self.lbl_meta_badge)
        self._meta_fields: dict[str, QLabel] = {}
        for key, role in (("size", "MetaValMono"), ("status", "MetaValStatus")):
            val = ElidedLabel("—")
            val.setObjectName(role)
            if key == "status":
                val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self._meta_fields[key] = val
            identity.addWidget(val, 3 if key == "size" else 4)
        pl.addLayout(identity)

        act_grid = QGridLayout()
        act_grid.setSpacing(6)
        self.btn_open_file = QPushButton("打开文件")
        self.btn_open_file.setObjectName("PrimaryBtn")
        self.btn_open_file.setToolTip("用系统默认程序打开本地文件")
        self.btn_open_file.setMinimumWidth(0)
        self.btn_open_file.setEnabled(False)
        self.btn_open_file.clicked.connect(self._on_open_selected)

        self.btn_lightbox = QPushButton("灯箱看图")
        self.btn_lightbox.setToolTip("在应用内浏览筛选后的本地图片")
        self.btn_lightbox.setObjectName("GhostBtn")
        self.btn_lightbox.setMinimumWidth(0)
        self.btn_lightbox.setEnabled(False)
        self.btn_lightbox.clicked.connect(self._on_open_lightbox)

        self.btn_reveal_dir = QPushButton("定位目录")
        self.btn_reveal_dir.setObjectName("GhostBtn")
        self.btn_reveal_dir.setMinimumWidth(0)
        self.btn_reveal_dir.setEnabled(False)
        self.btn_reveal_dir.clicked.connect(self._on_reveal_selected)

        self.btn_copy_url = QPushButton("复制链接")
        self.btn_copy_url.setToolTip("复制原始媒体链接；本地路径可在右键菜单中复制")
        self.btn_copy_url.setObjectName("GhostBtn")
        self.btn_copy_url.setMinimumWidth(0)
        self.btn_copy_url.setEnabled(False)
        self.btn_copy_url.clicked.connect(self._on_copy_url)

        act_grid.addWidget(self.btn_open_file, 0, 0)
        act_grid.addWidget(self.btn_lightbox, 0, 1)
        act_grid.addWidget(self.btn_reveal_dir, 1, 0)
        act_grid.addWidget(self.btn_copy_url, 1, 1)
        # Keep file actions directly under the identity, even when a long
        # diagnostic scrolls. The path and provenance form a separate group.
        act_grid.setContentsMargins(0, 4, 0, 4)
        pl.addLayout(act_grid)

        inspector = QFrame()
        inspector.setObjectName("InspectorBody")
        inspector.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        facts = QVBoxLayout(inspector)
        facts.setContentsMargins(0, 0, 4, 0)
        facts.setSpacing(6)
        # The artist community and provenance matter before the technical path.
        heading = QLabel("收藏信息")
        heading.setObjectName("MetaTitle")
        facts.addWidget(heading)
        # Structured key-value metadata, kept on the same background.
        self._meta_card = QFrame()
        self._meta_card.setObjectName("MetaCard")
        mg = QGridLayout(self._meta_card)
        mg.setContentsMargins(0, 5, 0, 4)
        mg.setHorizontalSpacing(10)
        mg.setVerticalSpacing(5)
        for row_i, (fkey, label_zh, val_obj) in enumerate(
            (
                ("fanclub", "社区", "MetaVal"),
                ("source", "来源", "MetaVal"),
                ("time", "更新时间", "MetaValMono"),
            )
        ):
            k_lbl = QLabel(label_zh)
            k_lbl.setObjectName("MetaKey")
            v_lbl = ElidedLabel("—")
            v_lbl.setObjectName(val_obj)
            v_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v_lbl.setMinimumWidth(0)
            mg.addWidget(k_lbl, row_i, 0, Qt.AlignLeft | Qt.AlignVCenter)
            mg.addWidget(v_lbl, row_i, 1)
            self._meta_fields[fkey] = v_lbl
        mg.setColumnStretch(1, 1)
        facts.addWidget(self._meta_card)
        self._notes_heading = QLabel("本地路径")
        self._notes_heading.setObjectName("MetaKey")
        facts.addWidget(self._notes_heading)
        self.lbl_meta_detail = _ArchiveNotes()
        facts.addWidget(self.lbl_meta_detail)
        facts.addStretch(1)
        preview_scroll = self._preview_scroll = QScrollArea()
        preview_scroll.setObjectName("InspectorScroll")
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setFrameShape(QFrame.NoFrame)
        preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        preview_scroll.setMinimumHeight(72)
        preview_scroll.setWidget(inspector)
        pl.addWidget(preview_scroll, 1)
        self._inspector = panel
        self._detail_items = (
            self.lbl_meta_title, self._meta_fields["size"], self._meta_fields["status"],
            self.btn_open_file, self.btn_lightbox, self.btn_reveal_dir, self.btn_copy_url, preview_scroll,
        )
        self._has_details = True
        # One inspector and one set of actions. Keep the dock itself in the
        # splitter; moving its content must not destroy/recreate the handle.
        self._dock = QWidget()
        self._dock.setMinimumWidth(_PREVIEW_MIN)
        self._dock.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        dock = QVBoxLayout(self._dock)
        dock.setContentsMargins(0, 0, 0, 0)
        dock.addWidget(panel)
        self.splitter.addWidget(self._dock)
        # Size the inspector for reading; an expanding window should generally
        # buy more cards, not a stretching strip of empty metadata.
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([740, _PREVIEW_DEFAULT])
        self.splitter.splitterMoved.connect(self._remember_inspector_width)
        lay.addWidget(self.splitter, 1)

        drawer = self._drawer = QFrame(self)
        drawer.setObjectName("InspectorDrawer")
        drawer.hide()
        dl = QVBoxLayout(drawer)
        dl.setContentsMargins(1, 4, 1, 0)
        dl.setSpacing(2)
        self.btn_drawer_close = QPushButton("关闭详情  Esc")
        self.btn_drawer_close.setObjectName("GhostBtn")
        self.btn_drawer_close.clicked.connect(self.btn_details.click)
        dl.addWidget(self.btn_drawer_close, 0, Qt.AlignLeft)
        self._drawer_scroll = QScrollArea()
        self._drawer_scroll.setWidgetResizable(True)
        self._drawer_scroll.setFrameShape(QFrame.NoFrame)
        self._drawer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        dl.addWidget(self._drawer_scroll)
        self._escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._escape.setContext(Qt.WindowShortcut)
        self._escape.setEnabled(False)
        self._escape.activated.connect(self.btn_details.click)
        self._drawer_motion = Motion(drawer, "panel", self._slide_drawer)
        self.splitter.installEventFilter(self)

    def restore_layout(self, data: dict) -> None:
        """Use the owner's preferences; never persist geometry from an inactive tab."""
        if not isinstance(data, dict):
            return
        width = data.get("preview_width")
        if type(width) is int:
            self._preview_width = min(_PREVIEW_MAX, max(_PREVIEW_MIN, width))
        self._wide_details = data.get("preview_hidden") is not True
        self.set_density(data.get("density", "standard"))
        self._fit_inspector()

    def layout_state(self) -> dict:
        # Automatic narrow mode must not overwrite the user's wide preference.
        return {"preview_hidden": not self._wide_details, "preview_width": self._preview_width,
                "density": self.cmb_density.currentData()}

    def set_density(self, density: str) -> None:
        if not isinstance(density, str) or density not in DENSITIES:
            density = "standard"
        self.cmb_density.setCurrentIndex(self.cmb_density.findData(density))

    @Slot(int)
    def _density_changed(self, _index: int) -> None:
        self.grid.set_density(self.cmb_density.currentData())

    def _remember_inspector_width(self, _position: int, _index: int) -> None:
        if self.btn_details.isChecked() and not self._narrow:
            self._preview_width = max(_PREVIEW_MIN, self.splitter.sizes()[1])

    def _reset_inspector(self) -> None:
        self._preview_width = _PREVIEW_DEFAULT
        self._fit_inspector()

    def navigation_budget(self) -> int:
        reserve = self._preview_width + self.splitter.handleWidth() if self._wide_details else 0
        return max(_DOCK_MIN + 4, reserve + DENSITIES[self.grid._density] * 5 // 2 + 20)

    def columns_for_page(self, width: int) -> int:
        # Only the rail changes in this comparison. Use the real gutter and
        # scrollbar allowance when visible, not the size of the selected item.
        gutter = self.splitter.widget(0).width() - self.grid.viewport().width()
        available = width - (gutter if self.grid.isVisible() else 20)
        if self._wide_details:
            room = width - self.splitter.handleWidth()
            available -= self.splitter.handleWidth() + min(self._preview_width, int(room * 0.44))
        return column_count(available, DENSITIES[self.grid._density])

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.splitter and event.type() in (QEvent.Resize, QEvent.Move) and self._slide:
            self._place_drawer()
        return super().eventFilter(obj, event)

    def _place_drawer(self) -> None:
        rect = self.splitter.geometry()
        width = rect.width() if self._full else min(372, rect.width())
        self._drawer.setGeometry(rect.right() + 1 - round(width * self._slide), rect.top(), width, rect.height())

    def _slide_drawer(self, progress: float) -> None:
        self._slide = self._slide_from * (1 - progress) + float(self._drawer_open) * progress
        self._place_drawer()
        if not self._drawer_open and progress == 1.0:
            self._drawer.hide()

    def _show_drawer(self, opened: bool, animate: bool) -> None:
        full = self._narrow and self.width() <= _DRAWER_FULL + (16 if self._full else 0)
        if full != self._full or opened != self._drawer_open:
            # A tall portrait's heightForWidth must not push all actions
            # below the fold. Give it a share of the actual drawer instead.
            self._panel_layout.setDirection(QVBoxLayout.LeftToRight if full else QVBoxLayout.TopToBottom)
            self._panel_layout.setStretch(0, 1 if opened else 0)
            if opened:
                self.lbl_preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            else:
                self.lbl_preview.setSizePolicy(self._preview_policy)
            self._full = full
            self.btn_drawer_close.setText("‹  返回媒体列表  Esc" if full else "关闭详情  Esc")
            # Covered controls must not receive keyboard navigation.
            self.stack.setDisabled(full and opened)
        if opened == self._drawer_open:
            if opened:
                self._place_drawer()
            return
        self._drawer_open = opened
        self._escape.setEnabled(opened)
        if opened:
            self._drawer.show()
            self._drawer.raise_()
            self.btn_drawer_close.setFocus(Qt.OtherFocusReason)
        else:
            origin = self._return_focus
            if not origin or not origin.isVisible() or not origin.isEnabled():
                origin = self.btn_details
            origin.setFocus(Qt.OtherFocusReason)
        self._drawer_motion.stop()
        self._slide_from = self._slide
        if animate:
            self._drawer_motion.play()
        else:
            self._slide_drawer(1.0)

    def _fit_inspector(self, *, animate: bool = False) -> None:
        if not self.isVisible():
            return
        # A selected thumbnail alone isn't an instruction to cover the grid.
        # Carry explicit reading (opened, focused or scrolled) into the drawer.
        narrow = self.width() < _DOCK_MIN + (40 if self._narrow else 0)
        if narrow != self._narrow:
            if narrow:
                reading = (self._explicit_details or self._inspector.isAncestorOf(self.focusWidget())
                           or self._preview_scroll.verticalScrollBar().value() > 0)
                self._narrow_details = self._temporary or (self._wide_details and reading)
                self._temporary = False
                self._return_focus = self.btn_details
            else:
                # A temporary viewing session can outlive the narrow window.
                # Closing it still leaves a hidden wide dock hidden.
                self._temporary = self._narrow_details and not self._wide_details
            self._narrow = narrow
        overlay = self._narrow or self._temporary
        if overlay != (self._drawer_scroll.widget() is not None):
            self._drawer_motion.finish()
            if overlay:
                self._dock.hide()
                self._drawer_scroll.setWidget(self._inspector)
            else:
                self._dock.layout().addWidget(self._drawer_scroll.takeWidget())
                self._inspector.show()

        visible = self._narrow_details if self._narrow else self._wide_details or self._temporary
        if visible != self.btn_details.isChecked():
            self.btn_details.blockSignals(True)
            self.btn_details.setChecked(visible)
            self.btn_details.blockSignals(False)
            self.refresh_theme_icons()
        self.btn_details.setToolTip("隐藏媒体详情" if visible else "临时展开媒体详情" if overlay else "显示媒体详情")
        hint = "搜索…" if self.width() < 900 else "搜索文件、社区或错误…"
        if hint != self.ed_keyword.placeholderText():
            self.ed_keyword.setPlaceholderText(hint)
        self._dock.setVisible(visible and not overlay)
        self._show_drawer(visible and overlay, animate and overlay)
        if overlay or not visible:
            return
        room = self.width() - self.splitter.handleWidth()
        cap = max(_PREVIEW_MIN, min(_PREVIEW_MAX, int(room * 0.44)))
        self._dock.setMaximumWidth(cap)
        target = min(cap, self._preview_width)
        if self.splitter.sizes()[1] != target:
            self.splitter.setSizes([max(1, room - target), target])

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_inspector()

    def _toggle_details(self, visible: bool) -> None:
        if self._narrow:
            self._narrow_details = visible
            if visible:
                self._return_focus = self.focusWidget()
        elif self._temporary:
            self._temporary = False
        else:
            self._wide_details = self._explicit_details = visible
        self._fit_inspector(animate=True)
        self.refresh_theme_icons()

    # ------------------------------------------------------------------ DB
    def _ensure_db(self) -> Database | None:
        root = Path(getattr(self.owner, "root", "."))
        cfg = getattr(self.owner, "cfg", None) or {}
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        if self._db is not None and self._db_path == db_path:
            return self._db
        if self._db is not None:
            try:
                self._db.close()
            except Exception:  # noqa: BLE001
                pass
            self._db = None
        if not db_path.exists():
            return None
        try:
            self._db = Database(db_path, tool_root=root)
            self._db_path = db_path
            return self._db
        except Exception as e:  # noqa: BLE001
            log.debug("recent tab db open failed: %s", e)
            return None

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._fit_inspector()
        if not self._rows:
            self.refresh()
        elif self._preview_raw is not None:
            self._apply_preview_scale()

    # ------------------------------------------------------------------ state switches
    def _set_scope(self, scope: str) -> None:
        self._scope = "all" if scope == "all" else "last"
        self.btn_scope_last.setChecked(self._scope == "last")
        self.btn_scope_all.setChecked(self._scope == "all")
        self.refresh(force=True)

    def _set_view_mode(self, mode: str) -> None:
        had_focus = self.stack.currentWidget().hasFocus()
        anchor = self._visible_anchor()
        self._view_mode = "list" if mode == "list" else "grid"
        self.btn_view_grid.setChecked(self._view_mode == "grid")
        self.btn_view_list.setChecked(self._view_mode == "list")
        self.refresh_theme_icons()
        if self._filtered:
            self.stack.setCurrentIndex(0 if self._view_mode == "grid" else 1)
            self._sync_selection_highlight(self._selected_idx)
            view = self.stack.currentWidget()
            if had_focus:
                view.setFocus()
            # Current row and reading position can belong to different files.
            # Setting the selection and focus first avoids Qt auto-scrolling
            # the hidden row into view *after* we restore the reading position.
            self._restore_position(anchor)

    def _clear_filters(self) -> None:
        self._keyword_timer.stop()
        for control in (self.ed_keyword, self.cmb_fanclub):
            control.blockSignals(True)
        try:
            self.ed_keyword.clear()
            self.cmb_fanclub.setCurrentIndex(0)
        finally:
            for control in (self.ed_keyword, self.cmb_fanclub):
                control.blockSignals(False)
        self._fanclub_filter = None
        self._keyword_filter = ""
        self._set_filter("all")
        self.ed_keyword.setFocus()

    def _set_filter(self, key: str) -> None:
        self._filter = key
        for k, b in self._filter_btns.items():
            b.setChecked(k == key)
        self._apply_filter_and_render()

    # ------------------------------------------------------------------ data loading
    @Slot()
    def refresh(self, *, force: bool = False) -> None:  # noqa: ARG002
        db = self._ensure_db()
        if db is None:
            self._rows = []
            self._last_summary = {}
            self._last_selected_id = None
            self.btn_retry_failed.hide()
            self._sync_fanclub_combo([])
            self.lbl_summary.setText("尚无本地数据库，请先执行一次同步")
            self._apply_filter_and_render()
            return

        root = Path(getattr(self.owner, "root", "."))
        try:
            started_at = db.get_meta("last_sync_started_at")
            last_at = db.get_meta("last_sync_at")
            last_mode = db.get_meta("last_sync_mode")
            summary = db.get_meta("last_sync_summary")
            if not isinstance(summary, dict):
                summary = {}
            since_ts = None
            if self._scope == "last":
                raw_since = summary.get("started_at") or started_at
                if raw_since:
                    try:
                        since_ts = int(raw_since)
                    except (TypeError, ValueError):
                        since_ts = None
            raw_rows = db.list_recent_media(since_ts=since_ts, limit=200)
            total_fail_row = db.fetchone("SELECT COUNT(*) FROM media_files WHERE status='fail'")
            total_failed = int(total_fail_row[0]) if total_fail_row else 0
        except Exception as e:  # noqa: BLE001
            log.debug("recent media refresh failed: %s", e)
            return

        self._total_failed = total_failed
        busy = self._retry_busy()
        if total_failed > 0:
            self.btn_retry_failed.setText(f"重试全库失败 ({total_failed})")
            self.btn_retry_failed.setVisible(True)
            self.btn_retry_failed.setEnabled(not busy)
        else:
            self.btn_retry_failed.setVisible(False)

        enriched: list[dict[str, Any]] = []
        for r in raw_rows:
            item = dict(r)
            lp = str(item.get("local_path") or "")
            abs_p = resolve_under_root(lp, root) if lp else None
            exists = bool(abs_p and abs_p.exists() and abs_p.is_file())
            size = 0
            if exists and abs_p is not None:
                try:
                    size = int(abs_p.stat().st_size)
                except OSError:
                    size = 0
            item["_abs_path"] = abs_p
            item["_exists"] = exists
            item["_size"] = size
            item["_filename"] = abs_p.name if abs_p is not None else (Path(lp).name if lp else f"#{item.get('ref_id')}")
            item["_cat"] = _category_of(item)
            enriched.append(item)

        self._rows = enriched
        self._last_summary = dict(summary)
        self._sync_fanclub_combo(enriched)
        self._update_summary_label(last_at, last_mode, summary, enriched)
        self._apply_filter_and_render()

    def _sync_fanclub_combo(self, rows: list[dict[str, Any]]) -> None:
        if not hasattr(self, "cmb_fanclub"):
            return
        seen: dict[int, str] = {}
        for r in rows:
            fid_raw = r.get("fanclub_id")
            if fid_raw is None:
                continue
            try:
                fid = int(fid_raw)
            except (TypeError, ValueError):
                continue
            if fid not in seen:
                seen[fid] = str(r.get("fanclub_name") or fid)
        cur = self.cmb_fanclub.currentData()
        self.cmb_fanclub.blockSignals(True)
        self.cmb_fanclub.clear()
        self.cmb_fanclub.addItem("全部社区", None)
        for fid, name in sorted(seen.items(), key=lambda kv: kv[1].lower()):
            self.cmb_fanclub.addItem(name, fid)
            self.cmb_fanclub.setItemData(self.cmb_fanclub.count() - 1, name, Qt.ToolTipRole)
        idx = self.cmb_fanclub.findData(cur) if cur is not None else 0
        self.cmb_fanclub.setCurrentIndex(idx if idx >= 0 else 0)
        self._fanclub_filter = self.cmb_fanclub.currentData()
        self.cmb_fanclub.setToolTip(self.cmb_fanclub.currentText())
        self.cmb_fanclub.blockSignals(False)

    @Slot(int)
    def _on_fanclub_changed(self, _idx: int) -> None:
        self._fanclub_filter = self.cmb_fanclub.currentData()
        self._apply_filter_and_render()

    @Slot(str)
    def _on_keyword_edited(self, text: str) -> None:
        """Debounce interactive typing so rapid keystrokes don't rebuild the grid per char."""
        self._keyword_filter = (text or "").strip().lower()
        self._keyword_timer.start()

    @Slot(str)
    def _on_keyword_changed(self, text: str) -> None:
        self._keyword_filter = (text or "").strip().lower()
        if self.ed_keyword.hasFocus() and self._keyword_filter:
            self._keyword_timer.start()
            return
        self._keyword_timer.stop()
        self._apply_filter_and_render()

    @Slot()
    def _apply_keyword_now(self) -> None:
        self._keyword_timer.stop()
        self._keyword_filter = (self.ed_keyword.text() or "").strip().lower()
        self._apply_filter_and_render()

    def _retry_busy(self) -> bool:
        return self._busy or bool(getattr(self.owner, "_busy", False))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_retry_failed.setEnabled(not busy)
        if self._selected and self._selected.get("status") == "fail":
            self.btn_open_file.setEnabled(not busy and self._selected.get("id") is not None)

    def _update_summary_label(
        self,
        last_at: Any,
        last_mode: Any,
        summary: dict[str, Any],
        rows: list[dict[str, Any]],
    ) -> None:
        if not last_at and not rows:
            self.lbl_summary.setText("尚无同步记录")
            return
        mode_zh = {"full": "全量", "incremental": "增量"}.get(
            str(summary.get("mode") or last_mode or "").lower(), ""
        )
        t_str = _fmt_time(summary.get("finished_at") or last_at)
        ok_n = sum(1 for r in rows if r.get("status") == "ok")
        fail_n = sum(1 for r in rows if r.get("status") == "fail")
        parts = [f"上次同步：{t_str}"]
        if mode_zh:
            parts.append(mode_zh)
        if summary.get("cancelled"):
            parts.append("已取消")
        elif summary.get("outcome") == "partial":
            sec_fails = len(summary.get("failures") or [])
            parts.append("部分完成" if sec_fails == 0 else f"部分完成 · 区段失败 {sec_fails}")
        if self._scope == "last":
            parts.append(f"媒体 +{ok_n}")
            new_cards = int(summary.get("new_cards") or 0)
            new_msgs = int(summary.get("new_messages") or 0)
            if new_cards > 0:
                parts.append(f"帖子 +{new_cards}")
            if new_msgs > 0:
                parts.append(f"消息 +{new_msgs}")
            if fail_n:
                parts.append(f"失败 {fail_n}")
            # download_many() counts download()->None (both skipped & failed) as "skip";
            # subtract fail_n so failed rows are not double-counted as skipped.
            skip_n = max(0, int(summary.get("skip") or 0) - fail_n)
            if skip_n:
                parts.append(f"跳过 {skip_n}")
        else:
            parts.append(f"展示最近 {len(rows)} 项")
        self.lbl_summary.setText(" · ".join(parts))

    def _apply_filter_and_render(self) -> None:
        base_rows: list[dict[str, Any]] = []
        kw = self._keyword_filter
        fc_f = self._fanclub_filter
        for r in self._rows:
            if fc_f is not None:
                try:
                    if int(r.get("fanclub_id")) != int(fc_f):
                        continue
                except (TypeError, ValueError):
                    continue
            if kw:
                src_raw = str(r.get("source") or "")
                hay = " ".join(
                    [
                        str(r.get("_filename") or ""),
                        str(r.get("fanclub_name") or ""),
                        src_raw,
                        _SOURCE_LABEL.get(src_raw, ""),
                        str(r.get("error") or ""),
                    ]
                ).lower()
                if kw not in hay:
                    continue
            base_rows.append(r)

        counts = {"all": len(base_rows), "image": 0, "video": 0, "voice": 0, "fail": 0}
        for r in base_rows:
            cat = r.get("_cat", "other")
            if cat in counts:
                counts[cat] += 1
        titles = {"all": "全部", "image": "图片", "video": "视频", "voice": "语音", "fail": "失败"}
        for k, b in self._filter_btns.items():
            b.setText(f"{titles[k]} ({counts[k]})")

        # A row number ceases to identify the same file after filtering,
        # sorting or refreshing. Keep the stable DB id and viewport offset.
        anchor = self._visible_anchor()
        if self._filter == "all":
            self._filtered = list(base_rows)
        else:
            self._filtered = [r for r in base_rows if r.get("_cat") == self._filter]

        self.lbl_count_hint.setText(f"当前显示 {len(self._filtered)} 项")
        self._render_items(anchor)

    def _visible_anchor(self) -> tuple[int, int] | None:
        view = self.stack.currentWidget()
        if view not in (self.grid, self.tbl):
            return None
        index = view.currentIndex()
        if not view.visualRect(index).intersects(view.viewport().rect()):
            index = view.indexAt(QPoint(0, 0))
        if not index.isValid() or index.row() >= len(self._filtered):
            return None
        media_id = self._filtered[index.row()].get("id")
        return (media_id, view.visualRect(index).top()) if media_id is not None else None

    def _is_dark(self) -> bool:
        return str(getattr(self.owner, "theme", "dark")).lower() != "light"

    def _placeholder_pixmap(self, kind: str, size: QSize) -> QPixmap:
        # The gallery already carries an opaque type/status chip. Only
        # transient loading and thumbnail failure need a second label.
        label = size != _THUMB_SIZE or kind in {"loading", "unavailable"}
        return QPixmap.fromImage(make_placeholder_image(kind, size, dark=self._is_dark(), label=label))

    def _render_items(self, anchor: tuple[int, int] | None = None) -> None:
        self._thumb_loader.bump_generation()
        self._grid_items.clear()
        self._position_by_id.clear()
        self._clear_preview()

        self.grid.blockSignals(True)
        self.tbl.blockSignals(True)
        try:
            self.grid.clear()
            self.tbl.setRowCount(0)

            if not self._filtered:
                if (
                    self._scope == "last"
                    and self._filter == "all"
                    and self._fanclub_filter is None
                    and not self._keyword_filter
                ):
                    new_cards = int(self._last_summary.get("new_cards") or 0)
                    new_msgs = int(self._last_summary.get("new_messages") or 0)
                    text_parts = []
                    if new_cards > 0:
                        text_parts.append(f"帖子 +{new_cards}")
                    if new_msgs > 0:
                        text_parts.append(f"消息 +{new_msgs}")
                    if text_parts:
                        self.lbl_empty.setText(
                            f"最近一次同步新增了 {'、'.join(text_parts)}（本次无新增图片/视频文件）。"
                        )
                    else:
                        self.lbl_empty.setText("最近一次同步没有新增媒体（或均已跳过）。")
                    self.btn_empty_show_all.setVisible(True)
                else:
                    self.lbl_empty.setText("当前筛选条件下没有媒体项。")
                    self.btn_empty_show_all.setVisible(self._scope == "last")
                self.btn_clear_filters.setVisible(bool(
                    self._filter != "all" or self._fanclub_filter is not None or self._keyword_filter
                ))
                self.stack.setCurrentIndex(2)
                return

            cfg = getattr(self.owner, "cfg", None) or {}
            ffmpeg = find_ffmpeg(cfg)
            placeholders: dict[str, QPixmap] = {}

            def _ph_pixmap(cat: str) -> QPixmap:
                pm = placeholders.get(cat)
                if pm is None:
                    pm = self._placeholder_pixmap(cat, _THUMB_SIZE)
                    placeholders[cat] = pm
                return pm

            self.tbl.setRowCount(len(self._filtered))
            # Preallocate rows once; avoid a table relayout per insert.
            by_id = self._position_by_id
            for idx, item in enumerate(self._filtered):
                if item.get("id") is not None:
                    by_id[item["id"]] = idx
                fname = str(item.get("_filename") or "")
                short_name = fname if len(fname) <= 22 else (fname[:19] + "…")
                cat = str(item.get("_cat") or "other")
                kind_key = str(item.get("media_kind") or "")
                kind_zh = _KIND_LABEL.get(kind_key, kind_key or "—")
                src_zh = _SOURCE_LABEL.get(str(item.get("source") or ""), str(item.get("source") or ""))
                fc_name = str(item.get("fanclub_name") or item.get("fanclub_id") or "")
                st_key = str(item.get("status") or "")
                st_zh = _STATUS_LABEL.get(st_key, st_key)
                size_str = _fmt_size(int(item.get("_size") or 0))
                abs_p: Path | None = item.get("_abs_path")
                exists = bool(item.get("_exists"))
                badge_text, badge_kind = _badge_for_item(item)

                requestable = (
                    exists and abs_p is not None and st_key not in {"fail", "skip", "pending"}
                    and (is_image_path(abs_p) or is_video_path(abs_p))
                )
                if st_key == "fail":
                    ph_kind = "fail"
                elif st_key == "skip":
                    ph_kind = "skip"
                elif st_key == "pending":
                    ph_kind = "pending"
                elif st_key == "ok" and not exists:
                    ph_kind = "missing"
                    st_zh = "本地缺失"
                elif requestable:
                    ph_kind = "loading"
                else:
                    ph_kind = cat
                ph_pm = _ph_pixmap(ph_kind)
                g_item = QListWidgetItem(QIcon(ph_pm), short_name)
                g_item.setData(Qt.UserRole, idx)
                g_item.setData(Qt.AccessibleTextRole, f"{fname} · {kind_zh} · {st_zh}")
                g_item.setData(_ROLE_PIXMAP, ph_pm)
                g_item.setData(_ROLE_PLACEHOLDER, ph_kind)
                g_item.setData(_ROLE_IS_REAL_THUMB, False)
                g_item.setData(
                    _ROLE_META,
                    {
                        "filename": fname,
                        "time": _fmt_short_time(item.get("updated_at")),
                        "size": size_str,
                        "badge": badge_text,
                        "badge_kind": badge_kind,
                    },
                )
                g_item.setToolTip(
                    f"{fname}\n社区：{fc_name} · 来源：{src_zh} · 类型：{kind_zh}\n"
                    f"大小：{size_str} · 状态：{st_zh}"
                    + (f"\n路径：{abs_p}" if abs_p else "")
                    + (f"\n错误：{item.get('error')}" if item.get("error") else "")
                )
                self.grid.addItem(g_item)

                key = f"grid:{idx}"
                self._grid_items[key] = g_item
                if requestable:
                    cached = self._thumb_loader.request(key, abs_p, _THUMB_SIZE, ffmpeg=ffmpeg)
                    if cached is not None:
                        g_item.setIcon(QIcon(cached))
                        g_item.setData(_ROLE_PIXMAP, cached)
                        g_item.setData(_ROLE_IS_REAL_THUMB, True)

                # Table row
                row = idx
                self.tbl.setItem(row, 0, QTableWidgetItem(kind_zh))
                fc_item = QTableWidgetItem(fc_name)
                fc_item.setToolTip(fc_name)
                self.tbl.setItem(row, 1, fc_item)
                self.tbl.setItem(row, 2, QTableWidgetItem(src_zh))
                name_item = QTableWidgetItem(fname)
                name_item.setToolTip(g_item.toolTip())
                self.tbl.setItem(row, 3, name_item)
                self.tbl.setItem(row, 4, QTableWidgetItem(size_str))
                self.tbl.setItem(row, 5, QTableWidgetItem(st_zh))

            self.stack.setCurrentIndex(0 if self._view_mode == "grid" else 1)
        finally:
            self.grid.blockSignals(False)
            self.tbl.blockSignals(False)

        if self._filtered:
            idx = by_id.get(self._last_selected_id, 0)
            self._sync_selection_highlight(idx)
            self._select_index(idx)
            self._restore_position(anchor)

    def _restore_position(self, anchor: tuple[int, int] | None) -> None:
        by_id = self._position_by_id
        view = self.stack.currentWidget()
        if not anchor or anchor[0] not in by_id:
            # Filtered-out anchor: use the surviving selection, else first item.
            view.scrollTo(view.currentIndex())
            return
        index = view.model().index(by_id[anchor[0]], 0)
        if view is self.grid:
            self.grid.restore_anchor(index, anchor[1])
        else:
            # A partly visible grid row can have a larger negative offset than
            # an entire table row. Keep at least the row itself in view.
            rect = view.visualRect(index)
            y = min(max(0, view.viewport().height() - rect.height()), anchor[1])
            bar = view.verticalScrollBar()
            bar.setValue(bar.value() + rect.top() - (y if y > -rect.height() else 0))

    def _sync_selection_highlight(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._filtered):
            return
        self.grid.blockSignals(True)
        self.tbl.blockSignals(True)
        try:
            self.grid.setCurrentRow(idx)
            if self.tbl.currentRow() != idx:
                self.tbl.setCurrentCell(idx, 0)
            self.tbl.selectRow(idx)
        finally:
            self.grid.blockSignals(False)
            self.tbl.blockSignals(False)

    @Slot(str, QPixmap)
    def _on_thumb_ready(self, key: str, pixmap: QPixmap) -> None:
        if key.startswith("grid:"):
            g_item = self._grid_items.get(key)
            if g_item is not None:
                try:
                    g_item.setIcon(QIcon(pixmap))
                    g_item.setData(_ROLE_PIXMAP, pixmap)
                    g_item.setData(_ROLE_IS_REAL_THUMB, True)
                    if g_item.listWidget() is self.grid:
                        self.grid.viewport().update(self.grid.visualItemRect(g_item))
                except RuntimeError:
                    pass
        elif key == self._preview_key:
            self._set_preview_pixmap(pixmap)

    @Slot(str)
    def _on_thumb_unavailable(self, key: str) -> None:
        if key == self._preview_key:
            self._show_placeholder("unavailable")
            return
        item = self._grid_items.get(key)
        if item is not None and not item.data(_ROLE_IS_REAL_THUMB):
            item.setData(_ROLE_PLACEHOLDER, "unavailable")
            pm = self._placeholder_pixmap("unavailable", _THUMB_SIZE)
            item.setData(_ROLE_PIXMAP, pm)
            item.setIcon(QIcon(pm))

    # ------------------------------------------------------------------ selection & preview
    def _stop_movie(self) -> None:
        if self._movie is not None:
            try:
                self._movie.stop()
                self.lbl_preview.setMovie(None)
                # Release Qt's file handle now, not at the next deferred event:
                # on Windows an immediate move of the previous GIF would fail.
                self._movie.setFileName("")
                self._movie.deleteLater()
            except RuntimeError:
                pass
            self._movie = None

    def _set_detail_items_visible(self, visible: bool) -> None:
        if self._has_details != visible:
            self._has_details = visible
            for widget in self._detail_items:
                widget.setVisible(visible)

    def _clear_preview(self) -> None:
        self._stop_movie()
        self._selected = None
        self._selected_idx = -1
        self._preview_key = ""
        self._preview_raw = None
        self._preview_placeholder = None
        self.lbl_preview.set_raw_pixmap(None)
        self.lbl_preview.setText("选择媒体后，在此查看预览")
        if not self._filtered:
            self._set_detail_items_visible(False)
        self.lbl_meta_title.setText("")
        self.lbl_meta_detail.setPlainText("")
        self.lbl_meta_detail.setToolTip("")
        if hasattr(self, "lbl_meta_badge"):
            self.lbl_meta_badge.setText("")
            self.lbl_meta_badge.setVisible(False)
        if hasattr(self, "_meta_fields"):
            for k, lbl in self._meta_fields.items():
                lbl.setText("—")
                if k == "status":
                    lbl.setProperty("tone", "")
                    lbl.style().unpolish(lbl)
                    lbl.style().polish(lbl)
        self.btn_open_file.setText("打开文件")
        self.btn_open_file.setToolTip("用系统默认程序打开本地文件")
        self._update_open_icon()
        self.btn_open_file.setEnabled(False)
        if hasattr(self, "btn_lightbox"):
            self.btn_lightbox.setEnabled(False)
        self.btn_reveal_dir.setEnabled(False)
        self.btn_copy_url.setEnabled(False)

    def _apply_preview_scale(self) -> None:
        self.lbl_preview.set_raw_pixmap(self._preview_raw)

    def _show_placeholder(self, kind: str) -> None:
        self._set_preview_pixmap(self._placeholder_pixmap(kind, QSize(220, 150)))
        self._preview_placeholder = kind

    def _set_preview_pixmap(self, pm: QPixmap) -> None:
        self._stop_movie()
        self._preview_placeholder = None
        self._preview_raw = pm
        self.lbl_preview.set_raw_pixmap(pm)

    def _select_index(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._filtered):
            self._clear_preview()
            return
        item = self._filtered[idx]
        self._set_detail_items_visible(True)
        if item is not self._selected:
            self._preview_scroll.verticalScrollBar().setValue(0)
            self._drawer_scroll.verticalScrollBar().setValue(0)
        self._selected = item
        self._last_selected_id = item.get("id")
        self._selected_idx = idx
        self._stop_movie()
        self._preview_key = ""
        self._preview_raw = None
        self._preview_placeholder = None

        fname = str(item.get("_filename") or "")
        fc_name = str(item.get("fanclub_name") or item.get("fanclub_id") or "")
        src_zh = _SOURCE_LABEL.get(str(item.get("source") or ""), str(item.get("source") or ""))
        kind_key = str(item.get("media_kind") or "")
        st_key = str(item.get("status") or "")
        st_zh = _STATUS_LABEL.get(st_key, st_key)
        size_str = _fmt_size(int(item.get("_size") or 0))
        abs_p: Path | None = item.get("_abs_path")
        exists = bool(item.get("_exists"))
        url = str(item.get("url") or "")

        self.lbl_meta_title.setText(fname)
        if hasattr(self, "lbl_meta_badge"):
            self.lbl_meta_badge.setText(_KIND_LABEL.get(kind_key, "文件"))
            self.lbl_meta_badge.setVisible(True)
        if hasattr(self, "_meta_fields"):
            self._meta_fields["source"].setText(src_zh or "—")
            self._meta_fields["fanclub"].setText(fc_name or "—")
            self._meta_fields["time"].setText(_fmt_time(item.get("updated_at")))
            self._meta_fields["size"].setText(size_str)
            st_lbl = self._meta_fields["status"]
            if st_key == "ok" and exists:
                st_lbl.setText("● 已归档")
                st_tone = "ok"
            elif st_key == "ok" and not exists:
                st_lbl.setText("● 本地缺失")
                st_tone = "warn"
            elif st_key == "fail":
                st_lbl.setText("● 下载失败")
                st_tone = "err"
            elif st_key == "skip":
                st_lbl.setText("● 已跳过")
                st_tone = "warn"
            else:
                st_lbl.setText(f"● {st_zh}")
                st_tone = "warn"
            st_lbl.setProperty("tone", st_tone)
            st_lbl.style().unpolish(st_lbl)
            st_lbl.style().polish(st_lbl)

        detail_lines: list[str] = []
        rel_path = str(item.get("local_path") or "")
        if abs_p is not None:
            shown_path = rel_path or str(abs_p)
            detail_lines.append(shown_path + ("（本地缺失）" if st_key == "ok" and not exists else ""))
            self.lbl_meta_detail.setToolTip(str(abs_p))
        else:
            self.lbl_meta_detail.setToolTip("")
        if item.get("error"):
            detail_lines.append(f"详情：{item.get('error')}")
        self._notes_heading.setText("路径与错误" if abs_p and item.get("error") else
                                    "错误详情" if item.get("error") else "本地路径")
        self._notes_heading.setVisible(bool(detail_lines))
        self.lbl_meta_detail.setPlainText("\n".join(detail_lines))

        busy = self._retry_busy()
        self._update_open_icon()
        if st_key == "fail":
            self.btn_open_file.setText("重试下载")
            self.btn_open_file.setToolTip("仅重试当前选中的失败项")
            self.btn_open_file.setEnabled(not busy and item.get("id") is not None)
        else:
            self.btn_open_file.setText("打开文件")
            self.btn_open_file.setToolTip("用系统默认程序打开本地文件")
            self.btn_open_file.setEnabled(exists)
        if hasattr(self, "btn_lightbox"):
            self.btn_lightbox.setEnabled(bool(exists and abs_p is not None and is_image_path(abs_p)))
        self.btn_reveal_dir.setEnabled(abs_p is not None)
        self.btn_copy_url.setEnabled(bool(url))

        if st_key == "fail":
            self._show_placeholder("fail")
            return
        if st_key == "skip":
            self._show_placeholder("skip")
            return
        if st_key == "pending" and not exists:
            self._show_placeholder("pending")
            return
        if not exists or abs_p is None:
            self._show_placeholder("missing")
            return

        if abs_p.suffix.lower() == ".gif":
            movie = QMovie(str(abs_p), parent=self)
            if movie.isValid():
                movie.jumpToFrame(0)
                self._movie = movie
                self.lbl_preview.set_animation(movie, movie.currentPixmap().size())
                return
            movie.deleteLater()

        if is_image_path(abs_p) or is_video_path(abs_p):
            cfg = getattr(self.owner, "cfg", None) or {}
            ffmpeg = find_ffmpeg(cfg)
            pkey = f"preview:{idx}"
            self._preview_key = pkey
            cached = self._thumb_loader.request(pkey, abs_p, _PREVIEW_SIZE, ffmpeg=ffmpeg)
            if cached is not None:
                self._set_preview_pixmap(cached)
            else:
                self._show_placeholder("loading")
        else:
            ph_kind = "voice" if is_audio_path(abs_p) or kind_key == "voice" else "other"
            self._show_placeholder(ph_kind)

    @Slot(int)
    def _on_grid_row_changed(self, row: int) -> None:
        if row >= 0:
            self._select_index(row)

    @Slot(int, int, int, int)
    def _on_table_row_changed(self, row: int, _col: int, _prev_r: int, _prev_c: int) -> None:
        if row >= 0:
            self._select_index(row)

    # ------------------------------------------------------------------ actions
    @Slot()
    def _on_retry_all_failed(self) -> None:
        if not self._retry_busy() and hasattr(self.owner, "on_retry_failed"):
            self.owner.on_retry_failed(None)

    @Slot()
    def _on_retry_selected(self) -> None:
        if self._retry_busy() or not self._selected or self._selected.get("status") != "fail":
            return
        mid = self._selected.get("id")
        if mid is not None and hasattr(self.owner, "on_retry_failed"):
            self.owner.on_retry_failed([int(mid)])

    @Slot()
    def _on_preview_double_clicked(self) -> None:
        if not self._selected:
            return
        abs_p: Path | None = self._selected.get("_abs_path")
        if self._selected.get("_exists") and abs_p is not None and is_image_path(abs_p):
            self._on_open_lightbox()
        else:
            self._on_open_selected()

    @Slot()
    def _on_open_lightbox(self) -> None:
        if not self._selected:
            return
        lb_items: list[dict[str, Any]] = []
        start_idx = 0
        sel_id = self._selected.get("id")
        for r in self._filtered:
            p: Path | None = r.get("_abs_path")
            if r.get("_exists") and p is not None and is_image_path(p):
                if r.get("id") == sel_id and sel_id is not None:
                    start_idx = len(lb_items)
                lb_items.append(
                    {
                        "path": p,
                        "filename": str(r.get("_filename") or p.name),
                        "size": int(r.get("_size") or 0),
                    }
                )
        if not lb_items:
            return
        dlg = ImageLightboxDialog(lb_items, start_index=start_idx, parent=self)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    @Slot()
    def _on_open_selected(self, *_args) -> None:
        if not self._selected:
            return
        if self._selected.get("status") == "fail":
            self._on_retry_selected()
            return
        self._open_local_file()

    def _open_local_file(self) -> None:
        if not self._selected:
            return
        abs_p: Path | None = self._selected.get("_abs_path")
        if abs_p is None or not open_file(abs_p):
            QMessageBox.information(self, "无法打开", "本地文件不存在或已被移动。")

    @Slot()
    def _on_reveal_selected(self) -> None:
        if not self._selected:
            return
        abs_p: Path | None = self._selected.get("_abs_path")
        if abs_p is None or not reveal_in_explorer(abs_p):
            QMessageBox.information(self, "无法定位", "找不到该文件的本地目录。")

    @Slot()
    def _on_copy_url(self) -> None:
        if not self._selected:
            return
        url = str(self._selected.get("url") or "")
        if url:
            QGuiApplication.clipboard().setText(url)
            self.owner._set_status("已复制媒体链接")

    def _keyboard_context(self) -> None:
        view = self.stack.currentWidget()
        if view in (self.grid, self.tbl) and view.currentIndex().isValid():
            view.scrollTo(view.currentIndex())
            self._show_context_menu(view.viewport().mapToGlobal(view.visualRect(view.currentIndex()).center()))

    def _show_context_menu(self, global_pos) -> None:
        if not self._selected:
            return
        menu = QMenu(self)
        if self._selected.get("status") == "fail":
            act_retry = QAction("重试下载", menu)
            act_retry.setEnabled(not self._retry_busy() and self._selected.get("id") is not None)
            act_retry.triggered.connect(self._on_retry_selected)
            menu.addAction(act_retry)
        abs_sel: Path | None = self._selected.get("_abs_path")
        if self._selected.get("_exists") and abs_sel is not None and is_image_path(abs_sel):
            act_lb = QAction("大图预览", menu)
            act_lb.triggered.connect(self._on_open_lightbox)
            menu.addAction(act_lb)
        act_open = QAction("默认程序打开", menu)
        act_open.setEnabled(bool(self._selected.get("_exists")))
        act_open.triggered.connect(self._open_local_file)
        act_reveal = QAction("打开所在目录并选中", menu)
        act_reveal.setEnabled(self._selected.get("_abs_path") is not None)
        act_reveal.triggered.connect(self._on_reveal_selected)
        act_copy_path = QAction("复制本地路径", menu)
        abs_p: Path | None = self._selected.get("_abs_path")
        act_copy_path.setEnabled(abs_p is not None)
        act_copy_path.triggered.connect(
            lambda: (QGuiApplication.clipboard().setText(str(abs_p)), self.owner._set_status("已复制本地路径"))
        )
        act_copy_url = QAction("复制原始链接", menu)
        act_copy_url.setEnabled(bool(self._selected.get("url")))
        act_copy_url.triggered.connect(self._on_copy_url)
        act_copy_name = QAction("复制文件名", menu)
        name = str(self._selected.get("_filename") or "")
        act_copy_name.setEnabled(bool(name))
        act_copy_name.triggered.connect(lambda: QGuiApplication.clipboard().setText(name))
        for a in (act_open, act_reveal, act_copy_name, act_copy_path, act_copy_url):
            menu.addAction(a)
        try:
            menu.exec(global_pos)
        finally:
            menu.deleteLater()

    def _on_grid_context_menu(self, pos) -> None:
        it = self.grid.itemAt(pos)
        if it is not None:
            row = self.grid.row(it)
            self._sync_selection_highlight(row)
            self._select_index(row)
            self._show_context_menu(self.grid.viewport().mapToGlobal(pos))

    def _on_table_context_menu(self, pos) -> None:
        idx = self.tbl.indexAt(pos)
        if idx.isValid():
            self._sync_selection_highlight(idx.row())
            self._select_index(idx.row())
            self._show_context_menu(self.tbl.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ lifecycle
    def shutdown(self) -> None:
        try:
            self._keyword_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._stop_movie()
        try:
            self._thumb_loader.shutdown()
        except Exception:  # noqa: BLE001
            pass
        if self._db is not None:
            try:
                self._db.close()
            except Exception:  # noqa: BLE001
                pass
            self._db = None
