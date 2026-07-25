# Fanicon Archive

[English](./README.md)

把 **你已加入的 Fanicon 社区** 中的图片 / 视频 / 群聊图 / 直播回放，归档到本地。

提供 **桌面 GUI** 与 **命令行 CLI**，共用同一套核心库 `fanicon_archive`。

> 仅供个人备份。非官方工具，不能绕过付费墙，请勿公开传播他人内容。

---

## 功能概览

- 登录：账号密码 或 Cookie（软件内完成，不必手改配置）
- 同步：增量 / 全量；可选时间线 · 群聊 · Talk · 资料图 · 话题板
- 时间线细分：图片 / 视频 / 直播回放 / 语音
- 直播：同步时用 ffmpeg 将 HLS 收成可播 mp4
- 代理分流：接口可走代理，大流量媒体默认直连
- 桌面界面：社区勾选、进度、日志、深色/浅色主题
- 路径便携：相对工具/exe 目录，整夹搬家即可

```text
登录会话
  → 社区列表（可勾选）
  → 扫描入队 → 分路下载
  → media/ + sqlite.db
```

---

## 环境

| 组件 | 必须 | 说明 |
|------|------|------|
| Windows 10/11 | 推荐 | 附带 `.bat` |
| Python 3.10+ | 是 | [python.org](https://www.python.org/downloads/)，勾选 PATH |
| requests、PySide6-Essentials | 是 | `install.bat` / `requirements.txt` |
| ffmpeg | 直播需要 | 只要图片可没有；可在设置里指定路径 |

---

## 快速开始（GUI）

```bat
install.bat      :: 装依赖、生成 config.yaml、检测 ffmpeg
run_gui.bat      :: 启动桌面版
```

在界面 **账号登录** 中：

1. 登录 / 刷新会话  
2. 拉取社区列表（勾选要同步的社区）  
3. 增量同步（首次历史多可用全量）

### 打包成 exe（可选）

```bat
build_exe.bat
```

输出：`dist\FaniconArchive\FaniconArchive.exe`  
首次运行会在 exe 同目录生成 `config.yaml`。  
**ffmpeg 不打进包**，请本机安装或在设置中指定。

---

## 命令行（CLI）

```bat
login.bat
sync.bat              :: 增量
sync.bat --full       :: 全量
fix-live.bat         :: 补拉直播 HLS → mp4
```

或：

```powershell
py -3 main.py login
py -3 main.py sync
py -3 main.py sync --full
py -3 main.py sync --timeline-only
py -3 main.py fix-live --live-workers 2
py -3 main.py status
py -3 main.py whoami
```

---

## 配置

复制 `config.example.yaml` → `config.yaml`（`install.bat` / GUI 会自动处理）。

**不要把 `config.yaml` 提交到 Git 或发给别人。**

### 登录（二选一）

**A. 密码**

```yaml
fanicon_id: "your_id_or_email"
password: "your_password"
```

**B. Cookie（推荐）**

1. 浏览器登录 https://fanicon.net/web/signin  
2. 导出 `fanicon.net` Cookie 为 `cookies.txt`  
3. GUI 导入，或配置 `cookies_path: "./cookies.txt"`

### 代理分流（可选）

```yaml
proxy:
  enabled: true
  url: "http://127.0.0.1:7890"
  for_api: true       # 接口
  for_media: false    # 图片直连
  for_live: false     # 直播直连
```

---

## 目录结构

```text
fanicon/
  install.bat / run_gui.bat / build_exe.bat
  login.bat / sync.bat / fix-live.bat
  main.py                 # CLI
  gui_main.py             # GUI
  gui/                    # PySide6 界面
  fanicon_archive/        # 核心库
  config.example.yaml
  requirements.txt
  # 以下本地生成，勿上传：
  config.yaml
  session.json
  cookies.txt
  media/
  sqlite.db
  logs/
```

媒体示例：

```text
media/<社区名>/
  timeline/yyyy/mm/
  video/
  group_chat/
  talk/
  live/          # *_archive.mp4
  profile/
```

---

## 隐私与安全

请勿分享或提交：

| 文件 | 原因 |
|------|------|
| `config.yaml` | 可能含密码 |
| `session.json` / `cookies.txt` | 登录态 |
| `sqlite.db` / `media/` | 个人备份内容 |
| `logs/` | 可能含路径与账号痕迹 |

本仓库应只含源码与示例配置。

---

## 常见问题

**登录失败**  
Web 版能否登录？可改用 Cookie；检查 `proxy.for_api`。

**直播只有 m3u8 / 无法播放**  
安装 ffmpeg 后同步（或 `fix-live.bat`）；设置里可填 `ffmpeg_path`。

**同步很慢**  
确认不是全量；增量应较快。慢多半在下新媒体或直播。

**搬家**  
整个文件夹一起复制即可（相对路径）。

---

## 免责声明

- 非 Fanicon 官方工具  
- 仅供已购/已加入内容的个人备份与学习  
- 账号风险与版权责任由使用者自负  
- 请遵守 Fanicon 服务条款与当地法律  

---

## 许可证

[MIT](./LICENSE) — 二次分发请保留免责声明。  
**不得** 附带任何账号、Cookie 或他人媒体文件。

---

## 贡献 / 安全

见 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [SECURITY.md](./SECURITY.md)。
