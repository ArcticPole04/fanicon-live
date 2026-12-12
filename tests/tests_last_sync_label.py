"""Regression pins for the '上次同步' label.

Covers the two defects found:
  1. the post-sync refresh was swallowed by the busy guard, so the label kept
     showing "—" until the user pulled communities again;
  2. the raw Syncer mode token ("full"/"incremental") was rendered inside a
     Chinese label.

Offline: no network, no ffmpeg, no real sync.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FAILS: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    if ok:
        print(f"PASS {label}")
    else:
        FAILS.append(label)
        print(f"FAIL {label}  {detail}")


def _tmpdir() -> Path:
    d = Path(".testout") / f"lastsync{os.getpid()}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _boot(root: Path):
    import gui.main_window as gmw
    import gui.paths as gp

    gp.app_root = lambda: root
    gmw.app_root = lambda: root

    from PySide6.QtWidgets import QApplication, QMessageBox

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)

    app = QApplication.instance() or QApplication([])
    return app, gmw.MainWindow()


def main() -> int:
    root = _tmpdir()
    app, w = _boot(root)

    def pump(seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def settle(limit: float = 20.0) -> None:
        end = time.time() + limit
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
            if w._worker is None and w._status_worker is None and not w._busy:
                break

    # ---- [1] formatting ----
    check(w._format_last_sync(None, None) == "上次同步: —", "no timestamp renders as a dash")
    txt = w._format_last_sync(1_700_000_000, "full")
    check("· 全量" in txt, "mode 'full' is shown in Chinese", txt)
    check("full" not in txt, "raw token 'full' does not leak", txt)
    txt = w._format_last_sync(1_700_000_000, "incremental")
    check("· 增量" in txt, "mode 'incremental' is shown in Chinese", txt)
    check("incremental" not in txt, "raw token 'incremental' does not leak", txt)
    check("·" not in w._format_last_sync(1_700_000_000, None), "no mode -> no separator")
    # partial outcome: the flag must stay visible with or without a timestamp,
    # and a stamped time is the last *successful* sync, not an attempt time.
    check(w._format_last_sync(None, None, "partial") == "上次同步: — · 部分完成", "partial without timestamp keeps the flag")
    txt = w._format_last_sync(1_700_000_000, "full", "partial")
    check(txt.endswith("· 部分完成") and "最近一次尝试" not in txt, "partial with timestamp shows last success + flag", txt)
    check(w._format_last_sync(1_700_000_000, "full", "ok") == w._format_last_sync(1_700_000_000, "full"), "ok outcome matches legacy line")

    # ---- [2] the refresh is deferred past the busy window, not dropped ----
    pump(1.0)
    settle()

    from fanicon_archive.db import Database

    db = Database(Path(w.cfg["db_path"]), tool_root=root)
    db.set_meta("last_sync_at", 1_700_000_000)
    db.set_meta("last_sync_mode", "full")
    db.close()

    from PySide6.QtCore import QThread, Signal

    class FakeWorker(QThread):
        ok = Signal(object)
        fail = Signal(str)
        status = Signal(str)
        progress = Signal(int, str, object)

        def request_cancel(self) -> None:
            pass

        def run(self) -> None:
            time.sleep(0.15)
            self.ok.emit({"cards": 1})

    w._bind_worker(FakeWorker(), on_ok=w._on_sync_ok, busy_label="同步中…")
    settle()
    pump(1.0)

    text = w.lbl_last_sync.text()
    check("1700000000" not in text and "上次同步: —" != text, "label updated after a sync", text)
    check("全量" in text, "label shows the mode from the DB", text)
    check(not w._refresh_pending, "pending refresh flag is consumed")
    check(not w._busy, "busy flag cleared")

    # ---- [3] the guard still refuses a refresh *during* a job ----
    w._set_busy(True, "同步中…")
    w.refresh_local_status()
    check(w._refresh_pending is True, "refresh during a job is deferred, not dropped")
    w._set_busy(False)
    pump(0.5)
    settle()
    check(w._refresh_pending is False, "deferred refresh ran on finish")

    # ---- [4] a second cycle keeps working ----
    db = Database(Path(w.cfg["db_path"]), tool_root=root)
    db.set_meta("last_sync_at", 1_700_000_600)
    db.set_meta("last_sync_mode", "incremental")
    db.close()
    w._bind_worker(FakeWorker(), on_ok=w._on_sync_ok, busy_label="同步中…")
    settle()
    pump(1.0)
    check("增量" in w.lbl_last_sync.text(), "second cycle updates too", w.lbl_last_sync.text())

    print(f"\nFAILS={len(FAILS)}")
    # Mirror tests_gui_display.py: tear the window down and let Qt unwind, so the
    # process exits 0/1 instead of dying in the QApplication destructor.
    w.close()
    app.quit()
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
