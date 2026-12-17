"""Settings tab builder for MainWindow."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .widgets import make_card, make_hint, make_section_title, make_stepper


def build_settings_tab(win) -> QWidget:
    page = QWidget()
    container = QVBoxLayout(page)
    container.setContentsMargins(12, 8, 12, 0)
    container.setSpacing(6)
    scroll = win.settings_scroll = QScrollArea()
    scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    inner = QWidget()
    inner.setObjectName("SettingsScrollInner")
    inner.setMaximumWidth(800)
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(0, 0, 0, 20)
    lay.setSpacing(16)

    # appearance
    card_t = make_card()
    ct = QVBoxLayout(card_t)
    ct.setContentsMargins(18, 16, 18, 16)
    ct.setSpacing(12)
    ct.addWidget(make_section_title("外观"))
    ct.addWidget(make_hint("外观即时生效，与账户配置分开保存；网格密度与左侧导航宽度相互独立。"))
    thr = QHBoxLayout()
    thr.setSpacing(8)
    theme = QLabel("界面主题")
    theme.setFixedWidth(92)
    thr.addWidget(theme)
    win.btn_set_dark = QPushButton("深色")
    win.btn_set_dark.setCheckable(True)
    win.btn_set_dark.setObjectName("GhostBtn")
    win.btn_set_dark.clicked.connect(lambda: win._apply_theme("dark"))
    win.btn_set_light = QPushButton("浅色")
    win.btn_set_light.setCheckable(True)
    win.btn_set_light.setObjectName("GhostBtn")
    win.btn_set_light.clicked.connect(lambda: win._apply_theme("light"))
    thr.addWidget(win.btn_set_dark)
    thr.addWidget(win.btn_set_light)
    thr.addStretch(1)
    ct.addLayout(thr)
    density = QHBoxLayout()
    density.setSpacing(8)
    label = QLabel("媒体网格密度")
    label.setFixedWidth(92)
    density.addWidget(label)
    win.cmb_media_density = QComboBox()
    win.cmb_media_density.setAccessibleName(label.text())
    label.setBuddy(win.cmb_media_density)
    win.cmb_media_density.setMinimumWidth(110)
    source = win.recent_tab.cmb_density
    for i in range(source.count()):
        win.cmb_media_density.addItem(source.itemText(i), source.itemData(i))

    def reflect_density(index: int) -> None:
        with QSignalBlocker(win.cmb_media_density):
            win.cmb_media_density.setCurrentIndex(index)

    reflect_density(source.currentIndex())
    source.currentIndexChanged.connect(reflect_density)
    win.cmb_media_density.currentIndexChanged.connect(
        lambda i: win.recent_tab.set_density(win.cmb_media_density.itemData(i))
    )
    density.addWidget(win.cmb_media_density)
    density.addSpacing(16)
    win.chk_reduce_motion = QCheckBox("减少动效")
    win.chk_reduce_motion.setChecked(win.property("reduceMotion"))
    win.chk_reduce_motion.setToolTip("立即完成装饰过渡，保留键盘焦点和所有操作反馈")
    win.chk_reduce_motion.toggled.connect(win._set_reduce_motion)
    density.addWidget(win.chk_reduce_motion)
    density.addStretch(1)
    ct.addLayout(density)
    lay.addWidget(card_t)

    # system tray
    card_tray = make_card()
    ctray = QVBoxLayout(card_tray)
    ctray.setContentsMargins(18, 16, 18, 16)
    ctray.setSpacing(10)
    ctray.addWidget(make_section_title("系统托盘与后台常驻"))
    win.lbl_tray_hint = make_hint("托盘偏好保存于 gui_prefs.json，点「保存全部设置」生效。")
    ctray.addWidget(win.lbl_tray_hint)
    win.chk_tray_enabled = QCheckBox("启用系统托盘图标")
    win.chk_close_to_tray = QCheckBox("点击关闭按钮（×）时最小化到托盘，不退出程序")
    win.chk_minimize_to_tray = QCheckBox("最小化窗口时隐藏到系统托盘")
    for c in (win.chk_tray_enabled, win.chk_close_to_tray, win.chk_minimize_to_tray):
        ctray.addWidget(c)

    def _sync_tray_subchecks(on: bool) -> None:
        win.chk_close_to_tray.setEnabled(bool(on))
        win.chk_minimize_to_tray.setEnabled(bool(on))

    win.chk_tray_enabled.toggled.connect(_sync_tray_subchecks)
    lay.addWidget(card_tray)

    # proxy
    card_p = make_card()
    cp = QVBoxLayout(card_p)
    cp.setContentsMargins(18, 16, 18, 16)
    cp.setSpacing(12)
    cp.addWidget(make_section_title("代理分流"))
    cp.addWidget(
        make_hint(
            "大流量（图片 / 直播）建议直连，只让 API 走梯子，避免把代理流量打光。"
            "国内若接口不通，打开「启用代理」并勾选 API。"
        )
    )
    win.chk_proxy = QCheckBox("启用代理")
    cp.addWidget(win.chk_proxy)
    cp.addWidget(QLabel("代理 URL"))
    px_row = QHBoxLayout()
    win.ed_proxy = QLineEdit()
    win.ed_proxy.setPlaceholderText("http://127.0.0.1:7890")
    win.ed_proxy.setMinimumHeight(36)
    win.btn_test_proxy = QPushButton("测试连通性")
    win.btn_test_proxy.setObjectName("GhostBtn")
    win.btn_test_proxy.clicked.connect(win.on_test_proxy)
    px_row.addWidget(win.ed_proxy, 1)
    px_row.addWidget(win.btn_test_proxy)
    cp.addLayout(px_row)
    win.lbl_proxy_probe = make_hint("")
    win.lbl_proxy_probe.setVisible(False)
    cp.addWidget(win.lbl_proxy_probe)
    prow = QHBoxLayout()
    prow.setSpacing(18)
    win.chk_px_api = QCheckBox("API 走代理")
    win.chk_px_media = QCheckBox("图片媒体走代理")
    win.chk_px_live = QCheckBox("直播回放走代理")
    prow.addWidget(win.chk_px_api)
    prow.addWidget(win.chk_px_media)
    prow.addWidget(win.chk_px_live)
    prow.addStretch(1)
    cp.addLayout(prow)
    lay.addWidget(card_p)

    # paths
    card_path = make_card()
    cpath = QVBoxLayout(card_path)
    cpath.setContentsMargins(18, 16, 18, 16)
    cpath.setSpacing(12)
    cpath.addWidget(make_section_title("路径"))
    cpath.addWidget(
        make_hint(
            "默认都相对「工具/exe 所在目录」。把整个文件夹拷到别的盘，路径会自动跟着变，"
            "无需改盘符。也可点浏览选绝对路径。"
        )
    )

    cpath.addWidget(QLabel("媒体目录 media_dir"))
    media_row = QHBoxLayout()
    win.ed_media = QLineEdit()
    win.ed_media.setPlaceholderText("./media")
    win.ed_media.setMinimumHeight(36)
    btn_media = QPushButton("浏览…")
    btn_media.setObjectName("GhostBtn")
    btn_media.clicked.connect(win._browse_media_dir)
    btn_media_open = QPushButton("打开")
    btn_media_open.setObjectName("GhostBtn")
    btn_media_open.clicked.connect(win.on_open_media)
    media_row.addWidget(win.ed_media, 1)
    media_row.addWidget(btn_media)
    media_row.addWidget(btn_media_open)
    cpath.addLayout(media_row)

    cpath.addWidget(QLabel("数据库 db_path"))
    db_row = QHBoxLayout()
    win.ed_db = QLineEdit()
    win.ed_db.setPlaceholderText("./sqlite.db")
    win.ed_db.setMinimumHeight(36)
    btn_db = QPushButton("浏览…")
    btn_db.setObjectName("GhostBtn")
    btn_db.clicked.connect(win._browse_db)
    db_row.addWidget(win.ed_db, 1)
    db_row.addWidget(btn_db)
    cpath.addLayout(db_row)

    cpath.addWidget(QLabel("ffmpeg 可执行文件（直播回放需要）"))
    ff_row = QHBoxLayout()
    win.ed_ffmpeg = QLineEdit()
    win.ed_ffmpeg.setPlaceholderText("留空则自动在 PATH 查找")
    win.ed_ffmpeg.setMinimumHeight(36)
    btn_ff = QPushButton("浏览…")
    btn_ff.setObjectName("GhostBtn")
    btn_ff.clicked.connect(win._browse_ffmpeg)
    btn_ff_which = QPushButton("检测 PATH")
    btn_ff_which.setObjectName("GhostBtn")
    btn_ff_which.clicked.connect(win._detect_ffmpeg)
    ff_row.addWidget(win.ed_ffmpeg, 1)
    ff_row.addWidget(btn_ff)
    ff_row.addWidget(btn_ff_which)
    cpath.addLayout(ff_row)

    win.lbl_root_path = QLabel("")
    win.lbl_root_path.setObjectName("PathValue")
    win.lbl_root_path.setWordWrap(True)
    win.lbl_root_path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    win.lbl_root_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    cpath.addWidget(win.lbl_root_path)
    lay.addWidget(card_path)

    # download
    card_d = make_card()
    cd = QVBoxLayout(card_d)
    cd.setContentsMargins(18, 16, 18, 16)
    cd.setSpacing(12)
    cd.addWidget(make_section_title("下载并发"))
    cd.addWidget(make_hint("图片并发可高一些；直播 ffmpeg 建议 1～3，太高容易抢带宽。"))
    grid = QGridLayout()
    grid.setHorizontalSpacing(20)
    grid.setVerticalSpacing(10)
    grid.addWidget(QLabel("图片 workers"), 0, 0)
    win.sp_workers = QSpinBox()
    win.sp_workers.setRange(1, 64)
    grid.addWidget(make_stepper(win.sp_workers), 0, 1)
    grid.addWidget(QLabel("直播 live_workers"), 1, 0)
    win.sp_live_workers = QSpinBox()
    win.sp_live_workers.setRange(1, 8)
    grid.addWidget(make_stepper(win.sp_live_workers), 1, 1)
    grid.setColumnStretch(2, 1)
    cd.addLayout(grid)

    # optional aria2 accelerator
    cd.addWidget(make_section_title("aria2 加速（可选，仅非直播 HTTP 媒体）"))
    cd.addWidget(
        make_hint(
            "对直链视频等大文件启用多线程分片加速；默认「自动」模式下小图/语音仍走内置连接池，HLS 回放仍由 ffmpeg 负责。"
        )
    )
    win.chk_aria2_enabled = QCheckBox("启用 aria2c 加速（找不到 aria2c 时自动回退内置下载器）")
    win.chk_aria2_enabled.toggled.connect(win._on_aria2_toggled)
    cd.addWidget(win.chk_aria2_enabled)

    a2_path_row = QHBoxLayout()
    win.ed_aria2_path = QLineEdit()
    win.ed_aria2_path.setPlaceholderText("留空自动查找 bin/aria2c.exe 或 PATH 中的 aria2c")
    win.ed_aria2_path.setMinimumHeight(36)
    win.btn_aria2_browse = QPushButton("浏览…")
    win.btn_aria2_browse.setObjectName("GhostBtn")
    win.btn_aria2_browse.clicked.connect(win._browse_aria2)
    win.btn_aria2_detect = QPushButton("检测 aria2")
    win.btn_aria2_detect.setObjectName("GhostBtn")
    win.btn_aria2_detect.clicked.connect(win._detect_aria2)
    a2_path_row.addWidget(win.ed_aria2_path, 1)
    a2_path_row.addWidget(win.btn_aria2_browse)
    a2_path_row.addWidget(win.btn_aria2_detect)
    cd.addLayout(a2_path_row)

    a2_grid = QGridLayout()
    a2_grid.setHorizontalSpacing(20)
    a2_grid.setVerticalSpacing(10)
    a2_grid.addWidget(QLabel("加速模式"), 0, 0)
    win.cmb_aria2_mode = QComboBox()
    win.cmb_aria2_mode.addItem("自动（仅视频/大文件，推荐）", "auto")
    win.cmb_aria2_mode.addItem("全部非直播 HTTP 媒体", "always")
    win.cmb_aria2_mode.setMinimumHeight(34)
    a2_grid.addWidget(win.cmb_aria2_mode, 0, 1)

    a2_grid.addWidget(QLabel("单文件分片数 split"), 1, 0)
    win.sp_aria2_split = QSpinBox()
    win.sp_aria2_split.setRange(1, 16)
    win.w_aria2_split = make_stepper(win.sp_aria2_split)
    a2_grid.addWidget(win.w_aria2_split, 1, 1)

    a2_grid.addWidget(QLabel("同时任务数 max_concurrent"), 2, 0)
    win.sp_aria2_conc = QSpinBox()
    win.sp_aria2_conc.setRange(1, 8)
    win.w_aria2_conc = make_stepper(win.sp_aria2_conc)
    a2_grid.addWidget(win.w_aria2_conc, 2, 1)
    a2_grid.setColumnStretch(2, 1)
    cd.addLayout(a2_grid)
    lay.addWidget(card_d)

    # live recording
    card_l = make_card()
    cl2 = QVBoxLayout(card_l)
    cl2.setContentsMargins(18, 16, 18, 16)
    cl2.setSpacing(12)
    cl2.addWidget(make_section_title("直播录制"))
    cl2.addWidget(
        make_hint(
            "这些是守望/录制的默认值；「直播录制」页可临时改轮询间隔与开关。"
            "分片越短，异常退出时丢得越少，但文件数量越多。"
        )
    )
    lgrid = QGridLayout()
    lgrid.setHorizontalSpacing(20)
    lgrid.setVerticalSpacing(10)

    lgrid.addWidget(QLabel("轮询间隔（秒）"), 0, 0)
    win.sp_live_poll = QSpinBox()
    win.sp_live_poll.setRange(20, 600)
    lgrid.addWidget(make_stepper(win.sp_live_poll), 0, 1)

    lgrid.addWidget(QLabel("每轮页数 page_limit"), 1, 0)
    win.sp_live_pages = QSpinBox()
    win.sp_live_pages.setRange(1, 5)
    lgrid.addWidget(make_stepper(win.sp_live_pages), 1, 1)

    lgrid.addWidget(QLabel("分片时长（秒）"), 2, 0)
    win.sp_live_seg = QSpinBox()
    win.sp_live_seg.setRange(2, 120)
    lgrid.addWidget(make_stepper(win.sp_live_seg), 2, 1)
    lgrid.setColumnStretch(2, 1)
    cl2.addLayout(lgrid)

    lrow = QHBoxLayout()
    lrow.setSpacing(18)
    win.chk_live_auto = QCheckBox("发现直播自动录制")
    win.chk_live_toast = QCheckBox("弹系统通知")
    lrow.addWidget(win.chk_live_auto)
    lrow.addWidget(win.chk_live_toast)
    lrow.addStretch(1)
    cl2.addLayout(lrow)

    cl2.addWidget(QLabel("通知 Webhook（可选，Telegram / Discord / Slack）"))
    win.ed_webhook = QLineEdit()
    win.ed_webhook.setPlaceholderText(
        "https://api.telegram.org/bot{token}/sendMessage （留空则只用系统通知）"
    )
    win.ed_webhook.setMinimumHeight(36)
    cl2.addWidget(win.ed_webhook)

    wrow = QHBoxLayout()
    win.chk_webhook_telegram = QCheckBox("Telegram 格式（需填 chat_id）")
    win.chk_webhook_telegram.toggled.connect(win._on_webhook_mode_toggled)
    win.ed_webhook_chat = QLineEdit()
    win.ed_webhook_chat.setPlaceholderText("chat_id，例如 123456789")
    win.ed_webhook_chat.setMinimumHeight(36)
    wrow.addWidget(win.chk_webhook_telegram)
    wrow.addWidget(win.ed_webhook_chat, 1)
    cl2.addLayout(wrow)

    cl2.addWidget(
        make_hint(
            "通知不需要本程序开着也能收到吗？不能——守望必须保持运行。"
            "想长期挂机可配合「任务计划程序」开机自启本程序。"
        )
    )
    lay.addWidget(card_l)

    # auto sync
    card_as = make_card()
    cas = QVBoxLayout(card_as)
    cas.setContentsMargins(18, 16, 18, 16)
    cas.setSpacing(12)
    cas.addWidget(make_section_title("定时自动增量同步"))
    cas.addWidget(
        make_hint(
            "按固定周期在后台静默执行一次增量同步（只读已保存配置，不会打断当前操作）；"
            "若会话过期会自动暂停并提醒。"
        )
    )
    win.chk_auto_sync = QCheckBox("启用定时自动增量同步")
    cas.addWidget(win.chk_auto_sync)

    as_row = QHBoxLayout()
    as_row.setSpacing(8)
    as_row.addWidget(QLabel("同步周期"))
    win.sp_auto_sync_min = QSpinBox()
    win.sp_auto_sync_min.setRange(15, 1440)
    win.sp_auto_sync_min.setSuffix(" 分钟")
    as_row.addWidget(make_stepper(win.sp_auto_sync_min))
    as_row.addStretch(1)
    cas.addLayout(as_row)

    as_presets = QHBoxLayout()
    as_presets.setSpacing(8)
    as_presets.addWidget(QLabel("快捷预设"))
    for label, mins in (("30分", 30), ("1小时", 60), ("2小时", 120), ("6小时", 360), ("12小时", 720)):
        b = QPushButton(label)
        b.setObjectName("PillBtn")
        b.clicked.connect(lambda _=False, m=mins: win.sp_auto_sync_min.setValue(m))
        as_presets.addWidget(b)
    as_presets.addStretch(1)
    cas.addLayout(as_presets)

    as_opts = QHBoxLayout()
    as_opts.setSpacing(18)
    win.chk_auto_sync_pause_rec = QCheckBox("直播录制中自动顺延，避免抢占带宽")
    win.chk_auto_sync_notify = QCheckBox("拉取到新媒体时发送托盘通知")
    as_opts.addWidget(win.chk_auto_sync_pause_rec)
    as_opts.addWidget(win.chk_auto_sync_notify)
    as_opts.addStretch(1)
    cas.addLayout(as_opts)

    win.lbl_auto_sync_status = make_hint("状态：未启用")
    cas.addWidget(win.lbl_auto_sync_status)
    lay.addWidget(card_as)

    # logging retention
    card_log = make_card()
    clg = QVBoxLayout(card_log)
    clg.setContentsMargins(18, 16, 18, 16)
    clg.setSpacing(12)
    clg.addWidget(make_section_title("日志"))
    clg.addWidget(
        make_hint("每次启动在 logs/ 下生成一个会话日志。改动在下次启动时生效。")
    )
    lggrid = QGridLayout()
    lggrid.setHorizontalSpacing(12)
    lggrid.setVerticalSpacing(10)
    lggrid.addWidget(QLabel("保留会话数"), 0, 0)
    win.sp_log_keep = QSpinBox()
    win.sp_log_keep.setRange(1, 500)
    win.sp_log_keep.setSuffix(" 个")
    win.sp_log_keep.setToolTip("超过这个数量的旧会话日志会被删除（只删旧的，当前的永远不删）")
    lggrid.addWidget(make_stepper(win.sp_log_keep), 0, 1)
    lggrid.addWidget(QLabel("单个文件上限"), 1, 0)
    win.sp_log_mb = QSpinBox()
    win.sp_log_mb.setRange(0, 2048)
    win.sp_log_mb.setSuffix(" MB")
    win.sp_log_mb.setSpecialValueText("不限制")
    win.sp_log_mb.setToolTip("会话日志超过这个大小就轮转，保留 3 个备份；0 = 不限制")
    lggrid.addWidget(make_stepper(win.sp_log_mb), 1, 1)
    lggrid.setColumnStretch(2, 1)
    clg.addLayout(lggrid)
    clg.addWidget(
        make_hint(
            "只开窗口不跑任务会产生两行的 198 字节碎片文件，启动时会自动清掉。"
        )
    )
    lay.addWidget(card_log)

    # default sync
    card_s = make_card()
    cs = QVBoxLayout(card_s)
    cs.setContentsMargins(18, 16, 18, 16)
    cs.setSpacing(12)
    cs.addWidget(make_section_title("默认同步范围"))
    cs.addWidget(make_hint("保存后作为新开任务的默认勾选（同步页仍可临时改）。"))
    srow = QHBoxLayout()
    srow.setSpacing(16)
    win.chk_def_timeline = QCheckBox("时间线")
    win.chk_def_group = QCheckBox("群聊")
    win.chk_def_talk = QCheckBox("Talk")
    win.chk_def_profiles = QCheckBox("资料图")
    win.chk_def_topics = QCheckBox("话题板")
    for c in (
        win.chk_def_timeline,
        win.chk_def_group,
        win.chk_def_talk,
        win.chk_def_profiles,
        win.chk_def_topics,
    ):
        srow.addWidget(c)
    srow.addStretch(1)
    cs.addLayout(srow)
    cs.addWidget(make_hint("时间线默认类型："))
    srow2 = QHBoxLayout()
    srow2.setSpacing(16)
    win.chk_def_tl_image = QCheckBox("图片")
    win.chk_def_tl_video = QCheckBox("视频")
    win.chk_def_tl_live = QCheckBox("直播回放")
    win.chk_def_tl_voice = QCheckBox("语音")
    win.chk_def_tl_other = QCheckBox("其他")
    for c in (
        win.chk_def_tl_image,
        win.chk_def_tl_video,
        win.chk_def_tl_live,
        win.chk_def_tl_voice,
        win.chk_def_tl_other,
    ):
        c.setChecked(True)
        srow2.addWidget(c)
    srow2.addStretch(1)
    cs.addLayout(srow2)
    lay.addWidget(card_s)

    # tools / folders
    card_tools = make_card()
    cto = QVBoxLayout(card_tools)
    cto.setContentsMargins(18, 16, 18, 16)
    cto.setSpacing(12)
    cto.addWidget(make_section_title("目录与工具"))
    cto.addWidget(
        make_hint(
            "同步时已自动把直播 HLS 收成 mp4。仅当个别失败/漏下时，才需要「补拉直播」。"
        )
    )
    tbtns = QHBoxLayout()
    # 设置页用独立按钮，不挪动侧栏上的同名按钮
    for text, slot in (
        ("打开媒体目录", win.on_open_media),
        ("打开工具目录", win.on_open_root),
        ("打开配置位置", win.on_open_cfg_dir),
        ("打开日志目录", win.on_open_logs),
    ):
        b = QPushButton(text)
        b.setObjectName("GhostBtn")
        b.clicked.connect(slot)
        tbtns.addWidget(b)
    tbtns.addStretch(1)
    cto.addLayout(tbtns)
    win.btn_fix_live.setObjectName("GhostBtn")
    cto.addWidget(win.btn_fix_live)
    lay.addWidget(card_tools)

    # actions
    act = QHBoxLayout()
    # A fixed locator avoids scrolling the entire form to find Save or a section.
    locator = QComboBox()
    locator.setAccessibleName("跳转至设置分组")
    locator.setPlaceholderText("跳转至分组…")
    sections = [lay.itemAt(i).widget() for i in range(lay.count())]
    for section in sections:
        locator.addItem(section.findChild(QLabel, "SectionTitle").text())
    locator.setCurrentIndex(-1)

    def jump(index: int) -> None:
        scroll.verticalScrollBar().setValue(sections[index].y())
        locator.setCurrentIndex(-1)

    locator.activated.connect(jump)
    act.addWidget(locator)
    act.addStretch(1)
    win.btn_reload_cfg = QPushButton("从文件重新加载")
    win.btn_reload_cfg.setObjectName("GhostBtn")
    win.btn_reload_cfg.clicked.connect(win._load_cfg_into_ui)
    win.btn_save_cfg = QPushButton("保存全部设置")
    win.btn_save_cfg.setObjectName("PrimaryBtn")
    win.btn_save_cfg.clicked.connect(win.on_save_settings)
    act.addWidget(win.btn_reload_cfg)
    act.addWidget(win.btn_save_cfg)
    bar = QWidget()
    bar.setMaximumWidth(800)
    bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    act.setContentsMargins(0, 2, 0, 6)
    bar.setLayout(act)
    header = QHBoxLayout()
    header.setContentsMargins(0, 0, 0, 0)
    header.addWidget(bar)
    container.addLayout(header)
    lay.addStretch(1)
    scroll.setWidget(inner)
    container.addWidget(scroll, 1)
    return page
