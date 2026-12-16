# fanicon-live — 直播实时录制层

在原 `fanicon-archive`（事后归档器）之上补了「**直播进行中**」这一半功能。

## 为什么原来录不了直播

原项目 `media.py` 里这段是故意的：

```python
SKIP_HOST_PARTS = ("playback.live-video.net",)
# realtime IVS channel URLs expire after stream ends
```

`media.playbackUrl` 指向 AWS IVS 实时通道，直播一结束就 404。对一个**归档器**来说跳过它是对的（存了也是死链）。但对「直播进行中录制」来说，这恰恰是唯一能用的地址。

原 `sync.py:450-470` 的判断：

```python
# fileUrl = CloudFront HLS archive -> ffmpeg mp4 during sync
# playbackUrl = realtime IVS channel (expires after live; skip inside MediaStore)
pull(media.get("fileUrl"), "live", "live")
if media.get("isOnLive"):
    pull(media.get("playbackUrl"), "live", "live")
```

`isOnLive` 已经在读了，只是读到的实时流地址被下游丢掉了。改造就是把它接上。

## 新增两个子命令

```bat
scripts\watch.bat                 :: 常驻守望：直播一开就通知 + 自动录制
scripts\watch.bat --no-record     :: 只通知，不录
scripts\watch.bat --interval 60   :: 轮询间隔

scripts\record.bat                        :: 录当前正在播的流
scripts\record.bat --card-id 12345 --fanclub-id 678   :: 录指定卡片
```

## GUI 里的「直播录制」页

`run_gui.bat` 打开后第二个 tab 就是直播录制（不用命令行）：

| 控件 | 作用 |
| --- | --- |
| 启动守望 | 常驻轮询，开播自动通知+录制 |
| 立即录制在播 | 扫一遍当前在播的流，有就录，不常驻 |
| 停止 | 取消当前任务（会 terminate ffmpeg 子进程） |
| 轮询间隔 | 20–600 秒 |
| 自动录制 / 桌面通知 | 对应 `live.auto_record` / `notify.toast` |

表格每 4 秒从 `live_recordings` 刷新一次，状态列 `录制中 / 完成 / 部分 / 失败`，双击行打开该录像所在文件夹。

设置页的「直播录制」卡片管轮询间隔、每轮页数、分片秒数、自动录制、气泡通知、webhook（Telegram 勾选后填 chat_id）。改完点保存。

两处必须知道的行为：

- **关窗口会先收直播任务再退出**。`closeEvent` 里 `live_tab.shutdown()` → `request_cancel()` → terminate ffmpeg 子进程，实测 0.8–0.9 秒退出、无孤儿进程，已录的 ts 分片保留并标记为 `partial`。
- **程序被硬杀后，DB 里会留下 `recording` 状态的行**。下一次启动时 `mark_live_interrupted()` 把它们改成 `partial`——否则 `live_already_recorded()` 会认为这场直播已经录过，从此拒绝重录同一个 card。

## 核心设计

**1. 分片录制，不做单文件**

```python
-f segment -segment_time 10 -reset_timestamps 1 -segment_format mpegts part_%04d.ts
```

直接写一个 mp4 时，进程被杀 = 整个文件作废（moov atom 没写完）。分段写 mpegts 则最多丢当前那一片。实测硬杀 ffmpeg：807,836 字节全部恢复，合并出 9.6 秒可播 mp4。

**2. 结束后自动合并**

```python
ffmpeg -f concat -safe 0 -i concat.txt -c copy -bsf:a aac_adtstoasc -movflags +faststart out.mp4
```

`-c copy` 不重编码，几十分钟的录像几秒合完。合并成功才删分片，失败保留分片供手动补救。

**3. 轮询只翻第一页**

`iter_cards(page_limit=1)` — 卡片接口本来就是 newest-first，新开的直播一定在第一页。一个社区一轮 = 1 个 HTTP 请求。

**4. 去重**

`_seen_live` set 记住已通知过的 card id，同一场直播不会每轮都弹通知。

**5. 通知不依赖第三方模块**

本机没装 BurntToast，所以用 PowerShell 自带的 `System.Windows.Forms.NotifyIcon.ShowBalloonTip`。另外配了通用 webhook（Telegram / Discord / Slack 都能吃）。

