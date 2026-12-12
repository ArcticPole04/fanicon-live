"""Regression tests for P2 Batch D (TASK-008 + TASK-012 + TASK-013):
  - Live drop (>=200KB TS parts, non-zero exit) marks 'partial' + stop_reason='error_exit' and allows LiveWatcher reconnect;
    manual_stop with a failed merge marks 'partial' yet stays suppressed (watcher keys on stop reason);
    manual_stop with a successful merge marks 'stopped'; limit_seconds/limit_bytes marks 'partial' and stays suppressed
  - _concat_ts_to_mp4 preserves .ts parts when _probe_mp4_clean rejects output
  - Separate -protocol_whitelist for local concat (file,concat) vs network HLS (file,http,https,tcp,tls,crypto) + HLS wall-clock timeout
  - iter_cards skips pinned old cards without truncating new cards and breaks on stalled cursor
  - _sync_timeline writes back detail raw_json and rechecks recent live cards without replay

Run either way:
    python tests/tests_live_and_timeline_p2d.py
    python -m unittest tests_live_and_timeline_p2d -v
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive import live as L
from fanicon_archive.client import FaniconClient, PaginationError
from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer


class _DummyProc:
    def __init__(self, rc: int = 0, cmd: list[str] | None = None, on_spawn=None) -> None:
        self.returncode = rc
        self._cmd = cmd or []
        self.stderr = None
        self._polled = False
        if on_spawn:
            on_spawn(self._cmd)

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        return None

    def kill(self):
        return None


class TestP2BatchD(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p2d_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _base_cfg(self) -> dict:
        return {
            "_root": str(self._tmp),
            "media_dir": str(self._tmp / "media"),
            "ffmpeg_path": sys.executable,
            "live": {"segment_seconds": 2, "poll_seconds": 20, "auto_record": True, "max_reconnect_attempts": 3},
            "notify": {"toast": False},
            "proxy": {"enabled": False, "url": ""},
            "download": {"max_retries": 1, "timeout_sec": 5},
        }

    def test_live_drop_marks_partial_and_watcher_allows_reconnect(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            rec = L.LiveRecorder(
                cfg,
                db,
                fanclub_id=1,
                card_id="live-drop-1",
                title="Drop Test",
                url="https://example.invalid/live.m3u8",
            )
            r_obj = rec._register()
            rec.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec.parts_dir / "part_0000.ts").write_bytes(b"T" * (220 * 1024))

            def _fake_popen(cmd, **kw):
                return _DummyProc(rc=1, cmd=cmd)

            with (
                mock.patch.object(L.subprocess, "Popen", side_effect=_fake_popen),
                mock.patch.object(rec, "_merge", return_value=None),
            ):
                rec._run(r_obj)

            row = db.fetchone("SELECT status, stop_reason, attempt_seq FROM live_recordings WHERE id=?", (r_obj.rec_id,))
            self.assertEqual(row["status"], "partial")
            self.assertEqual(row["stop_reason"], "error_exit")
            self.assertEqual(int(row["attempt_seq"]), 1)

            watcher = L.LiveWatcher(cfg, mock.Mock(), db)
            watcher._seen_live.add("live-drop-1")
            watcher.recorders["live-drop-1"] = rec
            watcher.stop_finished()
            # Drop -> partial must release _seen_live for reconnect
            self.assertNotIn("live-drop-1", watcher._seen_live)

            # Manual stop + failed merge -> 'partial' but stays suppressed
            # (watcher suppression follows the stop reason, not status)
            rec_manual = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="live-manual", title="M", url="https://example.invalid/m.m3u8")
            rm = rec_manual._register()
            rm.stop_reason = "manual_stop"
            rec_manual.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec_manual.parts_dir / "part_0000.ts").write_bytes(b"M" * (220 * 1024))
            with mock.patch.object(rec_manual, "_merge", return_value=None):
                rec_manual._finalize(rm)
            row_m = db.fetchone("SELECT status, stop_reason FROM live_recordings WHERE id=?", (rm.rec_id,))
            self.assertEqual(row_m["status"], "partial")
            watcher._seen_live.add("live-manual")
            watcher.recorders["live-manual"] = rec_manual
            watcher.stop_finished()
            self.assertIn("live-manual", watcher._manually_stopped)
            self.assertIn("live-manual", watcher._seen_live)

            # Limit reached -> 'partial' stays suppressed
            rec_lim = L.LiveRecorder(cfg, db, fanclub_id=1, card_id="live-limit", title="L", url="https://example.invalid/l.m3u8")
            rl = rec_lim._register()
            rl.stop_reason = "limit_seconds"
            rec_lim.parts_dir.mkdir(parents=True, exist_ok=True)
            (rec_lim.parts_dir / "part_0000.ts").write_bytes(b"L" * (220 * 1024))
            with mock.patch.object(rec_lim, "_merge", return_value=None):
                rec_lim._finalize(rl)
            watcher._seen_live.add("live-limit")
            watcher.recorders["live-limit"] = rec_lim
            watcher.stop_finished()
            self.assertIn("live-limit", watcher._limit_reached)
            self.assertIn("live-limit", watcher._seen_live)
        finally:
            db.close()

    def test_concat_ts_preserves_parts_when_ffprobe_rejects(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            rec = L.LiveRecorder(
                cfg, db, fanclub_id=1, card_id="probe-fail", title="Probe Fail", url="https://example.invalid/p.m3u8"
            )
            r_obj = rec._register()
            r_obj.stop_reason = "eof"
            rec.parts_dir.mkdir(parents=True, exist_ok=True)
            p0 = rec.parts_dir / "part_0000.ts"
            p0.write_bytes(b"Z" * (220 * 1024))
            seen_cmds: list[list[str]] = []

            def _fake_popen(cmd, **kw):
                seen_cmds.append(list(cmd))
                out_path = Path(cmd[-1])
                out_path.write_bytes(b"M" * (210 * 1024))
                return _DummyProc(rc=0, cmd=cmd)

            with (
                mock.patch.object(L.subprocess, "Popen", side_effect=_fake_popen),
                mock.patch.object(L, "_probe_mp4_clean", return_value=(False, "corrupt moov")),
            ):
                rec._finalize(r_obj)

            self.assertTrue(p0.exists(), "TS part must be preserved when ffprobe rejects merged MP4")
            row = db.fetchone("SELECT status FROM live_recordings WHERE id=?", (r_obj.rec_id,))
            self.assertEqual(row["status"], "partial")
            self.assertGreaterEqual(len(seen_cmds), 1)
            idx_wl = seen_cmds[0].index("-protocol_whitelist")
            self.assertEqual(seen_cmds[0][idx_wl + 1], "file,concat")
        finally:
            db.close()

    def test_ffmpeg_protocol_whitelist_and_hls_wall_clock_timeout(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            rec = L.LiveRecorder(
                cfg, db, fanclub_id=1, card_id="wl-1", title="WL", url="https://example.invalid/s.m3u8"
            )
            r_obj = rec._register()
            cmd = rec._cmd(r_obj)
            self.assertEqual(cmd[cmd.index("-rw_timeout") + 1], "30000000")
            self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file,http,https,tcp,tls,crypto")

            # Verify MediaStore._download_hls injects network whitelist and enforces wall-clock timeout
            cfg["download"]["hls_timeout_sec"] = 60
            store = MediaStore(cfg, db, requests.Session())
            store.ffmpeg = sys.executable
            hls_cmds: list[list[str]] = []

            class _FakeTimer:
                def __init__(self, interval, fn):
                    self.interval = interval
                    self.fn = fn
                    self.daemon = False

                def start(self):
                    self.fn()

                def cancel(self):
                    return None

            class _FakePipe:
                def read(self, n):
                    return ""

            def _fake_hls_popen(hcmd, **kw):
                hls_cmds.append(list(hcmd))
                p = _DummyProc(rc=0, cmd=hcmd)
                p.stderr = _FakePipe()
                return p

            with (
                mock.patch("fanicon_archive.media.subprocess.Popen", side_effect=_fake_hls_popen),
                mock.patch("fanicon_archive.media.threading.Timer", _FakeTimer),
                mock.patch.object(store.cancel, "kill_child"),
            ):
                with self.assertRaises(RuntimeError):
                    store._download_hls("https://example.invalid/vod.m3u8", self._tmp / "vod.mp4")

            self.assertTrue(hls_cmds)
            self.assertEqual(
                hls_cmds[0][hls_cmds[0].index("-protocol_whitelist") + 1],
                "file,http,https,tcp,tls,crypto",
            )
        finally:
            db.close()

    def test_iter_cards_pinned_old_card_and_stalled_cursor(self) -> None:
        cfg = self._base_cfg()
        cl = FaniconClient(cfg)
        cl.csrf_token = "x" * 32

        # Page 1 has pinned old card id=50 before new cards id=300, 250; watermark=200.
        pages = {
            None: {"cards": [{"id": 50}, {"id": 300}, {"id": 250}]},
            250: {"cards": [{"id": 240}, {"id": 200}, {"id": 190}]},
        }

        def _fake_get_tl(fid, *, max_id=None, row_count=10):
            return pages.get(max_id, {"cards": []})

        with mock.patch.object(cl, "get_timeline", side_effect=_fake_get_tl):
            ids = [c["id"] for c in cl.iter_cards(1, stop_at_id=200)]
        self.assertEqual(ids, [300, 250, 240])

        # A repeated multi-item page cannot certify a complete scan.
        calls = {"n": 0}

        def _stalled_tl(fid, *, max_id=None, row_count=10):
            calls["n"] += 1
            return {"cards": [{"id": 500}, {"id": 400}]}

        with mock.patch.object(cl, "get_timeline", side_effect=_stalled_tl):
            with self.assertRaises(PaginationError):
                list(cl.iter_cards(1))
        self.assertEqual(calls["n"], 2)

    def test_sync_timeline_writes_back_detail_and_rechecks_recent_live_replay(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            cfg = self._base_cfg()
            # Seed a recent live card (id=88) without replay fileUrl
            db.upsert_card(
                {
                    "id": 88,
                    "mediaType": 10,
                    "createdAt": "2026-12-05T10:00:00Z",
                    "media": {"isOnLive": True, "playbackUrl": "https://playback.live-video.net/live.m3u8"},
                },
                100,
            )

            client = mock.Mock()
            client.iter_cards.return_value = iter([])
            client.get_card.return_value = {
                "id": 88,
                "mediaType": 10,
                "createdAt": "2026-12-05T10:00:00Z",
                "media": {"fileUrl": "https://cdn.example.invalid/replay/88.m3u8"},
            }
            store = mock.Mock()
            store.download_many.return_value = {"total": 1, "ok": 1, "skip": 0, "fail": 0}

            syncer = Syncer(cfg, client, db, store, full=False)
            syncer._sync_timeline({"id": 100, "name": "FC100"})

            client.get_card.assert_called_once_with(88, 100)
            row = db.fetchone("SELECT raw_json FROM cards WHERE id=88")
            self.assertIn("https://cdn.example.invalid/replay/88.m3u8", row["raw_json"])
            m_row = db.fetchone("SELECT url, status FROM media_files WHERE ref_id='88' AND media_kind='live'")
            self.assertIsNotNone(m_row)
            self.assertEqual(m_row["url"], "https://cdn.example.invalid/replay/88.m3u8")
            self.assertEqual(m_row["status"], "pending")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
