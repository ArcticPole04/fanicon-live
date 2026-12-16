"""Recent sync results tab with Windows-style thumbnail grid, list view, and preview."""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QMovie,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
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
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.media import find_ffmpeg
from fanicon_archive.util import resolve_under_root

from .gallery_grid import GalleryGrid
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
from .widgets import ElidedLabel, StatusDelegate, make_card, make_hint, make_section_title, open_file, reveal_in_explorer

log = logging.getLogger("fanicon.gui")

_THUMB_SIZE = QSize(240, 168)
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
    "pending": "待下",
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


def _badge_for_item(item: dict[str, Any]) -> tuple[str, str]:
    """Return (badge_text, badge_kind) for Cinema card & preview badge."""
    st_key = str(item.get("status") or "").lower()
    if st_key == "fail":
        return ("FAIL", "fail")
    if st_key == "skip":
        return ("SKIP", "skip")
    kind_key = str(item.get("media_kind") or "").lower()
    if kind_key == "live":
        return ("LIVE", "live")
    cat = str(item.get("_cat") or "other")
    if cat == "video":
        return ("VIDEO", "video")
    if cat == "voice":
        return ("AUDIO", "voice")
    if cat == "image":
        return ("IMG", "image")
    return ("FILE", "other")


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
    """Cinema Darkroom media card delegate: rounded cover-crop thumbnail,
    top-right semantic format pill, and bottom gradient scrim metadata overlay.
    """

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

        card_rect = QRectF(option.rect.adjusted(4, 4, -4, -4))
        radius = 9.0
        clip = QPainterPath()
        clip.addRoundedRect(card_rect, radius, radius)

        # Base card surface
        colors = self._palette["dark" if dark else "light"]
        base_bg = QColor(colors["overlay"])
        painter.fillPath(clip, base_bg)

        # Thumbnail (cover-crop for real media, centered fit for placeholders)
        pm = index.data(_ROLE_PIXMAP)
        is_real = bool(index.data(_ROLE_IS_REAL_THUMB))
        painter.save()
        painter.setClipPath(clip)
        if isinstance(pm, QPixmap) and not pm.isNull():
            pw, ph = pm.width(), pm.height()
            cw, ch = card_rect.width(), card_rect.height()
            if pw > 0 and ph > 0 and cw > 0 and ch > 0:
                if is_real:
                    scale = max(cw / pw, ch / ph)
                    dw = pw * scale
                    dh = ph * scale
                    dx = card_rect.x() + (cw - dw) * 0.5
                    dy = card_rect.y() + (ch - dh) * 0.5
                    painter.drawPixmap(QRectF(dx, dy, dw, dh), pm, QRectF(0, 0, pw, ph))
                else:
                    scale = min(cw / pw, (ch * 0.78) / ph)
                    dw = pw * scale
                    dh = ph * scale
                    dx = card_rect.x() + (cw - dw) * 0.5
                    dy = card_rect.y() + (ch * 0.76 - dh) * 0.5
                    painter.drawPixmap(QRectF(dx, dy, dw, dh), pm, QRectF(0, 0, pw, ph))

        # Bottom cinema gradient scrim
        scrim_top = card_rect.y() + card_rect.height() * 0.44
        grad = QLinearGradient(0, scrim_top, 0, card_rect.bottom())
        grad.setColorAt(0.0, QColor(10, 12, 16, 0))
        grad.setColorAt(0.55, QColor(10, 12, 16, 175))
        grad.setColorAt(1.0, QColor(10, 12, 16, 232))
        painter.fillRect(
            QRectF(card_rect.x(), scrim_top, card_rect.width(), card_rect.bottom() - scrim_top),
            grad,
        )

        meta = index.data(_ROLE_META) or {}
        badge_text = str(meta.get("badge") or "IMG")
        badge_kind = str(meta.get("badge_kind") or "image")
        fname = str(meta.get("filename") or index.data(Qt.DisplayRole) or "")
        time_str = str(meta.get("time") or "")
        size_str = str(meta.get("size") or "")

        # Top-right semantic format pill
        badge_font = QFont("Cascadia Mono", 8, QFont.Bold)
        badge_font.setPixelSize(10)
        painter.setFont(badge_font)
        bfm = QFontMetrics(badge_font)
        bw = bfm.horizontalAdvance(badge_text) + 14
        bh = 19
        brect = QRectF(card_rect.right() - bw - 8, card_rect.top() + 8, bw, bh)

        badge_palette = {
            "live": (QColor(229, 107, 111, 235), QColor("#FFFFFF")),
            "video": (QColor(91, 141, 239, 235), QColor("#FFFFFF")),
            "voice": (QColor(73, 182, 117, 230), QColor("#FFFFFF")),
            "fail": (QColor(226, 109, 109, 235), QColor("#FFFFFF")),
            "skip": (QColor(224, 164, 75, 235), QColor("#14171D")),
        }
        bg_c, fg_c = badge_palette.get(badge_kind, (QColor(15, 17, 21, 195), QColor("#F1F3F6")))
        painter.setPen(QPen(QColor(255, 255, 255, 38), 1.0) if badge_kind not in badge_palette else Qt.NoPen)
        painter.setBrush(bg_c)
        painter.drawRoundedRect(brect, 5.0, 5.0)
        painter.setPen(fg_c)
        painter.drawText(brect, Qt.AlignCenter, badge_text)

        # Bottom overlay text: line 1 filename, line 2 time + size
        pad_x = 10.0
        text_w = max(20.0, card_rect.width() - pad_x * 2)
        title_font = QFont(option.font)
        title_font.setPixelSize(12)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        tfm = QFontMetrics(title_font)
        elided_name = tfm.elidedText(fname, Qt.ElideMiddle, int(text_w))
        title_rect = QRectF(card_rect.x() + pad_x, card_rect.bottom() - 36, text_w, 17)
        painter.setPen(QColor("#F1F3F6"))
        painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, elided_name)

        sub_font = QFont("Cascadia Mono", 8)
        sub_font.setPixelSize(10)
        painter.setFont(sub_font)
        sub_rect = QRectF(card_rect.x() + pad_x, card_rect.bottom() - 19, text_w, 14)
        painter.setPen(QColor("#D5D7E6"))
        sfm = QFontMetrics(sub_font)
        has_size = size_str and size_str != "—"
        budget = int(text_w) - (sfm.horizontalAdvance(size_str) + 6 if has_size else 0)
        # A narrow splitter can leave just 110 DIP per tile. Never overlap
        # date and size; the full values remain in the tooltip and inspector.
        if sfm.horizontalAdvance(time_str) > budget:
            time_str = time_str.split(" ")[0]
        if time_str and sfm.horizontalAdvance(time_str) <= budget:
            painter.drawText(sub_rect, Qt.AlignLeft | Qt.AlignVCenter, time_str)
        if has_size:
            text = sfm.elidedText(size_str, Qt.ElideRight, int(text_w))
            painter.drawText(sub_rect, Qt.AlignRight | Qt.AlignVCenter, text)

        painter.restore()

        if selected:
            border_c = QColor(colors["focus_ring"])
            pen_w = 2.0
            # A checkmark distinguishes selection even without color.
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["accent"]))
            painter.drawEllipse(QRectF(card_rect.left() + 8, card_rect.top() + 8, 18, 18))
            painter.setPen(QPen(QColor(colors["ink_on_accent"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x, y = int(card_rect.left()), int(card_rect.top())
            painter.drawLine(x + 13, y + 17, x + 16, y + 20)
            painter.drawLine(x + 16, y + 20, x + 21, y + 14)
        elif hovered:
            border_c = QColor(colors["accent_border"])
            pen_w = 1.5
        else:
            border_c = QColor(colors["border"])
            pen_w = 1.0
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_c, pen_w))
        painter.drawRoundedRect(card_rect, radius, radius)

        painter.restore()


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
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setMinimumSize(1, 64)
        self.setFrameShape(QFrame.NoFrame)
        self.setWordWrap(True)

    def set_raw_pixmap(self, pm: QPixmap | None) -> None:
        self._raw_pixmap = pm
        if pm is None or pm.isNull():
            self.setPixmap(QPixmap())
            return
        self._rescale()

    def _rescale(self) -> None:
        pm = self._raw_pixmap
        if pm is None or pm.isNull():
            return
        rect = self.contentsRect()
        w = max(16, rect.width() - 4)
        h = max(16, rect.height() - 4)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        tw = max(16, int(round(w * dpr)))
        th = max(16, int(round(h * dpr)))
        if pm.width() > tw or pm.height() > th:
            shown = pm.scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        else:
            shown = pm
        if dpr > 1.0:
            shown = shown.copy()
            shown.setDevicePixelRatio(dpr)
        self.setPixmap(_round_pixmap(shown, radius=8.0))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._raw_pixmap is not None:
            self._rescale()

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

        self._keyword_timer = QTimer(self)
        self._keyword_timer.setSingleShot(True)
        self._keyword_timer.setInterval(180)
        self._keyword_timer.timeout.connect(self._apply_filter_and_render)

        self._search_action = None
        self._build()
        self.refresh_theme_icons()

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
            self._search_action = self.ed_keyword.addAction(
                ui_icon("search", tok["ink_dim"], 14), QLineEdit.LeadingPosition
            )
        if hasattr(self, "btn_open_file"):
            self.btn_open_file.setIcon(ui_icon("external", tok["ink_on_accent"], 14))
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
        tl.setContentsMargins(16, 5, 16, 9)
        tl.setSpacing(5)

        # Row 1: Community + search + segmented scope/view/refresh toggles
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        self.cmb_fanclub = QComboBox()
        self.cmb_fanclub.setMinimumWidth(114)
        self.cmb_fanclub.setMaximumWidth(160)
        self.cmb_fanclub.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cmb_fanclub.setAccessibleName("筛选社区")
        self.cmb_fanclub.addItem("全部社区", None)
        self.cmb_fanclub.currentIndexChanged.connect(self._on_fanclub_changed)
        row1.addWidget(self.cmb_fanclub)

        self.ed_keyword = QLineEdit()
        self.ed_keyword.setPlaceholderText("搜索文件名或关键词…")
        self.ed_keyword.setClearButtonEnabled(True)
        self.ed_keyword.setMinimumWidth(120)
        self.ed_keyword.setMaximumWidth(360)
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
        self.btn_scope_last.setCheckable(True)
        self.btn_scope_last.setChecked(True)
        self.btn_scope_last.clicked.connect(lambda: self._set_scope("last"))
        self.btn_scope_all = QPushButton("最近 200 条")
        self.btn_scope_all.setObjectName("PillBtn")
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

        self.btn_refresh = QPushButton()
        self.btn_refresh.setToolTip("刷新媒体列表")
        self.btn_refresh.setAccessibleName("刷新媒体列表")
        self.btn_refresh.setObjectName("PillBtn")
        self.btn_refresh.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_refresh.clicked.connect(lambda: self.refresh(force=True))
        row1.addWidget(self.btn_refresh)
        self.btn_details = QPushButton()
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

        row2.addStretch(1)
        self.lbl_summary = QLabel("尚无同步记录")
        self.lbl_summary.setObjectName("PageHint")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        self.btn_retry_failed = QPushButton("重试失败项")
        self.btn_retry_failed.setObjectName("DangerBtn")
        self.btn_retry_failed.setVisible(False)
        self.btn_retry_failed.clicked.connect(self._on_retry_all_failed)
        row2.addWidget(self.btn_retry_failed)

        self.lbl_count_hint = QLabel("")
        self.lbl_count_hint.setObjectName("PageHint")
        self.lbl_count_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row2.addWidget(self.lbl_count_hint)
        tl.addLayout(row2)
        tl.addWidget(self.lbl_summary)
        lay.addWidget(toolbar)

        # Main splitter: left (seamless gallery canvas) + right (full-bleed inspector)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        left_wrap = QWidget()
        ll = QVBoxLayout(left_wrap)
        ll.setContentsMargins(12, 8, 8, 8)
        ll.setSpacing(6)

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
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setItemDelegateForColumn(5, StatusDelegate(self.tbl, self.owner, {
            "完成": ("done", "success"), "失败": ("error", "danger"),
            "跳过": ("skip", "ink_muted"), "待下": ("pending", "warning"),
        }))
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
        self.btn_empty_show_all = QPushButton("查看最近 200 条已入库媒体")
        self.btn_empty_show_all.setObjectName("GhostBtn")
        self.btn_empty_show_all.clicked.connect(lambda: self._set_scope("all"))
        el.addWidget(self.lbl_empty)
        el.addWidget(self.btn_empty_show_all, 0, Qt.AlignCenter)
        self.stack.addWidget(empty)

        ll.addWidget(self.stack, 1)
        ll.addWidget(
            make_hint("单击预览，双击用系统默认程序打开，右键可在资源管理器中定位文件。")
        )
        self.splitter.addWidget(left_wrap)

        # Resizable details pane, with a toggle for dense or narrow views.
        inspector = QFrame()
        inspector.setObjectName("InspectorBody")
        inspector.setMinimumWidth(0)
        inspector.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pl = QVBoxLayout(inspector)
        pl.setContentsMargins(12, 9, 12, 4)
        pl.setSpacing(6)

        prev_head = QHBoxLayout()
        prev_head.setSpacing(8)
        prev_head.addWidget(make_section_title("媒体预览"))
        prev_head.addStretch(1)
        self.lbl_meta_badge = QLabel("")
        self.lbl_meta_badge.setObjectName("MetaBadge")
        self.lbl_meta_badge.setVisible(False)
        prev_head.addWidget(self.lbl_meta_badge)
        pl.addLayout(prev_head)

        self.lbl_preview = _PreviewLabel("点击左侧媒体项目查看预览")
        self.lbl_preview.setObjectName("PreviewStage")
        self.lbl_preview.setMinimumHeight(90)
        self.lbl_preview.setToolTip("双击预览区可打开大图看图窗（图片项）")
        self.lbl_preview.doubleClicked.connect(self._on_preview_double_clicked)
        pl.addWidget(self.lbl_preview, 1)

        self.lbl_meta_title = QLabel("")
        self.lbl_meta_title.setObjectName("MetaTitle")
        self.lbl_meta_title.setTextFormat(Qt.PlainText)
        self.lbl_meta_title.setWordWrap(True)
        self.lbl_meta_title.setMinimumWidth(0)
        self.lbl_meta_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_meta_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pl.addWidget(self.lbl_meta_title, 0)

        # Structured key-value metadata card
        self._meta_card = QFrame()
        self._meta_card.setObjectName("MetaCard")
        mg = QGridLayout(self._meta_card)
        mg.setContentsMargins(11, 8, 11, 8)
        mg.setHorizontalSpacing(10)
        mg.setVerticalSpacing(5)
        self._meta_fields: dict[str, QLabel] = {}
        for row_i, (fkey, label_zh, val_obj) in enumerate(
            (
                ("source", "来源", "MetaVal"),
                ("fanclub", "社区", "MetaVal"),
                ("time", "时间", "MetaValMono"),
                ("size", "大小", "MetaValMono"),
                ("status", "状态", "MetaValStatus"),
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
        pl.addWidget(self._meta_card, 0)

        self.lbl_meta_detail = QLabel("")
        self.lbl_meta_detail.setObjectName("FieldHint")
        self.lbl_meta_detail.setWordWrap(True)
        self.lbl_meta_detail.setTextFormat(Qt.PlainText)
        self.lbl_meta_detail.setMinimumWidth(0)
        # Maximum caps a wrapped label at its unwrapped sizeHint, clipping
        # long diagnostics even after scrolling all the way to the bottom.
        self.lbl_meta_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_meta_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pl.addWidget(self.lbl_meta_detail, 0)

        act_grid = QGridLayout()
        act_grid.setSpacing(6)
        self.btn_open_file = QPushButton("预览 / 打开")
        self.btn_open_file.setObjectName("PrimaryBtn")
        self.btn_open_file.setMinimumWidth(0)
        self.btn_open_file.setEnabled(False)
        self.btn_open_file.clicked.connect(self._on_open_selected)

        self.btn_lightbox = QPushButton("灯箱大图")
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
        self.btn_copy_url.setObjectName("GhostBtn")
        self.btn_copy_url.setMinimumWidth(0)
        self.btn_copy_url.setEnabled(False)
        self.btn_copy_url.clicked.connect(self._on_copy_url)

        act_grid.addWidget(self.btn_open_file, 0, 0)
        act_grid.addWidget(self.btn_lightbox, 0, 1)
        act_grid.addWidget(self.btn_reveal_dir, 1, 0)
        act_grid.addWidget(self.btn_copy_url, 1, 1)
        # Keep actions outside the scroller. Content may be long (including
        # failed-download text), but the retry/open controls must stay reachable.
        panel = QFrame()
        panel.setObjectName("InspectorPane")
        panel.setMinimumWidth(272)
        panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        preview_scroll = self._preview_scroll = QScrollArea()
        preview_scroll.setObjectName("InspectorScroll")
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setFrameShape(QFrame.NoFrame)
        preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        preview_scroll.setWidget(inspector)
        panel_layout.addWidget(preview_scroll, 1)
        act_grid.setContentsMargins(12, 7, 12, 10)
        panel_layout.addLayout(act_grid)
        self._inspector = panel
        self.splitter.addWidget(panel)
        # Size the inspector for reading; an expanding window should generally
        # buy more cards, not a stretching strip of empty metadata.
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([740, 312])
        lay.addWidget(self.splitter, 1)

    def _toggle_details(self, visible: bool) -> None:
        self._inspector.setVisible(visible)
        self.refresh_theme_icons()
        self.btn_details.setToolTip("隐藏媒体详情" if visible else "显示媒体详情")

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
        self._view_mode = "list" if mode == "list" else "grid"
        self.btn_view_grid.setChecked(self._view_mode == "grid")
        self.btn_view_list.setChecked(self._view_mode == "list")
        self.refresh_theme_icons()
        if self._filtered:
            self.stack.setCurrentIndex(0 if self._view_mode == "grid" else 1)
            self._sync_selection_highlight(self._selected_idx)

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
        busy = bool(getattr(self.owner, "_busy", False))
        if total_failed > 0:
            self.btn_retry_failed.setText(f"重试失败项 ({total_failed})")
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
        idx = self.cmb_fanclub.findData(cur) if cur is not None else 0
        self.cmb_fanclub.setCurrentIndex(idx if idx >= 0 else 0)
        self._fanclub_filter = self.cmb_fanclub.currentData()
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

    def set_busy(self, busy: bool) -> None:
        self.btn_retry_failed.setEnabled(not busy)
        if self._selected and self._selected.get("status") == "fail":
            self.btn_open_file.setEnabled(not busy)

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

        if self._filter == "all":
            self._filtered = list(base_rows)
        else:
            self._filtered = [r for r in base_rows if r.get("_cat") == self._filter]

        self.lbl_count_hint.setText(f"当前显示 {len(self._filtered)} 项")
        self._render_items()

    def _is_dark(self) -> bool:
        return str(getattr(self.owner, "theme", "dark")).lower() != "light"

    def _placeholder_pixmap(self, kind: str, size: QSize) -> QPixmap:
        return QPixmap.fromImage(make_placeholder_image(kind, size, dark=self._is_dark()))

    def _render_items(self) -> None:
        self._thumb_loader.bump_generation()
        self._grid_items.clear()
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
                self.stack.setCurrentIndex(2)
                return

            cfg = getattr(self.owner, "cfg", None) or {}
            ffmpeg = find_ffmpeg(cfg)
            dark = self._is_dark()
            placeholders: dict[str, QPixmap] = {}

            def _ph_pixmap(cat: str) -> QPixmap:
                pm = placeholders.get(cat)
                if pm is None:
                    pm = QPixmap.fromImage(make_placeholder_image(cat, _THUMB_SIZE, dark=dark))
                    placeholders[cat] = pm
                return pm

            for idx, item in enumerate(self._filtered):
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

                # Grid item
                if st_key == "fail":
                    ph_kind = "fail"
                elif st_key == "skip":
                    ph_kind = "skip"
                elif st_key == "ok" and not exists:
                    ph_kind = "missing"
                elif kind_key == "live":
                    ph_kind = "live"
                else:
                    ph_kind = cat
                ph_pm = _ph_pixmap(ph_kind)
                g_item = QListWidgetItem(QIcon(ph_pm), short_name)
                g_item.setData(Qt.UserRole, idx)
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
                if exists and abs_p is not None and (is_image_path(abs_p) or is_video_path(abs_p)):
                    cached = self._thumb_loader.request(key, abs_p, _THUMB_SIZE, ffmpeg=ffmpeg)
                    if cached is not None:
                        g_item.setIcon(QIcon(cached))
                        g_item.setData(_ROLE_PIXMAP, cached)
                        g_item.setData(_ROLE_IS_REAL_THUMB, True)

                # Table row
                row = self.tbl.rowCount()
                self.tbl.insertRow(row)
                self.tbl.setItem(row, 0, QTableWidgetItem(kind_zh))
                self.tbl.setItem(row, 1, QTableWidgetItem(fc_name))
                self.tbl.setItem(row, 2, QTableWidgetItem(src_zh))
                name_item = QTableWidgetItem(fname)
                if st_key == "fail" and item.get("error"):
                    name_item.setToolTip(str(item.get("error")))
                self.tbl.setItem(row, 3, name_item)
                self.tbl.setItem(row, 4, QTableWidgetItem(size_str))
                self.tbl.setItem(row, 5, QTableWidgetItem(st_zh))

            self.stack.setCurrentIndex(0 if self._view_mode == "grid" else 1)
        finally:
            self.grid.blockSignals(False)
            self.tbl.blockSignals(False)

        if self._filtered:
            self._sync_selection_highlight(0)
            self._select_index(0)

    def _sync_selection_highlight(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._filtered):
            return
        self.grid.blockSignals(True)
        self.tbl.blockSignals(True)
        try:
            self.grid.setCurrentRow(idx)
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

    # ------------------------------------------------------------------ selection & preview
    def _stop_movie(self) -> None:
        if self._movie is not None:
            try:
                self._movie.stop()
                self.lbl_preview.setMovie(None)
                self._movie.deleteLater()
            except RuntimeError:
                pass
            self._movie = None

    def _clear_preview(self) -> None:
        self._stop_movie()
        self._selected = None
        self._selected_idx = -1
        self._preview_key = ""
        self._preview_raw = None
        self._preview_placeholder = None
        self.lbl_preview.set_raw_pixmap(None)
        self.lbl_preview.setText("点击左侧媒体项目查看预览")
        self.lbl_meta_title.setText("")
        self.lbl_meta_detail.setText("")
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
        self.btn_open_file.setText("预览 / 打开")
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
        if item is not self._selected:
            self._preview_scroll.verticalScrollBar().setValue(0)
        self._selected = item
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
            badge_text, _ = _badge_for_item(item)
            self.lbl_meta_badge.setText(badge_text)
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
            if len(shown_path) > 46:
                shown_path = "…" + shown_path[-45:]
            detail_lines.append(shown_path + ("" if exists else "（本地文件已移走）"))
            self.lbl_meta_detail.setToolTip(str(abs_p))
        else:
            self.lbl_meta_detail.setToolTip("")
        if item.get("error"):
            detail_lines.append(f"详情：{item.get('error')}")
        self.lbl_meta_detail.setText("\n".join(detail_lines))

        busy = bool(getattr(self.owner, "_busy", False))
        if st_key == "fail":
            self.btn_open_file.setText("重试下载")
            self.btn_open_file.setEnabled(not busy)
        else:
            self.btn_open_file.setText("预览 / 打开")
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
        if not exists or abs_p is None:
            self._show_placeholder("missing")
            return

        if abs_p.suffix.lower() == ".gif":
            movie = QMovie(str(abs_p), parent=self)
            if movie.isValid():
                rect = self.lbl_preview.contentsRect()
                target = QSize(max(16, rect.width() - 4), max(16, rect.height() - 4))
                movie.jumpToFrame(0)
                orig = movie.currentPixmap().size()
                if orig.isValid() and (orig.width() > target.width() or orig.height() > target.height()):
                    movie.setScaledSize(orig.scaled(target, Qt.KeepAspectRatio))
                self._movie = movie
                self.lbl_preview.set_raw_pixmap(None)
                self.lbl_preview.setMovie(movie)
                movie.start()
                return
            movie.deleteLater()

        if is_image_path(abs_p) or is_video_path(abs_p):
            ph_kind = "live" if kind_key == "live" else str(item.get("_cat") or "image")
            self._show_placeholder(ph_kind)
            cfg = getattr(self.owner, "cfg", None) or {}
            ffmpeg = find_ffmpeg(cfg)
            pkey = f"preview:{idx}"
            self._preview_key = pkey
            cached = self._thumb_loader.request(pkey, abs_p, _PREVIEW_SIZE, ffmpeg=ffmpeg)
            if cached is not None:
                self._set_preview_pixmap(cached)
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
        if hasattr(self.owner, "on_retry_failed"):
            self.owner.on_retry_failed(None)

    @Slot()
    def _on_retry_selected(self) -> None:
        if not self._selected:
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

    def _show_context_menu(self, global_pos) -> None:
        if not self._selected:
            return
        menu = QMenu(self)
        if self._selected.get("status") == "fail":
            act_retry = QAction("重试下载", self)
            act_retry.setEnabled(not bool(getattr(self.owner, "_busy", False)))
            act_retry.triggered.connect(self._on_retry_selected)
            menu.addAction(act_retry)
        abs_sel: Path | None = self._selected.get("_abs_path")
        if self._selected.get("_exists") and abs_sel is not None and is_image_path(abs_sel):
            act_lb = QAction("大图预览", self)
            act_lb.triggered.connect(self._on_open_lightbox)
            menu.addAction(act_lb)
        act_open = QAction("默认程序打开", self)
        act_open.setEnabled(bool(self._selected.get("_exists")))
        act_open.triggered.connect(self._on_open_selected)
        act_reveal = QAction("打开所在目录并选中", self)
        act_reveal.setEnabled(self._selected.get("_abs_path") is not None)
        act_reveal.triggered.connect(self._on_reveal_selected)
        act_copy_path = QAction("复制本地路径", self)
        abs_p: Path | None = self._selected.get("_abs_path")
        act_copy_path.setEnabled(abs_p is not None)
        act_copy_path.triggered.connect(
            lambda: (QGuiApplication.clipboard().setText(str(abs_p)), self.owner._set_status("已复制本地路径"))
        )
        act_copy_url = QAction("复制原始链接", self)
        act_copy_url.setEnabled(bool(self._selected.get("url")))
        act_copy_url.triggered.connect(self._on_copy_url)
        for a in (act_open, act_reveal, act_copy_path, act_copy_url):
            menu.addAction(a)
        menu.exec(global_pos)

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
