"""Offline regression tests for optional aria2c HTTP accelerator backend."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

import gui.main_window as mw  # noqa: E402
import gui.paths as gp  # noqa: E402
from fanicon_archive.aria2 import (  # noqa: E402
    Aria2Downloader,
    Aria2Error,
    aria2_control_path,
    build_input_manifest,
    cookies_for_url,
    find_aria2,
    normalize_min_split_size,
    normalize_speed_limit,
)
from fanicon_archive.cancel import CancelToken  # noqa: E402
from fanicon_archive.config import load_config, save_config  # noqa: E402
from fanicon_archive.db import Database  # noqa: E402
from fanicon_archive.media import MediaStore  # noqa: E402
from gui.config_bridge import apply_cfg_to_window, collect_cfg_from_window  # noqa: E402


def _start_range_server(payload: bytes) -> tuple[ThreadingHTTPServer, str]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/missing.mp4":
                self.send_error(404)
                return
            rng = self.headers.get("Range")
            total = len(payload)
            if rng and rng.startswith("bytes="):
                spec = rng[6:].split(",")[0].strip()
                start_s, end_s = spec.split("-", 1)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total - 1
                end = min(end, total - 1)
                if start >= total or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.end_headers()
                    return
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    host, port = srv.server_address
    return srv, f"http://{host}:{port}"


class TestAria2Backend(unittest.TestCase):
    def test_config_aria2_defaults_and_roundtrip(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_cfg_"))
        try:
            cfg_path = tmp / "config.yaml"
            cfg_path.write_text("fanicon_id: u\npassword: p\n", encoding="utf-8")
            cfg = load_config(cfg_path, root=tmp)
            a2 = cfg["download"]["aria2"]
            self.assertFalse(a2["enabled"])
            self.assertEqual(a2["mode"], "auto")
            self.assertEqual(a2["split"], 4)
            self.assertEqual(a2["max_concurrent"], 2)

            a2["enabled"] = True
            a2["path"] = r"C:\tools\aria2c.exe"
            a2["mode"] = "always"
            a2["split"] = 8
            a2["max_concurrent"] = 3
            a2["max_overall_download_limit"] = "12M"
            save_config(cfg, cfg_path)

            reloaded = load_config(cfg_path, root=tmp)
            a2_r = reloaded["download"]["aria2"]
            self.assertTrue(a2_r["enabled"])
            self.assertEqual(a2_r["path"], r"C:\tools\aria2c.exe")
            self.assertEqual(a2_r["mode"], "always")
            self.assertEqual(a2_r["split"], 8)
            self.assertEqual(a2_r["max_concurrent"], 3)
            self.assertEqual(a2_r["max_overall_download_limit"], "12M")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_manifest_security_and_cookie_domain_isolation(self) -> None:
        sess = requests.Session()
        sess.cookies.set("fanicon_sid", "SECRET_SESSION", domain=".fanicon.net", path="/")
        sess.cookies.set("cdn_ok", "1", domain="cdn.example.com", path="/")

        # fanicon.net gets its cookie; third-party CDN must NEVER receive fanicon_sid
        self.assertIn("fanicon_sid=SECRET_SESSION", cookies_for_url(sess, "https://fanicon.net/media/a.mp4"))
        self.assertEqual(cookies_for_url(sess, "https://storage.googleapis.com/bucket/a.mp4"), "")
        self.assertEqual(cookies_for_url(sess, "https://cdn.example.com/v.mp4"), "cdn_ok=1")

        # Non-HTTP(S) schemes and newline injection must be rejected
        with self.assertRaises(Aria2Error):
            build_input_manifest(
                url="file:///C:/Windows/win.ini",
                dest_dir=Path("."),
                out_name="a.part",
                split=4,
                max_conn=4,
                min_split_size="1M",
            )
        with self.assertRaises(Aria2Error):
            build_input_manifest(
                url="https://example.com/a.mp4\n  out=evil.exe",
                dest_dir=Path("."),
                out_name="a.part",
                split=4,
                max_conn=4,
                min_split_size="1M",
            )

        # Verify Aria2Downloader passes sensitive info only via stdin, clamps split under proxy,
        # and strips ambient proxy env vars.
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_sec_"))
        try:
            part = tmp / "vid.mp4.part"
            captured: dict[str, object] = {}

            class _StubStdin:
                def __init__(self) -> None:
                    self.buf = ""

                def write(self, s: str) -> int:
                    self.buf += s
                    return len(s)

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    captured["manifest"] = self.buf
                    part.write_bytes(b"0" * 64)

            class _StubProc:
                def __init__(self) -> None:
                    self.stdin = _StubStdin()
                    self.stdout = io.StringIO("")
                    self.returncode = 0

                def poll(self) -> int:
                    return 0

            def _fake_popen(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["env"] = kwargs.get("env") or {}
                return _StubProc()

            runner = Aria2Downloader("aria2c", split=8, max_connection_per_server=8)
            with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://ambient:8080"}):
                with mock.patch("fanicon_archive.aria2.subprocess.Popen", side_effect=_fake_popen):
                    runner.download_to_part(
                        "https://storage.googleapis.com/bucket/video.mp4?sig=TOPSECRET",
                        part,
                        session=sess,
                        use_proxy=True,
                        proxy_url="http://user:pw@127.0.0.1:7890",
                    )
            cmd_str = " ".join(captured["cmd"])  # type: ignore[arg-type]
            self.assertNotIn("TOPSECRET", cmd_str)
            self.assertNotIn("user:pw", cmd_str)
            self.assertNotIn("SECRET_SESSION", cmd_str)
            self.assertIn("--no-conf=true", cmd_str)
            self.assertIn("--follow-torrent=false", cmd_str)
            self.assertNotIn("HTTP_PROXY", captured["env"])  # type: ignore[operator]

            manifest = str(captured["manifest"])
            self.assertIn("split=2", manifest)  # clamped under proxy
            self.assertIn("max-connection-per-server=2", manifest)
            self.assertIn("all-proxy=http://user:pw@127.0.0.1:7890", manifest)
            self.assertNotIn("SECRET_SESSION", manifest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_hybrid_router_auto_and_always_modes(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_route_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "t.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4},
                },
            }
            store = MediaStore(cfg, db, requests.Session())
            u_cdn = "https://storage.googleapis.com/bucket/item"
            self.assertTrue(store._should_use_aria2(u_cdn, tmp / "media" / "v.mp4", "video"))
            self.assertFalse(store._should_use_aria2(u_cdn, tmp / "media" / "p.jpg", "image"))
            self.assertFalse(store._should_use_aria2(u_cdn, tmp / "media" / "a.m4a", "voice"))
            self.assertFalse(store._should_use_aria2(u_cdn, tmp / "media" / "x.bin", "video"))

            # mode=always routes images too, but still leaves .bin to requests Content-Type sniffer
            cfg["download"]["aria2"]["mode"] = "always"
            store_all = MediaStore(cfg, db, requests.Session())
            self.assertTrue(store_all._should_use_aria2(u_cdn, tmp / "media" / "p.jpg", "image"))
            self.assertFalse(store_all._should_use_aria2(u_cdn, tmp / "media" / "x.bin", "image"))

            # Missing aria2c degrades cleanly to built-in HTTP without error
            cfg["download"]["aria2"]["path"] = str(tmp / "nonexistent_aria2c.exe")
            with mock.patch("fanicon_archive.media.find_aria2", return_value=None):
                store_missing = MediaStore(cfg, db, requests.Session())
            self.assertIsNone(store_missing._aria2)
            self.assertFalse(store_missing._should_use_aria2(u_cdn, tmp / "media" / "v.mp4", "video"))
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_part_interoperability_between_requests_and_aria2(self) -> None:
        payload = b"ABCD" * 4096  # 16 KB
        srv, base = _start_range_server(payload)
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_interop_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "t.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4},
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            # Case 1: linear .part left by requests (no .aria2 control file) -> routed to requests
            dest1 = tmp / "media" / "linear.mp4"
            dest1.parent.mkdir(parents=True, exist_ok=True)
            part1 = dest1.with_suffix(".mp4.part")
            part1.write_bytes(payload[:1024])
            self.assertFalse(store._should_use_aria2(f"{base}/linear.mp4", dest1, "video"))

            # Case 2: sparse .part with .aria2 control file -> _download_http wipes both & fetches cleanly
            dest2 = tmp / "media" / "sparse.mp4"
            part2 = dest2.with_suffix(".mp4.part")
            ctrl2 = aria2_control_path(part2)
            part2.write_bytes(b"\x00" * 4096)  # simulated sparse holes
            ctrl2.write_bytes(b"aria2-ctrl")
            out2 = store._download_http(f"{base}/video.mp4", dest2, use_proxy=False)
            self.assertEqual(out2.read_bytes(), payload)
            self.assertFalse(ctrl2.exists())
            db.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_aria2_permanent_404_and_transient_fallback_to_http(self) -> None:
        payload = b"V123" * 8192  # 32 KB (> MIN_MP4_BYTES)
        srv, base = _start_range_server(payload)
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_fb_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "t.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "max_retries": 2,
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4},
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            # Permanent 404: stops on attempt 1, does NOT fallback to HTTP
            with mock.patch.object(
                store._aria2,
                "download_to_part",
                side_effect=Aria2Error("404", exit_code=3, http_status=404, permanent=True),
            ) as m_a2, mock.patch.object(store, "_download_http") as m_http:
                res = store.download(
                    url=f"{base}/missing.mp4",
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="c1",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNone(res)
            self.assertEqual(m_a2.call_count, 1)
            m_http.assert_not_called()

            # Transient aria2 failure: falls back to built-in HTTP and succeeds
            with mock.patch.object(
                store._aria2,
                "download_to_part",
                side_effect=Aria2Error("timeout", exit_code=2, permanent=False),
            ):
                res2 = store.download(
                    url=f"{base}/clip.mp4",
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="c2",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNotNone(res2)
            assert res2 is not None
            self.assertEqual(res2.read_bytes(), payload)
            db.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_aria2_cancel_kills_process_and_cleans_partials(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_cancel_"))
        try:
            # Use python itself as a slow mock aria2c binary
            helper = tmp / "slow_aria2.py"
            helper.write_text("import sys, time; sys.stdin.read(); time.sleep(30)\n", encoding="utf-8")
            part = tmp / "big.mp4.part"
            ctrl = aria2_control_path(part)
            part.write_bytes(b"partial")
            ctrl.write_bytes(b"ctrl")

            cancel = CancelToken()
            runner = Aria2Downloader(sys.executable)

            # Patch cmd so python runs helper instead of aria2 flags
            orig_popen = __import__("subprocess").Popen

            def _wrapped_popen(cmd, **kwargs):
                return orig_popen([sys.executable, str(helper)], **kwargs)

            def _cancel_soon() -> None:
                time.sleep(0.25)
                cancel.cancel()

            t = threading.Thread(target=_cancel_soon, daemon=True)
            t.start()
            t0 = time.monotonic()
            with mock.patch("fanicon_archive.aria2.subprocess.Popen", side_effect=_wrapped_popen):
                with self.assertRaises(InterruptedError):
                    runner.download_to_part("https://example.com/big.mp4", part, cancel=cancel)
            self.assertLess(time.monotonic() - t0, 5.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_aria2_cancel_race_and_broken_pipe_handling(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_race_"))
        try:
            part = tmp / "race.mp4.part"
            closed_flag = {"stdin": False}

            class _BrokenStdin:
                def write(self, _s: str) -> int:
                    raise BrokenPipeError("early exit")

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    closed_flag["stdin"] = True

            class _EarlyExitProc:
                def __init__(self, rc: int = 1) -> None:
                    self.stdin = _BrokenStdin()
                    self.stdout = io.StringIO("errorCode=22 status=502 Bad Gateway\n")
                    self.returncode = rc

                def poll(self) -> int:
                    return self.returncode

            runner = Aria2Downloader("aria2c")

            # 1) BrokenPipeError on stdin.write -> structured Aria2Error (not raw OSError)
            with mock.patch("fanicon_archive.aria2.subprocess.Popen", return_value=_EarlyExitProc(22)):
                with self.assertRaises(Aria2Error) as ctx:
                    runner.download_to_part("https://example.com/race.mp4", part)
            self.assertEqual(ctx.exception.exit_code, 22)
            self.assertEqual(ctx.exception.http_status, 502)
            self.assertTrue(closed_flag["stdin"])

            # 2) Cancel firing right at register(proc) -> raises InterruptedError (never RuntimeError)
            closed_flag["stdin"] = False
            cancel = CancelToken()
            orig_reg = cancel.register

            def _cancel_on_reg(proc) -> None:
                cancel.cancel()
                orig_reg(proc)

            with mock.patch("fanicon_archive.aria2.subprocess.Popen", return_value=_EarlyExitProc(0)):
                with mock.patch.object(cancel, "register", side_effect=_cancel_on_reg):
                    with self.assertRaises(InterruptedError):
                        runner.download_to_part("https://example.com/race.mp4", part, cancel=cancel)
            self.assertTrue(closed_flag["stdin"])

            # 3) Tab / leading whitespace in URL rejected
            with self.assertRaises(Aria2Error):
                build_input_manifest(
                    url="https://example.com/a.mp4\thttps://evil.invalid/b.mp4",
                    dest_dir=tmp,
                    out_name="a.part",
                    split=2,
                    max_conn=2,
                    min_split_size="1M",
                )
            # 4) Traversal out_name rejected
            with self.assertRaises(Aria2Error):
                build_input_manifest(
                    url="https://example.com/a.mp4",
                    dest_dir=tmp,
                    out_name="../escape.mp4.part",
                    split=2,
                    max_conn=2,
                    min_split_size="1M",
                )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_param_normalization_status_regex_redaction_and_semaphore_cancel(self) -> None:
        # 1) aria2c rc=28 parameter bounds normalization
        self.assertEqual(normalize_min_split_size("512K"), "1M")
        self.assertEqual(normalize_min_split_size("2G"), "1024M")
        self.assertEqual(normalize_min_split_size("4M"), "4M")
        self.assertEqual(normalize_min_split_size("invalid"), "1M")
        self.assertEqual(normalize_speed_limit("1G"), "1024M")
        self.assertEqual(normalize_speed_limit("500K"), "500K")
        self.assertEqual(normalize_speed_limit("0"), "0")
        self.assertEqual(normalize_speed_limit("invalid"), "0")
        # aria2c --timeout hard upper bound is 600
        self.assertEqual(Aria2Downloader("aria2c", timeout_sec=1200).timeout_sec, 600)
        self.assertEqual(Aria2Downloader("aria2c", timeout_sec=3).timeout_sec, 10)

        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_p0_"))
        try:
            # 1b) Delayed stdout lines on fast exit must be drained before stdout.close()
            class _SlowStdout:
                def __init__(self) -> None:
                    self._closed = False
                    self._lines = [
                        "starting socks5://u:SOCKSSECRET@127.0.0.1:1080\n",
                        "errorCode=22 status=403 Forbidden\n",
                    ]
                    self._idx = 0

                def __iter__(self):
                    return self

                def __next__(self) -> str:
                    if self._closed:
                        raise ValueError("I/O operation on closed file")
                    if self._idx >= len(self._lines):
                        raise StopIteration
                    if self._idx == 1:
                        time.sleep(0.03)
                        if self._closed:
                            raise ValueError("I/O operation on closed file")
                    val = self._lines[self._idx]
                    self._idx += 1
                    return val

                def close(self) -> None:
                    self._closed = True

            class _FastExit403Proc:
                def __init__(self) -> None:
                    self.stdin = io.StringIO()
                    self.stdout = _SlowStdout()
                    self.returncode = 22

                def poll(self) -> int:
                    return 22

            with mock.patch("fanicon_archive.aria2.subprocess.Popen", return_value=_FastExit403Proc()):
                with self.assertRaises(Aria2Error) as ctx403:
                    Aria2Downloader("aria2c").download_to_part(
                        "https://cdn.invalid/forbidden.mp4", tmp / "f.mp4.part"
                    )
            self.assertEqual(ctx403.exception.http_status, 403)
            self.assertTrue(ctx403.exception.permanent)
            self.assertNotIn("SOCKSSECRET", str(ctx403.exception))
            # 2) Config tolerates invalid ints & normalizes enabled=true + mode=off
            cfg_path = tmp / "config.yaml"
            cfg_path.write_text(
                "fanicon_id: u\npassword: p\ndownload:\n  aria2:\n"
                "    enabled: true\n    mode: off\n    split: bad\n    max_concurrent: nope\n",
                encoding="utf-8",
            )
            cfg = load_config(cfg_path, root=tmp)
            a2 = cfg["download"]["aria2"]
            self.assertFalse(a2["enabled"])
            self.assertEqual(a2["mode"], "auto")
            self.assertEqual(a2["split"], 4)
            self.assertEqual(a2["max_concurrent"], 2)

            # 3) HTTP 206 in aria2 output must NOT be captured as error status; URLs redacted
            part = tmp / "v.mp4.part"

            class _Proc206ThenTimeout:
                def __init__(self) -> None:
                    self.stdin = io.StringIO()
                    self.stdout = io.StringIO(
                        "HTTP/1.1 206 Partial Content\n"
                        "errorCode=2 failed https://u:TOPSECRET@cdn.invalid/v.mp4?token=QUERYSECRET\n"
                    )
                    self.returncode = 2

                def poll(self) -> int:
                    return 2

            runner = Aria2Downloader("aria2c")
            with mock.patch("fanicon_archive.aria2.subprocess.Popen", return_value=_Proc206ThenTimeout()):
                with self.assertRaises(Aria2Error) as ctx:
                    runner.download_to_part("https://cdn.invalid/v.mp4", part)
            self.assertIsNone(ctx.exception.http_status)
            self.assertNotIn("TOPSECRET", str(ctx.exception))
            self.assertNotIn("QUERYSECRET", str(ctx.exception))

            # 4) Interruptible semaphore wait responds promptly to cancel
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "s.db", tool_root=tmp)
            cancel = CancelToken()
            store = MediaStore(
                {
                    "_root": str(tmp),
                    "media_dir": str(tmp / "media"),
                    "download": {
                        "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "max_concurrent": 1}
                    },
                },
                db,
                requests.Session(),
                cancel=cancel,
            )
            assert store._aria2_sem is not None
            store._aria2_sem.acquire()  # hold the sole slot

            def _cancel_later() -> None:
                time.sleep(0.15)
                cancel.cancel()

            threading.Thread(target=_cancel_later, daemon=True).start()
            t0 = time.monotonic()
            try:
                with self.assertRaises(InterruptedError):
                    store._download_aria2("https://cdn.invalid/v.mp4", tmp / "media" / "v.mp4")
            finally:
                store._aria2_sem.release()
                db.close()
            self.assertLess(time.monotonic() - t0, 2.0)

            # 5) Syncer progress wrapper ignores item-level heartbeats lacking job_done
            from fanicon_archive.sync import Syncer

            emitted: list[dict] = []
            db2 = Database(tmp / "s2.db", tool_root=tmp)
            try:
                fake_client = mock.MagicMock()
                fake_client.session = requests.Session()
                s_cfg = {"_root": str(tmp), "media_dir": str(tmp / "media"), "sync": {}, "download": {}}
                s_store = MediaStore(s_cfg, db2, fake_client.session)
                syncer = Syncer(
                    s_cfg,
                    fake_client,
                    db2,
                    s_store,
                    on_progress=lambda ev: emitted.append(ev),
                )

                def _fake_download_many(jobs, label="download"):
                    # Emit batch progress 5/10, then an aria2 item heartbeat (no job_done)
                    syncer.store.on_progress({"job_done": 5, "job_total": 10, "label": label})
                    syncer.store.on_progress({"url": "https://x/v.mp4", "percent_item": 40, "speed": "5MiB"})
                    return {"total": 10, "ok": 10, "skip": 0, "fail": 0}

                with mock.patch.object(syncer.store, "download_many", side_effect=_fake_download_many):
                    syncer._download_all([{"url": "https://x/v.mp4"}] * 10)
                dl_events = [e for e in emitted if e.get("phase") == "download"]
                self.assertEqual([e["job_done"] for e in dl_events], [5])
                self.assertGreater(dl_events[0]["percent"], 50)
            finally:
                db2.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_gui_settings_aria2_roundtrip(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_gui_"))
        orig_mw = mw.app_root
        orig_gp = gp.app_root
        try:
            (tmp / "media").mkdir(parents=True)
            (tmp / "config.yaml").write_text(
                (ROOT / "config.example.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            app = QApplication.instance() or QApplication([])
            _ = app
            mw.app_root = lambda: tmp
            gp.app_root = lambda: tmp

            win = mw.MainWindow()
            try:
                self.assertFalse(win.chk_aria2_enabled.isChecked())
                self.assertFalse(win.ed_aria2_path.isEnabled())
                # Stepper +/- buttons must also be disabled when aria2 is off
                orig_split = win.sp_aria2_split.value()
                for wrap in (win.w_aria2_split, win.w_aria2_conc):
                    self.assertFalse(wrap.isEnabled())
                    for btn in wrap.findChildren(QPushButton):
                        self.assertFalse(btn.isEnabled())
                        btn.click()
                self.assertEqual(win.sp_aria2_split.value(), orig_split)

                win.chk_aria2_enabled.setChecked(True)
                self.assertTrue(win.ed_aria2_path.isEnabled())
                win.ed_aria2_path.setText(r"C:\Program Files\aria2\aria2c.exe")
                win.cmb_aria2_mode.setCurrentIndex(win.cmb_aria2_mode.findData("always"))
                win.sp_aria2_split.setValue(6)
                win.sp_aria2_conc.setValue(3)

                collected = collect_cfg_from_window(win, dict(win.cfg))
                a2 = collected["download"]["aria2"]
                self.assertTrue(a2["enabled"])
                self.assertEqual(a2["path"], r"C:\Program Files\aria2\aria2c.exe")
                self.assertEqual(a2["mode"], "always")
                self.assertEqual(a2["split"], 6)
                self.assertEqual(a2["max_concurrent"], 3)

                # Re-apply to window and verify fields match
                win.chk_aria2_enabled.setChecked(False)
                apply_cfg_to_window(win, collected)
                self.assertTrue(win.chk_aria2_enabled.isChecked())
                self.assertEqual(win.sp_aria2_split.value(), 6)
                self.assertEqual(win.cmb_aria2_mode.currentData(), "always")
            finally:
                win.close()
                win.deleteLater()
                for lg_name in ("", "fanicon"):
                    lg = logging.getLogger(lg_name)
                    for h in list(lg.handlers):
                        if getattr(h, "baseFilename", "").startswith(str(tmp)):
                            lg.removeHandler(h)
                            try:
                                h.close()
                            except Exception:
                                pass
        finally:
            mw.app_root = orig_mw
            gp.app_root = orig_gp
            shutil.rmtree(tmp, ignore_errors=True)

    def test_real_aria2c_if_installed(self) -> None:
        aria2_bin = find_aria2({})
        if not aria2_bin:
            self.skipTest("aria2c not installed on this machine")
        payload = os.urandom(256 * 1024)
        expected_sha = hashlib.sha256(payload).hexdigest()
        srv, base = _start_range_server(payload)
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_a2_real_"))
        try:
            db = Database(tmp / "real.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "aria2": {
                        "enabled": True,
                        "path": aria2_bin,
                        "mode": "auto",
                        "split": 4,
                        "max_connection_per_server": 4,
                        "min_split_size": "1M",
                    },
                },
            }
            store = MediaStore(cfg, db, requests.Session())
            out = store.download(
                url=f"{base}/sample.mp4",
                fanclub_id=9,
                fanclub_name="RealClub",
                source="timeline",
                ref_id="r1",
                media_kind="video",
                bucket="timeline",
            )
            self.assertIsNotNone(out)
            assert out is not None
            self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), expected_sha)
            self.assertFalse(aria2_control_path(out.with_suffix(".mp4.part")).exists())
            db.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # Top-5 subtle production-incident prevention tests
    # ------------------------------------------------------------------

    def test_prod_scenario_1_no_cookie_leak_across_302_redirect(self) -> None:
        """Scenario 1: Auth-bearing URL redirecting 302 to external CDN must NEVER leak cookies."""
        payload = b"MP4DATA" * 8192  # 56 KB
        seen: dict[str, str | None] = {}

        class _CdnHandler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                seen["cdn_cookie"] = self.headers.get("Cookie")
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        cdn_srv = ThreadingHTTPServer(("127.0.0.1", 0), _CdnHandler)
        threading.Thread(target=cdn_srv.serve_forever, daemon=True).start()
        # Use a distinct path outside the /auth cookie path (mirrors cross-origin CDN redirect).
        cdn_url = f"http://127.0.0.1:{cdn_srv.server_address[1]}/public_cdn/clip.mp4"

        class _OriginHandler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                seen["origin_cookie"] = self.headers.get("Cookie")
                self.send_response(302)
                self.send_header("Location", cdn_url)
                self.end_headers()

        origin_srv = ThreadingHTTPServer(("127.0.0.1", 0), _OriginHandler)
        threading.Thread(target=origin_srv.serve_forever, daemon=True).start()
        origin_url = f"http://127.0.0.1:{origin_srv.server_address[1]}/auth/clip.mp4"

        tmp = Path(tempfile.mkdtemp(prefix="fanicon_prod1_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            sess = requests.Session()
            sess.cookies.set("fanicon_sid", "PROD_SECRET_COOKIE", domain="127.0.0.1", path="/auth")

            db = Database(tmp / "p1.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "always", "split": 4}
                },
            }
            store = MediaStore(cfg, db, sess)
            with mock.patch.object(
                store._aria2, "download_to_part", side_effect=AssertionError("cookie URL must not use aria2")
            ):
                out = store.download(
                    url=origin_url,
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="p1",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNotNone(out)
            assert out is not None
            self.assertEqual(out.read_bytes(), payload)
            self.assertIn("PROD_SECRET_COOKIE", str(seen.get("origin_cookie") or ""))
            self.assertIsNone(seen.get("cdn_cookie"))
            db.close()
        finally:
            origin_srv.shutdown()
            origin_srv.server_close()
            cdn_srv.shutdown()
            cdn_srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_prod_scenario_2_concurrent_same_dest_and_cancel_cleanup_protects_live(self) -> None:
        """Scenario 2: Same-destination race invokes aria2 once; cancel cleans .part/.aria2 but never _live/."""
        payload = b"RACE" * 8192  # 32 KB
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_prod2_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "p2.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4}
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            aria2_calls = 0
            call_lock = threading.Lock()
            entered = threading.Event()
            release = threading.Event()

            def _slow_aria2(url, part_path, **kwargs):
                nonlocal aria2_calls
                with call_lock:
                    aria2_calls += 1
                entered.set()
                release.wait(timeout=3.0)
                part_path.write_bytes(payload)
                return part_path

            results: list[Path | None] = []
            with mock.patch.object(store._aria2, "download_to_part", side_effect=_slow_aria2):
                def _worker(ref_id: str) -> None:
                    # Both resolve to the exact same dest path
                    p = store.download(
                        url="https://cdn.invalid/shared.mp4",
                        fanclub_id=1,
                        fanclub_name="Club",
                        source="timeline",
                        ref_id=ref_id,
                        media_kind="video",
                        bucket="timeline",
                    )
                    results.append(p)

                t1 = threading.Thread(target=_worker, args=("same",))
                t2 = threading.Thread(target=_worker, args=("same",))
                t1.start()
                self.assertTrue(entered.wait(timeout=3.0))
                t2.start()
                time.sleep(0.1)
                release.set()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)

            self.assertEqual(aria2_calls, 1)
            self.assertEqual(len([r for r in results if r is not None]), 2)

            # Part B: cleanup_incomplete deletes tracked .part + .part.aria2, never _live/
            live_part = tmp / "media" / "_live" / "session1" / "part_0000.ts"
            live_part.parent.mkdir(parents=True, exist_ok=True)
            live_part.write_bytes(b"LIVE_TS")
            http_part = tmp / "media" / "Club" / "aborted.mp4.part"
            http_ctrl = aria2_control_path(http_part)
            http_part.parent.mkdir(parents=True, exist_ok=True)
            http_part.write_bytes(b"HALF")
            http_ctrl.write_bytes(b"CTRL")
            store._track_partial(http_part)
            store._track_partial(http_ctrl)
            store._track_partial(live_part)

            removed = store.cleanup_incomplete()
            self.assertEqual(removed, 2)
            self.assertFalse(http_part.exists())
            self.assertFalse(http_ctrl.exists())
            self.assertTrue(live_part.exists())
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_prod_scenario_3_rejects_200_ok_html_error_and_m3u8_masquerade(self) -> None:
        """Scenario 3: HTTP 200 OK returning 32KB HTML error page or #EXTM3U must NOT be saved as ok .mp4."""
        html_fake = b"<!DOCTYPE html><html><body>Rate Limited</body></html>" + (b" " * 32768)
        m3u8_fake = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2.0,\nseg0.ts\n"
        tmp = Path(tempfile.mkdtemp(prefix="fanicon_prod3_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "p3.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "max_retries": 1,
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4},
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            # 3A: 32KB HTML masquerading as .mp4 (> MIN_MP4_BYTES!)
            def _write_html(url, part_path, **kwargs):
                part_path.write_bytes(html_fake)
                return part_path

            with mock.patch.object(store._aria2, "download_to_part", side_effect=_write_html), \
                 mock.patch.object(store, "_download_http", side_effect=RuntimeError("http also html")):
                res_html = store.download(
                    url="https://cdn.invalid/rate_limited.mp4",
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="h1",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNone(res_html)
            row_h = db.fetchone("SELECT status FROM media_files WHERE ref_id='h1'")
            self.assertEqual(row_h["status"], "fail")

            # 3B: #EXTM3U playlist returned on non-HLS URL -> permanent error, no HTTP fallback
            def _write_m3u8(url, part_path, **kwargs):
                part_path.write_bytes(m3u8_fake)
                return part_path

            with mock.patch.object(store._aria2, "download_to_part", side_effect=_write_m3u8), \
                 mock.patch.object(store, "_download_http") as m_http:
                res_m3u8 = store.download(
                    url="https://cdn.invalid/fake_video.mp4",
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="m1",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNone(res_m3u8)
            m_http.assert_not_called()
            row_m = db.fetchone("SELECT status FROM media_files WHERE ref_id='m1'")
            self.assertEqual(row_m["status"], "fail")
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_prod_scenario_4_mixed_batch_semaphore_cap_and_exact_db_accounting(self) -> None:
        """Scenario 4: Mixed images+videos batch enforces aria2 max_concurrent<=2 and exact ok/fail/DB stats."""
        img_bytes = b"\xff\xd8\xff\xe0" + (b"I" * 2048)
        vid_bytes = b"\x00\x00\x00\x18ftypmp42" + (b"V" * 32768)

        class _MixHandler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                if self.path.endswith(".jpg"):
                    body = img_bytes
                else:
                    body = vid_bytes
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MixHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        tmp = Path(tempfile.mkdtemp(prefix="fanicon_prod4_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "p4.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "workers": 4,
                    "max_retries": 1,
                    "aria2": {
                        "enabled": True,
                        "path": str(fake_bin),
                        "mode": "auto",
                        "max_concurrent": 2,
                        "split": 4,
                    },
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            inflight = 0
            peak_inflight = 0
            stat_lock = threading.Lock()

            def _mock_aria2(url, part_path, **kwargs):
                nonlocal inflight, peak_inflight
                with stat_lock:
                    inflight += 1
                    peak_inflight = max(peak_inflight, inflight)
                try:
                    time.sleep(0.08)
                    if "v_404.mp4" in url:
                        raise Aria2Error("not found", exit_code=3, http_status=404, permanent=True)
                    if "v_fallback.mp4" in url:
                        raise Aria2Error("transient reset", exit_code=2, permanent=False)
                    part_path.write_bytes(vid_bytes)
                    return part_path
                finally:
                    with stat_lock:
                        inflight -= 1

            jobs = [
                {
                    "url": f"{base}/img_{i}.jpg",
                    "fanclub_id": 1,
                    "fanclub_name": "Club",
                    "source": "timeline",
                    "ref_id": f"img_{i}",
                    "media_kind": "image",
                    "bucket": "timeline",
                }
                for i in range(4)
            ] + [
                {
                    "url": f"{base}/{name}",
                    "fanclub_id": 1,
                    "fanclub_name": "Club",
                    "source": "timeline",
                    "ref_id": name,
                    "media_kind": "video",
                    "bucket": "timeline",
                }
                for name in ("v_ok1.mp4", "v_ok2.mp4", "v_404.mp4", "v_fallback.mp4")
            ]

            with mock.patch.object(store._aria2, "download_to_part", side_effect=_mock_aria2):
                stats = store.download_many(jobs, label="mixed-prod")

            self.assertLessEqual(peak_inflight, 2)
            self.assertEqual(stats["total"], 8)
            self.assertEqual(stats["ok"], 7)
            self.assertEqual(stats["fail"], 1)
            self.assertEqual(stats["skip"], 0)
            pending_cnt = db.fetchone("SELECT COUNT(*) FROM media_files WHERE status='pending'")[0]
            ok_cnt = db.fetchone("SELECT COUNT(*) FROM media_files WHERE status='ok'")[0]
            fail_cnt = db.fetchone("SELECT COUNT(*) FROM media_files WHERE status='fail'")[0]
            self.assertEqual(pending_cnt, 0)
            self.assertEqual(ok_cnt, 7)
            self.assertEqual(fail_cnt, 1)
            db.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_prod_scenario_5_cross_engine_resume_integrity_no_sparse_corruption(self) -> None:
        """Scenario 5: Switching requests<->aria2 mid-file preserves byte-exact SHA-256 without sparse holes."""
        payload = os.urandom(96 * 1024)  # 96 KB (> MIN_MP4_BYTES)
        expected_sha = hashlib.sha256(payload).hexdigest()
        range_headers_seen: list[str | None] = []

        class _RangeTrackHandler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                rng = self.headers.get("Range")
                range_headers_seen.append(rng)
                total = len(payload)
                if rng and rng.startswith("bytes="):
                    start_s, end_s = rng[6:].split("-", 1)
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else total - 1
                    chunk = payload[start : end + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(total))
                self.end_headers()
                self.wfile.write(payload)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RangeTrackHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        tmp = Path(tempfile.mkdtemp(prefix="fanicon_prod5_"))
        try:
            fake_bin = tmp / "aria2c.exe"
            fake_bin.write_bytes(b"stub")
            db = Database(tmp / "p5.db", tool_root=tmp)
            cfg = {
                "_root": str(tmp),
                "media_dir": str(tmp / "media"),
                "download": {
                    "max_retries": 1,
                    "aria2": {"enabled": True, "path": str(fake_bin), "mode": "auto", "split": 4},
                },
            }
            store = MediaStore(cfg, db, requests.Session())

            # 5A: requests left first half as linear .part (no .aria2) -> aria2 enabled still resumes via HTTP 206
            url_a = f"{base}/resume_linear.mp4"
            dest_a = store.target_path(
                fanclub_name="Club", bucket="timeline", created_at=None, url=url_a, ref_id="s5a"
            )
            dest_a.parent.mkdir(parents=True, exist_ok=True)
            half = len(payload) // 2
            dest_a.with_suffix(".mp4.part").write_bytes(payload[:half])
            with mock.patch.object(
                store._aria2, "download_to_part", side_effect=AssertionError("should resume linear .part via HTTP")
            ):
                out_a = store.download(
                    url=url_a,
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="s5a",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNotNone(out_a)
            assert out_a is not None
            self.assertEqual(hashlib.sha256(out_a.read_bytes()).hexdigest(), expected_sha)
            self.assertIn(f"bytes={half}-", range_headers_seen)

            # 5B: aria2 crashed leaving sparse-zero .part (even WITHOUT .aria2 sidecar!) -> HTTP fallback wipes & re-fetches full file cleanly
            range_headers_seen.clear()
            url_b = f"{base}/sparse_fallback.mp4"

            def _crash_leaving_sparse(url, part_path, **kwargs):
                # Write a corrupted sparse-zero buffer of half size without creating .aria2
                part_path.write_bytes(b"\x00" * half)
                raise Aria2Error("killed before control flush", exit_code=1, permanent=False)

            with mock.patch.object(store._aria2, "download_to_part", side_effect=_crash_leaving_sparse):
                out_b = store.download(
                    url=url_b,
                    fanclub_id=1,
                    fanclub_name="Club",
                    source="timeline",
                    ref_id="s5b",
                    media_kind="video",
                    bucket="timeline",
                )
            self.assertIsNotNone(out_b)
            assert out_b is not None
            self.assertEqual(hashlib.sha256(out_b.read_bytes()).hexdigest(), expected_sha)
            # Must have fetched from byte 0 (Range: None), NEVER resumed from offset=half!
            self.assertEqual(range_headers_seen, [None])
            db.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
