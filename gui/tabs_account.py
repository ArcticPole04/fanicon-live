"""Account / login tab builder for MainWindow."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .widgets import make_card, make_hint, make_section_title


class _AccountPage(QScrollArea):
    """Read the available width, not the widths of the cards we are moving."""

    def __init__(self) -> None:
        super().__init__()
        self.methods = QBoxLayout(QBoxLayout.TopToBottom)
        self.methods.setSpacing(16)

    def resizeEvent(self, event) -> None:  # noqa: N802
        direction = QBoxLayout.LeftToRight if self.width() >= 1080 else QBoxLayout.TopToBottom
        if direction != self.methods.direction():
            self.methods.setDirection(direction)
        super().resizeEvent(event)


def build_account_tab(win) -> QWidget:
    """All login-related actions in-app — no hand-editing config required."""
    scroll = _AccountPage()
    scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    inner = QWidget()
    inner.setObjectName("SettingsScrollInner")
    inner.setMaximumWidth(1180)
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(14, 16, 14, 20)
    lay.setSpacing(16)

    # --- password login ---
    card1 = make_card()
    c1 = QVBoxLayout(card1)
    c1.setContentsMargins(18, 16, 18, 16)
    c1.setSpacing(12)
    c1.addWidget(make_section_title("方式 A · 账号密码"))
    c1.addWidget(make_hint("填写 Web 版 Fanicon ID / 邮箱 + 密码。点登录后自动写入 config.yaml 与 session.json。"))

    c1.addWidget(QLabel("Fanicon ID / 邮箱"))
    win.ed_id = QLineEdit()
    win.ed_id.setPlaceholderText("your_id_or_email")
    win.ed_id.setMinimumHeight(36)
    c1.addWidget(win.ed_id)

    c1.addWidget(QLabel("密码"))
    pw_row = QHBoxLayout()
    win.ed_pw = QLineEdit()
    win.ed_pw.setEchoMode(QLineEdit.Password)
    win.ed_pw.setPlaceholderText("密码不会显示在界面日志中")
    win.ed_pw.setMinimumHeight(36)
    win.btn_show_pw = QPushButton("显示")
    win.btn_show_pw.setObjectName("GhostBtn")
    win.btn_show_pw.setCheckable(True)
    win.btn_show_pw.toggled.connect(win._toggle_password)
    pw_row.addWidget(win.ed_pw, 1)
    pw_row.addWidget(win.btn_show_pw)
    c1.addLayout(pw_row)

    btn_row = QHBoxLayout()
    win.btn_login_save = QPushButton("保存并登录")
    win.btn_login_save.setObjectName("PrimaryBtn")
    win.btn_login_save.clicked.connect(lambda: win.on_login(force=False))
    win.btn_relogin = QPushButton("强制重新登录")
    win.btn_relogin.setObjectName("GhostBtn")
    win.btn_relogin.setToolTip("删除旧 session.json 后重新走密码/Cookie 登录")
    win.btn_relogin.clicked.connect(lambda: win.on_login(force=True))
    win.btn_clear_session = QPushButton("清除会话")
    win.btn_clear_session.setObjectName("DangerBtn")
    win.btn_clear_session.clicked.connect(win.on_clear_session)
    btn_row.addWidget(win.btn_login_save)
    btn_row.addWidget(win.btn_relogin)
    btn_row.addWidget(win.btn_clear_session)
    btn_row.addStretch(1)
    c1.addLayout(btn_row)
    scroll.methods.addWidget(card1, 1, Qt.AlignTop)

    # --- cookies ---
    card2 = make_card()
    c2 = QVBoxLayout(card2)
    c2.setContentsMargins(18, 16, 18, 16)
    c2.setSpacing(12)
    c2.addWidget(make_section_title("方式 B · Cookie（推荐）"))
    c2.addWidget(
        make_hint(
            "浏览器登录 fanicon.net 后，用扩展导出 Netscape cookies.txt 或 JSON。\n"
            "可「浏览导入」文件，或把内容粘贴到下方后点「保存 Cookie」。存在时优先用 Cookie。"
        )
    )

    c2.addWidget(QLabel("Cookie 文件路径（相对工具目录或绝对路径）"))
    cookie_row = QHBoxLayout()
    win.ed_cookies = QLineEdit()
    win.ed_cookies.setPlaceholderText("./cookies.txt")
    win.ed_cookies.setMinimumHeight(36)
    btn_cookie_browse = QPushButton("浏览导入…")
    btn_cookie_browse.setObjectName("GhostBtn")
    btn_cookie_browse.clicked.connect(win._browse_cookies)
    btn_cookie_open = QPushButton("打开所在目录")
    btn_cookie_open.setObjectName("GhostBtn")
    btn_cookie_open.clicked.connect(win._open_cookies_dir)
    cookie_row.addWidget(win.ed_cookies, 1)
    cookie_row.addWidget(btn_cookie_browse)
    cookie_row.addWidget(btn_cookie_open)
    c2.addLayout(cookie_row)

    c2.addWidget(QLabel("粘贴 Cookie 内容（Netscape 文本或 JSON）"))
    win.ed_cookie_paste = QTextEdit()
    win.ed_cookie_paste.setObjectName("CookiePaste")
    win.ed_cookie_paste.setAccessibleName("粘贴 Cookie 内容")
    win.ed_cookie_paste.setPlaceholderText(
        "# Netscape HTTP Cookie File\n"
        '或 JSON：[{"name":"...","value":"...","domain":"fanicon.net"}, ...]'
    )
    win.ed_cookie_paste.setMinimumHeight(120)
    win.ed_cookie_paste.setMaximumHeight(148)
    win.ed_cookie_paste.setAcceptRichText(False)
    c2.addWidget(win.ed_cookie_paste)

    cookie_btns = QHBoxLayout()
    win.btn_save_cookie_paste = QPushButton("保存 Cookie 文件")
    win.btn_save_cookie_paste.setObjectName("GhostBtn")
    win.btn_save_cookie_paste.clicked.connect(win.on_save_cookie_paste)
    win.btn_login_cookie = QPushButton("用 Cookie 登录")
    win.btn_login_cookie.setObjectName("PrimaryBtn")
    win.btn_login_cookie.clicked.connect(win.on_login_with_cookie)
    win.btn_clear_cookie_paste = QPushButton("清空粘贴框")
    win.btn_clear_cookie_paste.setObjectName("GhostBtn")
    win.btn_clear_cookie_paste.clicked.connect(win.ed_cookie_paste.clear)
    cookie_btns.addWidget(win.btn_save_cookie_paste)
    cookie_btns.addWidget(win.btn_login_cookie)
    cookie_btns.addWidget(win.btn_clear_cookie_paste)
    cookie_btns.addStretch(1)
    c2.addLayout(cookie_btns)
    scroll.methods.addWidget(card2, 1, Qt.AlignTop)

    # --- session status ---
    card3 = make_card()
    c3 = QVBoxLayout(card3)
    c3.setContentsMargins(18, 16, 18, 16)
    c3.setSpacing(10)
    state = QHBoxLayout()
    state.addWidget(make_section_title("会话管理"))
    state.addStretch(1)
    win.btn_login = QPushButton(" 登录 / 刷新会话")
    win.btn_login.setToolTip("使用当前配置登录或刷新会话")
    win.btn_login.clicked.connect(lambda: win.on_login(force=False))
    state.addWidget(win.btn_login)
    c3.addLayout(state)
    win.lbl_session_detail = QLabel("")
    win.lbl_session_detail.setObjectName("PathValue")
    win.lbl_session_detail.setWordWrap(True)
    win.lbl_session_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    win.lbl_session_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
    c3.addWidget(win.lbl_session_detail)
    c3.addWidget(
        make_hint(
            "session.json 由登录成功后自动生成。换电脑时不要分享该文件。"
            "路径始终位于「工具/exe 所在目录」，搬家整夹即可。"
        )
    )
    sess_btns = QHBoxLayout()
    btn_open_sess = QPushButton("打开会话所在目录")
    btn_open_sess.setObjectName("GhostBtn")
    btn_open_sess.clicked.connect(win.on_open_root)
    btn_refresh_sess = QPushButton("刷新状态")
    btn_refresh_sess.setObjectName("GhostBtn")
    btn_refresh_sess.clicked.connect(win._refresh_session_labels)
    sess_btns.addWidget(btn_open_sess)
    sess_btns.addWidget(btn_refresh_sess)
    sess_btns.addStretch(1)
    c3.addLayout(sess_btns)
    lay.addWidget(card3)
    lay.addLayout(scroll.methods)
    lay.addStretch(1)
    scroll.setWidget(inner)
    return scroll
