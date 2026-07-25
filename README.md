# Fanicon Archive

[中文文档 (Chinese)](./README_zh.md)

Archive **images / videos / group-chat media / live replays** from Fanicon communities **you have joined** to your local disk.

Includes a **desktop GUI** and a **CLI**, sharing the same core package `fanicon_archive`.

> Personal backup only. **Unofficial**. Does not bypass paywalls. Do not redistribute other people’s content.

---

## Features

- Login with Fanicon ID/password or browser cookies (all inside the app)
- Incremental / full sync; optional timeline · group chat · Talk · profiles · topics
- Timeline filters: image / video / live archive / voice
- Live HLS → playable mp4 via ffmpeg during sync
- Proxy split: API may use proxy; large media defaults to direct
- GUI: community checkboxes, progress, logs, dark/light theme
- Portable paths relative to the tool / exe folder

```text
Login
  → Joined communities (selectable)
  → Scan & queue → parallel download
  → media/ + sqlite.db
```

---

## Requirements

| Component | Required | Notes |
|-----------|----------|--------|
| Windows 10/11 | Recommended | `.bat` helpers included |
| Python 3.10+ | Yes | [python.org](https://www.python.org/downloads/) — enable PATH |
| `requests`, `PySide6-Essentials` | Yes | `install.bat` / `requirements.txt` |
| ffmpeg | For live | Optional if you only need images; set path in Settings |

---

## Quick start (GUI)

```bat
install.bat      :: deps, config.yaml, ffmpeg check
run_gui.bat      :: start desktop app
```

In **Account**:

1. Sign in / refresh session  
2. Fetch community list (check communities to sync)  
3. Incremental sync (use full sync for the first deep history pass)

### Build exe (optional)

```bat
build_exe.bat
```

Output: `dist\FaniconArchive\FaniconArchive.exe`  
First launch creates `config.yaml` next to the exe.  
**ffmpeg is not bundled** — install system-wide or set path in Settings.

---

## CLI

```bat
login.bat
sync.bat              :: incremental
sync.bat --full       :: full rescan
fix-live.bat         :: re-fetch live HLS → mp4
```

Or:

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

## Configuration

Copy `config.example.yaml` → `config.yaml` (`install.bat` / GUI can do this).

**Never commit or share `config.yaml`.**

### Login (pick one)

**A. Password**

```yaml
fanicon_id: "your_id_or_email"
password: "your_password"
```

**B. Cookies (recommended)**

1. Sign in at https://fanicon.net/web/signin  
2. Export `fanicon.net` cookies as `cookies.txt`  
3. Import in the GUI, or set `cookies_path: "./cookies.txt"`

### Proxy split (optional)

```yaml
proxy:
  enabled: true
  url: "http://127.0.0.1:7890"
  for_api: true       # API
  for_media: false    # images direct
  for_live: false     # live direct
```

---

## Layout

```text
fanicon/
  install.bat / run_gui.bat / build_exe.bat
  login.bat / sync.bat / fix-live.bat
  main.py                 # CLI
  gui_main.py             # GUI entry
  gui/                    # PySide6 UI
  fanicon_archive/        # core library
  config.example.yaml
  requirements.txt
  # Local only — do not upload:
  config.yaml  session.json  cookies.txt
  media/  sqlite.db  logs/
```

Media example:

```text
media/<community>/
  timeline/yyyy/mm/
  video/
  group_chat/
  talk/
  live/          # *_archive.mp4
  profile/
```

---

## Privacy

Do **not** share or commit:

| Path | Why |
|------|-----|
| `config.yaml` | May contain password |
| `session.json` / `cookies.txt` | Login session |
| `sqlite.db` / `media/` | Personal backup |
| `logs/` | Paths / account traces |

This repository should contain **source + example config only**.

---

## FAQ

**Login failed**  
Can you sign in on the web? Try cookies; check `proxy.for_api`.

**Live is only m3u8 / won’t play**  
Install ffmpeg, then sync (or `fix-live.bat`). Set `ffmpeg_path` if needed.

**Sync is slow**  
Avoid full mode for daily use. Slowness is usually new media or live.

**Moving the folder**  
Copy the whole directory (relative paths).

---

## Disclaimer

- Not an official Fanicon product  
- For personal backup of content you already have access to  
- You accept account and copyright risk  
- Follow Fanicon ToS and local law  

---

## License

[MIT](./LICENSE) — keep the disclaimer when redistributing.  
**Do not** ship accounts, cookies, or other people’s media files.

---

## Contributing / security

See [CONTRIBUTING.md](./CONTRIBUTING.md) and [SECURITY.md](./SECURITY.md).
