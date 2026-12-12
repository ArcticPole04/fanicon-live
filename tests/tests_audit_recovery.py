"""Offline recovery tests. All writes use temporary data directories."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main
from fanicon_archive import secret_store
from fanicon_archive.client import ApiError, FaniconClient, PaginationError, _numeric_id
from fanicon_archive.config import save_config
from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = {
            "_root": str(self.root), "db_path": str(self.root / "db.sqlite"),
            "session_path": str(self.root / "session.json"), "media_dir": str(self.root / "media"),
            "sync": {"timeline": True, "profiles": False, "group_chat": False, "talk": False},
        }
        self.db = Database(Path(self.cfg["db_path"]), tool_root=self.root)
        self.addCleanup(self.db.close)
        self.client = mock.Mock()
        self.client.list_my_fanclubs.return_value = [
            {"id": 1, "name": "test", "owners": [{"id": 11}, {"id": 12}], "heroImageUrl": "mock"}
        ]
        self.store = MediaStore(self.cfg, self.db, FaniconClient(self.cfg).session)

    def sync(self, full=False):
        return Syncer(self.cfg, self.client, self.db, self.store, full=full).run({"id": 1})

    def test_timeline_restarts_at_last_complete_scan(self):
        self.db.upsert_card({"id": 100}, 1)
        starts = []

        def cards(fid, stop_at_id):
            starts.append(stop_at_id)
            for cid in range(130, stop_at_id or 0, -1):
                if cid == 105 and len(starts) == 1:
                    raise RuntimeError("page two")
                yield {"id": cid, "mediaType": 0}

        self.client.iter_cards.side_effect = cards
        self.assertEqual(self.sync()["outcome"], "partial")
        self.assertEqual(self.db.max_card_id(1), 130)
        self.assertEqual(self.sync()["outcome"], "ok")
        self.assertEqual(self.db.stats()["cards"], 31)
        self.sync()
        self.assertEqual(starts, [100, 100, 130])

    def test_interrupted_full_backfill_retries_from_scratch(self):
        self.cfg["sync"].update(timeline=False, group_chat=True)
        self.db.upsert_message("100", "group_chat", 1, "", 1, {"id": 100})

        def messages(*args, **kwargs):
            yield {"id": 200}
            raise InterruptedError()

        self.client.iter_group_chat.side_effect = messages
        with self.assertRaises(InterruptedError):
            self.sync(full=True)
        self.client.iter_group_chat.side_effect = None
        self.client.iter_group_chat.return_value = [{"id": 200}, {"id": 90}]
        self.sync()
        self.client.iter_group_chat.assert_called_with(1, since_id=None, full=True)
        self.assertEqual(self.db.get_meta("scan:group_chat:1"), 200)

    def test_talk_failure_isolated_and_cancel_propagates(self):
        self.cfg["sync"].update(timeline=False, talk=True)
        self.client.find_talk_thread.side_effect = lambda fid, oid: {"id": oid}

        def messages(tid, **kwargs):
            yield {"id": tid * 10}
            if tid == 11:
                raise RuntimeError("thread failed")

        self.client.iter_talk_messages.side_effect = messages
        result = self.sync()
        self.assertTrue(result["partial"])
        self.assertEqual(result["failures"][0]["owner_id"], 11)
        self.assertIsNone(self.db.get_meta("scan:talk:1:11", "missing"))
        self.assertEqual(self.db.get_meta("scan:talk:1:12"), 120)
        self.client.find_talk_thread.side_effect = [RuntimeError("lookup failed"), None]
        self.assertTrue(self.sync()["partial"])
        self.client.find_talk_thread.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            self.sync()

    def test_cursor_errors(self):
        for value in [True, 1.2, float("inf"), "7x", ""]:
            self.assertIsNone(_numeric_id(value))
        client = FaniconClient(self.cfg)
        with mock.patch.object(client, "get", return_value={"messages": [{"id": "abc"}]}):
            with self.assertRaises(PaginationError):
                list(client.iter_talk_messages(1, since_id=9))
        with mock.patch.object(client, "get", return_value={"chatMessages": [{"id": 8}]}):
            with self.assertRaises(PaginationError):
                list(client.iter_group_chat(1, since_id=9))
        with mock.patch.object(client, "get_timeline", side_effect=[{"cards": [{"id": 7}]}, {"cards": [{"id": 8}]}]):
            with self.assertRaises(PaginationError):
                list(client.iter_cards(1))

    def test_malformed_page_and_lossy_card_ids(self):
        client = FaniconClient(self.cfg)
        self.client.iter_cards.side_effect = client.iter_cards
        with mock.patch.object(client, "get_timeline", side_effect=[{"cards": [{"id": 12}]}, {}]):
            self.assertTrue(self.sync()["partial"])
        self.assertIsNone(self.db.get_meta("scan:timeline:1", "missing"))
        for bad in (10.9, True, 999999999):
            with mock.patch.object(client, "get_timeline", return_value={"cards": [{"id": bad}]}):
                self.assertTrue(self.sync()["partial"])
        self.assertEqual(self.db.stats()["cards"], 1)
        with mock.patch.object(client, "get", return_value={}):
            with self.assertRaises(PaginationError):
                list(client.iter_group_chat(1))

    def test_retry_snapshot_visits_each_id_once(self):
        ids = [self.db.upsert_media(
            source="timeline", fanclub_id=1, ref_id=str(i), url=f"https://example.invalid/{i}.png",
            url_fp=str(i), media_kind="image", status="fail", commit=False,
        ) for i in range(1001)]
        self.db.commit()
        syncer = Syncer(self.cfg, self.client, self.db, self.store)
        for selection in (None, ids + ids[:3]):
            with mock.patch.object(syncer, "_download_all") as download:
                result = syncer.retry_failed_media(media_ids=selection)
                refs = [job["ref_id"] for call in download.call_args_list for job in call.args[0]]
                self.assertEqual(download.call_count, 3)
                self.assertCountEqual(refs, map(str, range(1001)))
                self.assertEqual(result["fail"], 1001)

    def test_empty_ids_and_failed_login(self):
        parser = main.build_parser()
        session = Path(self.cfg["session_path"])
        session.write_bytes(b"original")
        with mock.patch.object(FaniconClient, "ensure_login", side_effect=RuntimeError("offline")) as login:
            for arg in ["", " , ", "0", "-1"]:
                self.assertEqual(main.cmd_retry_failed(self.cfg, parser.parse_args(["retry-failed", "--ids", arg])), 2)
            login.assert_not_called()
            self.assertEqual(main.cmd_retry_failed(self.cfg, parser.parse_args(["retry-failed"])), 0)
            self.assertEqual(session.read_bytes(), b"original")

    def test_gui_retry_preserves_session_on_login_failure(self):
        from gui.workers import RetryFailedWorker

        session = Path(self.cfg["session_path"])
        session.write_bytes(b"original")
        worker = RetryFailedWorker(self.cfg)
        results = []
        worker.ok.connect(results.append)
        with mock.patch.object(FaniconClient, "ensure_login", side_effect=ApiError("offline")):
            worker.run()
        self.assertEqual(results[0]["retry"]["total"], 0)
        self.assertEqual(session.read_bytes(), b"original")

    def test_repeated_pages_do_not_advance_scan(self):
        client = FaniconClient(self.cfg)
        self.client.iter_cards.side_effect = client.iter_cards
        with mock.patch.object(client, "get_timeline", return_value={"cards": [{"id": 7}, {"id": 5}]}):
            self.assertTrue(self.sync()["partial"])
        self.assertIsNone(self.db.get_meta("scan:timeline:1", "missing"))
        with mock.patch.object(client, "get", return_value={"messages": [{"id": 10}, {"id": 11}]}):
            with self.assertRaises(PaginationError):
                list(client.iter_talk_messages(1, since_id=9))

    def test_save_reports_actual_plaintext_and_preserves_old_file_on_failure(self):
        path = self.root / "config.yaml"
        cfg = dict(self.cfg, password="fake", notify={"webhook_token": "token"})
        fields = []
        with mock.patch.object(secret_store, "dpapi_available", return_value=True), \
             mock.patch.object(secret_store, "_dpapi_protect", side_effect=[OSError(), b"encrypted"]):
            save_config(cfg, path, plaintext_fields=fields)
        self.assertEqual(fields, ["password"])
        before = path.read_bytes()
        with mock.patch.object(secret_store.sys, "platform", "linux"), \
             mock.patch("os.chmod", side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                secret_store.write_private_text(path, "new")
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(list(self.root.glob(".*.tmp")))

    def test_background_save_warns_without_dialog(self):
        from gui.main_window import MainWindow

        win = mock.Mock()
        win.cfg_path = self.root / "config.yaml"
        win._secret_save_notes.side_effect = lambda cfg, fields: MainWindow._secret_save_notes(win, cfg, fields)
        with mock.patch.object(secret_store, "dpapi_available", return_value=False):
            MainWindow._save_background_config(win, dict(self.cfg, password="fake"))
        win.tray.notify.assert_called_once()
        self.assertIn("明文", win.tray.notify.call_args.args[1])

    def test_settings_warning_survives_final_dialog(self):
        from gui.main_window import MainWindow

        win = mock.Mock()
        win.cfg_path = self.root / "config.yaml"
        win._ui_to_cfg.return_value = dict(self.cfg, password="fake")
        win.root = self.root
        win._persist_cfg.side_effect = lambda: MainWindow._persist_cfg(win)
        win._secret_save_notes.side_effect = lambda cfg, fields: MainWindow._secret_save_notes(win, cfg, fields)
        with mock.patch("gui.main_window.QMessageBox") as box, \
             mock.patch.object(secret_store, "dpapi_available", return_value=True), \
             mock.patch.object(secret_store, "_dpapi_protect", side_effect=OSError()):
            MainWindow.on_save_settings(win)
            box.warning.assert_called_once()
            self.assertIn("明文", box.warning.call_args.args[-1])
            box.information.assert_not_called()
            self.assertIn("明文", win._set_status.call_args.args[0])
