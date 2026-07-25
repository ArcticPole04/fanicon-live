from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def prefs_path(root: Path) -> Path:
    return Path(root) / "gui_prefs.json"


def load_prefs(root: Path) -> dict[str, Any]:
    p = prefs_path(root)
    if not p.exists():
        return {"theme": "dark"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"theme": "dark"}
        data.setdefault("theme", "dark")
        return data
    except Exception:
        return {"theme": "dark"}


def save_prefs(root: Path, data: dict[str, Any]) -> Path:
    p = prefs_path(root)
    cur = load_prefs(root)
    cur.update(data)
    p.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
