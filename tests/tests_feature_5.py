"""Regression tests for Feature 5:
  - System tray controller (icon rendering, tooltip clamping, close-to-tray / request_quit)
  - Auto-sync scheduler (trigger, defer on busy/recording, sleep-wake grace, auth circuit-breaker)
  - Silent auto-sync semantics in MainWindow (no dirty config persist, no modal popups)
  - Config & prefs round-trip
  - Single-instance QLocalServer wakeup channel

Run either way:
    python tests_feature_5.py
    python -m unittest tests_feature_5 -v
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from fanicon_archive.config import load_config, save_config
from gui.prefs import load_prefs, save_prefs
from gui.scheduler import AutoSyncScheduler
from gui.single_instance import WakeServer, try_activate_existing
from gui.tray import TrayController, format_tooltip, make_app_icon


class TestFeature5(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_f5_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_config_auto_sync_defaults_clamping_and_roundtrip(self) -> None:
        cfg_p = self._tmp / "config.yaml"
        cfg_p.write_text("auto_sync:\n  enabled: true\n  interval_minutes: 3\n", encoding="utf-8")
        cfg = load_config(cfg_p, root=self._tmp)
        self.assertTrue(cfg["auto_sync"]["enabled"])
        self.assertEqual(cfg["auto_sync"]["interval_minutes"], 15)
        self.assertTrue(cfg["auto_sync"]["pause_when_recording"])
        self.assertTrue(cfg["auto_sync"]["notify_on_new"])

        cfg["auto_sync"]["interval_minutes"] = 9999
        cfg["auto_sync"]["pause_when_recording"] = False
        save_config(cfg, cfg_p)
        reloaded = load_config(cfg_p, root=self._tmp)
        self.assertEqual(reloaded["auto_sync"]["interval_minutes"], 1440)
        self.assertFalse(reloaded["auto_sync"]["pause_when_recording"])

    def test_prefs_tray_defaults_and_partial_save(self) -> None:
        p = load_prefs(self._tmp)
        self.assertEqual(p["theme"], "dark")
        self.assertTrue(p["tray_enabled"])
        self.assertFalse(p["close_to_tray"])
        self.assertFalse(p["minimize_to_tray"])

        save_prefs(self._tmp, {"close_to_tray": True})
        p2 = load_prefs(self._tmp)
        self.assertEqual(p2["theme"], "dark")
        self.assertTrue(p2["close_to_tray"])

    def test_tray_icons_and_tooltip_length(self) -> None:
        for st in ("idle", "watching", "syncing", "recording", "alert"):
            ic = make_app_icon(st)
            self.assertFalse(ic.isNull(), f"icon for {st} should not be null")

        tip = format_tooltip("状态：" + "很长的描述" * 30, "自动同步：12:00 (10分后)")
        self.assertLessEqual(len(tip), 120)

    def test_scheduler_state_machine(self) -> None:
        now_m = [1000.0]
        now_w = [1_700_000_000.0]
        busy = [False]
        recording = [False]

        sched = AutoSyncScheduler(
            is_busy_fn=lambda: busy[0],
            is_recording_fn=lambda: recording[0],
            mono_fn=lambda: now_m[0],
            wall_fn=lambda: now_w[0],
        )
        triggers: list[int] = []
        sched.trigger_sync.connect(lambda: triggers.append(1))

        sched.configure(enabled=True, interval_minutes=60, pause_when_recording=True, notify_on_new=True)
        self.assertEqual(sched.state, "waiting")
        self.assertEqual(sched.tick(), "waiting")
        self.assertEqual(len(triggers), 0)

        # Advance in normal heartbeat steps (<90s wall jump) to due while busy -> deferred
        now_m[0] += 3550.0
        now_w[0] += 3550.0
        self.assertEqual(sched.tick(), "waiting")
        now_m[0] += 50.0
        now_w[0] += 50.0
        busy[0] = True
        self.assertEqual(sched.tick(), "deferred_busy")
        self.assertEqual(sched.state, "deferred")
        self.assertEqual(len(triggers), 0)

        # Advance past 5m defer in heartbeat steps while recording -> deferred_recording
        busy[0] = False
        recording[0] = True
        now_m[0] += 250.0
        now_w[0] += 250.0
        self.assertEqual(sched.tick(), "waiting")
        now_m[0] += 50.0
        now_w[0] += 50.0
        self.assertEqual(sched.tick(), "deferred_recording")
        self.assertEqual(sched.state, "deferred")
        self.assertEqual(len(triggers), 0)

        # Clear recording and advance in heartbeat steps -> triggers!
        recording[0] = False
        now_m[0] += 250.0
        now_w[0] += 250.0
        self.assertEqual(sched.tick(), "waiting")
        now_m[0] += 50.0
        now_w[0] += 50.0
        self.assertEqual(sched.tick(), "triggered")
        self.assertEqual(len(triggers), 1)
        self.assertEqual(sched.state, "waiting")

        # Sleep-wake jump (>90s wall jump while due) -> 30s grace
        now_m[0] += 3600.0
        now_w[0] += 3700.0  # >90s jump from _last_tick_wall
        self.assertEqual(sched.tick(), "wake_grace")
        self.assertEqual(len(triggers), 1)
        now_m[0] += 31.0
        now_w[0] += 31.0
        self.assertEqual(sched.tick(), "triggered")
        self.assertEqual(len(triggers), 2)

        # Auth circuit breaker + dedup + recovery
        self.assertTrue(sched.pause_for_auth())
        self.assertFalse(sched.pause_for_auth())
        self.assertEqual(sched.state, "paused_auth")
        now_m[0] += 7200.0
        now_w[0] += 7200.0
        self.assertEqual(sched.tick(), "noop")
        sched.note_auth_recovered()
        self.assertEqual(sched.state, "waiting")

        sched.stop()

    def test_wake_server_and_activate_roundtrip(self) -> None:
        import subprocess

        srv = WakeServer()
        got: list[bool] = []
        srv.activated.connect(lambda: got.append(True))
        self.assertTrue(srv.start(self._tmp))
        try:
            loop = QEventLoop()
            out_lines: list[str] = []
            code = (
                "from pathlib import Path; "
                "from gui.single_instance import try_activate_existing; "
                f"print('OK' if try_activate_existing(Path(r'{self._tmp}'), timeout_ms=1500) else 'FAIL')"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", code],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            def _poll() -> None:
                if proc.poll() is not None:
                    out_lines.append((proc.stdout.read() if proc.stdout else "").strip())
                    loop.quit()
                else:
                    QTimer.singleShot(30, _poll)

            QTimer.singleShot(30, _poll)
            QTimer.singleShot(4000, loop.quit)
            loop.exec()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=2)

            self.assertEqual(out_lines, ["OK"])
            self.assertEqual(got, [True])
        finally:
            srv.stop()

    def test_mainwindow_silent_auto_sync_and_close_to_tray(self) -> None:
        import gui.main_window as mw
        import gui.paths as gp

        (self._tmp / "config.yaml").write_text(
            (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        orig_gp = gp.app_root
        orig_mw = mw.app_root
        gp.app_root = lambda: self._tmp
        mw.app_root = lambda: self._tmp
        try:
            win = mw.MainWindow()
            try:
                # 1. Auto sync never calls _persist_cfg or QMessageBox when missing communities/creds
                with (
                    mock.patch.object(win, "_persist_cfg", side_effect=AssertionError("must not persist")),
                    mock.patch.object(QMessageBox, "information", side_effect=AssertionError("no modal")),
                    mock.patch.object(QMessageBox, "warning", side_effect=AssertionError("no modal")),
                ):
                    win.on_sync(full=False, auto=True)

                # 2. Auto sync worker fail on auth error trips circuit breaker without modal
                win.scheduler.configure(enabled=True, interval_minutes=60)
                win._current_sync_auto = True
                with mock.patch.object(QMessageBox, "warning", side_effect=AssertionError("no modal")):
                    win._on_worker_fail("HTTP 401: Unauthorized")
                self.assertEqual(win.scheduler.state, "paused_auth")

                # 3. close_to_tray=True + visible tray -> close() hides instead of closing
                win.prefs["close_to_tray"] = True
                win.show()
                with (
                    mock.patch.object(win.tray, "is_visible", return_value=True),
                    mock.patch.object(win.tray, "notify", return_value=True),
                ):
                    win.close()
                    self.assertFalse(win.isVisible())

                # 4. request_quit() forces real close
                with mock.patch.object(win.tray, "is_visible", return_value=True):
                    win.request_quit()
                    self.assertTrue(win._force_quit)
            finally:
                try:
                    win.scheduler.stop()
                    win._wake_server.stop()
                    win.tray.shutdown()
                    win.live_tab.shutdown()
                    win.recent_tab.shutdown()
                except Exception:
                    pass
                win.deleteLater()
        finally:
            gp.app_root = orig_gp
            mw.app_root = orig_mw


if __name__ == "__main__":
    unittest.main()
