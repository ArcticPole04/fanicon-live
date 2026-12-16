"""Sync tab builder for MainWindow."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from .widgets import make_card, make_hint, make_section_title


def build_sync_tab(win) -> QWidget:
    w = QWidget()
    w.setObjectName("TabInner")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(16, 8, 16, 10)
    lay.setSpacing(9)

    opts = make_card()
    opts.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    og = QVBoxLayout(opts)
    og.setContentsMargins(16, 12, 16, 12)
    og.setSpacing(8)
    og.addWidget(make_section_title("本次同步范围"))

    win.chk_timeline = QCheckBox("时间线")
    win.chk_group = QCheckBox("群聊")
    win.chk_talk = QCheckBox("Talk")
    win.chk_profiles = QCheckBox("头像/封面")
    win.chk_topics = QCheckBox("话题板")
    row = QHBoxLayout()
    row.setSpacing(18)
    for c in (
        win.chk_timeline,
        win.chk_group,
        win.chk_talk,
        win.chk_profiles,
        win.chk_topics,
    ):
        c.setChecked(True)
        c.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row.addWidget(c)
    win.chk_topics.setChecked(False)
    row.addStretch(1)
    og.addLayout(row)

    # 时间线细分：保留图片/视频/直播/语音，不要「其他」
    og.addWidget(make_hint("时间线内容类型 · 勾选时间线后生效"))
    win.chk_tl_image = QCheckBox("图片")
    win.chk_tl_video = QCheckBox("视频")
    win.chk_tl_live = QCheckBox("直播回放")
    win.chk_tl_voice = QCheckBox("语音")
    trow = QHBoxLayout()
    trow.setSpacing(18)
    for c in (
        win.chk_tl_image,
        win.chk_tl_video,
        win.chk_tl_live,
        win.chk_tl_voice,
    ):
        c.setChecked(True)
        c.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        trow.addWidget(c)
    trow.addStretch(1)
    og.addLayout(trow)
    win.chk_timeline.toggled.connect(win._on_timeline_master_toggled)
    lay.addWidget(opts)

    head = QHBoxLayout()
    head.addWidget(make_section_title("社区列表"))
    head.addWidget(make_hint("仅同步勾选的社区"))
    head.addStretch(1)
    win.btn_sel_all = QPushButton("全选")
    win.btn_sel_all.setObjectName("GhostBtn")
    win.btn_sel_all.clicked.connect(lambda: win._select_all_fc(True))
    win.btn_sel_none = QPushButton("全不选")
    win.btn_sel_none.setObjectName("GhostBtn")
    win.btn_sel_none.clicked.connect(lambda: win._select_all_fc(False))
    head.addWidget(win.btn_sel_all)
    head.addWidget(win.btn_sel_none)
    lay.addLayout(head)

    win.tbl = QTableWidget(0, 4)
    win.tbl.setHorizontalHeaderLabels(["同步", "ID", "社区名", "本地上次"])
    win.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    win.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
    win.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
    win.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
    win.tbl.verticalHeader().setVisible(False)
    win.tbl.setAlternatingRowColors(True)
    win.tbl.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    win.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
    win.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
    win.tbl.setShowGrid(False)
    lay.addWidget(win.tbl, 1)

    lay.addWidget(
        make_hint(
            "提示：列表勾选决定同步哪些社区。首次建议全量；之后用增量。"
            "登录请到「账号登录」。"
        )
    )
    return w
