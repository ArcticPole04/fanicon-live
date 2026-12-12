"""Regression tests for P2 Batch C (TASK-009 + TASK-010):
  - Cross-process DataDirWriteLock (blocks write CLI commands, allows read-only status/doctor, releases on exit)
  - mark_live_interrupted respects alive owner_pid / current_token and reconciles dead PID
  - cleanup_incomplete only deletes tracked non-live partials and preserves _live/*.part*
  - Bounded CancelToken + download_many waits for pool exit before db.close()
  - LiveWatcher.run stops active recorders on KeyboardInterrupt (Ctrl+C)
  - retain_orphan_worker keeps running QThread alive until finished

Run either way:
    python tests/tests_lifecycle_locks.py
    python -m unittest tests_lifecycle_locks -v
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from fanicon_archive.cancel import CancelToken
from fanicon_archive.db import Database
from fanicon_archive.live import LiveWatcher
from fanicon_archive.lock import DataDirWriteLock, PROCESS_OWNER_TOKEN, WriteLockError
from fanicon_archive.media import MediaStore
from fanicon_archive.util import url_fingerprint
from gui.workers import _ORPHAN_WORKERS, retain_orphan_worker


class _SlowHandler(BaseHTTPRequestHandler):
    started_event: threading.Event | None = None
    release_event: threading.Event | None = None

    def do_GET(self) -> None:  # noqa: N802
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            self.release_event.wait(timeout=3.0)
        body = b"hello-world"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


class _DummyQThread(QThread):
    def __init__(self) -> None:
        super().__init__()
        self.gate = threading.Event()

    def run(self) -> None:
        self.gate.wait(timeout=3.0)


class TestLifecycleAndLocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p2c_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _spawn_holder(self, *, acquire: bool, ready_word: str) -> tuple[subprocess.Popen, Path, Path]:
        """Spawn a helper that signals readiness via a file, then blocks.

        The helper writes ``ready_word`` to a ready file (the write lock is
        held at that point when ``acquire`` is true), prints READY, and then
        polls for a go file, so it outlives every parent assertion -- no
        fixed sleep race. File signalling is used instead of a stdin pipe
        because piped stdin is unreliable under the harness sandbox.
        """
        ready_file = self._tmp / f"ready-{ready_word}.txt"
        go_file = self._tmp / f"go-{ready_word}.txt"
        if acquire:
            body = (
                f"lk = DataDirWriteLock(Path({str(self._tmp)!r}), role='test-{ready_word.lower()}').acquire(); "
            )
        else:
            body = ""
        holder_code = (
            "import sys, time; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "from pathlib import Path; "
            "from fanicon_archive.lock import DataDirWriteLock; "
            f"{body}"
            f"Path({str(ready_file)!r}).write_text({ready_word!r}); "
            "print('READY', flush=True); "
            f"_go = Path({str(go_file)!r}); "
            "exec('while not _go.exists():\\n    time.sleep(0.05)')"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", holder_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return proc, ready_file, go_file

    def _wait_ready_file(self, proc: subprocess.Popen, ready_file: Path, *, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if ready_file.exists():
                return
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else "") or ""
                self.fail(f"holder exited early rc={proc.returncode} stderr={err}")
            time.sleep(0.05)
        self.fail(f"holder did not signal readiness within {timeout}s")

    def _release_holder(self, proc: subprocess.Popen, go_file: Path) -> None:
        go_file.write_text("go", encoding="utf-8")
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise

    def test_write_lock_blocks_second_process_and_releases_on_exit(self) -> None:
        cfg_path = self._tmp / "config.yaml"
        db_path = self._tmp / "sqlite.db"
        media_dir = self._tmp / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            f"db_path: {db_path.name}\nmedia_dir: {media_dir.name}\n",
            encoding="utf-8",
        )
        db = Database(db_path, tool_root=self._tmp)
        db.close()

        proc, ready_file, go_file = self._spawn_holder(acquire=True, ready_word="LOCKED")
        try:
            self._wait_ready_file(proc, ready_file)
            self.assertEqual(ready_file.read_text(encoding="utf-8"), "LOCKED")

            # Write CLI commands must fail fast with exit code 3.
            r_sync = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "-c", str(cfg_path), "sync"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_sync.returncode, 3, r_sync.stderr)
            self.assertIn("写锁正被占用", r_sync.stderr)

            r_clean = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "-c", str(cfg_path), "doctor", "--clean"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_clean.returncode, 3, r_clean.stderr)

            # Read-only status and doctor must still work without write lock.
            r_status = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "-c", str(cfg_path), "status"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_status.returncode, 0, r_status.stderr)

            r_doc = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "-c", str(cfg_path), "doctor"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(r_doc.returncode, 0, r_doc.stderr)
            # Holder must still be alive: it only exits on our release signal.
            self.assertIsNone(proc.poll())
        finally:
            self._release_holder(proc, go_file)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

        # Once holder exits, lock can be acquired immediately.
        with DataDirWriteLock(self._tmp, role="after-exit"):
            pass

    def test_write_lock_negative_control_no_lock_no_exit3(self) -> None:
        cfg_path = self._tmp / "config.yaml"
        db_path = self._tmp / "sqlite.db"
        media_dir = self._tmp / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            f"db_path: {db_path.name}\nmedia_dir: {media_dir.name}\n",
            encoding="utf-8",
        )
        db = Database(db_path, tool_root=self._tmp)
        db.close()

        proc, ready_file, go_file = self._spawn_holder(acquire=False, ready_word="READY")
        try:
            self._wait_ready_file(proc, ready_file)
            self.assertEqual(ready_file.read_text(encoding="utf-8"), "READY")
            self.assertIsNone(proc.poll())
            # Negative control: with no lock held, doctor --clean must NOT
            # exit 3 (offline-safe probe; sync is never used here).
            r_clean = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "-c", str(cfg_path), "doctor", "--clean"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(r_clean.returncode, 3, r_clean.stderr)
        finally:
            self._release_holder(proc, go_file)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

    def test_mark_live_interrupted_respects_alive_owner_and_reconciles_dead_pid(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            # Row owned by current process token -> preserved
            id_same = db.start_live_recording(
                fanclub_id=1,
                card_id="c-same",
                title="same",
                url="https://example.invalid/1.m3u8",
                url_fp="fp-same",
                owner_pid=os.getpid(),
                owner_token=PROCESS_OWNER_TOKEN,
            )
            # Row owned by another token, but alive PID -> preserved
            id_alive = db.start_live_recording(
                fanclub_id=1,
                card_id="c-alive",
                title="alive",
                url="https://example.invalid/2.m3u8",
                url_fp="fp-alive",
                owner_pid=os.getpid(),
                owner_token="other-live-token",
            )
            # Row owned by dead PID -> reconciled to partial
            id_dead = db.start_live_recording(
                fanclub_id=1,
                card_id="c-dead",
                title="dead",
                url="https://example.invalid/3.m3u8",
                url_fp="fp-dead",
                owner_pid=999999,
                owner_token="dead-token",
            )

            fixed = db.mark_live_interrupted()
            self.assertEqual(fixed, 1)

            statuses = {
                r["id"]: r["status"]
                for r in db.fetchall("SELECT id, status FROM live_recordings")
            }
            self.assertEqual(statuses[id_same], "recording")
            self.assertEqual(statuses[id_alive], "recording")
            self.assertEqual(statuses[id_dead], "partial")
        finally:
            db.close()

    def test_cleanup_incomplete_only_deletes_tracked_and_preserves_live_parts(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            media_root = self._tmp / "media"
            live_dir = media_root / "_live" / "1-card-ts"
            live_dir.mkdir(parents=True, exist_ok=True)
            live_part = live_dir / "part_0000.ts.part.mp4"
            live_part.write_bytes(b"live-part")

            untracked_part = media_root / "1" / "timeline" / "untracked.jpg.part"
            untracked_part.parent.mkdir(parents=True, exist_ok=True)
            untracked_part.write_bytes(b"untracked")

            tracked_part = media_root / "1" / "timeline" / "tracked.jpg.part"
            tracked_part.write_bytes(b"tracked")

            store = MediaStore(
                {"media_dir": str(media_root), "_root": str(self._tmp)},
                db,
                requests.Session(),
            )
            store._track_partial(tracked_part)
            store._track_partial(live_part)

            removed = store.cleanup_incomplete()
            self.assertEqual(removed, 1)
            self.assertFalse(tracked_part.exists())
            self.assertTrue(untracked_part.exists())
            self.assertTrue(live_part.exists())
        finally:
            db.close()

    def test_bounded_cancel_waits_for_pool_before_db_close(self) -> None:
        started = threading.Event()
        release = threading.Event()
        _SlowHandler.started_event = started
        _SlowHandler.release_event = release
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        port = srv.server_address[1]

        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        token = CancelToken()
        store = MediaStore(
            {"media_dir": str(self._tmp / "media"), "_root": str(self._tmp), "download": {"timeout_sec": 5}},
            db,
            requests.Session(),
            cancel=token,
        )
        try:
            def _cancel_soon() -> None:
                self.assertTrue(started.wait(timeout=2.0))
                time.sleep(0.05)
                token.cancel()
                time.sleep(0.05)
                release.set()

            canceller = threading.Thread(target=_cancel_soon, daemon=True)
            canceller.start()

            jobs = [
                {
                    "url": f"http://127.0.0.1:{port}/a.bin",
                    "fanclub_id": 1,
                    "fanclub_name": "fc",
                    "source": "timeline",
                    "ref_id": "10",
                    "media_kind": "image",
                    "bucket": "timeline",
                }
            ]
            t0 = time.monotonic()
            with self.assertRaises(InterruptedError):
                store.download_many(jobs, workers=1, label="cancel-test")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.5)
            # Must be safe to close DB immediately because download_many waited for pool exit.
            db.close()
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

    def test_live_watcher_ctrl_c_stops_active_recorders(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            client = mock.Mock()
            client.list_my_fanclubs.return_value = [{"fanclub": {"id": 1, "name": "FC"}}]
            watcher = LiveWatcher({"live": {"poll_seconds": 20}}, client, db)
            rec = mock.Mock()
            rec.is_alive.return_value = True
            watcher.recorders["99"] = rec

            with mock.patch.object(watcher, "poll_once", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    watcher.run()

            rec.stop.assert_called_once()
        finally:
            db.close()

    def test_retain_orphan_worker_keeps_running_qthread_alive_until_finished(self) -> None:
        w = _DummyQThread()
        w.start()
        try:
            retain_orphan_worker(w)
            self.assertIn(w, _ORPHAN_WORKERS)
        finally:
            w.gate.set()
            w.wait(2000)
        for _ in range(30):
            self._app.processEvents()
            if w not in _ORPHAN_WORKERS:
                break
            time.sleep(0.02)
        self.assertNotIn(w, _ORPHAN_WORKERS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
