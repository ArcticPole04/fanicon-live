"""Archive & Export tab: offline HTML/Markdown export and local full-text search."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.search import SearchHit, SearchQuery

from .doctor_panel import DoctorPanel
from .widgets import (
    PanelSplitter,
    make_card,
    make_hint,
    make_section_title,
    step_label,
    open_file as _open_file_in_os,
    reveal_in_explorer as _reveal_in_explorer,
)
from .workers import ArchiveSearchWorker

log = logging.getLogger("fanicon.gui")

_SOURCE_ZH = {
    "timeline": "时间线",
    "group_chat": "群聊",
    "talk": "Talk",
    "topic": "话题板",
}


class ArchiveTab(QWidget):
    """离线归档导出 + 本地全文检索页。"""

    def __init__(self, owner: Any) -> None:
        super().__init__(owner if isinstance(owner, QWidget) else None)
        self.owner = owner
        self._fmt: str = "html"
        self._search_source: str = "all"
        self._search_seq: int = 0
        self._hits: list[SearchHit] = []
        self._active_search_workers: set[ArchiveSearchWorker] = set()
        self._build()
        self.refresh_fanclubs()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        sub_nav = QHBoxLayout()
        sub_nav.setSpacing(8)
        self.btn_sub_export = QPushButton("导出与搜索")
        self.btn_sub_export.setObjectName("PillBtn")
        self.btn_sub_export.setCheckable(True)
        self.btn_sub_export.setChecked(True)
        self.btn_sub_export.clicked.connect(lambda: self._set_sub_page(0))
        self.btn_sub_doctor = QPushButton("体检与空间分析")
        self.btn_sub_doctor.setObjectName("PillBtn")
        self.btn_sub_doctor.setCheckable(True)
        self.btn_sub_doctor.clicked.connect(lambda: self._set_sub_page(1))
        sub_nav.addWidget(self.btn_sub_export)
        sub_nav.addWidget(self.btn_sub_doctor)
        sub_nav.addStretch(1)
        lay.addLayout(sub_nav)

        self.sub_stack = QStackedWidget()
        export_page = QWidget()
        export_page.setObjectName("SettingsScrollInner")
        el = QVBoxLayout(export_page)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(12)

        # ---- Upper card: Offline Export ---------------------------------
        card_exp = make_card()
        ce = QVBoxLayout(card_exp)
        ce.setContentsMargins(14, 10, 14, 10)
        ce.setSpacing(8)

        title = QHBoxLayout()
        title.addWidget(make_section_title("离线归档"))
        detail = make_hint("生成静态网站或 Markdown，媒体保留相对路径。")
        detail.setWordWrap(False)
        title.addWidget(detail)
        title.addStretch(1)
        ce.addLayout(title)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        row1.addWidget(step_label(1))
        row1.addWidget(QLabel("社区范围"))
        self.cmb_export_fc = QComboBox()
        self.cmb_export_fc.setMinimumWidth(140)
        self.cmb_export_fc.setMaximumWidth(220)
        self.cmb_export_fc.addItem("全部社区", None)
        row1.addWidget(self.cmb_export_fc)

        row1.addStretch(1)
        ce.addLayout(row1)

        fmt = QHBoxLayout()
        fmt.setSpacing(10)
        fmt.addWidget(step_label(2))
        fmt.addWidget(QLabel("导出格式"))
        self.btn_fmt_html = QPushButton("静态 HTML")
        self.btn_fmt_html.setObjectName("PillBtn")
        self.btn_fmt_html.setCheckable(True)
        self.btn_fmt_html.setChecked(True)
        self.btn_fmt_html.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_fmt_html.clicked.connect(lambda: self._set_fmt("html"))
        self.btn_fmt_md = QPushButton("Markdown")
        self.btn_fmt_md.setObjectName("PillBtn")
        self.btn_fmt_md.setCheckable(True)
        self.btn_fmt_md.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_fmt_md.clicked.connect(lambda: self._set_fmt("md"))
        fmt.addWidget(self.btn_fmt_html)
        fmt.addWidget(self.btn_fmt_md)
        fmt.addStretch(1)

        row2_opts = QHBoxLayout()
        row2_opts.setSpacing(10)
        row2_opts.addSpacing(34)
        row2_opts.addWidget(QLabel("内容类型"))
        self.chk_exp_timeline = QCheckBox("时间线")
        self.chk_exp_group = QCheckBox("群聊")
        self.chk_exp_talk = QCheckBox("Talk")
        self.chk_exp_live = QCheckBox("直播录播")
        self.chk_exp_icon_only = QCheckBox("群聊仅艺人/运营")
        self.chk_exp_icon_only.setToolTip("仅导出群聊中艺人或运营发送的消息")
        for c in (self.chk_exp_timeline, self.chk_exp_group, self.chk_exp_talk, self.chk_exp_live):
            c.setChecked(True)
            row2_opts.addWidget(c)
        row2_opts.addWidget(self.chk_exp_icon_only)
        row2_opts.addStretch(1)
        ce.addLayout(row2_opts)
        ce.addLayout(fmt)

        row3 = QHBoxLayout()
        row3.setSpacing(8)
        row3.addWidget(step_label(3))
        row3.addWidget(QLabel("输出目录"))
        self.ed_export_dir = QLineEdit("./exports")
        self.ed_export_dir.setMinimumWidth(140)
        self.ed_export_dir.setMaximumWidth(600)
        self.ed_export_dir.setAccessibleName("归档输出目录")
        self.ed_export_dir.setToolTip(self.ed_export_dir.text())
        self.ed_export_dir.textChanged.connect(self.ed_export_dir.setToolTip)
        self.ed_export_dir.setMinimumHeight(32)
        self.ed_export_dir.textChanged.connect(lambda _t: self._sync_open_export_btn())
        row3.addWidget(self.ed_export_dir, 1)

        btn_browse = QPushButton("浏览…")
        btn_browse.setObjectName("GhostBtn")
        btn_browse.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn_browse.clicked.connect(self._browse_export_dir)
        row3.addWidget(btn_browse)

        self.btn_export = QPushButton("开始导出")
        self.btn_export.setObjectName("PrimaryBtn")
        self.btn_export.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_export.clicked.connect(self.on_start_export)
        row3.addStretch(0)

        self.btn_open_export = QPushButton("打开已导出首页")
        self.btn_open_export.setObjectName("GhostBtn")
        self.btn_open_export.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_open_export.clicked.connect(self.on_open_exported)
        row3.addWidget(self.btn_open_export)
        row3.addWidget(self.btn_export)
        ce.addLayout(row3)
        el.addWidget(card_exp)

        # ---- Lower card: Local Full-Text Search -------------------------
        card_s = make_card()
        cs = QVBoxLayout(card_s)
        cs.setContentsMargins(16, 12, 16, 12)
        cs.setSpacing(10)

        s_head = QHBoxLayout()
        s_head.setSpacing(8)
        s_head.addWidget(make_section_title("本地全文搜索"))
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("输入关键词搜索帖子标题、正文、聊天记录或发言人…")
        self.ed_search.setMinimumHeight(34)
        self.ed_search.setMaximumWidth(660)
        self.ed_search.setAccessibleName("本地全文搜索")
        self.ed_search.returnPressed.connect(self.on_search)
        s_head.addWidget(self.ed_search, 1)

        self.btn_search = QPushButton("搜索")
        self.btn_search.setObjectName("GhostBtn")
        self.btn_search.clicked.connect(self.on_search)
        s_head.addWidget(self.btn_search)
        s_head.addStretch(0)
        cs.addLayout(s_head)

        s_filter = QHBoxLayout()
        s_filter.setSpacing(6)
        self._src_btns: dict[str, QPushButton] = {}
        for key, label in (
            ("all", "全部"),
            ("timeline", "时间线"),
            ("group_chat", "群聊"),
            ("talk", "Talk"),
        ):
            b = QPushButton(label)
            b.setObjectName("PillBtn")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, k=key: self._set_search_source(k))
            self._src_btns[key] = b
            s_filter.addWidget(b)

        self.chk_search_icon_only = QCheckBox("仅看艺人/运营")
        self.chk_search_icon_only.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        s_filter.addWidget(self.chk_search_icon_only)

        self.cmb_search_fc = QComboBox()
        self.cmb_search_fc.setMinimumWidth(110)
        self.cmb_search_fc.setMaximumWidth(170)
        self.cmb_search_fc.addItem("全部社区", None)
        s_filter.addWidget(self.cmb_search_fc)
        s_filter.addStretch(1)
        cs.addLayout(s_filter)

        self.lbl_search_meta = make_hint("输入关键词开始检索")
        self.lbl_search_meta.setWordWrap(True)
        cs.addWidget(self.lbl_search_meta)

        splitter = PanelSplitter(Qt.Horizontal, "检索结果与正文详情")
        splitter.setChildrenCollapsible(True)
        splitter.resetRequested.connect(lambda: splitter.setSizes([600, 400]))
        splitter.setMinimumHeight(180)

        self.tbl_results = QTableWidget(0, 5)
        self.tbl_results.setHorizontalHeaderLabels(["时间", "来源", "发言人", "内容摘要", "媒体"])
        hh = self.tbl_results.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.tbl_results.verticalHeader().setVisible(False)
        self.tbl_results.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_results.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_results.setAlternatingRowColors(True)
        self.tbl_results.setShowGrid(False)
        self.tbl_results.itemSelectionChanged.connect(self._on_result_selected)
        splitter.addWidget(self.tbl_results)

        detail_wrap = QWidget()
        dl = QVBoxLayout(detail_wrap)
        dl.setContentsMargins(6, 0, 0, 0)
        dl.setSpacing(8)
        self.lbl_detail_meta = make_hint("选中结果查看正文与关联媒体")
        self.lbl_detail_meta.setWordWrap(False)
        self.lbl_detail_meta.setMinimumHeight(18)
        self.lbl_detail_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        dl.addWidget(self.lbl_detail_meta)
        self.txt_detail = QPlainTextEdit()
        self.txt_detail.setReadOnly(True)
        self.txt_detail.setMinimumHeight(72)
        self.txt_detail.setPlaceholderText("正文详情…")
        dl.addWidget(self.txt_detail, 1)

        lbl_media_title = QLabel("关联本地媒体")
        lbl_media_title.setMinimumHeight(18)
        lbl_media_title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        dl.addWidget(lbl_media_title)
        self._media_box = QWidget()
        self._media_lay = QVBoxLayout(self._media_box)
        self._media_lay.setContentsMargins(0, 0, 0, 0)
        self._media_lay.setSpacing(6)
        dl.addWidget(self._media_box)

        splitter.addWidget(detail_wrap)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        cs.addWidget(splitter, 1)

        el.addWidget(card_s, 1)
        export_scroll = QScrollArea()
        export_scroll.setWidgetResizable(True)
        export_scroll.setFrameShape(QFrame.NoFrame)
        export_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        export_scroll.setWidget(export_page)
        self.sub_stack.addWidget(export_scroll)
        self.doctor_panel = DoctorPanel(self.owner, self)
        self.sub_stack.addWidget(self.doctor_panel)
        lay.addWidget(self.sub_stack, 1)
        self._sync_open_export_btn()

    def _set_sub_page(self, idx: int) -> None:
        idx = 1 if idx == 1 else 0
        self.sub_stack.setCurrentIndex(idx)
        self.btn_sub_export.setChecked(idx == 0)
        self.btn_sub_doctor.setChecked(idx == 1)

    # ------------------------------------------------------------------ state
    def _set_fmt(self, fmt: str) -> None:
        self._fmt = "md" if fmt == "md" else "html"
        self.btn_fmt_html.setChecked(self._fmt == "html")
        self.btn_fmt_md.setChecked(self._fmt == "md")
        self._sync_open_export_btn()

    def _set_search_source(self, src: str) -> None:
        self._search_source = src
        for k, b in self._src_btns.items():
            b.setChecked(k == src)

    def _resolve_export_dir(self) -> Path:
        root = Path(getattr(self.owner, "root", "."))
        raw = self.ed_export_dir.text().strip() or "./exports"
        p = Path(raw)
        return p if p.is_absolute() else (root / p).resolve()

    def _export_entry_path(self) -> Path:
        out_dir = self._resolve_export_dir()
        return out_dir / ("README.md" if self._fmt == "md" else "index.html")

    def _sync_open_export_btn(self) -> None:
        entry = self._export_entry_path()
        alt = self._resolve_export_dir() / ("index.html" if self._fmt == "md" else "README.md")
        self.btn_open_export.setEnabled(entry.exists() or alt.exists())

    def set_busy(self, busy: bool) -> None:
        self.btn_export.setEnabled(not busy)
        if hasattr(self, "doctor_panel"):
            self.doctor_panel.set_busy(busy)

    def refresh_fanclubs(self) -> None:
        root = Path(getattr(self.owner, "root", "."))
        cfg = getattr(self.owner, "cfg", None) or {}
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        items: list[tuple[int, str]] = []
        if db_path.exists():
            try:
                db = Database(db_path, tool_root=root)
                try:
                    for r in db.fetchall("SELECT fanclub_id, name FROM fanclubs ORDER BY name COLLATE NOCASE, fanclub_id"):
                        items.append((int(r["fanclub_id"]), str(r["name"] or r["fanclub_id"])))
                finally:
                    db.close()
            except Exception as e:  # noqa: BLE001
                log.debug("archive tab refresh_fanclubs failed: %s", e)

        for cmb in (self.cmb_export_fc, self.cmb_search_fc):
            cur = cmb.currentData()
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItem("全部社区", None)
            for fid, name in items:
                cmb.addItem(f"{name} ({fid})", fid)
            if cur is not None:
                idx = cmb.findData(cur)
                if idx >= 0:
                    cmb.setCurrentIndex(idx)
            cmb.blockSignals(False)
        self._sync_open_export_btn()

    # ------------------------------------------------------------------ export
    @Slot()
    def _browse_export_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择导出目录", str(self._resolve_export_dir()))
        if path:
            root = Path(getattr(self.owner, "root", "."))
            try:
                self.ed_export_dir.setText(str(Path(path).resolve().relative_to(root.resolve())).replace("\\", "/"))
            except Exception:
                self.ed_export_dir.setText(path)

    @Slot()
    def on_start_export(self) -> None:
        out_dir = self._resolve_export_dir()
        if out_dir.exists() and out_dir.is_dir():
            try:
                has_entries = any(out_dir.iterdir())
            except OSError:
                has_entries = False
            if has_entries:
                ans = QMessageBox.question(
                    self,
                    "覆盖导出目录",
                    f"目标目录非空：\n{out_dir}\n\n继续导出将覆盖同名文件，是否继续？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if ans != QMessageBox.Yes:
                    return
        fid = self.cmb_export_fc.currentData()
        opts = {
            "out_dir": self.ed_export_dir.text().strip() or "./exports",
            "fmt": self._fmt,
            "fanclub_ids": [int(fid)] if fid is not None else None,
            "include_timeline": self.chk_exp_timeline.isChecked(),
            "include_group_chat": self.chk_exp_group.isChecked(),
            "include_talk": self.chk_exp_talk.isChecked(),
            "include_topic": self.chk_exp_group.isChecked(),
            "include_live": self.chk_exp_live.isChecked(),
            "icon_only": self.chk_exp_icon_only.isChecked(),
        }
        self.owner.on_export_archive(opts)

    @Slot()
    def on_open_exported(self) -> None:
        entry = self._export_entry_path()
        if not entry.exists():
            alt = self._resolve_export_dir() / ("index.html" if self._fmt == "md" else "README.md")
            if alt.exists():
                entry = alt
            else:
                QMessageBox.information(self, "提示", "尚未找到已导出的归档文件，请先点击「开始导出」。")
                return
        _open_file_in_os(entry)

    # ------------------------------------------------------------------ search
    @Slot()
    def on_search(self) -> None:
        kw = self.ed_search.text().strip()
        if not kw:
            self.lbl_search_meta.setText("请输入关键词后再搜索")
            return
        root = Path(getattr(self.owner, "root", "."))
        cfg = getattr(self.owner, "cfg", None) or {}
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        if not db_path.exists():
            self.lbl_search_meta.setText("尚无本地数据库，请先执行一次同步")
            return

        self._search_seq += 1
        seq = self._search_seq
        fid = self.cmb_search_fc.currentData()
        query = SearchQuery(
            keyword=kw,
            source=self._search_source,
            fanclub_id=int(fid) if fid is not None else None,
            icon_only=self.chk_search_icon_only.isChecked(),
            limit=200,
        )
        self.lbl_search_meta.setText("正在检索本地归档…")
        w = ArchiveSearchWorker(db_path, root, query, seq)
        self._active_search_workers.add(w)
        w.done.connect(self._on_search_done)
        w.failed.connect(self._on_search_failed)

        def _cleanup() -> None:
            self._active_search_workers.discard(w)
            w.deleteLater()

        w.finished.connect(_cleanup)
        w.start()

    @Slot(int, object, bool)
    def _on_search_done(self, seq_id: int, hits_obj: object, truncated: bool) -> None:
        if seq_id != self._search_seq:
            return
        hits: list[SearchHit] = hits_obj if isinstance(hits_obj, list) else []
        self._hits = hits
        self.tbl_results.setRowCount(0)
        for h in hits:
            row = self.tbl_results.rowCount()
            self.tbl_results.insertRow(row)
            src_label = _SOURCE_ZH.get(h.source, h.source)
            role = " [艺人]" if h.is_icon else (" [运营]" if h.is_manager else "")
            author_str = f"{h.author or '成员'}{role}"
            media_str = f"{len(h.media)} 个" if h.media else "—"
            self.tbl_results.setItem(row, 0, QTableWidgetItem(h.created_at_str or "—"))
            self.tbl_results.setItem(row, 1, QTableWidgetItem(src_label))
            self.tbl_results.setItem(row, 2, QTableWidgetItem(author_str))
            self.tbl_results.setItem(row, 3, QTableWidgetItem(h.snippet))
            self.tbl_results.setItem(row, 4, QTableWidgetItem(media_str))

        suffix = "（仅显示前 200 条，可加关键词或筛选缩小范围）" if truncated else ""
        self.lbl_search_meta.setText(f"找到 {len(hits)} 条结果{suffix}")
        self.txt_detail.clear()
        self._clear_media_list()
        if hits:
            self.tbl_results.selectRow(0)

    @Slot(int, str)
    def _on_search_failed(self, seq_id: int, msg: str) -> None:
        if seq_id != self._search_seq:
            return
        self.lbl_search_meta.setText(f"检索失败：{msg}")

    def _clear_media_list(self) -> None:
        while self._media_lay.count():
            item = self._media_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    @Slot()
    def _on_result_selected(self) -> None:
        rows = self.tbl_results.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if idx < 0 or idx >= len(self._hits):
            return
        h = self._hits[idx]
        src_label = _SOURCE_ZH.get(h.source, h.source)
        role = " · 艺人" if h.is_icon else (" · 运营" if h.is_manager else "")
        self.lbl_detail_meta.setText(
            f"{h.fanclub_name} · {src_label} · {h.author or '成员'}{role} · {h.created_at_str}"
        )
        detail_lines = []
        if h.title:
            detail_lines.append(f"【{h.title}】\n")
        detail_lines.append(h.body or "（无正文）")
        self.txt_detail.setPlainText("\n".join(detail_lines))

        self._clear_media_list()
        if not h.media:
            self._media_lay.addWidget(make_hint("无关联本地媒体"))
            return
        for sm in h.media[:8]:
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            lbl = QLabel(f"[{sm.media_kind or 'media'}] {sm.filename}")
            lbl.setToolTip(str(sm.abs_path or sm.local_path))
            rl.addWidget(lbl, 1)
            btn_open = QPushButton("打开")
            btn_open.setObjectName("PillBtn")
            btn_open.setEnabled(sm.exists and sm.abs_path is not None)
            if sm.abs_path is not None:
                p = sm.abs_path
                btn_open.clicked.connect(lambda _=False, path=p: _open_file_in_os(path))
            rl.addWidget(btn_open)

            btn_dir = QPushButton("目录")
            btn_dir.setObjectName("PillBtn")
            btn_dir.setEnabled(sm.exists and sm.abs_path is not None)
            if sm.abs_path is not None:
                p = sm.abs_path
                btn_dir.clicked.connect(lambda _=False, path=p: _reveal_in_explorer(path))
            rl.addWidget(btn_dir)
            self._media_lay.addWidget(row_w)

    # ------------------------------------------------------------------ lifecycle
    def shutdown(self) -> None:
        from .workers import retain_orphan_worker

        if hasattr(self, "doctor_panel"):
            self.doctor_panel.shutdown()
        for w in list(self._active_search_workers):
            for sig in (w.done, w.failed):
                try:
                    sig.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                if w.isRunning() and not w.wait(1500):
                    retain_orphan_worker(w)
            except RuntimeError:
                pass
        self._active_search_workers.clear()