## 下载速度（2026-11-22 优化）

瓶颈不在代码，在链路：直连 `storage.googleapis.com` 会被重置，单流只有 0.03–0.08 MB/s，而同一文件走本地代理单流 12–17 MB/s，相差两个数量级。所以这一轮的四项改动都是围绕"走代理、可续传、并发别堆过头"。

**改了什么**

| 项目 | 改前 | 改后 | 依据 |
|---|---|---|---|
| `proxy.enabled` | `false` | `true` | 这是所有 `for_*` 的总开关，不开的话改 for_media 是空操作 |
| `proxy.for_media` / `for_live` | `false` | `true` | 产品代码实测 0.03 → 3.86 MB/s |
| ffmpeg 输入超时参数 | `-timeout 30000000` | `-rw_timeout 30000000` | `-timeout` 是 RTMP listener 专用；一旦带 `-http_proxy` 就被 HTTP 命名空间解析并报 `Option timeout not found.`，导致所有代理 HLS 归档失败并静默回退直连 |
| `download.workers` / `live_workers` | 10 / 5 | 4 / 2 | 代理在 4 连接饱和，n=8 反而下降 |

**`_download_http` 现在支持 Range 断点续传**

原实现失败就把 `.part` 删掉从头再来，而 100 MB 以上的传输中途 `IncompleteRead` 是常态。现在保留 `.part`、下一轮带 `bytes=<offset>-` 续传，服务器忽略 Range 时（返回 200）或 416（偏移越界）会自动回退成从头下载，且不会把两段拼成残片。

`_http()` 也装了 `HTTPAdapter(pool_maxsize=workers+live_workers+2, max_retries=0)`：urllib3 默认的连接池上限和自带重试会和 `download()` 的重试循环打架，还会让每个块重新握手。

**实测（真实 CDN，2026-11-22）**

```
单文件 34.1 MB   proxy 5.5s  = 6.21 MB/s   （直连挂住，未在超时内完成）
断点续传          33.4% 中断 → 续传后 SHA256 与一次整取完全一致
HLS 归档 606 MB   proxy 131s = 4.6 MB/s    ffprobe duration=3279.043000
并发 n=1/2/4/8    3.14 / 12.83 / 18.40 / 18.03 MB/s 聚合 → 峰值在 4
```

并发测试使用 4 个不同资源，全部成功；n=8 没有一个失败，只是聚合吞吐不再上升。

**验收时踩到的两个假信号**

- 用 cancel token 去"限时"测 `_download_hls` 会得到 0 字节——取消路径本来就会删掉未完成的 `.part.mp4`，这证明不了任何事。要看真实产出必须让它跑完。
- `Select-Object -Last N` 会把输出缓冲到进程结束，后台任务里看不到任何进度；`python -u` 加不套管道才有流式输出。

## 新增配置

```yaml
live:
  poll_seconds: 30        # 轮询间隔
  page_limit: 1           # 每轮翻几页
  auto_record: true       # 发现就录
  segment_seconds: 10     # 分片时长
  max_bytes: 0            # 单任务上限字节，0=不限
  max_record_seconds: 0   # 单任务上限秒数，0=不限

notify:
  toast: true
  webhook_url: ""         # Telegram: https://api.telegram.org/bot{token}/sendMessage
  webhook_token: ""
  webhook_chat_id: ""

logging:
  keep_sessions: 20       # 保留多少个会话日志，更旧的删掉（当前的永不删）
  max_mb: 8               # 单个会话日志超过这个大小就轮转，保留 3 个备份；0=不限制
```

## 新增数据表

```sql
CREATE TABLE live_recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fanclub_id INTEGER NOT NULL,
    card_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    url_fp TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'recording',   -- recording / completed / partial / failed
    error TEXT NOT NULL DEFAULT '',
    bytes INTEGER NOT NULL DEFAULT 0,
    started_at INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0
);
```

## 录制落盘结构

```
media/_live/
├── 123-crash-1-20261121-235124/     # 录制中：分片
│   ├── part_0000.ts
│   └── part_0001.ts
└── 标题-123.mp4                      # 录完：合并结果
```

## 测试

