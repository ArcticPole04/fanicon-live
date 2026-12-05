"""About tab builder for MainWindow."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .widgets import make_card, make_section_title


def build_about_tab(win) -> QWidget:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    w = QWidget()
    w.setObjectName("TabInner")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(16, 18, 16, 16)
    lay.setSpacing(14)

    card = make_card()
    cl = QVBoxLayout(card)
    cl.setContentsMargins(20, 18, 20, 18)
    cl.setSpacing(12)
    t = QLabel("Fanicon Archive Desktop")
    t.setObjectName("PageTitle")
    cl.addWidget(t)

    body = QLabel(
        "把你已加入的 Fanicon 社区中的图片 / 视频 / 群聊图 / 直播回放归档到本地。\n\n"
        "· 非官方工具，仅供个人备份\n"
        "· 不绕过付费墙，不走内嵌浏览器\n"
        "· 核心逻辑与 CLI 共用 fanicon_archive 包\n"
        "· 直播回放在同步时会直接收成 mp4（需 ffmpeg）\n"
        "· 每次启动在 logs/ 下生成 session_时间戳.log\n"
        "· 请勿分享 config.yaml / session.json / cookies / media / sqlite.db"
    )
    body.setObjectName("PageHint")
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
    cl.addWidget(body)
    lay.addWidget(card)

    card2 = make_card()
    c2 = QVBoxLayout(card2)
    c2.setContentsMargins(20, 18, 20, 18)
    c2.setSpacing(10)
    c2.addWidget(make_section_title("数据路径"))

    win.lbl_about_root = QLabel("")
    win.lbl_about_root.setObjectName("PathValue")
    win.lbl_about_root.setWordWrap(True)
    win.lbl_about_root.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    win.lbl_about_root.setTextInteractionFlags(Qt.TextSelectableByMouse)
    c2.addWidget(win.lbl_about_root)

    win.lbl_about_cfg = QLabel("")
    win.lbl_about_cfg.setObjectName("PathValue")
    win.lbl_about_cfg.setWordWrap(True)
    win.lbl_about_cfg.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    win.lbl_about_cfg.setTextInteractionFlags(Qt.TextSelectableByMouse)
    c2.addWidget(win.lbl_about_cfg)

    row = QHBoxLayout()
    b1 = QPushButton("复制数据目录路径")
    b1.setObjectName("GhostBtn")
    b1.clicked.connect(lambda: win._copy_text(str(win.root)))
    b2 = QPushButton("打开数据目录")
    b2.setObjectName("GhostBtn")
    b2.clicked.connect(win.on_open_root)
    b3 = QPushButton("刷新显示")
    b3.setObjectName("GhostBtn")
    b3.clicked.connect(win._refresh_about_paths)
    row.addWidget(b1)
    row.addWidget(b2)
    row.addWidget(b3)
    row.addStretch(1)
    c2.addLayout(row)

    lay.addWidget(card2)
    lay.addStretch(1)
    scroll.setWidget(w)
    return scroll
