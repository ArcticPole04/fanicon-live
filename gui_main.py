#!/usr/bin/env python3
"""Desktop GUI entry (also PyInstaller target)."""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root is on sys.path when running as script
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> int:
    # Two windows used to be allowed, and both wrote the same sqlite.db /
    # config.yaml / gui_prefs.json. Acquire before importing gui.app: the lock
    # needs no QApplication, so a second launch fails fast and silently.
    from fanicon_archive.lock import DataDirWriteLock, WriteLockError
    from gui.paths import app_root
    from gui.single_instance import acquire, show_conflict, try_activate_existing

    root = app_root()
    lock, info = acquire(root)
    if lock is None:
        # If the running instance is hidden in the system tray, bring it back
        # instead of popping a "second instance" error dialog.
        if try_activate_existing(root):
            return 0
        # Returning 0 on purpose: run_gui.bat ends with "if errorlevel 1 pause",
        # so a non-zero code would leave the user staring at a black console
        # asking for a keypress just because they double-clicked twice.
        show_conflict(info)
        return 0

    write_lock = DataDirWriteLock(root, role="gui")
    try:
        write_lock.acquire()
    except WriteLockError as e:
        lock.unlock()
        show_conflict({"pid": e.holder_pid, "host": e.holder_role, "path": str(e.lock_path)})
        return 0

    try:
        from gui.app import run

        return run()
    finally:
        write_lock.release()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