```bat
py -3 run_tests.py                    :: 运行全部离线回归测试（11 组，CI 默认入口）
py -3 run_tests.py --all              :: 包含需 ffmpeg / 合成流的端到端测试

python tests/tests_live_smoke.py       :: 录制+合并+死链优雅失败
python tests/tests_watcher.py          :: 开播检测+去重+取消
python tests/tests_crash_recovery.py   :: 硬杀 ffmpeg 后的数据存活
python tests/tests_gui_close.py        :: 关窗口杀 ffmpeg、无孤儿进程
python tests/tests_review_fixes.py     :: 代码审查 13 项缺陷的回归钉
python tests/tests_review_2026_11_21.py :: 2026-11-21 复审报告的回归钉（32 断言）
python tests/tests_timeline_v2.py      :: v2 时间线迁移的回归钉（13 断言）
python tests/tests_archive_integrity.py :: 归档 mp4 不被写坏的回归钉（7 断言）
python tests/tests_gui_display.py      :: 设置页 stepper 数字与复选框对勾的回归钉
python tests/tests_single_instance.py  :: 单实例锁：第二实例被拒、硬杀不卡死（16 断言）
python tests/tests_log_retention.py    :: 日志碎片清理/轮转/配置往返（22 断言）
python tests/tests_last_sync_label.py  :: 「上次同步」刷新时机与中文模式名（13 断言）
python tests/tests_http_resume.py      :: Range 断点续传/连接池/-rw_timeout（25 断言）
```

`tests_review_fixes.py`、`tests_review_2026_11_21.py`、`tests_timeline_v2.py` 与 `tests_archive_integrity.py` 都不联网，几秒跑完，适合每次改完 `fanicon_archive/` 先跑它们。后者覆盖：配置里的 `#` 不再截断、过期 cookie 回退、代理双向回退、`-t` 在输出侧、`max_record_seconds` 墙上时钟、死代码清除、`live_workers` 默认一致、缺 ffmpeg 报可读错误、通知非阻塞、社区列表刷新、`live_via_proxy` 往返。`tests_timeline_v2.py` 用打桩的 HTTP 层钉住 v2 路由形态（`/v2/timeline/...` 不带 `/api`、`maxId` 分页、占位卡过滤、`stop_at_id` 增量、详情必带 `fanclubId`、水位线排除哨兵 id）。`tests_archive_integrity.py` 钉住归档损坏的三道防线：`_enqueue` 按 `(url, source, ref_id)` 去重、每目的地单写者锁（4 线程打桩后并发峰值必须为 1）、`decodes_cleanly` 对垃圾 mp4 判坏且对 ffmpeg 合成的真样本判好（它只用 ffmpeg 生成一个 2 秒样本，不联网）。

前三个用公开测试流 `https://demo.unified-streaming.com/k8s/live/stable/scte35.isml/.m3u8`，不需要 Fanicon 账号。

⚠ 公开测试流**会抽风**：同一命令有时录满 40 秒，有时只出 2.5 秒。想稳定复现用本地合成流（`tests/live_srv_helper.py` 里那个滑动窗口 HLS 服务器，`tests/tests_gui_close.py` 就是这么搭的），实测稳定录到 40.04 秒 / 1.5 MB。

`tests_gui_close.py` 用无头 Qt 跑，有两处坑：closeEvent 会弹「仍有后台任务，确定退出？」的模态框，无人点击会死锁——测试里把 `QMessageBox.question` 打成恒返回 `Yes`；列进程用 `tasklist /FI "IMAGENAME eq ffmpeg.exe"`，本机没有 `wmic`。

`tests_gui_display.py` 钉住设置页两个曾经真实出现过的显示缺陷，判据不是「看起来正常」而是可量化的像素/几何：

- **stepper 数字不显示**。`_make_stepper()` 曾用 `setButtonSymbols(NoButtons)`，而样式表给 `QSpinBox` 写了 `padding`/`border`/`border-radius`；两者叠加时 Qt 把内部 `QLineEdit` 宽度算成 1px，数字存在但永不绘制。测试断言 `le.width() >= horizontalAdvance(text) + 4`。修法是保留按钮机制、把 `up-button`/`down-button` 宽度压 0（同样不显示箭头）。
- **复选框对勾不显示**。`_qss_file_url()` 曾返回 `file:///C:/...`，Qt 的 QSS 解析器把它重写成反斜杠形式后打不开，只留一行 `Could not create pixmap from file:` 日志，`QCheckBox::indicator:checked` 的 `image:` 静默不画。测试在深浅两主题下抓图数 indicator 内部的近白像素。修法是 Windows 路径直接返回 `as_posix()` 的裸路径。

