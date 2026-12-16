# fanicon-live

> 面向已加入 Fanicon 社区的本地媒体归档与直播实时录制工具，提供 PySide6 桌面端（GUI）与命令行（CLI）。

[![CI](https://github.com/ArcticPole04/fanicon-live/actions/workflows/ci.yml/badge.svg)](https://github.com/ArcticPole04/fanicon-live/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/ArcticPole04/fanicon-live)](https://github.com/ArcticPole04/fanicon-live/releases/latest)

> 📥 **Windows 开箱即用**：前往 [最新版 Releases](https://github.com/ArcticPole04/fanicon-live/releases/latest) 下载（新手选带 FFmpeg 的完整版；预编译版无需 Python）。

本项目基于 [xingruo72-jpg/fanicon-archive](https://github.com/xingruo72-jpg/fanicon-archive) 演进，现独立维护并保留完整上游提交历史，补全了直播实时守望与分片录制、离线 HTML/Markdown 导出、本地全文检索、归档体检及桌面端托盘/定时同步等能力。

> **免责声明**：本工具为非官方个人备份工具，仅用于备份自己已加入/已购买的 Fanicon 社区内容，不提供也不支持绕过付费墙；请勿公开传播他人内容，并遵守 Fanicon 服务条款及当地法律法规。

<details>
<summary>🌐 English Overview (Click to expand)</summary>

**fanicon-live** is a personal local media archiver and real-time live stream recorder for Fanicon communities you have joined, featuring both a PySide6 desktop GUI and a CLI. Evolved from [xingruo72-jpg/fanicon-archive](https://github.com/xingruo72-jpg/fanicon-archive), now independently maintained with full upstream commit history preserved.

- **Live Stream Watcher & Recorder**: Poll joined communities (`watch` / `record`), notify via Windows toast or Webhook (Telegram / Discord / Slack), record segmented `mpegts` chunks (`part_*.ts`), and losslessly remux to `mp4` with `ffmpeg`.
- **Media Archiving**: Incremental/full sync for timeline (images, videos, live archives, voice), group chat, Talk, profiles, and topics with SQLite persistence, HTTP Range resume, and split proxy routing.
- **Desktop GUI & Offline Export**: 7-tab PySide6 interface with system tray residency, scheduled auto-sync, offline HTML/Markdown archive export, local full-text search, and archive health checks (`doctor`).
- **Quick Start (Windows)**: Download `FaniconArchive-v*-win64-with-ffmpeg.zip` from [GitHub Releases](https://github.com/ArcticPole04/fanicon-live/releases/latest) (includes `ffmpeg`), or run `install.bat` and `run_gui.bat` from source.

*Unofficial tool for personal backup of joined/purchased content only. Does not bypass paywalls.*

</details>

<details>
<summary>🌐 日本語概要 (クリックして展開)</summary>

**fanicon-live** は、参加済みの Fanicon コミュニティ向けのローカルメディアアーカイブおよびライブ配信リアルタイム録画ツールです（PySide6 デスクトップ GUI / CLI 両対応）。[xingruo72-jpg/fanicon-archive](https://github.com/xingruo72-jpg/fanicon-archive) をベースに発展し、現在は上流のコミット履歴を保持したまま独立してメンテナンスされています。

- **ライブ監視・分割録画**: 参加コミュニティを定期巡回し（`watch` / `record`）、配信開始時に Windows 通知・Webhook（Telegram / Discord / Slack）でお知らせ。`mpegts` 分割録画と `ffmpeg` による無劣化 `mp4` 結合に対応。
- **メディアアーカイブ**: タイムライン（画像・動画・ライブアーカイブ・ボイス）、グループチャット、Talk、プロフィール、トピックの差分／全量同期、HTTP Range レジューム、プロキシ振り分けに対応。
- **GUI・オフライン出力**: システムトレイ常駐、自動定期同期、オフライン HTML / Markdown エクスポート、ローカル全文検索、アーカイブ診断（`doctor`）を搭載。
- **クイックスタート（Windows）**: [GitHub Releases](https://github.com/ArcticPole04/fanicon-live/releases/latest) から `FaniconArchive-v*-win64-with-ffmpeg.zip`（`ffmpeg` 同梱）をダウンロードするか、ソースから `install.bat` → `run_gui.bat` を実行してください。

*非公式の個人バックアップ専用ツールです。有料コンテンツの制限回避には対応していません。*

</details>

---

## ✨ 核心功能

- **直播实时守望与分片录制**（`fanicon_archive/live.py`）
  - `watch` 常驻轮询已加入社区（单社区每轮仅请求第 1 页），开播自动桌面通知并触发录制。
  - `record` 支持指定卡片或 `--on-air` 自动捕获当前在播流。
  - 采用 `mpegts` 分片录制（`part_0000.ts`），录制结束自动通过 `ffmpeg -c copy` 无损合并为 `mp4`；异常中断后下次启动自动将残留 `recording` 状态修复为 `partial`，避免重复拒绝录制。
  - 支持 Windows 系统托盘气泡通知与通用 Webhook（Telegram / Discord / Slack）。更多实现细节见 [README_LIVE.md](./README_LIVE.md)。
- **增量 / 全量媒体归档**（`fanicon_archive/sync.py`、`media.py`、`db.py`）
  - 支持时间线（图片 / 视频 / 直播回放 / 语音）、群聊、Talk、资料图与话题板归档，本地记录持久化至 `sqlite.db`。
  - 支持 HTTP Range 断点续传、连接池复用、每目标文件单写者锁，以及 `proxy.for_api` / `for_media` / `for_live` 代理分流。
- **PySide6 桌面端（GUI）**（`gui/`）
  - 内置 7 个标签页：**同步**、**最近同步**（含缩略图与灯箱预览）、**直播录制**、**归档与导出**、**账号登录**、**设置**、**关于**。
  - 支持定时自动增量同步（直播录制期间自动顺延）、系统托盘常驻、单实例唤醒、深色/浅色主题与会话日志轮转。
- **离线导出、全文检索与归档体检**（`exporter.py`、`search.py`、`doctor.py`）
  - 导出可离线浏览的 HTML 或 Markdown 归档（支持 `--icon-only` 仅导出艺人/运营发言）。
  - 支持本地媒体与消息全文检索、按社区统计空间占用、清理残留 `.part`/空分片目录及将缺失文件重标为待补拉。

---

## 📦 环境要求

| 组件 | 必须 | 说明 |
| --- | --- | --- |
| Windows 10 / 11 | 推荐 | 根目录提供 `.bat` 快捷脚本（CI 在 `windows-latest` 运行） |
| Python 3.10+ | 是 | 推荐 Python 3.12，安装时勾选加入 `PATH` |
| Python 依赖 | 是 | 见 [requirements.txt](./requirements.txt)：`requests`、`PyYAML`、`PySide6-Essentials` |
| `ffmpeg` | 直播必需 | 直播录制与 HLS 回放转 `mp4` 必需；仅同步图文可不装 |

---

## 🚀 安装与快速开始

### 方式一：下载预编译版本（Windows 开箱即用）

前往 [GitHub Releases](https://github.com/ArcticPole04/fanicon-live/releases/latest) 下载压缩包，解压后直接运行 `FaniconArchive.exe`（无需安装 Python）：

- **完整版（新手推荐）**：`FaniconArchive-v*-win64-with-ffmpeg.zip` — 已内置 `bin/ffmpeg.exe` 与 `bin/ffprobe.exe`，程序会自动识别同目录 `bin/` 下的 `ffmpeg`，解压即可同步与录播。
- **精简版**：`FaniconArchive-v*-win64.zip` — 不含 `ffmpeg`，适合本机已配置 `ffmpeg` 或仅需覆盖升级的用户。
- 随附 `SHA256SUMS.txt` 可用于校验压缩包完整性。

### 方式二：从源码运行

#### 1. 克隆仓库

```powershell
git clone https://github.com/ArcticPole04/fanicon-live.git
cd fanicon-live
```

#### 2. 安装依赖并启动 GUI

**Windows 一键脚本**

```bat
install.bat
run_gui.bat
```

`install.bat` 会自动安装依赖、从 `config.example.yaml` 生成 `config.yaml` 并检测本机 `ffmpeg`。

**手动执行**

```powershell
py -3 -m pip install -r requirements.txt
if (-not (Test-Path config.yaml)) { Copy-Item config.example.yaml config.yaml }
py -3 gui_main.py
```

在桌面端 **账号登录** 页完成登录（密码或导入 `cookies.txt`）并拉取社区列表后，即可在 **同步** 或 **直播录制** 页使用。

#### 3. 打包独立 exe（可选）

```bat
scripts\build_exe.bat
```

打包产物位于 `dist\FaniconArchive\FaniconArchive.exe`（不包含 `ffmpeg`，可本机安装、在设置中填写 `ffmpeg_path`，或将 `ffmpeg.exe`/`ffprobe.exe` 放入同目录 `bin/` 文件夹）。

---

## 🧭 命令行（CLI）速查

所有 CLI 功能均通过 [main.py](./main.py) 提供（支持全局参数 `-c/--config` 与 `-v/--verbose`）：

```powershell
# 账号与状态
py -3 main.py login
py -3 main.py whoami
py -3 main.py status

# 媒体同步（默认增量）
py -3 main.py sync
py -3 main.py sync --full
py -3 main.py sync --timeline-only
py -3 main.py sync --no-chat --with-topics --fanclub-id 12345 --workers 4 --live-workers 2

# 重试失败、取消或待处理的媒体，也可按媒体记录 ID 选择
py -3 main.py retry-failed
py -3 main.py retry-failed --ids 12,34

# 补拉历史直播 HLS 回放为 mp4
py -3 main.py fix-live --live-workers 2
py -3 main.py fix-live --force

# 直播常驻守望与手动录制
py -3 main.py watch --interval 30
py -3 main.py watch --no-record --fanclub-id 12345
py -3 main.py record --on-air
py -3 main.py record --card-id 67890 --fanclub-id 12345

# 离线导出（HTML / Markdown）
py -3 main.py export --format html --out ./exports
py -3 main.py export --format md --icon-only --no-live

# 归档体检与清理
py -3 main.py doctor
py -3 main.py doctor --clean --mark-missing
```

时间线、群聊和每个 Talk 线程分别记录扫描进度。扫描中断后，下次增量同步会从该范围上次完整扫描的位置重新开始。旧数据库首次使用时沿用已入库的最大 ID，若怀疑升级前就有漏页，可用 `sync --full` 全量补扫。媒体下载失败可用 `retry-failed` 按原地址重试，每批最多 500 条，直至处理完本轮选中的记录。重试不会刷新已过期的下载地址。

Windows 下也可直接使用 `scripts\` 目录下的批处理脚本：`scripts\login.bat`、`scripts\sync.bat`、`scripts\fix-live.bat`、`scripts\watch.bat`、`scripts\record.bat`。

---

## ⚙️ 配置说明

复制 [config.example.yaml](./config.example.yaml) 为 `config.yaml` 后按需修改（GUI 的 **设置** 页也可直接读写配置）：

- **登录凭据**：支持 `fanicon_id` + `password`，或推荐使用浏览器导出的 `cookies_path: "./cookies.txt"`。Windows 上 `password`、`notify.webhook_token` 与 `session.json` 的登录态经 DPAPI 加密落盘（绑定当前用户；旧明文自动迁移，拷到别的电脑/账号需重新登录），非 Windows 或 Windows 加密不可用、单次加密失败时会回退明文，请留意保存提示及日志。
- **代理分流（`proxy`）**：通过 `enabled`、`url` 以及 `for_api` / `for_media` / `for_live` 分别控制接口、图片媒体与直播流是否走代理。
- **可选 aria2 下载加速（`download.aria2`）**：默认关闭；启用后自动探测 `bin/aria2c.exe`、系统 `PATH` 或指定路径，在 `auto` 模式下仅对非直播视频/大文件启用多线程分片加速（小图与语音继续走内置连接池，HLS 回放仍由 `ffmpeg` 负责），找不到 `aria2c` 或遇瞬时故障时自动无缝回退内置下载器。
- **直播与通知（`live` / `notify`）**：配置轮询间隔 `poll_seconds`、单轮页数 `page_limit`、自动录制 `auto_record`、分片时长 `segment_seconds`、气泡通知 `toast` 及 Webhook（`webhook_url` / `webhook_token` / `webhook_chat_id`）。
- **定时同步与日志（`auto_sync` / `logging`）**：配置后台定时增量同步周期 `interval_minutes`（15–1440 分钟）、录播时顺延 `pause_when_recording`，以及会话日志保留数量 `keep_sessions` 与单文件轮转上限 `max_mb`。
- **外部工具**：若 `ffmpeg` 不在系统 `PATH` 中，可设置 `ffmpeg_path`（例如 `C:\ffmpeg\bin\ffmpeg.exe`）。

---

## 📁 项目结构

```text
fanicon-live/
├── fanicon_archive/        # 核心包：API 客户端、数据库、下载器、同步、直播录制、导出、检索、体检
├── gui/                    # PySide6 桌面界面、主题样式、托盘控制、定时调度、日志桥接
├── tests/                  # 单元测试与回归测试套件（含本地滑动窗口 HLS 测试服务）
├── scripts/                # Windows CLI 快捷脚本与打包脚本（login/sync/fix-live/watch/record/build_exe.bat）
├── tools/                  # 辅助脚本（如 write_ffmpeg_path.py）
├── .github/workflows/      # GitHub Actions CI 与发布工作流（ci.yml / release.yml）
├── main.py                 # CLI 入口
├── gui_main.py             # GUI 入口
├── run_tests.py            # 统一测试运行器
├── config.example.yaml     # 配置模板
├── requirements.txt        # Python 依赖清单
├── fanicon_archive.spec    # PyInstaller 打包配置
├── install.bat             # Windows 一键安装脚本
├── run_gui.bat             # Windows 桌面端启动脚本
└── README_LIVE.md          # 直播录制层设计与优化说明
```

运行过程中会在本地生成 `config.yaml`、`session.json`、`cookies.txt`、`sqlite.db`、`media/`、`exports/`、`logs/`、`gui_prefs.json` 等个人数据与状态文件，均已在 [.gitignore](./.gitignore) 中忽略，请勿提交或外传。

---

## 🛠️ 开发与验证

运行全部离线单元测试与回归脚本（自动配置 `QT_QPA_PLATFORM=offscreen`）：

```powershell
py -3 run_tests.py
```

如需同时运行依赖本地合成流与 `ffmpeg` 的集成测试：

```powershell
py -3 run_tests.py --all
```

---

## 🔒 隐私、上游致谢与许可

- **隐私提醒**：切勿分享或提交 `config.yaml`、`session.json`、`cookies.txt`、`sqlite.db`、`media/`、`exports/` 与 `logs/`。
- **上游致谢与开源许可**：本项目基于 [xingruo72-jpg/fanicon-archive](https://github.com/xingruo72-jpg/fanicon-archive) 演进并保留其完整 Git 提交历史。上游当前目录树未包含 `LICENSE` 文件（其初版 `README` 曾提及 MIT，后续提交中移除了该段）；本项目新增与修改代码采用 **GNU GPLv3**（详见 [LICENSE](./LICENSE) 与上游/第三方归属说明 [NOTICE](./NOTICE)），随完整版分发的 `ffmpeg` 亦各自遵循其 GPLv3 许可（见压缩包内 `FFMPEG-LICENSE.txt`）。
- **AI 辅助开发**：本项目在扩展功能开发、测试编写与文档整理过程中使用了 AI 编程助手（Agent：Antigravity、Codex、DeepSeek Harness；模型：GPT-6.3 Astra、Gemini 4 Neon、GPT-6.2 Sol、GPT-6.1 Sol、GPT-5.6 Sol、Gemini 4 Hydrogen、DeepSeek-V4.1-Flash 等），所有改动均经维护者审核与测试验证。
