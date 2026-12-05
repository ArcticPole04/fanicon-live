from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def prefs_path(root: Path) -> Path:
    return Path(root) / "gui_prefs.json"


_DEFAULT_PREFS: dict[str, Any] = {
    "theme": "dark",
    "tray_enabled": True,
    "close_to_tray": False,
    "minimize_to_tray": False,
    "tray_hide_tip_shown": False,
}


def load_prefs(root: Path) -> dict[str, Any]:
    p = prefs_path(root)
    if not p.exists():
        return dict(_DEFAULT_PREFS)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(_DEFAULT_PREFS)
        for k, v in _DEFAULT_PREFS.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return dict(_DEFAULT_PREFS)


def save_prefs(root: Path, data: dict[str, Any]) -> Path:
    p = prefs_path(root)
    cur = load_prefs(root)
    cur.update(data)
    p.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
