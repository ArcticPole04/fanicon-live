from __future__ import annotations

import sys
from pathlib import Path


def app_root() -> Path:
    """Writable data root: next to exe when frozen, else project root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # gui/paths.py -> project root
    return Path(__file__).resolve().parent.parent


def bundle_root() -> Path:
    """Read-only resources root (PyInstaller _MEIPASS or project root)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))  # type: ignore[arg-type]
    return app_root()


def ensure_config_file(root: Path | None = None) -> Path:
    """Ensure config.yaml exists under root; copy from example if needed."""
    root = root or app_root()
    cfg = root / "config.yaml"
    if cfg.exists():
        return cfg
    for cand in (root / "config.example.yaml", bundle_root() / "config.example.yaml"):
        if cand.exists():
            cfg.write_text(cand.read_text(encoding="utf-8"), encoding="utf-8")
            return cfg
    # minimal fallback
    cfg.write_text(
        'fanicon_id: ""\npassword: ""\ncookies_path: "./cookies.txt"\n'
        "proxy:\n  enabled: false\n  url: \"http://127.0.0.1:7890\"\n"
        "  for_api: true\n  for_media: false\n  for_live: false\n"
        'media_dir: "./media"\ndb_path: "./sqlite.db"\nsession_path: "./session.json"\n'
        "sync:\n  timeline: true\n  group_chat: true\n  talk: true\n  profiles: true\n  topics: false\n"
        "fanclub_ids: []\n"
        "download:\n  skip_existing: true\n  timeout_sec: 60\n  max_retries: 3\n"
        "  try_locked_thumbnails: true\n  workers: 4\n  live_workers: 2\n"
        'ffmpeg_path: ""\nrate_limit_sec: 0.35\n',
        encoding="utf-8",
    )
    return cfg