这两个断言都做过变异测试：把缺陷改回去，前者报 5 条 `le=1` 失败、后者报 `whites=0`，确认测试真的能抓到 bug 而不是恒过。

`tests_single_instance.py` 与 `tests_log_retention.py` 同样不联网、不起 GUI，几秒跑完：

- 单实例锁用 `QLockFile`（`gui/single_instance.py`），锁文件在 `app_root()/fanicon-archive.lock`，`tryLock(0)` 非阻塞。测的四件事：子进程持锁时第二实例被拒且能报出占用者 PID、同进程只能取一把、`kill -9` 掉持有者后**下一次立刻能取锁**（这是选锁文件而非 `QSharedMemory` 的理由——`QLockFile` 靠 PID 存活判陈旧，不会崩溃后永久锁死）、冲突文案含占用者信息。
- 日志保留测 `prune_session_logs()` 与 `RotatingFileHandler`：碎片（<512 B）删、真实会话留、`current` 即使是空文件也不删、`keep=3` 时只留最新三个、`max_mb=1` 时真的会产出 `.log.1`、`make_session_log_path(pid=…)` 名字不撞、配置 `logging:` 段往返、恶意值 `0/-5` 被夹到 `≥1/≥0`、两处 formatter 的 datefmt 不同（面板带月日、文件带年月日）。

## 「上次同步」标签

`tests_last_sync_label.py` 钉住它，起因是两个缺陷一起让它看起来「没有实际作用」：

**缺陷一（主因）：直接调用的那次刷新永远被丢掉。** `refresh_local_status()` 开头是 `if self._busy: return`，而 worker 的 `ok` 信号在 `run()` **里**发出、`QThread.finished` 在 `run()` 返回**之后**才发，所以 `_on_sync_ok` 里的 `self.refresh_local_status()` 一定在 `_busy` 还是 `True` 的时候跑到，被那行早退直接吃掉。`Syncer.run()` 明明已经写好了 `last_sync_at` / `last_sync_mode`，界面却什么都不显示——除非用户随后又点了「拉取社区列表」（`_on_communities_ok` 里也调了一次刷新，而那时并不 busy）。修法是加一个 `_refresh_pending` 标志：busy 期间的刷新请求记下来，`_set_busy(False)` 时补跑一次。实测：`order: ['ok(busy=True)']` → 标签仍是 `上次同步: —`；补跑后变成 `上次同步: 2023-11-15 06:13:20 · full`。

**缺陷二（观感）：模式名是英文 token。** `Syncer` 存的是 `"full"` / `"incremental"`，`_format_last_sync` 原样拼进「上次同步: …」这行中文里，变成 `… · incremental`。改为映射到「全量」/「增量」，未知值仍回退原文。

三处变异测试确认断言真的能抓到（都是把修复改回原样）：删掉 `_refresh_pending = True` 那行 → 4 条 FAIL；删掉 `_set_busy` 里的补跑块 → 5 条 FAIL；删掉中文映射 → 6 条 FAIL。

## 断点续传与连接池

`tests_http_resume.py` 用本地 `ThreadingHTTPServer` 钉住 `_download_http` 的续传语义，25 条断言。它检查的不是「落盘文件对不对」而是「服务器实际收到了什么请求」——最初我只看字节，结果 7 个变异里有 3 个逃过：把 `offset` 清零、提前删 `.part`、忽略长度不符，产出的文件和真续传一模一样。改成断言 `server.seen`（每条的 `range` / `status` / `sent`）后才全部抓到。

覆盖：预置 700 KiB 的 `.part` 后必须发出 `Range` 且拿到 206、连接中途断开后 partial 存活且二次请求是续传、服务器忽略 Range 返回 200 时干净重来（不拼残片）、206 谎报长度时宁可失败也不接受拼接结果、`.part` 比对象还大时的 416 分支、`HTTPAdapter` 真的挂上且 `max_retries.total == 0`、源码里是 `-rw_timeout` 且 `-timeout` 已不存在。

