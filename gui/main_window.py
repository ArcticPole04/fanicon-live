from __future__ import annotations

import datetime as dt
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.config import load_config, save_config

from .icons import ensure_theme_icons
from .logging_bridge import LogEmitter, install_qt_logging, make_session_log_path
from .paths import app_root, ensure_config_file
from .prefs import load_prefs, save_prefs
from .styles import LOG_COLORS, stylesheet_for
from .workers import (
    BaseWorker,
    CommunitiesWorker,
    FixLiveWorker,
    LoginWorker,
    StatusWorker,
    SyncWorker,
)

log = logging.getLogger("fanicon.gui")


def _open_path(path: Path) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _card() -> QFrame:
    f = QFrame()
    f.setObjectName("SettingsCard")
    return f


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("FieldHint")
    lab.setWordWrap(True)
    return lab


def _section_title(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("SectionTitle")
    return lab


def _make_stepper(spin: QSpinBox) -> QWidget:
    """SpinBox + 明确的 - / + 文字按钮（大号加粗，避免显示成小点）。"""
    spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
    spin.setAlignment(Qt.AlignCenter)
    spin.setMinimumHeight(40)
    spin.setMinimumWidth(80)
    spin.setMaximumWidth(100)
    spin.setStyleSheet("font-size: 16px; font-weight: 600;")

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


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Fanicon Archive")
        self.resize(1240, 820)
        self.setMinimumSize(1000, 680)

        self.root = app_root()
        self.cfg_path = ensure_config_file(self.root)
        self.prefs = load_prefs(self.root)
        self.theme = str(self.prefs.get("theme") or "dark")
        self.cfg: dict[str, Any] = {}
        self._worker: BaseWorker | None = None
        self._status_worker: BaseWorker | None = None
        self._communities: list[dict[str, Any]] = []
        self._busy = False
        self.session_log_path: Path | None = None
        self._icon_cache = self.root / ".gui_icons"

        self._apply_theme(self.theme, persist=False)
        self._build_ui()
        self._setup_logging()
        self._load_cfg_into_ui()
        self._refresh_about_paths()
        QTimer.singleShot(100, self.refresh_local_status)

    # ------------------------------------------------------------------ theme
    def _apply_theme(self, theme: str, *, persist: bool = True) -> None:
        theme = "light" if str(theme).lower() == "light" else "dark"
        self.theme = theme
        icons = ensure_theme_icons(self._icon_cache, theme=theme)
        ss = stylesheet_for(theme, icons)
        self.setStyleSheet(ss)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(ss)
        if persist:
            self.prefs["theme"] = theme
            save_prefs(self.root, {"theme": theme})
        # sync toggle buttons if already built
        if hasattr(self, "btn_theme_dark"):
            self.btn_theme_dark.setEnabled(theme != "dark")
            self.btn_theme_light.setEnabled(theme != "light")
            self.lbl_theme.setText("当前：深色" if theme == "dark" else "当前：浅色")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("CentralRoot")
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_sidebar())

        main = QWidget()
        main.setObjectName("MainPane")
        ml = QVBoxLayout(main)
        ml.setContentsMargins(20, 16, 20, 12)
        ml.setSpacing(10)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        pt = QLabel("工作台")
        pt.setObjectName("PageTitle")
        ph = QLabel("账号 / 代理 / 路径 / 主题 均可在软件内完成，无需手改配置文件")
        ph.setObjectName("PageHint")
        titles.addWidget(pt)
        titles.addWidget(ph)
        head.addLayout(titles, 1)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(6)
        self.lbl_theme = QLabel("")
        self.lbl_theme.setObjectName("PageHint")
        self.btn_theme_dark = QPushButton("深色")
        self.btn_theme_dark.setObjectName("GhostBtn")
        self.btn_theme_dark.clicked.connect(lambda: self._apply_theme("dark"))
        self.btn_theme_light = QPushButton("浅色")
        self.btn_theme_light.setObjectName("GhostBtn")
        self.btn_theme_light.clicked.connect(lambda: self._apply_theme("light"))
        theme_row.addWidget(self.lbl_theme)
        theme_row.addWidget(self.btn_theme_dark)
        theme_row.addWidget(self.btn_theme_light)
        head.addLayout(theme_row)

        self.lbl_busy = QLabel("")
        self.lbl_busy.setObjectName("PageHint")
        head.addWidget(self.lbl_busy, 0, Qt.AlignRight | Qt.AlignVCenter)
        ml.addLayout(head)

        # init theme button states
        self._apply_theme(self.theme, persist=False)

        prog_row = QVBoxLayout()
        prog_row.setSpacing(4)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.setVisible(False)
        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("PageHint")
        self.lbl_progress.setVisible(False)
        prog_row.addWidget(self.progress)
        prog_row.addWidget(self.lbl_progress)
        ml.addLayout(prog_row)

        # 上：工作区 / 下：日志 —— 固定分区，不可拖拽拉伸
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_sync_tab(), "同步")
        self.tabs.addTab(self._build_account_tab(), "账号登录")
        self.tabs.addTab(self._build_settings_tab(), "设置")
        self.tabs.addTab(self._build_about_tab(), "关于")
        ml.addWidget(self.tabs, 1)

        log_wrap = QWidget()
        log_wrap.setObjectName("LogWrap")
        log_wrap.setFixedHeight(200)
        ll = QVBoxLayout(log_wrap)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        log_head = QHBoxLayout()
        log_title = QLabel("运行日志")
        log_title.setObjectName("SectionTitle")
        log_head.addWidget(log_title)
        log_head.addStretch(1)
        btn_clear = QPushButton("清空")
        btn_clear.setObjectName("GhostBtn")
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        log_head.addWidget(btn_clear)
        ll.addLayout(log_head)
        self.log_view = QTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        ll.addWidget(self.log_view, 1)
        ml.addWidget(log_wrap, 0)

        outer.addWidget(main, 1)

        self.setStatusBar(QStatusBar())
        self._set_status(f"数据目录: {self.root}")

    def _build_sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(256)
        side_l = QVBoxLayout(side)
        side_l.setContentsMargins(16, 18, 16, 16)
        side_l.setSpacing(10)

        brand = QLabel("Fanicon Archive")
        brand.setObjectName("BrandTitle")
        sub = QLabel("个人媒体归档 · 桌面版")
        sub.setObjectName("BrandSub")
        side_l.addWidget(brand)
        side_l.addWidget(sub)

        badge = QFrame()
        badge.setObjectName("UserBadge")
        bl = QVBoxLayout(badge)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(4)
        self.lbl_user = QLabel("未登录")
        self.lbl_user.setObjectName("UserName")
        self.lbl_user_meta = QLabel("请到「账号登录」填写信息")
        self.lbl_user_meta.setObjectName("UserMeta")
        self.lbl_user_meta.setWordWrap(True)
        self.lbl_session = QLabel("会话: 未知")
        self.lbl_session.setObjectName("UserMeta")
        self.lbl_session.setWordWrap(True)
        bl.addWidget(self.lbl_user)
        bl.addWidget(self.lbl_user_meta)
        bl.addWidget(self.lbl_session)
        side_l.addWidget(badge)

        # 侧栏仅保留核心操作
        self.btn_login = QPushButton("登录 / 刷新会话")
        self.btn_login.setObjectName("PrimaryBtn")
        self.btn_login.clicked.connect(lambda: self.on_login(force=False))
        side_l.addWidget(self.btn_login)

        self.btn_refresh_fc = QPushButton("拉取社区列表")
        self.btn_refresh_fc.clicked.connect(self.on_refresh_communities)
        side_l.addWidget(self.btn_refresh_fc)

        self.btn_sync = QPushButton("增量同步")
        self.btn_sync.setObjectName("SuccessBtn")
        self.btn_sync.clicked.connect(lambda: self.on_sync(full=False))
        side_l.addWidget(self.btn_sync)

        self.btn_sync_full = QPushButton("全量同步")
        self.btn_sync_full.clicked.connect(lambda: self.on_sync(full=True))
        side_l.addWidget(self.btn_sync_full)

        self.btn_stop = QPushButton("请求停止")
        self.btn_stop.setObjectName("DangerBtn")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.on_stop)
        side_l.addWidget(self.btn_stop)

        side_l.addSpacing(6)
        stats_box = QFrame()
        stats_box.setObjectName("StatCard")
        sg = QGridLayout(stats_box)
        sg.setContentsMargins(12, 12, 12, 12)
        sg.setHorizontalSpacing(14)
        sg.setVerticalSpacing(10)
        self.stat_labels: dict[str, QLabel] = {}
        for i, (key, title) in enumerate(
            [
                ("fanclubs", "社区"),
                ("cards", "帖子"),
                ("media_ok", "已下"),
                ("media_fail", "失败"),
                ("live_mp4", "直播mp4"),
                ("media_pending", "待下"),
            ]
        ):
            cell = QVBoxLayout()
            cell.setSpacing(2)
            t = QLabel(title)
            t.setObjectName("StatLabel")
            v = QLabel("—")
            v.setObjectName("StatValue")
            cell.addWidget(t)
            cell.addWidget(v)
            wrap = QWidget()
            wrap.setLayout(cell)
            sg.addWidget(wrap, i // 2, i % 2)
            self.stat_labels[key] = v
        side_l.addWidget(stats_box)

        self.lbl_last_sync = QLabel("上次同步: —")
        self.lbl_last_sync.setObjectName("UserMeta")
        self.lbl_last_sync.setWordWrap(True)
        side_l.addWidget(self.lbl_last_sync)

        side_l.addStretch(1)

        self.btn_open_media = QPushButton("打开媒体目录")
        self.btn_open_media.setObjectName("GhostBtn")
        self.btn_open_media.clicked.connect(self.on_open_media)
        side_l.addWidget(self.btn_open_media)

        self.btn_open_root = QPushButton("打开工具目录")
        self.btn_open_root.setObjectName("GhostBtn")
        self.btn_open_root.clicked.connect(self.on_open_root)
        side_l.addWidget(self.btn_open_root)

        self.btn_open_cfg = QPushButton("打开配置位置")
        self.btn_open_cfg.setObjectName("GhostBtn")
        self.btn_open_cfg.clicked.connect(self.on_open_cfg_dir)
        side_l.addWidget(self.btn_open_cfg)

        # 设置页单独使用的按钮（避免把侧栏控件 reparent 走）
        self.btn_fix_live = QPushButton("补拉直播 fix-live")
        self.btn_fix_live.clicked.connect(self.on_fix_live)
        return side

    def _build_sync_tab(self) -> QWidget:
        w = QWidget()
        w.setObjectName("TabInner")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 16, 14, 14)
        lay.setSpacing(12)

        opts = _card()
        opts.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        og = QVBoxLayout(opts)
        og.setContentsMargins(16, 12, 16, 12)
        og.setSpacing(8)
        og.addWidget(_section_title("本次同步范围"))
        og.addWidget(
            _hint("范围一行五个；时间线类型可细分。同步哪些社区以下方列表勾选为准。")
        )

        self.chk_timeline = QCheckBox("时间线")
        self.chk_group = QCheckBox("群聊")
        self.chk_talk = QCheckBox("Talk")
        self.chk_profiles = QCheckBox("头像/封面")
        self.chk_topics = QCheckBox("话题板")
        row = QHBoxLayout()
        row.setSpacing(18)
        for c in (
            self.chk_timeline,
            self.chk_group,
            self.chk_talk,
            self.chk_profiles,
            self.chk_topics,
        ):
            c.setChecked(True)
            c.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            row.addWidget(c)
        self.chk_topics.setChecked(False)
        row.addStretch(1)
        og.addLayout(row)

        # 时间线细分：保留图片/视频/直播/语音，不要「其他」
        og.addWidget(_hint("时间线内容类型（需勾选「时间线」）："))
        self.chk_tl_image = QCheckBox("图片")
        self.chk_tl_video = QCheckBox("视频")
        self.chk_tl_live = QCheckBox("直播回放")
        self.chk_tl_voice = QCheckBox("语音")
        trow = QHBoxLayout()
        trow.setSpacing(18)
        for c in (
            self.chk_tl_image,
            self.chk_tl_video,
            self.chk_tl_live,
            self.chk_tl_voice,
        ):
            c.setChecked(True)
            c.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            trow.addWidget(c)
        trow.addStretch(1)
        og.addLayout(trow)
        self.chk_timeline.toggled.connect(self._on_timeline_master_toggled)
        lay.addWidget(opts)

        head = QHBoxLayout()
        head.addWidget(_section_title("社区列表（勾选 = 参与同步）"))
        head.addStretch(1)
        self.btn_sel_all = QPushButton("全选")
        self.btn_sel_all.setObjectName("GhostBtn")
        self.btn_sel_all.clicked.connect(lambda: self._select_all_fc(True))
        self.btn_sel_none = QPushButton("全不选")
        self.btn_sel_none.setObjectName("GhostBtn")
        self.btn_sel_none.clicked.connect(lambda: self._select_all_fc(False))
        head.addWidget(self.btn_sel_all)
        head.addWidget(self.btn_sel_none)
        lay.addLayout(head)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["同步", "ID", "社区名", "本地上次"])
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setShowGrid(False)
        lay.addWidget(self.tbl, 1)

        lay.addWidget(
            _hint(
                "提示：列表勾选决定同步哪些社区。首次建议全量；之后用增量。"
                "登录请到「账号登录」。"
            )
        )
        return w

    def _build_account_tab(self) -> QWidget:
        """All login-related actions in-app — no hand-editing config required."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        inner.setObjectName("SettingsScrollInner")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(14, 16, 14, 20)
        lay.setSpacing(16)

        # --- password login ---
        card1 = _card()
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(18, 16, 18, 16)
        c1.setSpacing(12)
        c1.addWidget(_section_title("方式 A · 账号密码"))
        c1.addWidget(_hint("填写 Web 版 Fanicon ID / 邮箱 + 密码。点登录后自动写入 config.yaml 与 session.json。"))

        c1.addWidget(QLabel("Fanicon ID / 邮箱"))
        self.ed_id = QLineEdit()
        self.ed_id.setPlaceholderText("your_id_or_email")
        self.ed_id.setMinimumHeight(36)
        c1.addWidget(self.ed_id)

        c1.addWidget(QLabel("密码"))
        pw_row = QHBoxLayout()
        self.ed_pw = QLineEdit()
        self.ed_pw.setEchoMode(QLineEdit.Password)
        self.ed_pw.setPlaceholderText("密码不会显示在界面日志中")
        self.ed_pw.setMinimumHeight(36)
        self.btn_show_pw = QPushButton("显示")
        self.btn_show_pw.setObjectName("GhostBtn")
        self.btn_show_pw.setCheckable(True)
        self.btn_show_pw.toggled.connect(self._toggle_password)
        pw_row.addWidget(self.ed_pw, 1)
        pw_row.addWidget(self.btn_show_pw)
        c1.addLayout(pw_row)

        btn_row = QHBoxLayout()
        self.btn_login_save = QPushButton("保存并登录")
        self.btn_login_save.setObjectName("PrimaryBtn")
        self.btn_login_save.clicked.connect(lambda: self.on_login(force=False))
        self.btn_relogin = QPushButton("强制重新登录")
        self.btn_relogin.setObjectName("GhostBtn")
        self.btn_relogin.setToolTip("删除旧 session.json 后重新走密码/Cookie 登录")
        self.btn_relogin.clicked.connect(lambda: self.on_login(force=True))
        self.btn_clear_session = QPushButton("清除会话")
        self.btn_clear_session.setObjectName("DangerBtn")
        self.btn_clear_session.clicked.connect(self.on_clear_session)
        btn_row.addWidget(self.btn_login_save)
        btn_row.addWidget(self.btn_relogin)
        btn_row.addWidget(self.btn_clear_session)
        btn_row.addStretch(1)
        c1.addLayout(btn_row)
        lay.addWidget(card1)

        # --- cookies ---
        card2 = _card()
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(18, 16, 18, 16)
        c2.setSpacing(12)
        c2.addWidget(_section_title("方式 B · Cookie（推荐）"))
        c2.addWidget(
            _hint(
                "浏览器登录 fanicon.net 后，用扩展导出 Netscape cookies.txt 或 JSON。\n"
                "可「浏览导入」文件，或把内容粘贴到下方后点「保存 Cookie」。存在时优先用 Cookie。"
            )
        )

        c2.addWidget(QLabel("Cookie 文件路径（相对工具目录或绝对路径）"))
        cookie_row = QHBoxLayout()
        self.ed_cookies = QLineEdit()
        self.ed_cookies.setPlaceholderText("./cookies.txt")
        self.ed_cookies.setMinimumHeight(36)
        btn_cookie_browse = QPushButton("浏览导入…")
        btn_cookie_browse.setObjectName("GhostBtn")
        btn_cookie_browse.clicked.connect(self._browse_cookies)
        btn_cookie_open = QPushButton("打开所在目录")
        btn_cookie_open.setObjectName("GhostBtn")
        btn_cookie_open.clicked.connect(self._open_cookies_dir)
        cookie_row.addWidget(self.ed_cookies, 1)
        cookie_row.addWidget(btn_cookie_browse)
        cookie_row.addWidget(btn_cookie_open)
        c2.addLayout(cookie_row)

        c2.addWidget(QLabel("粘贴 Cookie 内容（Netscape 文本或 JSON）"))
        self.ed_cookie_paste = QTextEdit()
        self.ed_cookie_paste.setPlaceholderText(
            "# Netscape HTTP Cookie File\n"
            "或 JSON：[{\"name\":\"...\",\"value\":\"...\",\"domain\":\"fanicon.net\"}, ...]"
        )
        self.ed_cookie_paste.setMinimumHeight(140)
        self.ed_cookie_paste.setAcceptRichText(False)
        c2.addWidget(self.ed_cookie_paste)

        cookie_btns = QHBoxLayout()
        self.btn_save_cookie_paste = QPushButton("保存粘贴内容为 Cookie 文件")
        self.btn_save_cookie_paste.setObjectName("PrimaryBtn")
        self.btn_save_cookie_paste.clicked.connect(self.on_save_cookie_paste)
        self.btn_login_cookie = QPushButton("用 Cookie 登录")
        self.btn_login_cookie.setObjectName("SuccessBtn")
        self.btn_login_cookie.clicked.connect(self.on_login_with_cookie)
        self.btn_clear_cookie_paste = QPushButton("清空粘贴框")
        self.btn_clear_cookie_paste.setObjectName("GhostBtn")
        self.btn_clear_cookie_paste.clicked.connect(self.ed_cookie_paste.clear)
        cookie_btns.addWidget(self.btn_save_cookie_paste)
        cookie_btns.addWidget(self.btn_login_cookie)
        cookie_btns.addWidget(self.btn_clear_cookie_paste)
        cookie_btns.addStretch(1)
        c2.addLayout(cookie_btns)
        lay.addWidget(card2)

        # --- session status ---
        card3 = _card()
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(18, 16, 18, 16)
        c3.setSpacing(10)
        c3.addWidget(_section_title("本地会话文件"))
        self.lbl_session_detail = QLabel("")
        self.lbl_session_detail.setObjectName("PathValue")
        self.lbl_session_detail.setWordWrap(True)
        self.lbl_session_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c3.addWidget(self.lbl_session_detail)
        c3.addWidget(
            _hint(
                "session.json 由登录成功后自动生成。换电脑时不要分享该文件。"
                "路径始终位于「工具/exe 所在目录」，搬家整夹即可。"
            )
        )
        sess_btns = QHBoxLayout()
        btn_open_sess = QPushButton("打开会话所在目录")
        btn_open_sess.setObjectName("GhostBtn")
        btn_open_sess.clicked.connect(self.on_open_root)
        btn_refresh_sess = QPushButton("刷新状态")
        btn_refresh_sess.setObjectName("GhostBtn")
        btn_refresh_sess.clicked.connect(self._refresh_session_labels)
        sess_btns.addWidget(btn_open_sess)
        sess_btns.addWidget(btn_refresh_sess)
        sess_btns.addStretch(1)
        c3.addLayout(sess_btns)
        lay.addWidget(card3)

        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _build_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        inner.setObjectName("SettingsScrollInner")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(14, 16, 14, 20)
        lay.setSpacing(16)

        # appearance
        card_t = _card()
        ct = QVBoxLayout(card_t)
        ct.setContentsMargins(18, 16, 18, 16)
        ct.setSpacing(12)
        ct.addWidget(_section_title("外观"))
        ct.addWidget(_hint("主题保存在工具目录 gui_prefs.json，与账号配置分开。"))
        thr = QHBoxLayout()
        self.btn_set_dark = QPushButton("使用深色主题")
        self.btn_set_dark.setObjectName("GhostBtn")
        self.btn_set_dark.clicked.connect(lambda: self._apply_theme("dark"))
        self.btn_set_light = QPushButton("使用浅色主题")
        self.btn_set_light.setObjectName("GhostBtn")
        self.btn_set_light.clicked.connect(lambda: self._apply_theme("light"))
        thr.addWidget(self.btn_set_dark)
        thr.addWidget(self.btn_set_light)
        thr.addStretch(1)
        ct.addLayout(thr)
        lay.addWidget(card_t)

        # proxy
        card_p = _card()
        cp = QVBoxLayout(card_p)
        cp.setContentsMargins(18, 16, 18, 16)
        cp.setSpacing(12)
        cp.addWidget(_section_title("代理分流"))
        cp.addWidget(
            _hint(
                "大流量（图片 / 直播）建议直连，只让 API 走梯子，避免把代理流量打光。"
                "国内若接口不通，打开「启用代理」并勾选 API。"
            )
        )
        self.chk_proxy = QCheckBox("启用代理")
        cp.addWidget(self.chk_proxy)
        cp.addWidget(QLabel("代理 URL"))
        self.ed_proxy = QLineEdit()
        self.ed_proxy.setPlaceholderText("http://127.0.0.1:7890")
        self.ed_proxy.setMinimumHeight(36)
        cp.addWidget(self.ed_proxy)
        prow = QHBoxLayout()
        prow.setSpacing(18)
        self.chk_px_api = QCheckBox("API 走代理")
        self.chk_px_media = QCheckBox("图片媒体走代理")
        self.chk_px_live = QCheckBox("直播回放走代理")
        prow.addWidget(self.chk_px_api)
        prow.addWidget(self.chk_px_media)
        prow.addWidget(self.chk_px_live)
        prow.addStretch(1)
        cp.addLayout(prow)
        lay.addWidget(card_p)

        # paths
        card_path = _card()
        cpath = QVBoxLayout(card_path)
        cpath.setContentsMargins(18, 16, 18, 16)
        cpath.setSpacing(12)
        cpath.addWidget(_section_title("路径"))
        cpath.addWidget(
            _hint(
                "默认都相对「工具/exe 所在目录」。把整个文件夹拷到别的盘，路径会自动跟着变，"
                "无需改盘符。也可点浏览选绝对路径。"
            )
        )

        cpath.addWidget(QLabel("媒体目录 media_dir"))
        media_row = QHBoxLayout()
        self.ed_media = QLineEdit()
        self.ed_media.setPlaceholderText("./media")
        self.ed_media.setMinimumHeight(36)
        btn_media = QPushButton("浏览…")
        btn_media.setObjectName("GhostBtn")
        btn_media.clicked.connect(self._browse_media_dir)
        btn_media_open = QPushButton("打开")
        btn_media_open.setObjectName("GhostBtn")
        btn_media_open.clicked.connect(self.on_open_media)
        media_row.addWidget(self.ed_media, 1)
        media_row.addWidget(btn_media)
        media_row.addWidget(btn_media_open)
        cpath.addLayout(media_row)

        cpath.addWidget(QLabel("数据库 db_path"))
        db_row = QHBoxLayout()
        self.ed_db = QLineEdit()
        self.ed_db.setPlaceholderText("./sqlite.db")
        self.ed_db.setMinimumHeight(36)
        btn_db = QPushButton("浏览…")
        btn_db.setObjectName("GhostBtn")
        btn_db.clicked.connect(self._browse_db)
        db_row.addWidget(self.ed_db, 1)
        db_row.addWidget(btn_db)
        cpath.addLayout(db_row)

        cpath.addWidget(QLabel("ffmpeg 可执行文件（直播回放需要）"))
        ff_row = QHBoxLayout()
        self.ed_ffmpeg = QLineEdit()
        self.ed_ffmpeg.setPlaceholderText("留空则自动在 PATH 查找")
        self.ed_ffmpeg.setMinimumHeight(36)
        btn_ff = QPushButton("浏览…")
        btn_ff.setObjectName("GhostBtn")
        btn_ff.clicked.connect(self._browse_ffmpeg)
        btn_ff_which = QPushButton("检测 PATH")
        btn_ff_which.setObjectName("GhostBtn")
        btn_ff_which.clicked.connect(self._detect_ffmpeg)
        ff_row.addWidget(self.ed_ffmpeg, 1)
        ff_row.addWidget(btn_ff)
        ff_row.addWidget(btn_ff_which)
        cpath.addLayout(ff_row)

        self.lbl_root_path = QLabel("")
        self.lbl_root_path.setObjectName("PathValue")
        self.lbl_root_path.setWordWrap(True)
        self.lbl_root_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cpath.addWidget(self.lbl_root_path)
        lay.addWidget(card_path)

        # download
        card_d = _card()
        cd = QVBoxLayout(card_d)
        cd.setContentsMargins(18, 16, 18, 16)
        cd.setSpacing(12)
        cd.addWidget(_section_title("下载并发"))
        cd.addWidget(_hint("图片并发可高一些；直播 ffmpeg 建议 1～3，太高容易抢带宽。"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("图片 workers"), 0, 0)
        self.sp_workers = QSpinBox()
        self.sp_workers.setRange(1, 64)
        grid.addWidget(_make_stepper(self.sp_workers), 0, 1)
        grid.addWidget(QLabel("直播 live_workers"), 1, 0)
        self.sp_live_workers = QSpinBox()
        self.sp_live_workers.setRange(1, 8)
        grid.addWidget(_make_stepper(self.sp_live_workers), 1, 1)
        grid.setColumnStretch(2, 1)
        cd.addLayout(grid)
        lay.addWidget(card_d)

        # default sync
        card_s = _card()
        cs = QVBoxLayout(card_s)
        cs.setContentsMargins(18, 16, 18, 16)
        cs.setSpacing(12)
        cs.addWidget(_section_title("默认同步范围"))
        cs.addWidget(_hint("保存后作为新开任务的默认勾选（同步页仍可临时改）。"))
        srow = QHBoxLayout()
        srow.setSpacing(16)
        self.chk_def_timeline = QCheckBox("时间线")
        self.chk_def_group = QCheckBox("群聊")
        self.chk_def_talk = QCheckBox("Talk")
        self.chk_def_profiles = QCheckBox("资料图")
        self.chk_def_topics = QCheckBox("话题板")
        for c in (
            self.chk_def_timeline,
            self.chk_def_group,
            self.chk_def_talk,
            self.chk_def_profiles,
            self.chk_def_topics,
        ):
            srow.addWidget(c)
        srow.addStretch(1)
        cs.addLayout(srow)
        cs.addWidget(_hint("时间线默认类型："))
        srow2 = QHBoxLayout()
        srow2.setSpacing(16)
        self.chk_def_tl_image = QCheckBox("图片")
        self.chk_def_tl_video = QCheckBox("视频")
        self.chk_def_tl_live = QCheckBox("直播回放")
        self.chk_def_tl_voice = QCheckBox("语音")
        self.chk_def_tl_other = QCheckBox("其他")
        for c in (
            self.chk_def_tl_image,
            self.chk_def_tl_video,
            self.chk_def_tl_live,
            self.chk_def_tl_voice,
            self.chk_def_tl_other,
        ):
            c.setChecked(True)
            srow2.addWidget(c)
        srow2.addStretch(1)
        cs.addLayout(srow2)
        lay.addWidget(card_s)

        # tools / folders
        card_tools = _card()
        cto = QVBoxLayout(card_tools)
        cto.setContentsMargins(18, 16, 18, 16)
        cto.setSpacing(12)
        cto.addWidget(_section_title("目录与工具"))
        cto.addWidget(
            _hint(
                "同步时已自动把直播 HLS 收成 mp4。仅当个别失败/漏下时，才需要「补拉直播」。"
            )
        )
        tbtns = QHBoxLayout()
        # 设置页用独立按钮，不挪动侧栏上的同名按钮
        for text, slot in (
            ("打开媒体目录", self.on_open_media),
            ("打开工具目录", self.on_open_root),
            ("打开配置位置", self.on_open_cfg_dir),
            ("打开日志目录", self.on_open_logs),
        ):
            b = QPushButton(text)
            b.setObjectName("GhostBtn")
            b.clicked.connect(slot)
            tbtns.addWidget(b)
        tbtns.addStretch(1)
        cto.addLayout(tbtns)
        self.btn_fix_live.setObjectName("GhostBtn")
        cto.addWidget(self.btn_fix_live)
        lay.addWidget(card_tools)

        # actions
        act = QHBoxLayout()
        act.addStretch(1)
        self.btn_reload_cfg = QPushButton("从文件重新加载")
        self.btn_reload_cfg.setObjectName("GhostBtn")
        self.btn_reload_cfg.clicked.connect(self._load_cfg_into_ui)
        self.btn_save_cfg = QPushButton("保存全部设置")
        self.btn_save_cfg.setObjectName("PrimaryBtn")
        self.btn_save_cfg.clicked.connect(self.on_save_settings)
        act.addWidget(self.btn_reload_cfg)
        act.addWidget(self.btn_save_cfg)
        lay.addLayout(act)

        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _build_about_tab(self) -> QWidget:
        w = QWidget()
        w.setObjectName("TabInner")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 18, 16, 16)
        lay.setSpacing(14)

        card = _card()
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

        card2 = _card()
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(20, 18, 20, 18)
        c2.setSpacing(10)
        c2.addWidget(_section_title("数据路径"))

        self.lbl_about_root = QLabel("")
        self.lbl_about_root.setObjectName("PathValue")
        self.lbl_about_root.setWordWrap(True)
        self.lbl_about_root.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c2.addWidget(self.lbl_about_root)

        self.lbl_about_cfg = QLabel("")
        self.lbl_about_cfg.setObjectName("PathValue")
        self.lbl_about_cfg.setWordWrap(True)
        self.lbl_about_cfg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c2.addWidget(self.lbl_about_cfg)

        row = QHBoxLayout()
        b1 = QPushButton("复制数据目录路径")
        b1.setObjectName("GhostBtn")
        b1.clicked.connect(lambda: self._copy_text(str(self.root)))
        b2 = QPushButton("打开数据目录")
        b2.setObjectName("GhostBtn")
        b2.clicked.connect(self.on_open_root)
        b3 = QPushButton("刷新显示")
        b3.setObjectName("GhostBtn")
        b3.clicked.connect(self._refresh_about_paths)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(b3)
        row.addStretch(1)
        c2.addLayout(row)

        lay.addWidget(card2)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ logging / cfg
    def _setup_logging(self) -> None:
        self._log_emitter = LogEmitter()
        self.session_log_path = make_session_log_path(self.root)
        install_qt_logging(
            self._log_emitter,
            level=logging.INFO,
            log_file=self.session_log_path,
        )
        self._log_emitter.message.connect(self._append_log)
        log.info("session log file: %s", self.session_log_path)
        self._set_status(f"日志: {self.session_log_path.name}")

    @Slot(str, str)
    def _append_log(self, level: str, text: str) -> None:
        colors = LOG_COLORS.get(self.theme) or LOG_COLORS["dark"]
        color = colors.get(level, colors["default"])
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.log_view.moveCursor(QTextCursor.End)
        self.log_view.insertHtml(f'<span style="color:{color}">{safe}</span><br>')
        self.log_view.moveCursor(QTextCursor.End)

    def _rel_display(self, path: Path | str | None, default: str = "") -> str:
        if not path:
            return default
        p = Path(path)
        try:
            return str(p.resolve().relative_to(self.root.resolve())).replace("\\", "/")
        except Exception:
            return str(p)

    def _load_cfg_into_ui(self) -> None:
        try:
            self.cfg = load_config(self.cfg_path, root=self.root)
        except Exception as e:
            QMessageBox.critical(self, "配置错误", str(e))
            return

        self.ed_id.setText(str(self.cfg.get("fanicon_id") or ""))
        self.ed_pw.setText(str(self.cfg.get("password") or ""))
        cookies = self.cfg.get("cookies_path")
        self.ed_cookies.setText(self._rel_display(cookies, "") if cookies else "")

        px = self.cfg.get("proxy") or {}
        self.chk_proxy.setChecked(bool(px.get("enabled")))
        self.ed_proxy.setText(str(px.get("url") or ""))
        self.chk_px_api.setChecked(bool(px.get("for_api", True)))
        self.chk_px_media.setChecked(bool(px.get("for_media", False)))
        self.chk_px_live.setChecked(bool(px.get("for_live", False)))

        self.ed_media.setText(self._rel_display(self.cfg.get("media_dir"), "media"))
        self.ed_db.setText(self._rel_display(self.cfg.get("db_path"), "sqlite.db"))
        self.ed_ffmpeg.setText(str(self.cfg.get("ffmpeg_path") or ""))

        dl = self.cfg.get("download") or {}
        self.sp_workers.setValue(int(dl.get("workers") or 8))
        self.sp_live_workers.setValue(int(dl.get("live_workers") or 2))

        syn = self.cfg.get("sync") or {}
        self.chk_def_timeline.setChecked(bool(syn.get("timeline", True)))
        self.chk_def_group.setChecked(bool(syn.get("group_chat", True)))
        self.chk_def_talk.setChecked(bool(syn.get("talk", True)))
        self.chk_def_profiles.setChecked(bool(syn.get("profiles", True)))
        self.chk_def_topics.setChecked(bool(syn.get("topics", False)))

        self.chk_def_tl_image.setChecked(bool(syn.get("timeline_image", True)))
        self.chk_def_tl_video.setChecked(bool(syn.get("timeline_video", True)))
        self.chk_def_tl_live.setChecked(bool(syn.get("timeline_live", True)))
        self.chk_def_tl_voice.setChecked(bool(syn.get("timeline_voice", True)))
        self.chk_def_tl_other.setChecked(bool(syn.get("timeline_other", True)))

        self.chk_timeline.setChecked(self.chk_def_timeline.isChecked())
        self.chk_group.setChecked(self.chk_def_group.isChecked())
        self.chk_talk.setChecked(self.chk_def_talk.isChecked())
        self.chk_profiles.setChecked(self.chk_def_profiles.isChecked())
        self.chk_topics.setChecked(self.chk_def_topics.isChecked())
        self.chk_tl_image.setChecked(self.chk_def_tl_image.isChecked())
        self.chk_tl_video.setChecked(self.chk_def_tl_video.isChecked())
        self.chk_tl_live.setChecked(self.chk_def_tl_live.isChecked())
        self.chk_tl_voice.setChecked(self.chk_def_tl_voice.isChecked())
        self._on_timeline_master_toggled(self.chk_timeline.isChecked())

        self._refresh_session_labels()
        self._refresh_about_paths()
        self.lbl_root_path.setText(f"当前工具根目录：{self.root}")
        self._set_status(f"已加载配置: {self.cfg_path}")
        log.info("config loaded: %s", self.cfg_path)

    def _resolve_user_path(self, text: str, default_rel: str) -> Path:
        raw = (text or "").strip() or default_rel
        p = Path(raw)
        return p if p.is_absolute() else (self.root / p).resolve()

    def _ui_to_cfg(self) -> dict[str, Any]:
        cfg = load_config(self.cfg_path, root=self.root)
        cfg["fanicon_id"] = self.ed_id.text().strip()
        cfg["password"] = self.ed_pw.text()

        cookies = self.ed_cookies.text().strip()
        if cookies:
            cfg["cookies_path"] = self._resolve_user_path(cookies, "cookies.txt")
        else:
            cfg["cookies_path"] = None

        cfg["proxy"] = {
            "enabled": self.chk_proxy.isChecked(),
            "url": self.ed_proxy.text().strip(),
            "for_api": self.chk_px_api.isChecked(),
            "for_media": self.chk_px_media.isChecked(),
            "for_live": self.chk_px_live.isChecked(),
        }

        cfg["media_dir"] = self._resolve_user_path(self.ed_media.text(), "media")
        cfg["db_path"] = self._resolve_user_path(self.ed_db.text(), "sqlite.db")
        cfg["ffmpeg_path"] = self.ed_ffmpeg.text().strip()
        cfg["download"]["workers"] = int(self.sp_workers.value())
        cfg["download"]["live_workers"] = int(self.sp_live_workers.value())
        cfg["sync"] = {
            "timeline": self.chk_def_timeline.isChecked(),
            "timeline_image": self.chk_def_tl_image.isChecked(),
            "timeline_video": self.chk_def_tl_video.isChecked(),
            "timeline_live": self.chk_def_tl_live.isChecked(),
            "timeline_voice": self.chk_def_tl_voice.isChecked(),
            "timeline_other": self.chk_def_tl_other.isChecked(),
            "group_chat": self.chk_def_group.isChecked(),
            "talk": self.chk_def_talk.isChecked(),
            "profiles": self.chk_def_profiles.isChecked(),
            "topics": self.chk_def_topics.isChecked(),
        }
        cfg["_root"] = self.root
        cfg["_config_path"] = self.cfg_path
        # keep session next to root by default
        if not cfg.get("session_path"):
            cfg["session_path"] = (self.root / "session.json").resolve()
        self.cfg = cfg
        return cfg

    def _cfg_for_job(self) -> dict[str, Any]:
        cfg = self._ui_to_cfg()
        cfg["sync"] = {
            "timeline": self.chk_timeline.isChecked(),
            "timeline_image": self.chk_tl_image.isChecked(),
            "timeline_video": self.chk_tl_video.isChecked(),
            "timeline_live": self.chk_tl_live.isChecked(),
            "timeline_voice": self.chk_tl_voice.isChecked(),
            # 同步页不提供「其他」；始终关闭，避免拉入 OGP 等杂项
            "timeline_other": False,
            "group_chat": self.chk_group.isChecked(),
            "talk": self.chk_talk.isChecked(),
            "profiles": self.chk_profiles.isChecked(),
            "topics": self.chk_topics.isChecked(),
        }
        return cfg

    def _on_timeline_master_toggled(self, checked: bool) -> None:
        for c in (
            self.chk_tl_image,
            self.chk_tl_video,
            self.chk_tl_live,
            self.chk_tl_voice,
        ):
            c.setEnabled(bool(checked))

    def _persist_cfg(self) -> dict[str, Any]:
        cfg = self._ui_to_cfg()
        save_config(cfg, self.cfg_path)
        self.cfg = load_config(self.cfg_path, root=self.root)
        return self.cfg

    def _refresh_session_labels(self) -> None:
        sess = self.root / "session.json"
        cookies_txt = self.ed_cookies.text().strip()
        cookie_path = (
            self._resolve_user_path(cookies_txt, "cookies.txt") if cookies_txt else self.root / "cookies.txt"
        )
        parts = []
        if sess.exists():
            try:
                mtime = dt.datetime.fromtimestamp(sess.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                size = sess.stat().st_size
                parts.append(f"session.json 存在 · {mtime} · {size} bytes")
                self.lbl_session.setText(f"会话: 有 ({mtime})")
            except Exception:
                parts.append("session.json 存在")
                self.lbl_session.setText("会话: 有")
        else:
            parts.append("session.json 不存在（登录后生成）")
            self.lbl_session.setText("会话: 无")
        if cookie_path.exists():
            parts.append(f"Cookie 文件: {cookie_path}")
        else:
            parts.append(f"Cookie 文件尚不存在: {cookie_path}")
        parts.append(f"配置: {self.cfg_path}")
        self.lbl_session_detail.setText("\n".join(parts))

    def _refresh_about_paths(self) -> None:
        mode = "打包 exe" if getattr(sys, "frozen", False) else "源码运行"
        self.lbl_about_root.setText(f"数据目录（{mode}）：\n{self.root}")
        self.lbl_about_cfg.setText(f"配置文件：\n{self.cfg_path}")
        if hasattr(self, "lbl_root_path"):
            self.lbl_root_path.setText(f"当前工具根目录：{self.root}")

    def _copy_text(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self._set_status("已复制到剪贴板")

    # ------------------------------------------------------------------ table
    def _fill_communities(
        self,
        rows: list[dict[str, Any]],
        *,
        local_map: dict[int, dict] | None = None,
    ) -> None:
        local_map = local_map or {}
        by_id: dict[int, dict[str, Any]] = {}
        for r in rows:
            by_id[int(r["id"])] = dict(r)
        for lid, info in local_map.items():
            if lid not in by_id:
                by_id[lid] = {"id": lid, "name": info.get("name") or str(lid)}
            by_id[lid]["synced_at"] = info.get("synced_at")

        self._communities = sorted(by_id.values(), key=lambda x: (x.get("name") or "").lower())
        self.tbl.setRowCount(0)
        for r in self._communities:
            row = self.tbl.rowCount()
            self.tbl.insertRow(row)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked)
            self.tbl.setItem(row, 0, chk)
            self.tbl.setItem(row, 1, QTableWidgetItem(str(r["id"])))
            self.tbl.setItem(row, 2, QTableWidgetItem(str(r.get("name") or "")))
            ts = r.get("synced_at")
            if ts:
                try:
                    text = dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    text = str(ts)
            else:
                text = "—"
            self.tbl.setItem(row, 3, QTableWidgetItem(text))

    def _selected_fanclub_ids(self) -> list[int]:
        ids: list[int] = []
        for row in range(self.tbl.rowCount()):
            it = self.tbl.item(row, 0)
            if it and it.checkState() == Qt.Checked:
                id_item = self.tbl.item(row, 1)
                if id_item:
                    ids.append(int(id_item.text()))
        return ids

    def _select_all_fc(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for row in range(self.tbl.rowCount()):
            it = self.tbl.item(row, 0)
            if it:
                it.setCheckState(state)

    # ------------------------------------------------------------------ busy
    def _set_status(self, text: str) -> None:
        self.statusBar().showMessage(text)

    def _set_busy(self, busy: bool, label: str = "") -> None:
        self._busy = busy
        self.progress.setVisible(busy)
        self.lbl_progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setFormat("%p%")
            self.lbl_progress.setText(label or "处理中…")
        else:
            self.progress.setValue(0)
            self.lbl_progress.setText("")
        self.lbl_busy.setText(label if busy else "")
        for b in (
            self.btn_login,
            self.btn_refresh_fc,
            self.btn_sync,
            self.btn_sync_full,
            self.btn_fix_live,
            self.btn_save_cfg,
            self.btn_login_save,
            self.btn_relogin,
            self.btn_login_cookie,
            self.btn_save_cookie_paste,
            self.btn_clear_session,
        ):
            b.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)

    def _worker_running(self) -> bool:
        w = self._worker
        if w is None:
            return False
        try:
            return bool(w.isRunning())
        except RuntimeError:
            self._worker = None
            return False

    def _clear_worker(self, worker: BaseWorker | None = None) -> None:
        if worker is None or self._worker is worker:
            self._worker = None

    def _bind_worker(self, worker: BaseWorker, *, on_ok, busy_label: str) -> None:
        if self._worker_running():
            QMessageBox.warning(self, "忙碌中", "已有任务在运行，请等待结束或请求停止。")
            worker.deleteLater()
            return
        self._worker = worker
        self._set_busy(True, busy_label)
        worker.status.connect(lambda s: self._set_status(s))
        worker.progress.connect(self._on_worker_progress)
        worker.ok.connect(on_ok)
        worker.fail.connect(self._on_worker_fail)

        def _done() -> None:
            self._set_busy(False)
            self._clear_worker(worker)
            worker.deleteLater()

        worker.finished.connect(_done)
        worker.start()

    @Slot(int, str, object)
    def _on_worker_progress(self, percent: int, message: str, payload: object) -> None:
        self.progress.setVisible(True)
        self.lbl_progress.setVisible(True)
        self.progress.setRange(0, 100)
        pct = max(0, min(100, int(percent)))
        self.progress.setValue(pct)
        detail = ""
        if isinstance(payload, dict):
            jd, jt = payload.get("job_done"), payload.get("job_total")
            if jt is not None and int(jt or 0) > 0 and jd is not None:
                detail = f"  {jd}/{jt}"
                self.progress.setFormat(f"{pct}%  ({jd}/{jt})")
            else:
                self.progress.setFormat(f"{pct}%")
        else:
            self.progress.setFormat(f"{pct}%")
        if message:
            self.lbl_progress.setText(message + detail if detail and detail.strip() not in message else message)
            self.lbl_busy.setText(message)

    @Slot(str)
    def _on_worker_fail(self, msg: str) -> None:
        self._set_status(f"失败: {msg}")
        log.error("%s", msg)
        self._refresh_session_labels()
        QMessageBox.warning(self, "任务失败", msg)

    def _update_stats(self, stats: dict[str, Any]) -> None:
        for k, lbl in self.stat_labels.items():
            v = stats.get(k)
            lbl.setText("—" if v is None else str(v))

    def _format_last_sync(self, ts: Any, mode: Any) -> str:
        if not ts:
            return "上次同步: —"
        try:
            t = dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            t = str(ts)
        m = f" · {mode}" if mode else ""
        return f"上次同步: {t}{m}"

    # ------------------------------------------------------------------ actions
    @Slot(bool)
    def _toggle_password(self, show: bool) -> None:
        self.ed_pw.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)
        self.btn_show_pw.setText("隐藏" if show else "显示")

    @Slot()
    def on_save_settings(self) -> None:
        try:
            self._persist_cfg()
            self._load_cfg_into_ui()
            self._set_status(f"设置已保存: {self.cfg_path}")
            log.info("settings saved: %s", self.cfg_path)
            QMessageBox.information(self, "已保存", f"配置已写入\n{self.cfg_path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def on_login(self, force: bool = False) -> None:
        try:
            cfg = self._persist_cfg()
            cfg["sync"] = self._cfg_for_job()["sync"]
        except Exception as e:
            QMessageBox.warning(self, "配置", f"保存配置失败: {e}")
            return
        # basic validation
        cookies = cfg.get("cookies_path")
        has_cookie = bool(cookies and Path(cookies).exists())
        has_pw = bool(cfg.get("fanicon_id") and cfg.get("password"))
        has_session = Path(cfg["session_path"]).exists() and not force
        if not (has_cookie or has_pw or has_session):
            QMessageBox.information(
                self,
                "缺少登录信息",
                "请填写账号密码，或导入/粘贴 Cookie 后再登录。\n"
                "（也可先保留已有 session.json 点「登录 / 刷新会话」。）",
            )
            self.tabs.setCurrentIndex(1)
            return
        w = LoginWorker(cfg, force=force)
        self._bind_worker(
            w,
            on_ok=self._on_login_ok,
            busy_label="强制登录中…" if force else "登录中…",
        )

    @Slot()
    def on_login_with_cookie(self) -> None:
        # if paste box has content, save first
        paste = self.ed_cookie_paste.toPlainText().strip()
        if paste:
            try:
                self._write_cookie_file(paste)
            except Exception as e:
                QMessageBox.warning(self, "Cookie", str(e))
                return
        self.on_login(force=True)

    def _write_cookie_file(self, text: str) -> Path:
        rel = self.ed_cookies.text().strip() or "./cookies.txt"
        path = self._resolve_user_path(rel, "cookies.txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip() + "\n", encoding="utf-8")
        try:
            self.ed_cookies.setText(str(path.relative_to(self.root)).replace("\\", "/"))
        except Exception:
            self.ed_cookies.setText(str(path))
        self._persist_cfg()
        self._refresh_session_labels()
        log.info("cookie file written: %s (%s bytes)", path, path.stat().st_size)
        return path

    @Slot()
    def on_save_cookie_paste(self) -> None:
        text = self.ed_cookie_paste.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "Cookie", "粘贴框是空的。")
            return
        try:
            path = self._write_cookie_file(text)
            QMessageBox.information(self, "已保存", f"Cookie 已写入\n{path}\n\n可点「用 Cookie 登录」。")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    @Slot()
    def on_clear_session(self) -> None:
        sess = Path(self.cfg.get("session_path") or (self.root / "session.json"))
        if not sess.exists():
            QMessageBox.information(self, "会话", "没有 session.json。")
            self._refresh_session_labels()
            return
        r = QMessageBox.question(
            self,
            "清除会话",
            f"确定删除？\n{sess}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        try:
            sess.unlink()
            self.lbl_user.setText("未登录")
            self.lbl_user_meta.setText("会话已清除，请重新登录")
            self._refresh_session_labels()
            self._set_status("会话已清除")
            log.info("session removed: %s", sess)
        except Exception as e:
            QMessageBox.warning(self, "失败", str(e))

    @Slot(object)
    def _on_login_ok(self, me: object) -> None:
        user = me if isinstance(me, dict) else {}
        name = user.get("name") or "已登录"
        uid = user.get("id")
        email = user.get("email") or ""
        self.lbl_user.setText(str(name))
        self.lbl_user_meta.setText(f"id={uid}" + (f" · {email}" if email else ""))
        self._refresh_session_labels()
        self._set_status(f"登录成功: {name}")
        self.on_refresh_communities()

    @Slot()
    def on_refresh_communities(self) -> None:
        try:
            cfg = self._persist_cfg()
            cfg["sync"] = self._cfg_for_job()["sync"]
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return
        w = CommunitiesWorker(cfg)
        self._bind_worker(w, on_ok=self._on_communities_ok, busy_label="拉取社区…")

    @Slot(object)
    def _on_communities_ok(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        me = data.get("me") or {}
        if me:
            self.lbl_user.setText(str(me.get("name") or "已登录"))
            self.lbl_user_meta.setText(
                f"id={me.get('id')}" + (f" · {me.get('email')}" if me.get("email") else "")
            )
        rows = data.get("communities") or []
        self._fill_communities(rows)
        self._set_status(f"社区 {len(rows)} 个")
        self._refresh_session_labels()
        self.refresh_local_status()

    @Slot()
    def refresh_local_status(self) -> None:
        if self._busy:
            return
        sw = self._status_worker
        if sw is not None:
            try:
                if sw.isRunning():
                    return
            except RuntimeError:
                self._status_worker = None
        try:
            cfg = load_config(self.cfg_path, root=self.root)
            self.cfg = cfg
        except Exception:
            return
        w = StatusWorker(cfg)
        self._status_worker = w
        w.ok.connect(self._on_status_ok)
        w.fail.connect(lambda m: log.warning("status: %s", m))

        def _done() -> None:
            if self._status_worker is w:
                self._status_worker = None
            w.deleteLater()

        w.finished.connect(_done)
        w.start()

    @Slot(object)
    def _on_status_ok(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        stats = data.get("stats") or {}
        self._update_stats(stats)
        self.lbl_last_sync.setText(
            self._format_last_sync(data.get("last_sync_at"), data.get("last_sync_mode"))
        )
        user = data.get("user")
        if isinstance(user, dict) and user.get("name") and self.lbl_user.text() == "未登录":
            self.lbl_user.setText(str(user.get("name")))
            self.lbl_user_meta.setText(f"id={user.get('id')} · 来自本地库")

        local_map = {
            int(f["id"]): f for f in (data.get("fanclubs") or []) if f.get("id") is not None
        }
        if self.tbl.rowCount() == 0 and local_map:
            self._fill_communities([], local_map=local_map)
        else:
            for row in range(self.tbl.rowCount()):
                id_item = self.tbl.item(row, 1)
                if not id_item:
                    continue
                fid = int(id_item.text())
                info = local_map.get(fid)
                if not info:
                    continue
                ts = info.get("synced_at")
                if ts:
                    try:
                        text = dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
                    except Exception:
                        text = str(ts)
                    self.tbl.setItem(row, 3, QTableWidgetItem(text))
        self._refresh_session_labels()

    @Slot()
    def on_sync(self, full: bool = False) -> None:
        try:
            cfg = self._persist_cfg()
            cfg["sync"] = self._cfg_for_job()["sync"]
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return

        # 始终以社区列表勾选为准
        fids = self._selected_fanclub_ids()
        if self.tbl.rowCount() == 0:
            QMessageBox.information(
                self, "社区", "还没有社区列表，请先「拉取社区列表」。"
            )
            return
        if not fids:
            QMessageBox.information(
                self, "社区", "请至少在社区列表中勾选一个要同步的社区。"
            )
            return
        cfg["fanclub_ids"] = fids

        mode = "全量" if full else "增量"
        if full:
            r = QMessageBox.question(
                self,
                "全量同步",
                f"将对勾选的 {len(fids)} 个社区做全量重扫，耗时更长。确定开始？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if r != QMessageBox.Yes:
                return

        w = SyncWorker(cfg, full=full, fanclub_ids=fids)
        self._bind_worker(w, on_ok=self._on_sync_ok, busy_label=f"{mode}同步中…")

    @Slot(object)
    def _on_sync_ok(self, stats: object) -> None:
        if isinstance(stats, dict) and stats.get("cancelled"):
            self.progress.setValue(0)
            self.lbl_progress.setText("已取消")
            self._set_status("已取消")
            self.refresh_local_status()
            return
        if isinstance(stats, dict):
            self._update_stats(stats)
        self.progress.setValue(100)
        self._set_status("同步完成")
        log.info("sync ok: %s", stats)
        self.refresh_local_status()
        QMessageBox.information(self, "完成", "同步已完成。详情见日志。")

    @Slot()
    def on_fix_live(self) -> None:
        try:
            cfg = self._persist_cfg()
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return
        w = FixLiveWorker(cfg, force=False)
        self._bind_worker(w, on_ok=self._on_fix_live_ok, busy_label="fix-live…")

    @Slot(object)
    def _on_fix_live_ok(self, stats: object) -> None:
        if isinstance(stats, dict) and stats.get("cancelled"):
            self.progress.setValue(0)
            self.lbl_progress.setText("已取消")
            self._set_status("已取消")
            self.refresh_local_status()
            return
        if isinstance(stats, dict):
            self._update_stats(stats)
        self._set_status("fix-live 完成")
        self.refresh_local_status()
        QMessageBox.information(self, "完成", "直播修复完成。")

    @Slot()
    def on_stop(self) -> None:
        if not self._worker_running():
            return
        w = self._worker
        if w is not None:
            try:
                w.request_cancel()
            except RuntimeError:
                return
        self._set_status("正在停止…")
        self.lbl_progress.setText("正在停止…")
        self.btn_stop.setEnabled(False)
        QTimer.singleShot(8000, self._force_clear_busy_if_stuck)

    def _force_clear_busy_if_stuck(self) -> None:
        if not self._busy:
            return
        if self._worker_running():
            log.warning("stop timeout: worker still running, UI stays busy until thread ends")
            self._set_status("仍在收尾，请稍候…")
            return
        self._set_busy(False)
        self._set_status("已停止")

    @Slot()
    def on_open_media(self) -> None:
        try:
            media = self._resolve_user_path(self.ed_media.text(), "media")
            _open_path(media)
        except Exception as e:
            QMessageBox.warning(self, "打开失败", str(e))

    @Slot()
    def on_open_root(self) -> None:
        _open_path(self.root)

    @Slot()
    def on_open_cfg_dir(self) -> None:
        _open_path(self.cfg_path.parent)

    @Slot()
    def on_open_logs(self) -> None:
        logs = self.root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        _open_path(logs)

    def _browse_cookies(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 cookies 文件（将复制到工具目录）",
            str(self.root),
            "Cookie / Text (*.txt *.json);;All (*.*)",
        )
        if not path:
            return
        src = Path(path)
        # copy into tool root as cookies.txt unless already inside
        try:
            src.resolve().relative_to(self.root.resolve())
            dest = src.resolve()
            self.ed_cookies.setText(str(dest.relative_to(self.root)).replace("\\", "/"))
        except Exception:
            dest_name = "cookies.txt"
            if src.suffix.lower() == ".json":
                dest_name = "cookies.json"
            dest = self.root / dest_name
            try:
                shutil.copy2(src, dest)
            except Exception as e:
                QMessageBox.warning(self, "导入失败", str(e))
                return
            self.ed_cookies.setText(dest_name)
            # also load into paste box for visibility
            try:
                self.ed_cookie_paste.setPlainText(dest.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                pass
        try:
            self._persist_cfg()
        except Exception:
            pass
        self._refresh_session_labels()
        self._set_status(f"Cookie 已就绪: {self.ed_cookies.text()}")

    def _open_cookies_dir(self) -> None:
        raw = self.ed_cookies.text().strip()
        p = self._resolve_user_path(raw, "cookies.txt") if raw else self.root / "cookies.txt"
        _open_path(p.parent if p.suffix else p)

    def _browse_media_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择媒体目录", str(self.root))
        if path:
            try:
                self.ed_media.setText(str(Path(path).resolve().relative_to(self.root)).replace("\\", "/"))
            except Exception:
                self.ed_media.setText(path)

    def _browse_db(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "选择数据库文件",
            str(self.root / "sqlite.db"),
            "SQLite (*.db);;All (*.*)",
        )
        if path:
            try:
                self.ed_db.setText(str(Path(path).resolve().relative_to(self.root)).replace("\\", "/"))
            except Exception:
                self.ed_db.setText(path)

    def _browse_ffmpeg(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 ffmpeg.exe",
            str(self.root),
            "Executable (*.exe);;All (*.*)",
        )
        if path:
            self.ed_ffmpeg.setText(path)

    def _detect_ffmpeg(self) -> None:
        found = shutil.which("ffmpeg")
        if found:
            self.ed_ffmpeg.setText(found)
            self._set_status(f"找到 ffmpeg: {found}")
            QMessageBox.information(self, "ffmpeg", f"已填入：\n{found}")
        else:
            QMessageBox.information(
                self,
                "ffmpeg",
                "PATH 中未找到 ffmpeg。\n请安装后重试，或点浏览选择 ffmpeg.exe。",
            )

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker_running():
            r = QMessageBox.question(
                self,
                "任务进行中",
                "仍有后台任务在运行，确定退出？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if r != QMessageBox.Yes:
                event.ignore()
                return
            w = self._worker
            if w is not None:
                try:
                    w.request_cancel()
                    w.wait(1500)
                except RuntimeError:
                    pass
            self._worker = None
        event.accept()
