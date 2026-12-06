from __future__ import annotations

import datetime as dt
import logging
import shutil
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStatusBar,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.client import ApiError, is_auth_error
from fanicon_archive.config import load_config, save_config

from .archive_tab import ArchiveTab
from .icons import ensure_theme_icons
from .live_tab import LiveTab
from .logging_bridge import (
    DEFAULT_KEEP_SESSIONS,
    DEFAULT_MAX_MB,
    LogEmitter,
    install_qt_logging,
    make_session_log_path,
    prune_session_logs,
)
from .paths import app_root, ensure_config_file
from .prefs import load_prefs, save_prefs
from .recent_tab import RecentSyncTab
from .scheduler import AutoSyncScheduler
from .single_instance import WakeServer
from .styles import LOG_COLORS, stylesheet_for
from .tabs_about import build_about_tab
from .tabs_account import build_account_tab
from .workers import retain_orphan_worker
from .tabs_settings import build_settings_tab
from .tabs_sync import build_sync_tab
from .tray import TrayController, make_app_icon
from .widgets import open_path as _open_path
from .workers import (
    BaseWorker,
    CommunitiesWorker,
    ExportArchiveWorker,
    FixLiveWorker,
    LoginWorker,
    MergeLiveWorker,
    ProxyTestWorker,
    RetryFailedWorker,
    StatusWorker,
    SyncWorker,
)

log = logging.getLogger("fanicon.gui")
# Keep live ProxyTestWorker QThreads alive until their OS thread exits even if
# MainWindow is closed during a slow socket connect (prevents Qt abort).
_ACTIVE_PROBE_WORKERS: set[ProxyTestWorker] = set()