变异测试 `_mutate_resume.py` 七个变异全部 CAUGHT。

## 单实例与日志保留

两个结构性缺陷在 2026-11-22 一并修掉，起因是 `logs/` 里躺着 8 个内容完全相同的 198 字节文件（同秒双开窗口各建一个），而日志永不清理、也永不轮转。

**单实例**：`gui_main.py` 在建 `QApplication` **之前**取锁，失败用 `MessageBoxW` 弹一句「已经有一个实例在运行，占用者 PID xxx」然后 `return 0`。返回 0 而不是 1 是因为 `run_gui.bat` 末尾是 `if errorlevel 1 pause`——返回非零会让用户看到一个等着按键的黑窗，而这不是运行错误。顺带消掉了 `gui/prefs.py` 两个窗口同时读改写 `gui_prefs.json` 的竞态。

**日志**：文件名从 `session_{时间戳}.log` 变成 `session_{时间戳}_{pid}.log`（同秒双开不再追加进同一文件）；每次启动先 `prune_session_logs()`——删掉所有 <512 B 的碎片、真实会话只留最新 `keep_sessions` 个，当前正在写的那个无论如何都不删；超过 `max_mb` 用 `RotatingFileHandler` 轮转保 3 个备份。另有两处小改：面板时间戳加了月日（跨夜守望时只有时钟没法读），`QTextEdit` 的 `maximumBlockCount` 设成 5000（约 8 小时连续同步的量，此前永不封顶），`closeEvent` 末尾补了 `logging.shutdown()`。

⚠ 新增配置段的老坑：`load_config` 与 `save_config` 都是**按段白名单**，以前漏写 `live:`/`notify:` 导致「点保存把整段抹掉」。`logging:` 段两处都加了，`tests_log_retention.py` 的往返断言就是为了钉住这点——改配置段时别只改一边。

## 已知边界

