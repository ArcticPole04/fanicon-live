"""Closing the window mid-recording must terminate the ffmpeg child process."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pids() -> list[str]:
    """List ffmpeg PIDs via tasklist (wmic is absent on this build)."""
    proc = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
    )
    got: list[str] = []
    for line in proc.stdout.splitlines():
        cells = [c.strip('"') for c in line.split('","')]
        if len(cells) >= 2 and cells[0].lower() == "ffmpeg.exe":
            got.append(cells[1])
    return got


def main() -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)

    from tests import live_srv_helper

    src = ROOT / ".live_src"
    srv, url = live_srv_helper.start(src)
    print("live url:", url)

    work = ROOT / ".close_probe2"
    shutil.rmtree(work, ignore_errors=True)
    (work / "media").mkdir(parents=True)
    (work / "config.yaml").write_text(
        (ROOT / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    cards = [{"id": 301, "media": {"isOnLive": True, "playbackUrl": url, "title": "close test"}}]

    class FakeClient:
        def __init__(self, cfg, *a, **k):
            pass

        def ensure_login(self):
            return {"id": 7, "name": "t"}

        def list_my_fanclubs(self):
            return [{"fanclub": {"id": 333, "name": "C"}}]

        def iter_cards(self, fid, *, page_limit=None, stop_at_id=None):
            for c in cards:
                yield c

        def save_session(self, p):
            pass

    import fanicon_archive.client as cm
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    import gui.main_window as mw
    import gui.paths as gp
    from fanicon_archive.db import Database

    cm.FaniconClient = FakeClient  # type: ignore[misc]
    app = QApplication.instance() or QApplication([])
    gp.app_root = lambda: work
    mw.app_root = lambda: work

    # closeEvent raises a modal "quit anyway?" prompt; headless tests must auto-answer
    # it or the run deadlocks waiting for a click that never comes.
    mw.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    mw.QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    mw.QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)

    win = mw.MainWindow()
    win.cfg["db_path"] = work / "sqlite.db"
    win.live_tab.chk_toast.setChecked(False)
    pre_pids = set(_pids())
    win.live_tab.on_record_now()

    result: dict = {}

    def check() -> None:
        result["before"] = _pids()
        print("ffmpeg before close:", result["before"])
        print("recorder alive:", win.live_tab.recorder is not None)
        # Only track PIDs this test actually started. RecordNowWorker stores
        # LiveRecorder instances in ``_recorders``, each holding ``r.rec.proc``.
        rec_worker = win.live_tab.recorder
        tracked = set()
        if rec_worker is not None:
            for r in getattr(rec_worker, "_recorders", []) or []:
                proc_obj = getattr(getattr(r, "rec", None), "proc", None)
                if proc_obj is not None and getattr(proc_obj, "pid", None) is not None:
                    tracked.add(str(proc_obj.pid))
        if not tracked:
            tracked = set(result["before"]) - pre_pids
        result["tracked"] = tracked
        print("tracked pids:", tracked)
        t0 = time.time()
        win.close()
        print("close took %.1fs" % (time.time() - t0))
        time.sleep(1.5)
        result["after"] = _pids()
        print("ffmpeg after close:", result["after"])
        app.quit()

    QTimer.singleShot(10000, check)
    try:
        app.exec()
    finally:
        srv.shutdown()

    db = Database(work / "sqlite.db", tool_root=work)
    try:
        rows = db.list_live_recordings()
    finally:
        db.close()
    print("rows:", [(r["card_id"], r["status"], r["bytes"]) for r in rows])

    orphans = result.get("tracked", set()) & set(result.get("after", []))
    print("orphaned:", orphans)
    print("recorded bytes:", rows[0]["bytes"] if rows else None)

    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(src, ignore_errors=True)

    if orphans:
        print(f"FAIL: ffmpeg orphaned after close: {orphans}")
        return 1
    if not rows or rows[0]["bytes"] <= 0:
        print("FAIL: nothing recorded before close")
        return 1
    print("\nCLOSE CLEANUP OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