# 日志面板行数上限（约等于 8 小时连续同步的量）。超出后 Qt 自动丢弃最旧的行。
LOG_VIEW_MAX_BLOCKS = 5000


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
        self._proxy_worker: ProxyTestWorker | None = None
        self._next_after_worker: Any = None
        self._communities: list[dict[str, Any]] = []
        self._busy = False
        self._force_quit = False
        self._shutting_down = False
        self._was_maximized = False
        self._current_sync_auto = False
        self._sync_before_media_ok: int | None = None
        self._last_progress_pct: int = 0
        # refresh_local_status() bails out while a job is running. The job's ok
        # handler always runs *while* busy is still True (see _bind_worker), so
        # without this flag the post-sync refresh would be dropped for good and
        # "上次同步" would stay at "—" until the user pulled communities again.
        self._refresh_pending = False
        self.session_log_path: Path | None = None
        self._icon_cache = self.root / ".gui_icons"

        self.setWindowIcon(make_app_icon("idle"))
        self._build_ui()
        self._setup_logging()

        self.tray = TrayController(self)
        self.scheduler = AutoSyncScheduler(
            self,
            is_busy_fn=self._worker_running,
            is_recording_fn=lambda: bool(hasattr(self, "live_tab") and self.live_tab.has_active_recording()),
        )
        self.scheduler.trigger_sync.connect(lambda: self.on_sync(full=False, auto=True))
        self.scheduler.state_changed.connect(self._on_scheduler_state_changed)

        self._wake_server = WakeServer(self)
        self._wake_server.activated.connect(self.restore_from_tray)
        self._wake_server.start(self.root)

        self._load_cfg_into_ui()
        self._load_prefs_into_ui()
        self._refresh_about_paths()
        self._refresh_tray_state()
        QTimer.singleShot(100, self.refresh_local_status)

    # ------------------------------------------------------------------ theme
    def _sync_theme_buttons(self) -> None:
        if hasattr(self, "btn_theme_dark"):
            self.btn_theme_dark.setChecked(self.theme == "dark")
            self.btn_theme_light.setChecked(self.theme == "light")
            self.lbl_theme.setText("主题")

    def _apply_theme(self, theme: str, *, persist: bool = True) -> None:
        theme = "light" if str(theme).lower() == "light" else "dark"
        self.theme = theme
        icons = ensure_theme_icons(self._icon_cache, theme=theme)
        ss = stylesheet_for(theme, icons)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(ss)
        else:
            self.setStyleSheet(ss)
        if persist:
            self.prefs["theme"] = theme
            save_prefs(self.root, {"theme": theme})
        self._sync_theme_buttons()
        rt = getattr(self, "recent_tab", None)
        if rt is not None and getattr(rt, "_rows", None):
            rt._render_items()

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
        self.lbl_theme = QLabel("主题")
        self.lbl_theme.setObjectName("PageHint")
        self.btn_theme_dark = QPushButton("深色")
        self.btn_theme_dark.setObjectName("PillBtn")
        self.btn_theme_dark.setCheckable(True)
        self.btn_theme_dark.clicked.connect(lambda: self._apply_theme("dark"))
        self.btn_theme_light = QPushButton("浅色")
        self.btn_theme_light.setObjectName("PillBtn")
        self.btn_theme_light.setCheckable(True)
        self.btn_theme_light.clicked.connect(lambda: self._apply_theme("light"))
        theme_row.addWidget(self.lbl_theme)
        theme_row.addWidget(self.btn_theme_dark)
        theme_row.addWidget(self.btn_theme_light)
        head.addLayout(theme_row)

        self.lbl_busy = QLabel("")
        self.lbl_busy.setObjectName("PageHint")
        head.addWidget(self.lbl_busy, 0, Qt.AlignRight | Qt.AlignVCenter)
        ml.addLayout(head)

        # init theme button states; apply QSS only if gui.app.run() didn't already
        app = QApplication.instance()
        if app is None or not app.styleSheet():
            self._apply_theme(self.theme, persist=False)
        else:
            self._sync_theme_buttons()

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
        self.recent_tab = RecentSyncTab(self)
        self.tabs.addTab(self.recent_tab, "最近同步")
        self.live_tab = LiveTab(self)
        self.tabs.addTab(self.live_tab, "直播录制")
        self.archive_tab = ArchiveTab(self)
        self.tabs.addTab(self.archive_tab, "归档与导出")
        self.tabs.addTab(self._build_account_tab(), "账号登录")
        self.tabs.addTab(self._build_settings_tab(), "设置")
        self.tabs.addTab(self._build_about_tab(), "关于")
        ml.addWidget(self.tabs, 1)

        self._log_wrap = QWidget()
        self._log_wrap.setObjectName("LogWrap")
        self._log_wrap.setFixedHeight(168)
        self._log_collapsed = False
        ll = QVBoxLayout(self._log_wrap)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        log_head = QHBoxLayout()
        log_head.setSpacing(6)
        log_title = QLabel("运行日志")
        log_title.setObjectName("SectionTitle")
        log_head.addWidget(log_title)
        log_head.addStretch(1)
        self.btn_toggle_log = QPushButton("折叠")
        self.btn_toggle_log.setObjectName("PillBtn")
        self.btn_toggle_log.clicked.connect(self._toggle_log_panel)
        log_head.addWidget(self.btn_toggle_log)
        btn_clear = QPushButton("清空")
        btn_clear.setObjectName("PillBtn")
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        log_head.addWidget(btn_clear)
        ll.addLayout(log_head)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        # A long watch session emits a line per download; without a cap the
        # document (and its re-layout cost) grows forever.
        self.log_view.setMaximumBlockCount(LOG_VIEW_MAX_BLOCKS)
        ll.addWidget(self.log_view, 1)
        ml.addWidget(self._log_wrap, 0)

        outer.addWidget(main, 1)

        self.setStatusBar(QStatusBar())
        self._set_status(f"数据目录: {self.root}")

    def _toggle_log_panel(self) -> None:
        self._log_collapsed = not self._log_collapsed
        self.log_view.setVisible(not self._log_collapsed)
        self._log_wrap.setFixedHeight(34 if self._log_collapsed else 168)
        self.btn_toggle_log.setText("展开" if self._log_collapsed else "折叠")

    def _build_sidebar(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("SidebarScroll")
        scroll.setFixedWidth(256)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        side = QFrame()
        side.setObjectName("Sidebar")
        side_l = QVBoxLayout(side)
        side_l.setContentsMargins(14, 14, 14, 14)
        side_l.setSpacing(8)

        brand = QLabel("Fanicon Archive")
        brand.setObjectName("BrandTitle")
        sub = QLabel("个人媒体归档 · 桌面版")
        sub.setObjectName("BrandSub")
        side_l.addWidget(brand)
        side_l.addWidget(sub)

        badge = QFrame()
        badge.setObjectName("UserBadge")
        bl = QVBoxLayout(badge)
        bl.setContentsMargins(10, 10, 10, 10)
        bl.setSpacing(3)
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

        side_l.addSpacing(4)
        stats_box = QFrame()
        stats_box.setObjectName("StatCard")
        stats_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        sg = QGridLayout(stats_box)
        sg.setContentsMargins(10, 8, 10, 8)
        sg.setHorizontalSpacing(10)
        sg.setVerticalSpacing(6)
        self.stat_labels: dict[str, QLabel] = {}
        for i, (key, title) in enumerate(
            [
                ("fanclubs", "社区"),
                ("cards", "帖子"),
                ("messages", "消息"),
                ("media_ok", "已下"),
                ("live_mp4", "直播"),
                ("media_pending", "待下"),
                ("media_fail", "失败"),
                ("media_skip", "跳过"),
            ]
        ):
            cell = QHBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(4)
            t = QLabel(title)
            t.setObjectName("StatLabel")
            v = QLabel("—")
            v.setObjectName("StatValue")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            cell.addWidget(t)
            cell.addStretch(1)
            cell.addWidget(v)
            wrap = QWidget()
            wrap.setMinimumHeight(20)
            wrap.setLayout(cell)
            sg.addWidget(wrap, i // 2, i % 2)
            self.stat_labels[key] = v
        side_l.addWidget(stats_box)

        self.lbl_last_sync = QLabel("上次同步: —")
        self.lbl_last_sync.setObjectName("UserMeta")
        self.lbl_last_sync.setWordWrap(True)
        side_l.addWidget(self.lbl_last_sync)

        self.lbl_next_auto_sync = QLabel("")
        self.lbl_next_auto_sync.setObjectName("UserMeta")
        self.lbl_next_auto_sync.setWordWrap(True)
        self.lbl_next_auto_sync.setVisible(False)
        side_l.addWidget(self.lbl_next_auto_sync)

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
        scroll.setWidget(side)
        return scroll

    def _build_sync_tab(self) -> QWidget:
        return build_sync_tab(self)

    def _build_account_tab(self) -> QWidget:
        return build_account_tab(self)

    def _build_settings_tab(self) -> QWidget:
        return build_settings_tab(self)

    def _build_about_tab(self) -> QWidget:
        return build_about_tab(self)

    # ------------------------------------------------------------------ logging / cfg
    def _setup_logging(self) -> None:
        self._log_emitter = LogEmitter()
        self.session_log_path = make_session_log_path(self.root)

        # `self.cfg` is still empty here (_load_cfg_into_ui runs a few lines
        # later), so read the file directly for the retention policy.
        try:
            log_cfg = dict((load_config(self.cfg_path, root=self.root) or {}).get("logging") or {})
        except Exception:  # noqa: BLE001 - a broken config must not block logging
            log_cfg = {}
        keep = int(log_cfg.get("keep_sessions") or DEFAULT_KEEP_SESSIONS)
        raw_max_mb = log_cfg.get("max_mb")
        max_mb = DEFAULT_MAX_MB if (raw_max_mb is None or raw_max_mb == "") else max(0, int(raw_max_mb))

        # Prune before creating the new file, so "how many sessions exist" is not
        # off by the one being written right now.
        removed = prune_session_logs(self.root, keep=keep)

        install_qt_logging(
            self._log_emitter,
            level=logging.INFO,
            log_file=self.session_log_path,
            max_mb=max_mb,
        )
        self._log_emitter.message.connect(self._append_log)
        if removed:
            log.info("pruned %s stale session log(s)", len(removed))
        log.info("session log file: %s", self.session_log_path)
        self._set_status(f"日志: {self.session_log_path.name}")

    @Slot(str, str)
    def _append_log(self, level: str, text: str) -> None:
        colors = LOG_COLORS.get(self.theme) or LOG_COLORS["dark"]
        color = colors.get(level, colors["default"])
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        sb = self.log_view.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 2
        self.log_view.appendHtml(f'<span style="color:{color}">{safe}</span>')
        if at_bottom:
            sb.setValue(sb.maximum())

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
        self.sp_workers.setValue(int(dl.get("workers") or 4))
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

        live = self.cfg.get("live") or {}
        self.sp_live_poll.setValue(int(live.get("poll_seconds") or 30))
        self.sp_live_pages.setValue(int(live.get("page_limit") or 1))
        self.sp_live_seg.setValue(int(live.get("segment_seconds") or 10))
        self.chk_live_auto.setChecked(bool(live.get("auto_record", True)))
        ntf = self.cfg.get("notify") or {}
        self.chk_live_toast.setChecked(bool(ntf.get("toast", True)))
        self.ed_webhook.setText(str(ntf.get("webhook_url") or ""))
        chat = str(ntf.get("webhook_chat_id") or "")
        self.chk_webhook_telegram.setChecked(bool(chat))
        self.ed_webhook_chat.setText(chat)
        self.ed_webhook_chat.setEnabled(bool(chat))

        logc = self.cfg.get("logging") or {}
        self.sp_log_keep.setValue(int(logc.get("keep_sessions") or DEFAULT_KEEP_SESSIONS))
        raw_mb = logc.get("max_mb")
        self.sp_log_mb.setValue(DEFAULT_MAX_MB if (raw_mb is None or raw_mb == "") else max(0, int(raw_mb)))

        asyn = self.cfg.get("auto_sync") or {}
        if hasattr(self, "chk_auto_sync"):
            self.chk_auto_sync.setChecked(bool(asyn.get("enabled", False)))
            self.sp_auto_sync_min.setValue(max(15, min(1440, int(asyn.get("interval_minutes") or 120))))
            self.chk_auto_sync_pause_rec.setChecked(bool(asyn.get("pause_when_recording", True)))
            self.chk_auto_sync_notify.setChecked(bool(asyn.get("notify_on_new", True)))
        self._apply_auto_sync_cfg()

        self.chk_timeline.setChecked(self.chk_def_timeline.isChecked())
        self.chk_group.setChecked(self.chk_def_group.isChecked())
        self.chk_talk.setChecked(self.chk_def_talk.isChecked())
        self.chk_profiles.setChecked(self.chk_def_profiles.isChecked())
        if hasattr(self, "live_tab"):
            self.live_tab.sync_from_cfg(self.cfg)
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
        cfg["live"] = {
            "poll_seconds": int(self.sp_live_poll.value()),
            "page_limit": int(self.sp_live_pages.value()),
            "auto_record": self.chk_live_auto.isChecked(),
            "segment_seconds": int(self.sp_live_seg.value()),
            # 页面上不暴露；保留文件名里的既有值
            "max_bytes": int((cfg.get("live") or {}).get("max_bytes") or 0),
            "max_record_seconds": int((cfg.get("live") or {}).get("max_record_seconds") or 0),
        }
        tg = self.chk_webhook_telegram.isChecked()
        url = self.ed_webhook.text().strip()
        cfg["notify"] = {
            "toast": self.chk_live_toast.isChecked(),
            "webhook_url": url,
            "webhook_token": str((cfg.get("notify") or {}).get("webhook_token") or ""),
            "webhook_chat_id": self.ed_webhook_chat.text().strip() if tg else "",
        }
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
        # 日志保留策略在设置页可改；页面未暴露 keep_sessions/max_mb 时沿用文件里的值。
        prev_log = cfg.get("logging") or {}
        prev_mb = prev_log.get("max_mb")
        cfg["logging"] = {
            "keep_sessions": int(getattr(self, "sp_log_keep", None).value())
            if getattr(self, "sp_log_keep", None) is not None
            else int(prev_log.get("keep_sessions") or DEFAULT_KEEP_SESSIONS),
            "max_mb": int(getattr(self, "sp_log_mb", None).value())
            if getattr(self, "sp_log_mb", None) is not None
            else (DEFAULT_MAX_MB if (prev_mb is None or prev_mb == "") else max(0, int(prev_mb))),
        }
        prev_as = cfg.get("auto_sync") or {}
        if hasattr(self, "chk_auto_sync"):
            cfg["auto_sync"] = {
                "enabled": self.chk_auto_sync.isChecked(),
                "interval_minutes": max(15, min(1440, int(self.sp_auto_sync_min.value()))),
                "pause_when_recording": self.chk_auto_sync_pause_rec.isChecked(),
                "notify_on_new": self.chk_auto_sync_notify.isChecked(),
            }
        else:
            cfg["auto_sync"] = dict(prev_as)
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
            "timeline_other": self.chk_def_tl_other.isChecked(),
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

    def _on_webhook_mode_toggled(self, checked: bool) -> None:
        self.ed_webhook_chat.setEnabled(bool(checked))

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
        # Remember what the user had ticked before the table is rebuilt; the
        # refresh used to reset every row to Checked, silently discarding the
        # selection that limits which communities get synced.
        prev: dict[int, bool] = {}
        for r in range(self.tbl.rowCount()):
            it = self.tbl.item(r, 0)
            id_it = self.tbl.item(r, 1)
            if it is not None and id_it is not None:
                try:
                    prev[int(id_it.text())] = it.checkState() == Qt.Checked
                except ValueError:
                    pass
        saved = {int(x) for x in (self.cfg.get("fanclub_ids") or [])}
        self.tbl.setRowCount(0)
        for r in self._communities:
            row = self.tbl.rowCount()
            self.tbl.insertRow(row)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            rid = int(r["id"])
            if rid in prev:
                state = Qt.Checked if prev[rid] else Qt.Unchecked
            elif saved:
                state = Qt.Checked if rid in saved else Qt.Unchecked
            else:
                state = Qt.Checked
            chk.setCheckState(state)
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
    def _focus_tab(self, title: str) -> bool:
        """Switch to a tab by label, so inserting a tab cannot misroute the user.

        The "no credentials" prompt used a hardcoded index 1, which pointed at
        「直播录制」 while telling the user to go fill in an account.
        """
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == title:
                self.tabs.setCurrentIndex(i)
                return True
        self.tabs.setCurrentIndex(0)
        return False

    def _set_status(self, text: str) -> None:
        self.statusBar().showMessage(text)

    def _set_busy(self, busy: bool, label: str = "") -> None:
        was_busy = self._busy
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
        if hasattr(self, "recent_tab"):
            self.recent_tab.set_busy(busy)
        if hasattr(self, "live_tab"):
            self.live_tab._sync_merge_btn()
        if hasattr(self, "archive_tab"):
            self.archive_tab.set_busy(busy)
        # Leaving the busy state is the only moment a deferred refresh may run:
        # during the job every call was swallowed by the guard above.
        if was_busy and not busy and self._refresh_pending:
            self._refresh_pending = False
            QTimer.singleShot(0, self.refresh_local_status)
        self._refresh_tray_state()
        self._on_scheduler_state_changed()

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
        self._next_after_worker = None
        self._set_busy(True, busy_label)
        worker.status.connect(lambda s: self._set_status(s))
        worker.progress.connect(self._on_worker_progress)
        worker.ok.connect(on_ok)
        worker.fail.connect(self._on_worker_fail)

        def _done() -> None:
            self._set_busy(False)
            self._clear_worker(worker)
            worker.deleteLater()
            nxt = self._next_after_worker
            if nxt is not None:
                self._next_after_worker = None
                QTimer.singleShot(0, nxt)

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
        self._last_progress_pct = pct
        if self._busy:
            self._refresh_tray_state()

    @Slot(str)
    def _on_worker_fail(self, msg: str) -> None:
        was_auto = self._current_sync_auto
        self._current_sync_auto = False
        self._sync_before_media_ok = None
        self._set_status(f"失败: {msg}")
        log.error("%s", msg)
        self._refresh_session_labels()
        if was_auto:
            low = msg.lower()
            if is_auth_error(ApiError(msg)) or "401" in low or "unauthorized" in low:
                if hasattr(self, "scheduler") and self.scheduler.pause_for_auth():
                    if hasattr(self, "tray"):
                        self.tray.notify(
                            "定时同步已暂停",
                            "登录会话已过期，请打开主窗口重新登录。",
                            warning=True,
                        )
            self._refresh_tray_state()
            return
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
        # Syncer stores the raw mode token ("full"/"incremental"); showing it
        # as-is put an English word inside an otherwise Chinese line.
        label = {"full": "全量", "incremental": "增量"}.get(str(mode or "").lower(), str(mode or ""))
        m = f" · {label}" if label else ""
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
            self._save_tray_prefs()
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
            self._focus_tab("账号登录")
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
        if hasattr(self, "scheduler"):
            self.scheduler.note_auth_recovered()
        self._refresh_tray_state()
        # LoginWorker.ok fires before LoginWorker.finished; wait until the
        # worker has fully exited before starting CommunitiesWorker so
        # _bind_worker never hits a spurious "busy" race.
        self._next_after_worker = self.on_refresh_communities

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
            # A job is running, but its own ok handler asked for a refresh (a
            # sync just wrote last_sync_at). Remember it and run it on finish.
            self._refresh_pending = True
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
        if hasattr(self, "archive_tab"):
            self.archive_tab.refresh_fanclubs()

    @Slot()
    def on_sync(self, full: bool = False, *, auto: bool = False) -> None:
        if auto:
            if self._worker_running():
                return
            try:
                cfg = load_config(self.cfg_path, root=self.root)
            except Exception as e:  # noqa: BLE001
                log.warning("auto sync skipped (invalid config): %s", e)
                return
            fids = (
                self._selected_fanclub_ids()
                if self.tbl.rowCount() > 0
                else [int(x) for x in (cfg.get("fanclub_ids") or [])]
            )
            if not fids:
                log.warning("auto sync skipped: no fanclub selected")
                return
            cookies = cfg.get("cookies_path")
            has_cookie = bool(cookies and Path(cookies).exists())
            has_pw = bool(cfg.get("fanicon_id") and cfg.get("password"))
            has_session = Path(cfg["session_path"]).exists()
            if not (has_cookie or has_pw or has_session):
                log.warning("auto sync skipped: missing login credentials/session")
                return
            cfg["fanclub_ids"] = fids
            try:
                raw_ok = self.stat_labels["media_ok"].text().strip()
                self._sync_before_media_ok = int(raw_ok) if raw_ok.isdigit() else None
            except Exception:  # noqa: BLE001
                self._sync_before_media_ok = None
            self._current_sync_auto = True
            self._last_progress_pct = 0
            w = SyncWorker(cfg, full=False, fanclub_ids=fids)
            self._bind_worker(w, on_ok=self._on_sync_ok, busy_label="定时增量同步中…")
            return

        self._current_sync_auto = False
        self._sync_before_media_ok = None
        self._last_progress_pct = 0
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
        try:
            persisted = dict(self.cfg)
            persisted["fanclub_ids"] = fids
            save_config(persisted, self.cfg_path)
            self.cfg["fanclub_ids"] = fids
        except Exception as e:  # noqa: BLE001
            log.debug("persist fanclub_ids failed: %s", e)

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
        was_auto = self._current_sync_auto
        before_ok = self._sync_before_media_ok
        self._current_sync_auto = False
        self._sync_before_media_ok = None
        if isinstance(stats, dict) and stats.get("cancelled"):
            self.progress.setValue(0)
            self.lbl_progress.setText("已取消")
            self._set_status("已取消")
            self.refresh_local_status()
            if hasattr(self, "recent_tab"):
                self.recent_tab._set_scope("last")
            return
        if isinstance(stats, dict):
            self._update_stats(stats)
        self.progress.setValue(100)
        summary = stats.get("_summary") if isinstance(stats, dict) and isinstance(stats.get("_summary"), dict) else {}
        new_cards = int(summary.get("new_cards") or 0)
        new_msgs = int(summary.get("new_messages") or 0)
        new_media = int(summary.get("ok") or 0)
        delta_parts: list[str] = []
        if new_cards > 0:
            delta_parts.append(f"帖子 +{new_cards}")
        if new_msgs > 0:
            delta_parts.append(f"消息 +{new_msgs}")
        if new_media > 0:
            delta_parts.append(f"媒体 +{new_media}")
        prefix = "定时同步完成" if was_auto else "同步完成"
        if delta_parts:
            self._set_status(f"{prefix} · {' / '.join(delta_parts)}")
        elif summary:
            self._set_status(f"{prefix}（无新增内容）")
        else:
            self._set_status(prefix)
        log.info("%s ok: %s", "auto sync" if was_auto else "sync", stats)
        if hasattr(self, "scheduler"):
            self.scheduler.note_sync_completed()
        self.refresh_local_status()
        if was_auto:
            if hasattr(self, "recent_tab"):
                self.recent_tab.refresh(force=True)
            if (
                isinstance(stats, dict)
                and hasattr(self, "scheduler")
                and self.scheduler.notify_on_new
                and hasattr(self, "tray")
            ):
                try:
                    after_ok = int(stats.get("media_ok") or 0)
                    media_delta = new_media if new_media > 0 else (
                        (after_ok - before_ok) if before_ok is not None else 0
                    )
                    if delta_parts:
                        self.tray.notify("定时同步完成", f"新增 {' / '.join(delta_parts)}")
                    elif media_delta > 0:
                        self.tray.notify("定时同步完成", f"新增 {media_delta} 个媒体文件")
                except (TypeError, ValueError):
                    pass
            return
        if hasattr(self, "recent_tab"):
            if bool(self.prefs.get("auto_focus_recent", False)) or self.tabs.currentIndex() == 0:
                self._focus_tab("最近同步")
            self.recent_tab._set_scope("last")

    @Slot()
    def on_retry_failed(self, media_ids: list[int] | None = None) -> None:
        if self._worker_running():
            QMessageBox.warning(self, "忙碌中", "已有任务在运行，请等待结束或请求停止。")
            return
        try:
            cfg = self._persist_cfg()
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return
        w = RetryFailedWorker(cfg, media_ids=media_ids)
        label = "重试单条失败媒体…" if media_ids else "重试全部失败媒体…"
        self._bind_worker(w, on_ok=self._on_retry_failed_ok, busy_label=label)

    @Slot(object)
    def _on_retry_failed_ok(self, payload: object) -> None:
        if isinstance(payload, dict) and payload.get("cancelled"):
            self.progress.setValue(0)
            self.lbl_progress.setText("已取消")
            self._set_status("已取消")
            self.refresh_local_status()
            if hasattr(self, "recent_tab"):
                self.recent_tab.refresh(force=True)
            return
        if isinstance(payload, dict):
            st = payload.get("stats")
            if isinstance(st, dict):
                self._update_stats(st)
            rs = payload.get("retry") or {}
            self._set_status(
                f"失败重试完成：成功 {rs.get('ok', 0)} / 仍失败 {rs.get('fail', 0)}"
            )
        self.progress.setValue(100)
        self.refresh_local_status()
        if hasattr(self, "recent_tab"):
            self.recent_tab.refresh(force=True)

    @Slot(object)
    def on_merge_live_partial(self, rec_row: dict[str, Any]) -> None:
        if self._worker_running():
            QMessageBox.warning(self, "忙碌中", "已有任务在运行，请等待结束或请求停止。")
            return
        try:
            cfg = self._persist_cfg()
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return
        w = MergeLiveWorker(cfg, rec_row)
        self._bind_worker(w, on_ok=self._on_merge_live_ok, busy_label="合并直播分片…")

    @Slot(object)
    def _on_merge_live_ok(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        if data.get("cancelled"):
            self._set_status("分片合并已取消")
            if hasattr(self, "live_tab"):
                self.live_tab.refresh_table(force=True)
            return
        name = data.get("name") or "MP4"
        self._set_status(f"分片已合并：{name}")
        if hasattr(self, "live_tab"):
            self.live_tab.refresh_table(force=True)
        QMessageBox.information(self, "合并完成", f"分片已合并为：\n{data.get('path') or name}")

    @Slot(object)
    def on_export_archive(self, opts: dict[str, Any]) -> None:
        if self._worker_running():
            QMessageBox.warning(self, "忙碌中", "已有任务在运行，请等待结束或请求停止。")
            return
        try:
            cfg = load_config(self.cfg_path, root=self.root)
        except Exception as e:
            QMessageBox.warning(self, "配置", str(e))
            return
        w = ExportArchiveWorker(cfg, opts)
        self._bind_worker(w, on_ok=self._on_export_ok, busy_label="导出离线归档中…")

    @Slot(object)
    def _on_export_ok(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        if data.get("cancelled"):
            self.progress.setValue(0)
            self.lbl_progress.setText("已取消")
            self._set_status("导出已取消")
            return
        self.progress.setValue(100)
        entry = str(data.get("entry") or data.get("out_dir") or "")
        self._set_status(f"归档导出完成：{entry}")
        if hasattr(self, "archive_tab"):
            self.archive_tab._sync_open_export_btn()
        QMessageBox.information(
            self,
            "导出完成",
            f"已生成离线归档（{data.get('format', 'html')}）：\n"
            f"社区 {data.get('fanclubs', 0)} 个 · 帖子 {data.get('cards', 0)} 条 · "
            f"消息 {data.get('messages', 0)} 条 · 直播 {data.get('live', 0)} 场\n\n"
            f"入口文件：\n{entry}",
        )

    @Slot()
    def on_test_proxy(self) -> None:
        pw = self._proxy_worker
        if pw is not None:
            try:
                if pw.isRunning():
                    return
            except RuntimeError:
                self._proxy_worker = None
        try:
            cfg = self._ui_to_cfg()
        except Exception as e:
            self.lbl_proxy_probe.setText(f"配置无效：{e}")
            self.lbl_proxy_probe.setVisible(True)
            return
        self.btn_test_proxy.setEnabled(False)
        self.lbl_proxy_probe.setText("正在探测 fanicon.net 连通性…")
        self.lbl_proxy_probe.setVisible(True)
        w = ProxyTestWorker(cfg)
        self._proxy_worker = w
        _ACTIVE_PROBE_WORKERS.add(w)
        w.done.connect(self._on_proxy_probe_done)
        w.failed.connect(self._on_proxy_probe_fail)

        def _done() -> None:
            _ACTIVE_PROBE_WORKERS.discard(w)
            try:
                if self._proxy_worker is w:
                    self._proxy_worker = None
                self.btn_test_proxy.setEnabled(True)
            except RuntimeError:
                pass
            w.deleteLater()

        w.finished.connect(_done)
        w.start()

    @Slot(object)
    def _on_proxy_probe_done(self, res: object) -> None:
        data = res if isinstance(res, dict) else {}
        route = "经代理" if data.get("route") == "proxy" else "直连"
        ms = data.get("ms", 0)
        if data.get("ok"):
            msg = f"✓ API（{route}）可达 · HTTP {data.get('status')} · {ms} ms"
        else:
            msg = f"✗ API（{route}）不可达 · {data.get('error') or '连接失败'}（{ms} ms）"
        if data.get("direct_ok") is not None:
            if data["direct_ok"]:
                msg += f"  |  直连对比：可达（{data.get('direct_ms')} ms）"
            else:
                msg += "  |  直连对比：不可达（需保持开启代理）"
        self.lbl_proxy_probe.setText(msg)
        self.lbl_proxy_probe.setVisible(True)
        self._set_status(msg)

    @Slot(str)
    def _on_proxy_probe_fail(self, msg: str) -> None:
        self.lbl_proxy_probe.setText(f"✗ 测试异常：{msg}")
        self.lbl_proxy_probe.setVisible(True)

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
        self._next_after_worker = None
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
        from fanicon_archive.media import find_ffmpeg

        found = find_ffmpeg(self.cfg) or shutil.which("ffmpeg")
        if found:
            self.ed_ffmpeg.setText(found)
            self._set_status(f"找到 ffmpeg: {found}")
            QMessageBox.information(self, "ffmpeg", f"已填入：\n{found}")
        else:
            QMessageBox.information(
                self,
                "ffmpeg",
                "未找到 ffmpeg（包括内置 bin/ 与 PATH）。\n请安装后重试，或点浏览选择 ffmpeg.exe。",
            )

    # ------------------------------------------------------------------ tray & auto-sync
    def _load_prefs_into_ui(self) -> None:
        self.prefs = load_prefs(self.root)
        avail = TrayController.is_available()
        if hasattr(self, "chk_tray_enabled"):
            self.chk_tray_enabled.setChecked(bool(self.prefs.get("tray_enabled", True)))
            self.chk_close_to_tray.setChecked(bool(self.prefs.get("close_to_tray", False)))
            self.chk_minimize_to_tray.setChecked(bool(self.prefs.get("minimize_to_tray", False)))
            sub_on = self.chk_tray_enabled.isChecked() and avail
            self.chk_close_to_tray.setEnabled(sub_on)
            self.chk_minimize_to_tray.setEnabled(sub_on)
            if not avail and hasattr(self, "lbl_tray_hint"):
                self.lbl_tray_hint.setText("当前系统环境不支持系统托盘图标；托盘功能已自动禁用。")
        self._apply_tray_prefs()

    def _save_tray_prefs(self) -> None:
        if not hasattr(self, "chk_tray_enabled"):
            return
        patch = {
            "tray_enabled": self.chk_tray_enabled.isChecked(),
            "close_to_tray": self.chk_close_to_tray.isChecked(),
            "minimize_to_tray": self.chk_minimize_to_tray.isChecked(),
        }
        save_prefs(self.root, patch)
        self.prefs.update(patch)
        self._apply_tray_prefs()

    def _apply_tray_prefs(self) -> None:
        if not hasattr(self, "tray"):
            return
        enabled = bool(self.prefs.get("tray_enabled", True))
        visible = self.tray.setup(enabled)
        stay_in_bg = bool(
            visible
            and (self.prefs.get("close_to_tray", False) or self.prefs.get("minimize_to_tray", False))
        )
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(not stay_in_bg)
        self._refresh_tray_state()

    def _apply_auto_sync_cfg(self) -> None:
        if not hasattr(self, "scheduler"):
            return
        asyn = (self.cfg or {}).get("auto_sync") or {}
        self.scheduler.configure(
            enabled=bool(asyn.get("enabled", False)),
            interval_minutes=int(asyn.get("interval_minutes") or 120),
            pause_when_recording=bool(asyn.get("pause_when_recording", True)),
            notify_on_new=bool(asyn.get("notify_on_new", True)),
        )
        self._on_scheduler_state_changed()

    @Slot()
    def _on_scheduler_state_changed(self) -> None:
        if not hasattr(self, "scheduler"):
            return
        if hasattr(self, "lbl_next_auto_sync"):
            compact = self.scheduler.status_text(compact=True)
            self.lbl_next_auto_sync.setText(compact)
            self.lbl_next_auto_sync.setVisible(bool(compact))
        if hasattr(self, "lbl_auto_sync_status"):
            self.lbl_auto_sync_status.setText("状态：" + self.scheduler.status_text(compact=False))
        self._refresh_tray_state()

    def _refresh_tray_state(self) -> None:
        if not hasattr(self, "tray"):
            return
        lt = getattr(self, "live_tab", None)
        sched = getattr(self, "scheduler", None)
        auth_alert = bool(
            (lt is not None and lt.is_auth_expired())
            or (sched is not None and sched.state == "paused_auth")
        )
        if auth_alert:
            state = "alert"
            status_line = "状态：告警（登录会话已过期）"
        elif lt is not None and lt.has_active_recording():
            state = "recording"
            status_line = "状态：正在录制直播"
        elif self._busy:
            state = "syncing"
            pct = int(getattr(self, "_last_progress_pct", 0) or 0)
            status_line = f"状态：同步中（{pct}%）" if pct > 0 else "状态：任务进行中…"
        elif lt is not None and lt.is_watching():
            state = "watching"
            status_line = "状态：直播守望中"
        else:
            state = "idle"
            status_line = "状态：空闲"

        next_line = sched.status_text(compact=True) if sched is not None else ""
        self.tray.update_state(state, status_line, next_line)

    @Slot(bool)
    def toggle_auto_sync_from_tray(self, enabled: bool) -> None:
        try:
            disk_cfg = load_config(self.cfg_path, root=self.root)
        except Exception as e:  # noqa: BLE001
            log.warning("toggle auto_sync load config failed: %s", e)
            return
        asyn = dict(disk_cfg.get("auto_sync") or {})
        asyn["enabled"] = bool(enabled)
        disk_cfg["auto_sync"] = asyn
        try:
            save_config(disk_cfg, self.cfg_path)
            self.cfg = load_config(self.cfg_path, root=self.root)
        except Exception as e:  # noqa: BLE001
            log.warning("toggle auto_sync save config failed: %s", e)
            return
        if hasattr(self, "chk_auto_sync"):
            self.chk_auto_sync.setChecked(bool(enabled))
        self._apply_auto_sync_cfg()

    @Slot()
    def hide_to_tray(self, *, show_tip: bool = True) -> None:
        self._was_maximized = self.isMaximized()
        self.hide()
        if show_tip and not self.prefs.get("tray_hide_tip_shown"):
            if hasattr(self, "tray") and self.tray.notify(
                "Fanicon Archive",
                "程序已最小化到系统托盘继续运行；右键托盘图标可彻底退出。",
            ):
                self.prefs["tray_hide_tip_shown"] = True
                save_prefs(self.root, {"tray_hide_tip_shown": True})

    @Slot()
    def restore_from_tray(self) -> None:
        if self.isMinimized():
            self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        if self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self.raise_()
        self.activateWindow()

    @Slot()
    def request_quit(self) -> None:
        self._force_quit = True
        live_busy = bool(getattr(getattr(self, "live_tab", None), "watcher", None)) or bool(
            getattr(getattr(self, "live_tab", None), "recorder", None)
        )
        if (self._worker_running() or live_busy) and not self.isVisible():
            self.restore_from_tray()
        self.close()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if (
            event.type() == QEvent.WindowStateChange
            and self.isMinimized()
            and bool(self.prefs.get("minimize_to_tray", False))
            and hasattr(self, "tray")
            and self.tray.is_visible()
        ):
            QTimer.singleShot(0, lambda: self.hide_to_tray(show_tip=True))

    @Slot(object)
    def on_session_commit_data(self, _manager: object = None) -> None:
        """Handle OS session shutdown/logoff without modal prompts or tray interception."""
        self._force_quit = True
        self._shutting_down = True
        lt = getattr(self, "live_tab", None)
        if lt is not None:
            try:
                lt.shutdown()
            except Exception:  # noqa: BLE001
                pass
        w = self._worker
        if w is not None:
            try:
                w.request_cancel()
                if w.isRunning() and not w.wait(1500):
                    retain_orphan_worker(w)
            except RuntimeError:
                pass
            self._worker = None
        if hasattr(self, "scheduler"):
            try:
                self.scheduler.stop()
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self, "_wake_server"):
            try:
                self._wake_server.stop()
            except Exception:  # noqa: BLE001
                pass

    def closeEvent(self, event) -> None:  # noqa: N802
        if (
            not self._force_quit
            and not self._shutting_down
            and bool(self.prefs.get("close_to_tray", False))
            and hasattr(self, "tray")
            and self.tray.is_visible()
        ):
            event.ignore()
            self.hide_to_tray(show_tip=True)
            return

        self._next_after_worker = None
        live_busy = bool(getattr(getattr(self, "live_tab", None), "watcher", None)) or bool(
            getattr(getattr(self, "live_tab", None), "recorder", None)
        )
        if self._worker_running() or live_busy:
            if not self._shutting_down:
                r = QMessageBox.question(
                    self,
                    "任务进行中",
                    "仍有后台任务在运行，确定退出？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if r != QMessageBox.Yes:
                    self._force_quit = False
                    event.ignore()
                    return
            # 先收直播（会 terminate ffmpeg 子进程），再收普通任务
            lt = getattr(self, "live_tab", None)
            if lt is not None:
                try:
                    lt.shutdown()
                except Exception:  # noqa: BLE001
                    pass
            w = self._worker
            if w is not None:
                try:
                    w.request_cancel()
                    if w.isRunning() and not w.wait(1500):
                        retain_orphan_worker(w)
                except RuntimeError:
                    pass
            self._worker = None
        else:
            lt = getattr(self, "live_tab", None)
            if lt is not None:
                try:
                    lt.shutdown()
                except Exception:  # noqa: BLE001
                    pass
        if hasattr(self, "scheduler"):
            try:
                self.scheduler.stop()
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self, "_wake_server"):
            try:
                self._wake_server.stop()
            except Exception:  # noqa: BLE001
                pass
        rt = getattr(self, "recent_tab", None)
        if rt is not None:
            try:
                rt.shutdown()
            except Exception:  # noqa: BLE001
                pass
        at = getattr(self, "archive_tab", None)
        if at is not None:
            try:
                at.shutdown()
            except Exception:  # noqa: BLE001
                pass
        pw = self._proxy_worker
        if pw is not None:
            for sig in (pw.done, pw.failed):
                try:
                    sig.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                pw.request_cancel()
                if pw.isRunning() and not pw.wait(3000):
                    retain_orphan_worker(pw)
                self._proxy_worker = None
            except RuntimeError:
                self._proxy_worker = None
        sw = self._status_worker
        if sw is not None:
            try:
                if sw.isRunning() and not sw.wait(1000):
                    retain_orphan_worker(sw)
            except RuntimeError:
                pass
            self._status_worker = None
        if hasattr(self, "tray"):
            try:
                self.tray.shutdown()
            except Exception:  # noqa: BLE001
                pass
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(True)
        # 退出时刷新并关闭文件 handler：install_qt_logging 只在「重装」时关旧
        # handler，正常退出路径此前没人关，缓冲里最后几行可能丢失。
        try:
            logging.shutdown()
        except Exception:  # noqa: BLE001
            pass
        event.accept()
        if self._force_quit and app is not None:
            QTimer.singleShot(0, app.quit)