- **只能录自己看得到的**。它不绕过付费墙：只读已登录账号本来就能读的卡片，用 API 已经返回的地址。
- **零 DRM 是前提，不是巧合**。全仓 grep `drm|widevine|fairplay|clearkey` 零命中，HLS 是明文切片，所以 `-c copy` 能直通。这条一旦变化，工具**会静默录出废片**——判断方法是看日志里有没有 `merge output too small ... keeping ts parts`，或手动 `ffprobe` 一个分片；真上了 Widevine/FairPlay 时 ffmpeg 报的是 `Unable to open key file` / `decryption failed`，此时本工具无能为力，也不应尝试绕过。
- **ffmpeg 必须能写目标目录**。请确保项目与输出目录位于当前用户有写入权限的常规路径，避免被 Windows 完整性级别或目录权限策略拦截。
- **ffmpeg 需要代理**才能连外网（本机 `-138` 错误）。`proxy.for_live` 现在决定**先试哪一边**：`true` 先代理后直连，`false` 先直连后代理；没有配 `proxy.url` 时一律直连。直连分支会显式清掉继承来的 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY`，否则系统代理会让「直连」名不副实。
- **`proxy.enabled` 是总开关**（2026-11-22 明确）。`for_api` / `for_media` / `for_live` 只在 `enabled: true` 且 `url` 非空时才起作用；只把 `for_media` 改 `true` 而 `enabled` 还是 `false` 是空操作，这一点在排查「改完配置速度没变」时最容易踩。
- **`-timeout` 只在没有代理时才"能用"**（2026-11-22 修复）。它是 RTMP listener 专用选项，直连时 ffmpeg 走另一条内部路径静默忽略，一旦参数里出现 `-http_proxy` 就会被 HTTP 协议命名空间解析并报 `Option timeout not found.` → 整条代理归档失败、静默回退到被墙的直连。现在用 `-rw_timeout`（AVIO generic）。
- **凭据在 Windows 上走 DPAPI 加密**。`config.yaml` 的 `password` / `notify.webhook_token` 与 `session.json` 的 cookie/csrf 落盘时经 Windows DPAPI（`fanicon_archive/secret_store.py`，`dpapi:v1:` 前缀）加密，绑定当前 Windows 用户；旧明文文件仍可读，下次保存自动迁移。把这两个文件拷到别的电脑/账号会解不开（按未设置处理，重新登录即可），非 Windows 或 Windows 加密不可用、单次加密失败时会回退明文，请留意保存提示及日志。仍建议不要把它们同步到网盘或放进共享目录。只想避免存密码的话也可改用 `cookies.txt` 导入（`client.py:88-127`），会话过期再导一次即可。
- **同一场直播不会重复录**。`live_recordings` 表里已有的 card（`completed`/`partial`）会被跳过；程序被硬杀留下的 `recording` 行，CLI 与 GUI 启动时都会自动改判为 `partial`（`mark_live_interrupted()`），否则那张卡永远录不了。真要重录，删掉对应行或换 `--card-id` 手动指定。
- **输出文件不覆盖**。同名已存在时自动加 `-2`、`-3` 后缀；`雑談` 这类标题很常见，card id 重启后也会复用，靠覆盖去重会直接吃掉上一场的录像。
- **配置解析不再靠 PyYAML 独撑**。`requirements.txt` 已显式列出 `PyYAML`；万一导入失败走手写回退解析器，它现在也不会再把 `password: "p#ss:word"` 截成 `'"p'`（只剥行尾 `# ` 注释，引号内与非空白前的 `#` 保留）。
- **过期 cookies 不会锁死登录**。`cookies.txt` 存在但失效时，会自动回退到 `session.json`，再退到账号密码；以前会直接抛错。
- **单场录制上限同时看媒体时间与墙上时间**。ffmpeg 的 `-t` 按读到的媒体时间计，流卡住就永远到不了；现在监视循环另有一个 `time.monotonic()` 截止点，卡流也会按 `max_record_seconds` 收尾。
- **通知不阻塞轮询**。Windows 气泡改为 `Popen` 发出即返回；原来的 `subprocess.run` 要等 PowerShell 里那 8.2 秒 `Start-Sleep`，两场同时开播时轮询会停摆。
- **时间线接口 2026-11-22 迁移到 v2**。旧的 `/api/fan/cards` 已被官方「强制升级 App」的版本门接管：登录状态下它只回一条硬编码占位卡（`id=999999999`，正文「タイムラインを引き続きご利用いただくには、アプリを最新バージョンにアップデートしてください。」），真实帖子一条都不给，换 UA / 加 `X-App-Version` / 加 `appVersion` 参数都没用——是服务端拦的。现在改用前端 bundle 里真实在跑的 `/v2/timeline/fan/cards`，注意它**不在 `/api` 前缀下**（web 客户端是 `baseUrl + path` 拼的，baseUrl 就是站点根）。分页仍用 `maxId`，`stop_at_id` 增量语义不变，详情用 `/v2/timeline/fan/cards/{id}?fanclubId=…`（漏 `fanclubId` 会 HTTP 400）。
- **旧库里的占位卡会自动被无视**。占位卡 `999999999` 若曾被同步写进 `cards` 表，它会成为 `max_card_id()` 的水位线，而真实帖子 id 全都比它小 → 增量同步永远返回空。`max_card_id()` 现在显式排除该哨兵 id，`iter_cards()` 也不会再把它当内容吐出来。已中招的库不用手工清理，下次同步就会自愈。
- **归档 mp4 不会再被写坏**（2026-11-22 修复）。症状是文件巨大却播不动：`ffprobe`/播放器报 `[h264] Invalid NAL unit size` / `Error splitting the input into NAL units`。根因不是源流（用同一条命令重下同一 CloudFront HLS 得到的是干净文件），而是**同一个 URL 被排进两个下载任务**：直播卡片先在列表摘要里 `pull(fileUrl)` 一次，再在卡片详情里 `pull(dmedia.fileUrl)` 一次，两个 job 落到同一个 `dest`，而 `download_many` 用 `live_workers` 并发跑，于是两个 ffmpeg 同时写同一个 `<名字>.part.mp4`，把两份 muxer 头（两个 `moov`）和交错的数据挤进一个文件。现在有三道防线：① `Syncer._enqueue` 按 `(url, source, ref_id)` 去重；② `MediaStore.download` 用每目的地一把锁串行化写入者，进锁后重新检查是否已被别的 worker 完成；③ 成品落盘前用 `ffprobe` 验一次有没有 duration，不合格就删掉重来（日志 `discarding corrupt capture ...`）。历史坏文件不会自愈，需要重新下载。

