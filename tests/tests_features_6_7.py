"""Regression tests for Features 6 + 7:
  - Feature 6: ImageLightboxDialog (zoom, fit, step navigation) + RecentSyncTab fanclub & keyword filters
  - Feature 7: Archive doctor (per-fanclub storage, residual detection & path-safe cleanup,
    active recording dir protection, missing ok file -> fail retry marking, CLI doctor, DoctorPanel)

Run either way:
    python tests_features_6_7.py
    python -m unittest tests_features_6_7 -v
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from fanicon_archive.db import Database
from fanicon_archive.doctor import (
    ResidualItem,
    clean_residuals,
    mark_missing_for_retry,
    scan_archive_health,
)
from fanicon_archive.util import url_fingerprint
from gui.archive_tab import ArchiveTab
from gui.doctor_panel import DoctorPanel
from gui.lightbox import ImageLightboxDialog
from gui.recent_tab import RecentSyncTab


def _write_png(path: Path, w: int = 80, h: int = 60) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(0xFF3D6DF0)
    img.save(str(path), "PNG")


class TestFeatures67(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_f67_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- Feature 6 ---------------------------------------------------------
    def test_lightbox_zoom_and_navigation(self) -> None:
        p1 = self._tmp / "a.png"
        p2 = self._tmp / "b.png"
        _write_png(p1, 200, 100)
        _write_png(p2, 100, 200)

        dlg = ImageLightboxDialog(
            [
                {"path": p1, "filename": "a.png", "size": p1.stat().st_size},
                {"path": p2, "filename": "b.png", "size": p2.stat().st_size},
            ],
            start_index=0,
        )
        try:
            self.assertEqual(dlg.current_index(), 0)
            dlg.set_zoom(2.5)
            self.assertAlmostEqual(dlg.zoom_factor(), 2.5, places=2)
            dlg.reset_fit()
            self.assertLessEqual(dlg.zoom_factor(), 1.0)
            dlg.step(1)
            self.assertEqual(dlg.current_index(), 1)
            dlg.step(1)
            self.assertEqual(dlg.current_index(), 0)
            dlg.step(-1)
            self.assertEqual(dlg.current_index(), 1)
        finally:
            dlg.close()
            dlg.deleteLater()

    def test_recent_tab_fanclub_and_keyword_filters(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "Alpha", {"id": 1, "name": "Alpha"})
            db.upsert_fanclub(2, "Beta", {"id": 2, "name": "Beta"})
            p1 = self._tmp / "media" / "Alpha" / "timeline" / "2026" / "12" / "alpha_photo.png"
            p2 = self._tmp / "media" / "Beta" / "group_chat" / "2026" / "12" / "beta_clip.mp4"
            _write_png(p1)
            p2.parent.mkdir(parents=True, exist_ok=True)
            p2.write_bytes(b"V" * 2048)

            for fid, src, kind, fp_obj in (
                (1, "timeline", "image", p1),
                (2, "group_chat", "video", p2),
            ):
                u = f"http://example.invalid/{fp_obj.name}"
                db.upsert_media(
                    source=src,
                    fanclub_id=fid,
                    ref_id=str(fid),
                    url=u,
                    url_fp=url_fingerprint(u),
                    media_kind=kind,
                    local_path=str(fp_obj.relative_to(self._tmp)),
                    status="ok",
                )
            db.set_meta("last_sync_at", 1_700_000_000)
        finally:
            db.close()

        class _DummyOwner(QWidget):
            root = self._tmp
            theme = "dark"
            _busy = False
            cfg = {"db_path": self._tmp / "sqlite.db"}

            def _set_status(self, _s: str) -> None:
                pass

        owner = _DummyOwner()
        rt = RecentSyncTab(owner)
        try:
            rt._set_scope("all")
            self.assertEqual(len(rt._filtered), 2)
            self.assertEqual(rt.cmb_fanclub.count(), 3)  # 全部 + Alpha + Beta

            # Filter by fanclub Alpha
            idx_a = rt.cmb_fanclub.findData(1)
            rt.cmb_fanclub.setCurrentIndex(idx_a)
            self.assertEqual(len(rt._filtered), 1)
            self.assertEqual(rt._filtered[0]["fanclub_name"], "Alpha")
            self.assertEqual(rt._filter_btns["image"].text(), "图片 (1)")
            self.assertEqual(rt._filter_btns["video"].text(), "视频 (0)")

            # Reset fanclub and filter by keyword 'beta'
            rt.cmb_fanclub.setCurrentIndex(0)
            rt.ed_keyword.setText("beta")
            self.assertEqual(len(rt._filtered), 1)
            self.assertEqual(rt._filtered[0]["fanclub_name"], "Beta")
        finally:
            rt.shutdown()
            rt.deleteLater()
            owner.deleteLater()

    # -- Feature 7 ---------------------------------------------------------
    def test_doctor_scan_clean_traversal_guard_and_mark_missing(self) -> None:
        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(10, "GroupA", {"id": 10, "name": "GroupA"})
            media_root = self._tmp / "media"

            img_ok = media_root / "GroupA" / "timeline" / "2026" / "12" / "ok.png"
            _write_png(img_ok)
            sz_ok = img_ok.stat().st_size

            u_ok = "http://example.invalid/ok.png"
            db.upsert_media(
                source="timeline",
                fanclub_id=10,
                ref_id="1",
                url=u_ok,
                url_fp=url_fingerprint(u_ok),
                media_kind="image",
                local_path=str(img_ok.relative_to(self._tmp)),
                status="ok",
            )

            # Missing ok record (file does not exist on disk)
            u_miss = "http://example.invalid/gone.png"
            mid_miss = db.upsert_media(
                source="timeline",
                fanclub_id=10,
                ref_id="2",
                url=u_miss,
                url_fp=url_fingerprint(u_miss),
                media_kind="image",
                local_path="media/GroupA/timeline/2026/12/gone.png",
                status="ok",
            )

            # Residual .part file & empty _live dir
            part_f = media_root / "GroupA" / "temp.part"
            part_f.parent.mkdir(parents=True, exist_ok=True)
            part_f.write_bytes(b"P" * 512)
            empty_live = media_root / "_live" / "10-old-empty"
            empty_live.mkdir(parents=True, exist_ok=True)

            # Active recording empty dir must NOT be flagged as residual!
            active_live = media_root / "_live" / "10-active"
            active_live.mkdir(parents=True, exist_ok=True)
            db.start_live_recording(
                fanclub_id=10,
                card_id="99",
                title="live",
                url="http://example.invalid/l.m3u8",
                url_fp="fplive",
                local_path="media/_live/10-active",
            )

            cfg = {"_root": str(self._tmp), "media_dir": str(media_root), "db_path": str(self._tmp / "sqlite.db")}
            rep = scan_archive_health(db, cfg)
            self.assertEqual(rep.total_files, 1)
            self.assertEqual(rep.total_bytes, sz_ok)
            self.assertEqual(len(rep.missing), 1)
            self.assertEqual(rep.missing[0].id, mid_miss)

            res_paths = {r.path.resolve() for r in rep.residuals}
            self.assertIn(part_f.resolve(), res_paths)
            self.assertIn(empty_live.resolve(), res_paths)
            self.assertNotIn(active_live.resolve(), res_paths)

            # Path traversal guard: outside file must NOT be deleted
            outside = self._tmp / "outside_secret.part"
            outside.write_bytes(b"KEEP")
            c_res = clean_residuals(
                [*rep.residuals, ResidualItem(kind="part_file", path=outside, bytes=4)],
                media_root,
            )
            self.assertEqual(c_res["removed_files"], 1)
            self.assertEqual(c_res["removed_dirs"], 1)
            self.assertEqual(c_res["skipped"], 1)
            self.assertTrue(outside.exists())
            self.assertFalse(part_f.exists())
            self.assertFalse(empty_live.exists())
            self.assertTrue(active_live.exists())

            # Mark missing -> becomes retryable via list_failed_media()
            n_marked = mark_missing_for_retry(db, [m.id for m in rep.missing])
            self.assertEqual(n_marked, 1)
            failed = db.list_failed_media()
            self.assertEqual([r["id"] for r in failed], [mid_miss])
        finally:
            db.close()

    def test_cli_doctor_and_archive_tab_subview(self) -> None:
        import main as cli_main

        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "TestFC", {"id": 1, "name": "TestFC"})
        finally:
            db.close()

        cfg_p = self._tmp / "config.yaml"
        cfg_p.write_text("media_dir: ./media\ndb_path: ./sqlite.db\n", encoding="utf-8")
        rc = cli_main.main(["-c", str(cfg_p), "doctor"])
        self.assertEqual(rc, 0)

        class _DummyOwner(QWidget):
            root = self._tmp
            cfg = {"db_path": self._tmp / "sqlite.db", "media_dir": self._tmp / "media"}

        owner = _DummyOwner()
        at = ArchiveTab(owner)
        try:
            self.assertIsInstance(at.doctor_panel, DoctorPanel)
            at._set_sub_page(1)
            self.assertEqual(at.sub_stack.currentIndex(), 1)
            self.assertTrue(at.btn_sub_doctor.isChecked())
            at.set_busy(True)
            self.assertFalse(at.btn_export.isEnabled())
        finally:
            at.shutdown()
            at.deleteLater()
            owner.deleteLater()

    def test_text_sync_delta_summary_and_recent_tab_display(self) -> None:
        import requests
        from fanicon_archive.media import MediaStore
        from fanicon_archive.sync import Syncer

        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "FC", {"id": 1, "name": "FC"})
            db.upsert_card({"id": 1, "createdAt": "2026-12-01T00:00:00Z"}, 1)
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "sync": {
                    "timeline": True,
                    "group_chat": True,
                    "talk": False,
                    "profiles": False,
                    "topics": False,
                },
                "download": {"workers": 1},
                "proxy": {},
            }
            store = MediaStore(cfg, db, requests.Session())

            class _FakeClient:
                def list_my_fanclubs(self):
                    return [{"fanclub": {"id": 1, "name": "FC"}}]

                def iter_cards(self, fid, *, stop_at_id=None):
                    yield {"id": 2, "createdAt": "2026-12-05T00:00:00Z", "body": "new post"}

                def iter_group_chat(self, fid, *, since_id=None, full=False):
                    yield {"id": "10", "createdAt": "2026-12-05T00:01:00Z", "body": "msg1", "user": {"name": "A"}}
                    yield {"id": "11", "createdAt": "2026-12-05T00:02:00Z", "body": "msg2", "user": {"name": "B"}}

            syncer = Syncer(cfg, _FakeClient(), db, store, full=True)  # type: ignore[arg-type]
            syncer.run({"id": 99, "name": "me"})
            summary = db.get_meta("last_sync_summary")
            self.assertEqual(summary["new_cards"], 1)
            self.assertEqual(summary["new_messages"], 2)

            # Re-running with same items -> net-new delta is 0
            syncer.run({"id": 99, "name": "me"})
            summary2 = db.get_meta("last_sync_summary")
            self.assertEqual(summary2["new_cards"], 0)
            self.assertEqual(summary2["new_messages"], 0)

            # Restore text-only summary and verify RecentSyncTab displays it
            db.set_meta("last_sync_summary", summary)
        finally:
            db.close()

        class _DummyOwner(QWidget):
            root = self._tmp
            theme = "dark"
            _busy = False
            cfg = {"db_path": self._tmp / "sqlite.db"}

            def _set_status(self, _s: str) -> None:
                pass

        owner = _DummyOwner()
        rt = RecentSyncTab(owner)
        try:
            rt._set_scope("last")
            self.assertIn("帖子 +1", rt.lbl_summary.text())
            self.assertIn("消息 +2", rt.lbl_summary.text())
            self.assertIn("帖子 +1", rt.lbl_empty.text())
            self.assertIn("消息 +2", rt.lbl_empty.text())
        finally:
            rt.shutdown()
            rt.deleteLater()
            owner.deleteLater()

    def test_all_tabs_no_text_clipping_at_min_and_default_size(self) -> None:
        from PySide6.QtWidgets import (
            QCheckBox,
            QLabel,
            QLineEdit,
            QPushButton,
            QRadioButton,
            QSizePolicy,
            QSpinBox,
            QDoubleSpinBox,
            QStackedWidget,
            QTabBar,
        )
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
                win._update_stats(
                    {
                        "fanclubs": 1,
                        "cards": 266,
                        "messages": 31040,
                        "media_ok": 962,
                        "live_mp4": 5,
                        "media_pending": 0,
                        "media_fail": 0,
                        "media_skip": 6,
                    }
                )
                win.recent_tab.lbl_summary.setText(
                    "上次同步：2026-12-05 11:34 · 全量 · 媒体 +0 · 帖子 +2 · 消息 +15 · 跳过 968"
                )
                for w, h in ((1000, 680), (1240, 820)):
                    win.resize(w, h)
                    win.show()
                    self._app.processEvents()
                    for tab_idx in range(win.tabs.count()):
                        win.tabs.setCurrentIndex(tab_idx)
                        tab_name = win.tabs.tabText(tab_idx)
                        self._app.processEvents()
                        sub_pages = [0, 1] if tab_name == "归档与导出" else [0]
                        for sp in sub_pages:
                            if tab_name == "归档与导出":
                                win.archive_tab._set_sub_page(sp)
                                self._app.processEvents()
                            page = win.tabs.widget(tab_idx)

                            # 1. Zero sibling widget overlap inside the active tab page
                            for parent in [page] + page.findChildren(QWidget):
                                if isinstance(parent, (QStackedWidget, QTabBar)) or not parent.isVisible():
                                    continue
                                siblings = [
                                    c
                                    for c in parent.children()
                                    if isinstance(c, QWidget)
                                    and c.isVisible()
                                    and c.width() > 0
                                    and c.height() > 0
                                ]
                                for i in range(len(siblings)):
                                    for j in range(i + 1, len(siblings)):
                                        a, b = siblings[i], siblings[j]
                                        inter = a.geometry().intersected(b.geometry())
                                        self.assertFalse(
                                            inter.width() > 2 and inter.height() > 2,
                                            f"[{w}x{h}] {tab_name}[sub={sp}] overlap: "
                                            f"{type(a).__name__}({a.geometry().getRect()}) vs "
                                            f"{type(b).__name__}({b.geometry().getRect()})",
                                        )

                            # 2. Zero clipping / out-of-bounds on buttons, checkboxes, radios, edits
                            for child in page.findChildren(QWidget):
                                if not child.isVisible():
                                    continue
                                sh = child.sizeHint()
                                if isinstance(child, (QCheckBox, QRadioButton, QPushButton)):
                                    self.assertGreaterEqual(
                                        child.width() + 2,
                                        sh.width(),
                                        f"[{w}x{h}] {tab_name}[sub={sp}] {type(child).__name__}('{child.text()}') clipped W: {child.width()} < {sh.width()}",
                                    )
                                    self.assertGreaterEqual(
                                        child.height() + 2,
                                        sh.height(),
                                        f"[{w}x{h}] {tab_name}[sub={sp}] {type(child).__name__}('{child.text()}') clipped H: {child.height()} < {sh.height()}",
                                    )
                                elif isinstance(child, QLineEdit) and not isinstance(
                                    child.parentWidget(), (QSpinBox, QDoubleSpinBox)
                                ):
                                    if len(child.text()) > 3 or len(child.placeholderText()) > 4:
                                        self.assertGreaterEqual(
                                            child.width(),
                                            90,
                                            f"[{w}x{h}] {tab_name}[sub={sp}] QLineEdit('{child.text() or child.placeholderText()}') squashed: w={child.width()}",
                                        )
                                p = child.parentWidget()
                                if p and p.isVisible() and not isinstance(p, QStackedWidget):
                                    self.assertLessEqual(
                                        child.geometry().right(),
                                        p.width() + 2,
                                        f"[{w}x{h}] {tab_name}[sub={sp}] {type(child).__name__} out of parent right: {child.geometry().right()} > {p.width()}",
                                    )

                            # 3. Existing window-wide QLabel & QPushButton text clipping check
                            for child in list(win.findChildren(QLabel)) + list(win.findChildren(QPushButton)):
                                if not child.isVisible():
                                    continue
                                txt = child.text().strip()
                                if not txt or child.objectName() in ("PreviewStage", "BrandTitle"):
                                    continue
                                req_h = (
                                    child.heightForWidth(child.width())
                                    if child.hasHeightForWidth()
                                    else child.sizeHint().height()
                                )
                                if req_h > 0:
                                    self.assertGreaterEqual(
                                        child.height() + 2,
                                        req_h,
                                        f"[{w}x{h}] {tab_name} {child.objectName()} '{txt[:20]}' vertical crush: h={child.height()} < req={req_h}",
                                    )
                                cr = child.contentsRect()
                                if isinstance(child, QLabel) and not child.wordWrap():
                                    if child.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored:
                                        continue
                                    tw = child.fontMetrics().horizontalAdvance(txt)
                                    self.assertLessEqual(
                                        tw,
                                        cr.width() + 2,
                                        f"[{w}x{h}] {tab_name} QLabel({child.objectName()}) '{txt}' horizontal clip: tw={tw} > w={cr.width()}",
                                    )
                                elif isinstance(child, QPushButton):
                                    tw = child.fontMetrics().horizontalAdvance(txt)
                                    self.assertLessEqual(
                                        tw,
                                        cr.width() + 2,
                                        f"[{w}x{h}] {tab_name} QPushButton({child.objectName()}) '{txt}' clipped: tw={tw} > w={cr.width()}",
                                    )
            finally:
                try:
                    win.scheduler.stop()
                    win._wake_server.stop()
                    win.tray.shutdown()
                    win.live_tab.shutdown()
                    win.recent_tab.shutdown()
                    win.archive_tab.shutdown()
                    win.close()
                except Exception:
                    pass
                # This fixture installs real session handlers. Do not let
                # later suites try to reopen a temporary log after tearDown.
                logger = logging.getLogger()
                for handler in list(logger.handlers):
                    if (getattr(handler, "emitter", None) is win._log_emitter
                            or (getattr(handler, "_fanicon_session_file", False)
                                and Path(handler.baseFilename) == win.session_log_path)):
                        logger.removeHandler(handler)
                        handler.close()
                win.deleteLater()
        finally:
            gp.app_root = orig_gp
            mw.app_root = orig_mw

    def test_find_ffmpeg_bundled_search_paths(self) -> None:
        from unittest import mock
        from fanicon_archive.media import find_ffmpeg

        exe_name = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
        bundled_root = self._tmp / exe_name
        bundled_bin = self._tmp / "bin" / exe_name
        explicit = self._tmp / "custom" / exe_name
        bundled_bin.parent.mkdir(parents=True, exist_ok=True)
        explicit.parent.mkdir(parents=True, exist_ok=True)
        bundled_root.write_bytes(b"")
        bundled_bin.write_bytes(b"")
        explicit.write_bytes(b"")

        # 1. Explicit ffmpeg_path overrides bundled root
        got_explicit = find_ffmpeg({"_root": str(self._tmp), "ffmpeg_path": str(explicit)})
        self.assertIsNotNone(got_explicit)
        self.assertEqual(Path(got_explicit).resolve(), explicit.resolve())  # type: ignore[arg-type]

        # 2. Bundled root beats shutil.which("ffmpeg")
        with mock.patch("fanicon_archive.media.shutil.which", return_value=r"C:\system\ffmpeg.exe"):
            got_root = find_ffmpeg({"_root": str(self._tmp), "ffmpeg_path": ""})
            self.assertIsNotNone(got_root)
            self.assertEqual(Path(got_root).resolve(), bundled_root.resolve())  # type: ignore[arg-type]

            # 3. Directory named ffmpeg is ignored; falls through to bin/ffmpeg.exe
            bundled_root.unlink()
            (self._tmp / "ffmpeg").mkdir(exist_ok=True)
            got_bin = find_ffmpeg({"_root": str(self._tmp), "ffmpeg_path": ""})
            self.assertIsNotNone(got_bin)
            self.assertEqual(Path(got_bin).resolve(), bundled_bin.resolve())  # type: ignore[arg-type]

        # 4. Frozen exe mode checks <exe_dir>/bin/ffmpeg.exe ahead of PATH
        frozen_dir = self._tmp / "frozen_dist"
        frozen_ff = frozen_dir / "bin" / exe_name
        frozen_ff.parent.mkdir(parents=True, exist_ok=True)
        frozen_ff.write_bytes(b"")
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(frozen_dir / "FaniconArchive.exe")),
            mock.patch("fanicon_archive.media.shutil.which", return_value=None),
        ):
            got_frozen = find_ffmpeg({"ffmpeg_path": ""})
            self.assertIsNotNone(got_frozen)
            self.assertEqual(Path(got_frozen).resolve(), frozen_ff.resolve())  # type: ignore[arg-type]

    def test_win_toast_uses_env_not_command_interpolation(self) -> None:
        from unittest import mock
        from fanicon_archive.live import _win_toast

        evil_title = "Live\u2019;Start-Process calc;'"
        evil_msg = "$(whoami) \u2018test\u2019"
        with mock.patch("fanicon_archive.live.subprocess.Popen") as popen_mock:
            ok = _win_toast(evil_title, evil_msg)
        self.assertTrue(ok)
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        cmd = args[0]
        ps_script = cmd[-1]
        self.assertIn("$env:FANICON_TOAST_TITLE", ps_script)
        self.assertIn("$env:FANICON_TOAST_MSG", ps_script)
        self.assertNotIn("calc", ps_script)
        self.assertNotIn("whoami", ps_script)
        self.assertEqual(kwargs["env"]["FANICON_TOAST_TITLE"], evil_title)
        self.assertEqual(kwargs["env"]["FANICON_TOAST_MSG"], evil_msg)

    def test_log_redaction_for_webhook_and_proxy(self) -> None:
        from unittest import mock
        import requests
        from fanicon_archive.client import FaniconClient
        from fanicon_archive.live import _webhook_notify
        from fanicon_archive.util import redact_url

        self.assertEqual(
            redact_url("http://alice:s3cr3t@127.0.0.1:7890"),
            "http://***@127.0.0.1:7890",
        )
        self.assertEqual(
            redact_url("https://api.telegram.org/bot123456:ABCDEF_SECRET/sendMessage?token=xyz"),
            "https://api.telegram.org/bot***/sendMessage?token=***",
        )

        with self.assertLogs("fanicon.client", level="INFO") as cm:
            FaniconClient(
                {
                    "proxy": {
                        "enabled": True,
                        "url": "http://u1:superpass@127.0.0.1:7890",
                        "for_api": True,
                    }
                }
            )
        joined = "\n".join(cm.output)
        self.assertNotIn("superpass", joined)
        self.assertIn("***@127.0.0.1:7890", joined)

        err = requests.RequestException(
            "400 Client Error for url: https://api.telegram.org/bot999:MY_BOT_SECRET/sendMessage"
        )
        with (
            mock.patch("fanicon_archive.live.requests.post", side_effect=err),
            self.assertLogs("fanicon.live", level="WARNING") as wcm,
        ):
            ok = _webhook_notify(
                {
                    "notify": {
                        "webhook_url": "https://api.telegram.org/bot{token}/sendMessage",
                        "webhook_token": "999:MY_BOT_SECRET",
                        "webhook_chat_id": "1",
                    }
                },
                "t",
                "m",
            )
        self.assertFalse(ok)
        wjoined = "\n".join(wcm.output)
        self.assertNotIn("MY_BOT_SECRET", wjoined)

    def test_archive_tab_and_lightbox_reveal_no_file_exists_error(self) -> None:
        from unittest import mock
        from PySide6.QtWidgets import QPushButton
        from fanicon_archive.search import SearchHit, SearchMedia
        from gui.archive_tab import ArchiveTab

        img_path = self._tmp / "shot.png"
        _write_png(img_path)

        dlg = ImageLightboxDialog(
            [{"path": img_path, "filename": "shot.png", "size": img_path.stat().st_size}],
            start_index=0,
        )
        try:
            with mock.patch("gui.widgets.subprocess.Popen"), mock.patch("gui.widgets.os.startfile", create=True):
                dlg._reveal_current()
                dlg._open_current_os()
        finally:
            dlg.close()
            dlg.deleteLater()

        class _DummyOwner(QWidget):
            root = self._tmp
            cfg = {"db_path": self._tmp / "sqlite.db"}

        owner = _DummyOwner()
        at = ArchiveTab(owner)
        try:
            at._hits = [
                SearchHit(
                    source="timeline",
                    fanclub_id=1,
                    fanclub_name="FC",
                    ref_id="1",
                    created_ts=0.0,
                    created_at_str="2026-12-05",
                    author="Artist",
                    is_icon=True,
                    is_manager=False,
                    title="T",
                    body="B",
                    snippet="B",
                    media=[
                        SearchMedia(
                            id=1,
                            filename="shot.png",
                            media_kind="image",
                            local_path="shot.png",
                            abs_path=img_path,
                            exists=True,
                        )
                    ],
                )
            ]
            at.tbl_results.setRowCount(1)
            at.tbl_results.selectRow(0)
            self._app.processEvents()
            with mock.patch("gui.widgets.subprocess.Popen"), mock.patch("gui.widgets.os.startfile", create=True):
                btns = [b for b in at._media_box.findChildren(QPushButton) if b.text() == "目录"]
                self.assertEqual(len(btns), 1)
                btns[0].click()
        finally:
            at.shutdown()
            at.deleteLater()
            owner.deleteLater()

    def test_schema_v0_to_v1_migration_and_messages_composite_pk(self) -> None:
        import sqlite3

        db_path = self._tmp / "legacy_v0.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                fanclub_id INTEGER NOT NULL,
                thread_id TEXT NOT NULL DEFAULT '',
                msg_type INTEGER,
                created_at TEXT,
                raw_json TEXT NOT NULL DEFAULT '',
                synced_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE live_recordings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fanclub_id INTEGER NOT NULL,
                card_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                url_fp TEXT NOT NULL DEFAULT '',
                local_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'recording',
                error TEXT NOT NULL DEFAULT '',
                bytes INTEGER NOT NULL DEFAULT 0,
                started_at INTEGER NOT NULL DEFAULT 0,
                finished_at INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO messages(id, source, fanclub_id, thread_id, msg_type, created_at, raw_json, synced_at)
            VALUES('100', 'group_chat', 1, '', 0, '2026-12-01', '{"body":"gc"}', 10);
            INSERT INTO live_recordings(fanclub_id, card_id, title, status, bytes)
            VALUES(1, '555', 'LegacyLive', 'completed', 4096);
            PRAGMA user_version = 0;
            """
        )
        conn.commit()
        conn.close()

        from fanicon_archive.db import CURRENT_SCHEMA_VERSION

        db = Database(db_path, tool_root=self._tmp)
        try:
            ver = int(db.fetchone("PRAGMA user_version")[0])
            self.assertEqual(ver, CURRENT_SCHEMA_VERSION)

            backups = list((self._tmp / "backups").glob("legacy_v0_pre_v1_*.db"))
            self.assertEqual(len(backups), 1)

            rec_row = db.fetchone("SELECT stop_reason, attempt_seq, coverage FROM live_recordings WHERE card_id='555'")
            self.assertEqual(rec_row["stop_reason"], "legacy")
            self.assertEqual(rec_row["attempt_seq"], 1)
            self.assertEqual(rec_row["coverage"], "unknown")

            # Same message ID across different sources & fanclubs must NOT overwrite each other
            db.upsert_message("100", "talk", 1, "t1", 0, {"body": "talk1"})
            db.upsert_message("100", "topic", 1, "", 0, {"body": "topic1"})
            db.upsert_message("100", "topic", 2, "", 0, {"body": "topic2"})
            total = int(db.fetchone("SELECT COUNT(*) FROM messages WHERE id='100'")[0])
            self.assertEqual(total, 4)
        finally:
            db.close()

    def test_external_media_dir_and_path_traversal_guard(self) -> None:
        from fanicon_archive.live import _unique_live_out_path
        from fanicon_archive.util import resolve_under_root, to_rel_under_root

        tool_root = self._tmp / "app"
        ext_media = self._tmp / "external_backup" / "FC1" / "timeline" / "2026" / "12" / "photo.jpg"
        tool_root.mkdir(parents=True, exist_ok=True)
        ext_media.parent.mkdir(parents=True, exist_ok=True)
        ext_media.write_bytes(b"JPEGDATA")

        stored = to_rel_under_root(ext_media, tool_root)
        self.assertTrue(Path(stored).is_absolute())
        self.assertEqual(Path(stored).resolve(), ext_media.resolve())

        db = Database(tool_root / "sqlite.db", tool_root=tool_root)
        try:
            u = "http://example.invalid/photo.jpg"
            fp = url_fingerprint(u)
            db.upsert_media(
                source="timeline",
                fanclub_id=1,
                ref_id="10",
                url=u,
                url_fp=fp,
                media_kind="image",
                local_path=stored,
                status="ok",
            )
            self.assertTrue(db.media_done(fp, "timeline", "10"))
            resolved = resolve_under_root(stored, tool_root)
            self.assertEqual(resolved, ext_media.resolve())
        finally:
            db.close()

        # Relative traversal must be rejected
        self.assertIsNone(resolve_under_root("../../evil.txt", tool_root))

        # card_id with traversal chars must stay sanitized inside live_root
        live_root = self._tmp / "live_root"
        live_root.mkdir(parents=True, exist_ok=True)
        out = _unique_live_out_path(live_root, "Show", "../../bad:id")
        self.assertTrue(out.resolve().is_relative_to(live_root.resolve()))

    def test_sync_cancel_persists_pending_and_cancelled_not_skipped(self) -> None:
        from unittest import mock
        import requests
        from fanicon_archive.cancel import CancelToken
        from fanicon_archive.doctor import recover_cancelled_skips
        from fanicon_archive.media import MediaStore
        from fanicon_archive.sync import Syncer

        db = Database(self._tmp / "sqlite.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1, "FC", {"id": 1, "name": "FC"})
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "download": {"workers": 1, "max_retries": 1},
                "proxy": {},
            }
            tok = CancelToken()
            store = MediaStore(cfg, db, requests.Session(), cancel=tok)
            syncer = Syncer(cfg, client=None, db=db, store=store)  # type: ignore[arg-type]

            u1 = "http://example.invalid/item1.jpg"
            u2 = "http://example.invalid/item2.jpg"
            syncer._enqueue(
                url=u1,
                fanclub_id=1,
                fanclub_name="FC",
                source="timeline",
                ref_id="101",
                media_kind="image",
                bucket="timeline",
            )
            syncer._enqueue(
                url=u2,
                fanclub_id=1,
                fanclub_name="FC",
                source="timeline",
                ref_id="102",
                media_kind="image",
                bucket="timeline",
            )
            db.commit()

            # 1. Both enqueued jobs are persisted as pending
            pending_rows = db.fetchall("SELECT ref_id, status FROM media_files ORDER BY ref_id")
            self.assertEqual([(r["ref_id"], r["status"]) for r in pending_rows], [("101", "pending"), ("102", "pending")])

            # 2. Cancelling mid-download writes status='cancelled' (NOT 'skip') and media_done stays False
            def cancel_http(*_a, **_kw):
                tok.cancel()
                raise InterruptedError("cancelled")

            with mock.patch.object(store, "_download_http", side_effect=cancel_http):
                with self.assertRaises(InterruptedError):
                    store.download(
                        url=u1,
                        fanclub_id=1,
                        fanclub_name="FC",
                        source="timeline",
                        ref_id="101",
                        media_kind="image",
                        bucket="timeline",
                    )

            row101 = db.fetchone("SELECT status FROM media_files WHERE ref_id='101'")
            self.assertEqual(row101["status"], "cancelled")
            self.assertFalse(db.media_done(url_fingerprint(u1), "timeline", "101"))

            # 3. list_failed_media returns both cancelled and pending
            retry_refs = {r["ref_id"] for r in db.list_failed_media()}
            self.assertEqual(retry_refs, {"101", "102"})

            # 4. download_many counts a failing download as fail=1, skip=0
            store2 = MediaStore(cfg, db, requests.Session())
            with mock.patch.object(store2, "_download_http", side_effect=RuntimeError("boom")):
                st = store2.download_many(
                    [
                        {
                            "url": u2,
                            "fanclub_id": 1,
                            "fanclub_name": "FC",
                            "source": "timeline",
                            "ref_id": "102",
                            "media_kind": "image",
                            "bucket": "timeline",
                        }
                    ]
                )
            self.assertEqual(st["fail"], 1)
            self.assertEqual(st["skip"], 0)

            # 5. Legacy cancelled-skip dry-run & recovery leaves expired live skip untouched
            u_old_cancel = "http://example.invalid/old_cancel.jpg"
            u_live_exp = "https://playback.live-video.net/expired.m3u8"
            db.upsert_media(
                source="timeline", fanclub_id=1, ref_id="201",
                url=u_old_cancel, url_fp=url_fingerprint(u_old_cancel),
                media_kind="image", status="skip", error="用户取消",
            )
            db.upsert_media(
                source="timeline", fanclub_id=1, ref_id="202",
                url=u_live_exp, url_fp=url_fingerprint(u_live_exp),
                media_kind="live", status="skip", error="realtime IVS playbackUrl (expired after live)",
            )
            dry = recover_cancelled_skips(db, dry_run=True)
            self.assertEqual(dry, {"candidates": 1, "updated": 0})
            self.assertEqual(db.fetchone("SELECT status FROM media_files WHERE ref_id='201'")["status"], "skip")

            applied = recover_cancelled_skips(db, dry_run=False)
            self.assertEqual(applied, {"candidates": 1, "updated": 1})
            self.assertEqual(db.fetchone("SELECT status FROM media_files WHERE ref_id='201'")["status"], "fail")
            self.assertEqual(db.fetchone("SELECT status FROM media_files WHERE ref_id='202'")["status"], "skip")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
