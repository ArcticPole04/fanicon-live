"""Recent sync results tab with Windows-style thumbnail grid, list view, and preview."""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QMovie, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.media import find_ffmpeg
from fanicon_archive.util import resolve_under_root

from .lightbox import ImageLightboxDialog
from .thumbnails import (
    ThumbnailLoader,
    is_audio_path,
    is_image_path,
    is_video_path,
    make_placeholder_image,
)
from .widgets import make_card, make_hint, make_section_title, open_file, reveal_in_explorer

log = logging.getLogger("fanicon.gui")

_THUMB_SIZE = QSize(136, 102)
_PREVIEW_SIZE = QSize(480, 340)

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
        self.setPixmap(shown)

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
        self._last_summary: dict[str, Any] = {}

        self._thumb_loader = ThumbnailLoader(max_cache=256, max_threads=3, parent=self)
        self._thumb_loader.ready.connect(self._on_thumb_ready)

        self._keyword_timer = QTimer(self)
        self._keyword_timer.setSingleShot(True)
        self._keyword_timer.setInterval(180)
        self._keyword_timer.timeout.connect(self._apply_filter_and_render)

        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 16, 14, 14)
        lay.setSpacing(10)

        # Top summary & controls card
        top = make_card()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(14, 10, 14, 10)
        tl.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(make_section_title("最近同步内容"))
        row1.addStretch(1)

        self.btn_scope_last = QPushButton("仅本次")
        self.btn_scope_last.setObjectName("PillBtn")
        self.btn_scope_last.setCheckable(True)
        self.btn_scope_last.setChecked(True)
        self.btn_scope_last.clicked.connect(lambda: self._set_scope("last"))

        self.btn_scope_all = QPushButton("最近 200 条")
        self.btn_scope_all.setObjectName("PillBtn")
        self.btn_scope_all.setCheckable(True)
        self.btn_scope_all.clicked.connect(lambda: self._set_scope("all"))

        sep = QFrame()
        sep.setObjectName("ToolSep")

        self.btn_view_grid = QPushButton("缩略图")
        self.btn_view_grid.setObjectName("PillBtn")
        self.btn_view_grid.setCheckable(True)
        self.btn_view_grid.setChecked(True)
        self.btn_view_grid.clicked.connect(lambda: self._set_view_mode("grid"))

        self.btn_view_list = QPushButton("列表")
        self.btn_view_list.setObjectName("PillBtn")
        self.btn_view_list.setCheckable(True)
        self.btn_view_list.clicked.connect(lambda: self._set_view_mode("list"))

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setObjectName("PillBtn")
        self.btn_refresh.clicked.connect(lambda: self.refresh(force=True))

        for w in (
            self.btn_scope_last,
            self.btn_scope_all,
            sep,
            self.btn_view_grid,
            self.btn_view_list,
            self.btn_refresh,
        ):
            row1.addWidget(w)
        tl.addLayout(row1)

        # Row 2: summary + retry
        row_sum = QHBoxLayout()
        row_sum.setSpacing(8)
        self.lbl_summary = QLabel("尚无同步记录")
        self.lbl_summary.setObjectName("PageHint")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        row_sum.addWidget(self.lbl_summary, 1)

        self.btn_retry_failed = QPushButton("重试失败项")
        self.btn_retry_failed.setObjectName("DangerBtn")
        self.btn_retry_failed.setVisible(False)
        self.btn_retry_failed.clicked.connect(self._on_retry_all_failed)
        row_sum.addWidget(self.btn_retry_failed)
        tl.addLayout(row_sum)

        # Row 3: type pills + count
        row2 = QHBoxLayout()
        row2.setSpacing(6)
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
            row2.addWidget(b)
        row2.addStretch(1)

        self.lbl_count_hint = QLabel("")
        self.lbl_count_hint.setObjectName("PageHint")
        self.lbl_count_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row2.addWidget(self.lbl_count_hint)
        tl.addLayout(row2)

        # Row 4: fanclub + keyword filter
        row3 = QHBoxLayout()
        row3.setSpacing(8)
        row3.addWidget(QLabel("筛选"))
        self.cmb_fanclub = QComboBox()
        self.cmb_fanclub.setMinimumWidth(130)
        self.cmb_fanclub.setMaximumWidth(200)
        self.cmb_fanclub.addItem("全部社区", None)
        self.cmb_fanclub.currentIndexChanged.connect(self._on_fanclub_changed)
        row3.addWidget(self.cmb_fanclub)

        self.ed_keyword = QLineEdit()
        self.ed_keyword.setPlaceholderText("过滤文件名/来源…")
        self.ed_keyword.setClearButtonEnabled(True)
        self.ed_keyword.setMinimumWidth(140)
        self.ed_keyword.setMaximumWidth(260)
        self.ed_keyword.textEdited.connect(self._on_keyword_edited)
        self.ed_keyword.textChanged.connect(self._on_keyword_changed)
        self.ed_keyword.returnPressed.connect(self._apply_keyword_now)
        row3.addWidget(self.ed_keyword)
        row3.addStretch(1)
        tl.addLayout(row3)
        lay.addWidget(top)

        # Main splitter: left (grid / list stack) + right (preview panel)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        left_wrap = QWidget()
        ll = QVBoxLayout(left_wrap)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)

        self.stack = QStackedWidget()

        # Page 0: Windows-style thumbnail grid
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setWrapping(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(_THUMB_SIZE)
        self.grid.setGridSize(QSize(_THUMB_SIZE.width() + 20, _THUMB_SIZE.height() + 40))
        self.grid.setSpacing(6)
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
        self.splitter.addWidget(left_wrap)

        # Right preview panel
        preview_card = make_card()
        pl = QVBoxLayout(preview_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(8)
        pl.addWidget(make_section_title("媒体预览"))

        self.lbl_preview = _PreviewLabel("点击左侧媒体项目查看预览")
        self.lbl_preview.setObjectName("PreviewStage")
        self.lbl_preview.setToolTip("双击预览区可打开大图看图窗（图片项）")
        self.lbl_preview.doubleClicked.connect(self._on_preview_double_clicked)
        pl.addWidget(self.lbl_preview, 1)

        self.lbl_meta_title = QLabel("")
        self.lbl_meta_title.setObjectName("MetaTitle")
        self.lbl_meta_title.setWordWrap(True)
        self.lbl_meta_title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.lbl_meta_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pl.addWidget(self.lbl_meta_title, 0)

        self.lbl_meta_detail = QLabel("")
        self.lbl_meta_detail.setObjectName("PathValue")
        self.lbl_meta_detail.setWordWrap(True)
        self.lbl_meta_detail.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.lbl_meta_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pl.addWidget(self.lbl_meta_detail, 0)

        act_grid = QGridLayout()
        act_grid.setSpacing(6)
        self.btn_open_file = QPushButton("预览 / 打开")
        self.btn_open_file.setObjectName("PrimaryBtn")
        self.btn_open_file.setEnabled(False)
        self.btn_open_file.clicked.connect(self._on_open_selected)
        self.btn_lightbox = QPushButton("大图")
        self.btn_lightbox.setObjectName("GhostBtn")
        self.btn_lightbox.setEnabled(False)
        self.btn_lightbox.clicked.connect(self._on_open_lightbox)
        self.btn_reveal_dir = QPushButton("定位目录")
        self.btn_reveal_dir.setObjectName("GhostBtn")
        self.btn_reveal_dir.setEnabled(False)
        self.btn_reveal_dir.clicked.connect(self._on_reveal_selected)
        self.btn_copy_url = QPushButton("复制链接")
        self.btn_copy_url.setObjectName("GhostBtn")
        self.btn_copy_url.setEnabled(False)
        self.btn_copy_url.clicked.connect(self._on_copy_url)
        act_grid.addWidget(self.btn_open_file, 0, 0)
        act_grid.addWidget(self.btn_lightbox, 0, 1)
        act_grid.addWidget(self.btn_reveal_dir, 1, 0)
        act_grid.addWidget(self.btn_copy_url, 1, 1)
        pl.addLayout(act_grid)

        preview_scroll = QScrollArea()
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setFrameShape(QFrame.NoFrame)
        preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        preview_scroll.setMinimumWidth(290)
        preview_scroll.setWidget(preview_card)
        self.splitter.addWidget(preview_scroll)
        self.splitter.setStretchFactor(0, 5)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([600, 340])
        lay.addWidget(self.splitter, 1)

        lay.addWidget(
            make_hint("单击预览，双击用系统默认程序打开，右键或点「打开所在目录」可在资源管理器中定位该文件。")
        )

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

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._preview_raw is not None:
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
            placeholders: dict[str, QIcon] = {}

            def _ph_icon(cat: str) -> QIcon:
                ic = placeholders.get(cat)
                if ic is None:
                    ic = QIcon(QPixmap.fromImage(make_placeholder_image(cat, _THUMB_SIZE, dark=dark)))
                    placeholders[cat] = ic
                return ic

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
                g_item = QListWidgetItem(_ph_icon(ph_kind), short_name)
                g_item.setData(Qt.UserRole, idx)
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
        self.lbl_preview.set_raw_pixmap(None)
        self.lbl_preview.setText("点击左侧媒体项目查看预览")
        self.lbl_meta_title.setText("")
        self.lbl_meta_detail.setText("")
        self.btn_open_file.setText("预览 / 打开")
        self.btn_open_file.setEnabled(False)
        if hasattr(self, "btn_lightbox"):
            self.btn_lightbox.setEnabled(False)
        self.btn_reveal_dir.setEnabled(False)
        self.btn_copy_url.setEnabled(False)

    def _apply_preview_scale(self) -> None:
        self.lbl_preview.set_raw_pixmap(self._preview_raw)

    def _set_preview_pixmap(self, pm: QPixmap) -> None:
        self._stop_movie()
        self._preview_raw = pm
        self.lbl_preview.set_raw_pixmap(pm)

    def _select_index(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._filtered):
            self._clear_preview()
            return
        item = self._filtered[idx]
        self._selected = item
        self._selected_idx = idx
        self._stop_movie()
        self._preview_key = ""
        self._preview_raw = None

        fname = str(item.get("_filename") or "")
        fc_name = str(item.get("fanclub_name") or item.get("fanclub_id") or "")
        src_zh = _SOURCE_LABEL.get(str(item.get("source") or ""), str(item.get("source") or ""))
        kind_key = str(item.get("media_kind") or "")
        kind_zh = _KIND_LABEL.get(kind_key, kind_key or "—")
        st_key = str(item.get("status") or "")
        st_zh = _STATUS_LABEL.get(st_key, st_key)
        size_str = _fmt_size(int(item.get("_size") or 0))
        abs_p: Path | None = item.get("_abs_path")
        exists = bool(item.get("_exists"))
        url = str(item.get("url") or "")

        self.lbl_meta_title.setText(fname)
        meta_lines = [
            f"社区：{fc_name} · 来源：{src_zh} · 类型：{kind_zh}",
            f"大小：{size_str} · 状态：{st_zh} · 更新：{_fmt_time(item.get('updated_at'))}",
        ]
        rel_path = str(item.get("local_path") or "")
        if abs_p is not None:
            shown_path = rel_path or str(abs_p)
            meta_lines.append(f"路径：{shown_path}" + ("" if exists else "（本地文件已移走）"))
            self.lbl_meta_detail.setToolTip(str(abs_p))
        else:
            self.lbl_meta_detail.setToolTip("")
        if item.get("error"):
            meta_lines.append(f"详情：{item.get('error')}")
        self.lbl_meta_detail.setText("\n".join(meta_lines))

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
            self._set_preview_pixmap(self._placeholder_pixmap("fail", QSize(220, 150)))
            return
        if st_key == "skip":
            self._set_preview_pixmap(self._placeholder_pixmap("skip", QSize(220, 150)))
            return
        if not exists or abs_p is None:
            self._set_preview_pixmap(self._placeholder_pixmap("missing", QSize(220, 150)))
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
                self.lbl_preview.setMovie(movie)
                movie.start()
                return
            movie.deleteLater()

        if is_image_path(abs_p) or is_video_path(abs_p):
            ph_kind = "live" if kind_key == "live" else str(item.get("_cat") or "image")
            self._set_preview_pixmap(self._placeholder_pixmap(ph_kind, QSize(220, 150)))
            cfg = getattr(self.owner, "cfg", None) or {}
            ffmpeg = find_ffmpeg(cfg)
            pkey = f"preview:{idx}"
            self._preview_key = pkey
            cached = self._thumb_loader.request(pkey, abs_p, _PREVIEW_SIZE, ffmpeg=ffmpeg)
            if cached is not None:
                self._set_preview_pixmap(cached)
        else:
            ph_kind = "voice" if is_audio_path(abs_p) or kind_key == "voice" else "other"
            self._set_preview_pixmap(self._placeholder_pixmap(ph_kind, QSize(220, 150)))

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
