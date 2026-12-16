"""Offline regression tests for Phase 3 live pre-flight probe and target refresh."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget  # noqa: E402

import fanicon_archive.client as client_mod  # noqa: E402
import fanicon_archive.live as L  # noqa: E402
import main as cli_main  # noqa: E402
from fanicon_archive.cancel import CancelToken  # noqa: E402
from fanicon_archive.client import ApiError  # noqa: E402
from fanicon_archive.lock import DataDirWriteLock  # noqa: E402
from gui.live_tab import LiveTab, _LiveProbeConfirmDialog  # noqa: E402
from gui.workers import LiveProbeWorker, RecordNowWorker  # noqa: E402


class _FakeClient:
    def __init__(self, fanclubs: list[dict], cards_by_fc: dict[int, list[dict]], details: dict[tuple[int, int], dict]):
        self._fanclubs = fanclubs
        self._cards_by_fc = cards_by_fc
        self._details = details
        self.get_card_calls: list[tuple[int, int]] = []

    def ensure_login(self):
        return {"id": 1, "name": "Tester"}

    def list_my_fanclubs(self):
        return list(self._fanclubs)

    def iter_cards(self, fid: int, *, page_limit=None, stop_at_id=None):
        val = self._cards_by_fc.get(int(fid), [])
        if isinstance(val, Exception):
            raise val
        for c in val:
            yield c

    def get_card(self, card_id: int, fanclub_id: int):
        self.get_card_calls.append((int(card_id), int(fanclub_id)))
        key = (int(card_id), int(fanclub_id))
        val = self._details.get(key)
        if isinstance(val, Exception):
            raise val
        return val if val is not None else {"id": card_id, "media": {"isOnLive": False}}

    def save_session(self, path):
        pass


class TestLiveProbeAndConfirm(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_p3_probe_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _base_cfg(self) -> dict:
        return {
            "_root": str(self._tmp),
            "db_path": str(self._tmp / "sqlite.db"),
            "session_path": str(self._tmp / "session.json"),
            "media_dir": str(self._tmp / "media"),
            "ffmpeg_path": sys.executable,
            "live": {"segment_seconds": 5, "poll_seconds": 30, "auto_record": True},
            "notify": {"toast": False},
            "proxy": {"enabled": False, "url": ""},
            "download": {"max_retries": 1, "timeout_sec": 5},
        }

    def test_probe_live_targets_filters_dedups_and_falls_back_to_detail(self) -> None:
        now_iso = dt.datetime.fromtimestamp(time.time() - 180, tz=dt.timezone.utc).isoformat()
        fc = [
            {"fanclub": {"id": 10, "name": "ClubA"}},
            {"fanclub": {"id": 20, "name": "ClubB"}},
        ]
        cards = {
            10: [
                {
                    "id": 1001,
                    "createdAt": now_iso,
                    "media": {"isOnLive": True, "title": "ShowA", "playbackUrl": "https://cdn.example/a.m3u8"},
                },
                {
                    "id": 1002,
                    "media": {"isOnLive": True, "title": "DetailOnly"},
                },
                {
                    "id": 1003,
                    "media": {"isOnLive": False, "playbackUrl": "https://cdn.example/ended.m3u8"},
                },
            ],
            20: [
                {
                    "id": 2001,
                    "media": {"isOnLive": True, "title": "ShowB", "playbackUrl": "https://cdn.example/b.m3u8"},
                },
            ],
        }
        details = {
            (1002, 10): {
                "id": 1002,
                "media": {"isOnLive": True, "title": "DetailOnly", "playbackUrl": "https://cdn.example/d.m3u8"},
            }
        }
        client = _FakeClient(fc, cards, details)

        all_targets = L.probe_live_targets(client)
        self.assertEqual([t["card_id"] for t in all_targets], ["1001", "1002", "2001"])
        self.assertIsNotNone(all_targets[0]["started_at"])
        self.assertEqual(all_targets[1]["url"], "https://cdn.example/d.m3u8")

        only_b = L.probe_live_targets(client, fanclub_ids=[20, "bad-id", ""])
        self.assertEqual([t["card_id"] for t in only_b], ["2001"])

        # Single community ApiError must NOT abort probing remaining communities
        err_client = _FakeClient(
            fc,
            {
                10: ApiError("HTTP 500 internal error", code=500),
                20: cards[20],
            },
            {},
        )
        partial_ok = L.probe_live_targets(err_client)
        self.assertEqual([t["card_id"] for t in partial_ok], ["2001"])

        tok = CancelToken()
        tok.cancel()
        with self.assertRaises(InterruptedError):
            L.probe_live_targets(client, cancel=tok)

    def test_refresh_live_target_locks_fresh_url_and_rejects_ended_stream(self) -> None:
        details = {
            (1001, 10): {
                "id": 1001,
                "media": {"isOnLive": True, "title": "FreshTitle", "playbackUrl": "https://cdn.example/fresh_v2.m3u8"},
            },
            (1002, 10): {
                "id": 1002,
                "media": {"isOnLive": False, "playbackUrl": "https://cdn.example/stale.m3u8"},
            },
            (1003, 10): ApiError("http error https://u:SecretPass@proxy:7890?token=TOK99", code=500),
        }
        client = _FakeClient([], {}, details)

        refreshed = L.refresh_live_target(client, fanclub_id=10, card_id="1001", fanclub_name="ClubA")
        self.assertEqual(refreshed["url"], "https://cdn.example/fresh_v2.m3u8")
        self.assertEqual(refreshed["title"], "FreshTitle")

        with self.assertRaises(L.LiveError) as ended_ctx:
            L.refresh_live_target(client, fanclub_id=10, card_id="1002")
        self.assertIn("已下播", str(ended_ctx.exception))

        with self.assertRaises(L.LiveError) as err_ctx:
            L.refresh_live_target(client, fanclub_id=10, card_id="1003")
        self.assertNotIn("SecretPass", str(err_ctx.exception))
        self.assertNotIn("TOK99", str(err_ctx.exception))
        self.assertIn("***@proxy:7890", str(err_ctx.exception))

    def test_cli_record_probe_only_is_read_only_and_checks_single_card(self) -> None:
        cfg_p = self._tmp / "config.yaml"
        cfg_p.write_text("fanicon_id: u\npassword: p\n", encoding="utf-8")

        fake = _FakeClient(
            [{"fanclub": {"id": 10, "name": "ClubA"}}],
            {
                10: [
                    {
                        "id": 1001,
                        "media": {"isOnLive": True, "title": "LiveNow", "playbackUrl": "https://cdn.example/live.m3u8"},
                    }
                ]
            },
            {
                (1002, 10): {"id": 1002, "media": {"isOnLive": False}},
            },
        )
        with mock.patch.object(cli_main, "FaniconClient", return_value=fake):
            # Must succeed even while DataDirWriteLock is already held by another writer
            with DataDirWriteLock(self._tmp, role="test:holder"):
                rc_on_air = cli_main.main(["-c", str(cfg_p), "record", "--probe-only"])
            self.assertEqual(rc_on_air, 0)
            # Read-only probe must not create sqlite.db
            self.assertFalse((self._tmp / "sqlite.db").exists())

            # --card-id without --fanclub-id must be rejected with exit code 2
            rc_missing_fc = cli_main.main(["-c", str(cfg_p), "record", "--probe-only", "--card-id", "1002"])
            self.assertEqual(rc_missing_fc, 2)

            rc_ended = cli_main.main(
                ["-c", str(cfg_p), "record", "--fanclub-id", "10", "--card-id", "1002", "--probe-only"]
            )
            self.assertEqual(rc_ended, 1)

    def test_record_now_worker_refreshes_url_on_verify_and_fails_when_ended(self) -> None:
        _app = QApplication.instance() or QApplication([])
        cfg = self._base_cfg()
        started_urls: list[str] = []

        class _StubRecorder:
            def __init__(self, _cfg, _db, *, url, **kw):
                self.url = url
                self._alive = False

            def start(self):
                started_urls.append(self.url)

            def is_alive(self):
                return self._alive

            def stop(self):
                pass

        # Case A: verify_targets=True must use refreshed URL from get_card, not stale pre-flight URL
        fake_ok = _FakeClient(
            [],
            {},
            {
                (1001, 10): {
                    "id": 1001,
                    "media": {"isOnLive": True, "title": "ShowA", "playbackUrl": "https://cdn.example/refreshed_new.m3u8"},
                }
            },
        )
        done_payloads: list[object] = []
        failed_msgs: list[str] = []
        w = RecordNowWorker(
            cfg,
            selected_targets=[{"fanclub_id": 10, "fanclub_name": "ClubA", "card_id": "1001", "title": "ShowA"}],
            verify_targets=True,
        )
        w.done.connect(done_payloads.append)
        w.failed.connect(failed_msgs.append)
        with (
            mock.patch.object(client_mod, "FaniconClient", return_value=fake_ok),
            mock.patch.object(L, "LiveRecorder", _StubRecorder),
        ):
            w.run()
        self.assertEqual(failed_msgs, [])
        self.assertEqual(started_urls, ["https://cdn.example/refreshed_new.m3u8"])
        self.assertEqual(fake_ok.get_card_calls, [(1001, 10)])
        self.assertEqual(len(done_payloads), 1)

        # Case B: target ended before confirmation -> fails explicitly, starts 0 recorders
        started_urls.clear()
        failed_msgs.clear()
        fake_ended = _FakeClient([], {}, {(1001, 10): {"id": 1001, "media": {"isOnLive": False}}})
        w2 = RecordNowWorker(
            cfg,
            selected_targets=[{"fanclub_id": 10, "fanclub_name": "ClubA", "card_id": "1001", "title": "ShowA"}],
            verify_targets=True,
        )
        w2.failed.connect(failed_msgs.append)
        with (
            mock.patch.object(client_mod, "FaniconClient", return_value=fake_ended),
            mock.patch.object(L, "LiveRecorder", _StubRecorder),
        ):
            w2.run()
        self.assertEqual(started_urls, [])
        self.assertEqual(len(failed_msgs), 1)
        self.assertIn("已下播", failed_msgs[0])

        # Case C: LiveProbeWorker returns structured dict and strips playbackUrl
        fake_probe = _FakeClient(
            [{"fanclub": {"id": 10, "name": "ClubA"}}],
            {10: [{"id": 1001, "media": {"isOnLive": True, "title": "ShowA", "playbackUrl": "https://secret/u.m3u8"}}]},
            {},
        )
        probed: list[object] = []
        pw = LiveProbeWorker(cfg)
        pw.done.connect(probed.append)
        with mock.patch.object(client_mod, "FaniconClient", return_value=fake_probe):
            pw.run()
        self.assertEqual(len(probed), 1)
        self.assertIsInstance(probed[0], dict)
        self.assertFalse(probed[0]["cancelled"])
        self.assertEqual(len(probed[0]["targets"]), 1)
        self.assertNotIn("url", probed[0]["targets"][0])

        # Case D: LiveProbeWorker cancellation sets cancelled=True
        probed_cancel: list[object] = []
        pw_c = LiveProbeWorker(cfg)
        pw_c.request_cancel()
        pw_c.done.connect(probed_cancel.append)
        with mock.patch.object(client_mod, "FaniconClient", return_value=fake_probe):
            pw_c.run()
        self.assertEqual(probed_cancel, [{"cancelled": True, "targets": []}])

        # Case E: Partial refresh failure emits record_partial_warning (NOT live_error)
        started_urls.clear()
        events_partial: list[tuple[str, object]] = []
        fake_partial = _FakeClient(
            [],
            {},
            {
                (1001, 10): {"id": 1001, "media": {"isOnLive": True, "title": "ShowA", "playbackUrl": "https://cdn/ok.m3u8"}},
                (1002, 10): {"id": 1002, "media": {"isOnLive": False}},
            },
        )
        w3 = RecordNowWorker(
            cfg,
            selected_targets=[
                {"fanclub_id": 10, "fanclub_name": "ClubA", "card_id": "1001", "title": "ShowA"},
                {"fanclub_id": 10, "fanclub_name": "ClubA", "card_id": "1002", "title": "ShowEnded"},
            ],
            verify_targets=True,
        )
        w3.event.connect(lambda k, p: events_partial.append((k, p)))
        with (
            mock.patch.object(client_mod, "FaniconClient", return_value=fake_partial),
            mock.patch.object(L, "LiveRecorder", _StubRecorder),
        ):
            w3.run()
        self.assertEqual(started_urls, ["https://cdn/ok.m3u8"])
        ev_kinds = [k for k, _ in events_partial]
        self.assertIn("record_partial_warning", ev_kinds)
        self.assertNotIn("live_error", ev_kinds)

    def test_gui_probe_confirm_dialog_and_live_tab_handoff(self) -> None:
        _app = QApplication.instance() or QApplication([])
        targets = [
            {"fanclub_id": 10, "fanclub_name": "ClubA", "card_id": "1001", "title": "ShowA", "started_at": time.time() - 120},
            {"fanclub_id": 20, "fanclub_name": "ClubB", "card_id": "2001", "title": "ShowB", "started_at": None},
        ]
        dlg = _LiveProbeConfirmDialog(targets)
        self.assertEqual(len(dlg.selected_targets()), 2)
        dlg.list_widget.item(1).setCheckState(Qt.Unchecked)
        self.assertEqual([t["card_id"] for t in dlg.selected_targets()], ["1001"])

        class _Owner(QWidget):
            def __init__(self, root: Path, cfg: dict) -> None:
                super().__init__()
                self.root = root
                self.cfg = cfg
                self._busy = False

            def _set_status(self, _s: str) -> None:
                pass

            def _persist_cfg(self) -> dict:
                return dict(self.cfg)

            def _selected_fanclub_ids(self) -> list[int]:
                return []

        owner = _Owner(self._tmp, self._base_cfg())
        tab = LiveTab(owner)
        try:
            tab._probe_cfg = self._base_cfg()
            launched: list[tuple] = []

            def _fake_start(cfg, *, selected_targets=None, verify_targets=False):
                launched.append((selected_targets, verify_targets))

            with (
                mock.patch.object(_LiveProbeConfirmDialog, "exec", return_value=QDialog.Accepted),
                mock.patch.object(_LiveProbeConfirmDialog, "selected_targets", return_value=[targets[0]]),
                mock.patch.object(tab, "_start_record_worker", side_effect=_fake_start),
            ):
                tab._on_probe_done({"cancelled": False, "targets": targets})
            self.assertEqual(len(launched), 1)
            self.assertEqual([t["card_id"] for t in launched[0][0]], ["1001"])
            self.assertTrue(launched[0][1])

            # Cancelled probe must NOT open "no live streams" dialog
            with mock.patch.object(QMessageBox, "information") as m_info:
                tab._on_probe_done({"cancelled": True, "targets": []})
            m_info.assert_not_called()
            self.assertEqual(tab.lbl_state.text(), "预检已取消")

            # record_partial_warning must preserve _active_rec_flag=True
            tab._active_rec_flag = True
            with mock.patch.object(QMessageBox, "warning") as m_warn:
                tab._on_event("record_partial_warning", {"error": "target 2 ended"})
            m_warn.assert_called_once()
            self.assertTrue(tab._active_rec_flag)
        finally:
            tab.shutdown()


if __name__ == "__main__":
    unittest.main()
