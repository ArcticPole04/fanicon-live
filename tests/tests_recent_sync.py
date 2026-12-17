"""Regression tests for RecentSyncTab, sync summary metadata, and thumbnails.

Run either way:
    python tests_recent_sync.py
    python -m unittest tests_recent_sync -v
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer
from gui.thumbnails import (
    ThumbnailLoader,
    extract_thumbnail_sync,
    load_image_thumbnail,
    make_placeholder_image,
    stamp_video_badge,
)


def _make_sample_png(path: Path, w: int = 320, h: int = 240) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor("#3d6df0"))
    img.save(str(path), "PNG")
    return path


class TestRecentSyncFeature(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_recent_"))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_db_list_recent_media_filters_by_since_ts_and_joins_fanclub_name(self) -> None:
        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})
            db.upsert_media(
                source="timeline",
                fanclub_id=1001,
                ref_id="1",
                url="http://x/old.png",
                url_fp="oldfp",
                media_kind="image",
                local_path="media/SampleClub/old.png",
                status="ok",
            )
            # Backdate the first row so since_ts separates old vs new.
            db.execute("UPDATE media_files SET updated_at=? WHERE url_fp='oldfp'", (1_700_000_000,))
            db.commit()

            now_ts = int(time.time())
            db.upsert_media(
                source="group_chat",
                fanclub_id=1001,
                ref_id="2",
                url="http://x/new.png",
                url_fp="newfp",
                media_kind="image",
                local_path="media/SampleClub/new.png",
                status="ok",
            )

            only_new = db.list_recent_media(since_ts=now_ts - 5)
            self.assertEqual(len(only_new), 1)
            self.assertEqual(only_new[0]["ref_id"], "2")
            self.assertEqual(only_new[0]["fanclub_name"], "SampleClub")

            all_rows = db.list_recent_media(since_ts=None)
            self.assertEqual(len(all_rows), 2)
        finally:
            db.close()

    def test_syncer_records_last_sync_started_at_and_summary(self) -> None:
        import requests

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cfg = {
                "_root": str(self._tmp),
                "media_dir": str(self._tmp / "media"),
                "sync": {
                    "timeline": False,
                    "group_chat": False,
                    "talk": False,
                    "profiles": False,
                    "topics": False,
                },
                "download": {},
                "proxy": {},
            }

            class _Client:
                def list_my_fanclubs(self):
                    return []

            store = MediaStore(cfg, db, requests.Session())
            Syncer(cfg, _Client(), db, store, full=False).run({"id": 1, "name": "u"})

            started = db.get_meta("last_sync_started_at")
            summary = db.get_meta("last_sync_summary")
            self.assertIsInstance(started, int)
            self.assertIsInstance(summary, dict)
            self.assertEqual(summary["mode"], "incremental")
            self.assertEqual(summary["queued"], 0)
            self.assertFalse(summary["cancelled"])
        finally:
            db.close()

    def test_thumbnails_image_placeholder_badge_and_async_loader(self) -> None:
        png = _make_sample_png(self._tmp / "media" / "pic.png", 640, 480)
        im = load_image_thumbnail(png, QSize(160, 120))
        self.assertIsNotNone(im)
        self.assertLessEqual(im.width(), 160)
        self.assertLessEqual(im.height(), 120)

        ex = extract_thumbnail_sync(png, QSize(160, 120))
        self.assertIsNotNone(ex)

        badged = stamp_video_badge(im)
        self.assertFalse(badged.isNull())

        for kind in ("video", "live", "voice", "fail", "missing"):
            ph = make_placeholder_image(kind, QSize(120, 90), dark=True)
            self.assertEqual((ph.width(), ph.height()), (120, 90))

        loader = ThumbnailLoader(max_cache=8, max_threads=2)
        got: list[tuple[str, int]] = []
        loader.ready.connect(lambda k, pm: got.append((k, pm.width())))
        try:
            first = loader.request("k1", png, QSize(160, 120))
            self.assertIsNone(first)
            deadline = time.monotonic() + 5.0
            while not got and time.monotonic() < deadline:
                self._app.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0][0], "k1")
            # Second request hits LRU cache synchronously.
            cached = loader.request("k2", png, QSize(160, 120))
            self.assertIsNotNone(cached)
        finally:
            loader.shutdown()

    def test_concurrent_windows_shell_thumbnails_thread_safe(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        from gui.thumbnails import load_windows_shell_thumbnail

        paths = [_make_sample_png(self._tmp / f"p{i}.png", 200, 150) for i in range(6)]
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(lambda p: load_windows_shell_thumbnail(p, QSize(120, 90)), paths))
        if sys.platform == "win32":
            self.assertTrue(all(im is not None and not im.isNull() for im in results))

    def test_sync_section_failure_isolated_per_fanclub(self) -> None:
        """One fanclub's section ApiError must not abort the whole run.

        Regression: iter_group_chat/iter_cards are generators, so their
        errors surface only during iteration; previously that exception
        escaped Syncer.run(), later fanclubs were never scanned and the
        download phase never ran.
        """
        import requests
        from fanicon_archive.client import ApiError

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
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
                "download": {},
                "proxy": {},
            }

            class _Client:
                def list_my_fanclubs(self):
                    return [
                        {"fanclub": {"id": 1, "name": "Alpha"}},
                        {"fanclub": {"id": 2, "name": "Bravo"}},
                        {"fanclub": {"id": 3, "name": "Charlie"}},
                    ]

                def iter_cards(self, fid, *, stop_at_id=None):
                    if fid == 3:
                        raise OSError("network down")
                    yield {"id": 1000 + fid, "createdAt": "2026-12-05T00:00:00Z", "body": "x"}

                def iter_group_chat(self, fid, *, since_id=None, full=False):
                    if fid == 2:
                        # Generator body raises only on first next() — the old
                        # try around iterator creation could not catch this.
                        raise ApiError("unauthorized", code=401)
                    yield {"id": str(2000 + fid), "createdAt": "2026-12-05T00:01:00Z", "body": "m"}

            store = MediaStore(cfg, db, requests.Session())
            Syncer(cfg, _Client(), db, store, full=True).run({"id": 1, "name": "u"})  # type: ignore[arg-type]

            summary = db.get_meta("last_sync_summary")
            self.assertIsInstance(summary, dict)
            self.assertFalse(summary["cancelled"])
            failures = summary.get("failures") or []
            self.assertEqual(len(failures), 2, failures)
            by_key = {(f["section"], f["fanclub_id"]) for f in failures}
            self.assertIn(("group_chat", 2), by_key)
            self.assertIn(("timeline", 3), by_key)
            # Remaining sections/fanclubs still scanned.
            cards = db.fetchall("SELECT fanclub_id FROM cards ORDER BY fanclub_id")
            self.assertEqual([int(r["fanclub_id"]) for r in cards], [1, 2])
            msgs = db.fetchall("SELECT fanclub_id FROM messages ORDER BY fanclub_id")
            self.assertEqual([int(r["fanclub_id"]) for r in msgs], [1, 3])
        finally:
            db.close()

    def test_phase1_cancel_still_records_cancelled_summary(self) -> None:
        import requests
        from fanicon_archive.cancel import CancelToken

        db = Database(self._tmp / "test.db", tool_root=self._tmp)
        try:
            cancel = CancelToken()
            cfg = {"_root": str(self._tmp), "media_dir": str(self._tmp / "media"), "sync": {}, "download": {}, "proxy": {}}

            class _Client:
                def list_my_fanclubs(self):
                    cancel.cancel()
                    return [{"id": 1, "name": "fc"}]

            store = MediaStore(cfg, db, requests.Session(), cancel=cancel)
            with self.assertRaises(InterruptedError):
                Syncer(cfg, _Client(), db, store, cancel=cancel).run({"id": 1, "name": "u"})

            summary = db.get_meta("last_sync_summary")
            self.assertIsInstance(summary, dict)
            self.assertTrue(summary.get("cancelled"))
        finally:
            db.close()

    def test_recent_sync_tab_displays_filters_and_auto_switches_without_modal(self) -> None:
        import gui.main_window as mw
        import gui.paths as gp

        (self._tmp / "config.yaml").write_text(
            (ROOT / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )
        png = _make_sample_png(self._tmp / "media" / "SampleClub" / "img1.png")
        db_path = self._tmp / "sqlite.db"
        db = Database(db_path, tool_root=self._tmp)
        try:
            now_ts = int(time.time())
            db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})
            db.set_meta("last_sync_started_at", now_ts - 2)
            db.set_meta("last_sync_at", now_ts)
            db.set_meta("last_sync_mode", "incremental")
            db.set_meta(
                "last_sync_summary",
                {"started_at": now_ts - 2, "finished_at": now_ts, "mode": "incremental", "queued": 2, "ok": 1, "skip": 0, "fail": 1},
            )
            db.upsert_media(
                source="timeline",
                fanclub_id=1001,
                ref_id="10",
                url="http://x/img1.png",
                url_fp="fp10",
                media_kind="image",
                local_path="media/SampleClub/img1.png",
                status="ok",
            )
            db.upsert_media(
                source="group_chat",
                fanclub_id=1001,
                ref_id="11",
                url="http://x/broken.mp4",
                url_fp="fp11",
                media_kind="video",
                local_path="",
                status="fail",
                error="404 Not Found",
            )
        finally:
            db.close()

        orig_gp = gp.app_root
        orig_mw = mw.app_root
        gp.app_root = lambda: self._tmp
        mw.app_root = lambda: self._tmp
        try:
            win = mw.MainWindow()
            try:
                with mock.patch.object(mw.QMessageBox, "information") as mbox:
                    win._on_sync_ok({"media_ok": 1, "media_fail": 1})
                    # No modal dialog after sync!
                    mbox.assert_not_called()

                # Automatically switched to "最近同步" tab.
                cur_title = win.tabs.tabText(win.tabs.currentIndex())
                self.assertEqual(cur_title, "最近同步")

                rt = win.recent_tab
                self.assertEqual(len(rt._rows), 2)
                self.assertEqual(rt.grid.count(), 2)
                self.assertEqual(rt.tbl.rowCount(), 2)

                # Filter to images only -> 1 item
                rt._set_filter("image")
                self.assertEqual(len(rt._filtered), 1)
                self.assertTrue(rt.btn_open_file.isEnabled())
                self.assertTrue(rt.btn_reveal_dir.isEnabled())

                # Filter to failed only -> 1 item, primary action switches to "重试下载"
                rt._set_filter("fail")
                self.assertEqual(len(rt._filtered), 1)
                self.assertEqual(rt.btn_open_file.text(), "重试下载")
                self.assertTrue(rt.btn_open_file.isEnabled())
                self.assertFalse(rt.btn_retry_failed.isHidden())
                self.assertTrue(rt.btn_copy_url.isEnabled())
                self.assertIn("404 Not Found", rt.lbl_meta_detail.text())

                # Toggle grid <-> list view preserves selection
                rt._set_view_mode("list")
                self.assertEqual(rt.stack.currentIndex(), 1)
                rt._set_view_mode("grid")
                self.assertEqual(rt.stack.currentIndex(), 0)
                self.assertTrue(png.exists())

                # At default compact window size (1240x820), preview image must
                # never overlap the metadata labels or action buttons below it.
                rt._set_filter("image")
                win.resize(1240, 820)
                win.show()
                for _ in range(10):
                    self._app.processEvents()
                    time.sleep(0.01)
                # Compare one coordinate space: the summary and actions are
                # fixed; the diagnostic block lives in its own scroll area.
                for above, below in (
                    (rt.lbl_preview, rt.lbl_meta_title),
                    (rt.lbl_meta_title, rt.btn_open_file),
                    (rt.btn_open_file, rt.lbl_meta_detail),
                ):
                    self.assertTrue(above.isVisible() and below.isVisible())
                    self.assertLess(
                        above.mapTo(rt, above.rect().bottomLeft()).y(),
                        below.mapTo(rt, below.rect().topLeft()).y(),
                        f"{above.objectName()} overlaps {below.objectName()}",
                    )
            finally:
                win.close()
                win.deleteLater()
                self._app.processEvents()
                import logging

                root_log = logging.getLogger()
                for h in list(root_log.handlers):
                    if getattr(h, "_fanicon_session_file", False) or type(h).__name__ == "QtLogHandler":
                        root_log.removeHandler(h)
                        try:
                            h.close()
                        except Exception:
                            pass
        finally:
            gp.app_root = orig_gp
            mw.app_root = orig_mw

    def test_on_sync_ok_partial_outcome_status_text_exact(self) -> None:
        import gui.main_window as mw
        import gui.paths as gp

        (self._tmp / "config.yaml").write_text(
            (ROOT / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )
        orig_gp = gp.app_root
        orig_mw = mw.app_root
        gp.app_root = lambda: self._tmp
        mw.app_root = lambda: self._tmp
        try:
            win = mw.MainWindow()
            try:
                win._on_sync_ok(
                    {
                        "media_ok": 1,
                        "media_fail": 1,
                        "_summary": {
                            "outcome": "partial",
                            "fail": 1,
                            "failures": [{"section": "timeline", "fanclub_id": 1001, "error": "boom"}],
                            "new_cards": 2,
                            "new_messages": 0,
                            "ok": 3,
                        },
                    }
                )
                self.assertEqual(win.statusBar().currentMessage(), "同步部分完成 · 失败 2 项 / 帖子 +2 / 媒体 +3")
                # No outcome key (direct call): legacy "同步完成" prefix stands.
                win._on_sync_ok({"media_ok": 1, "media_fail": 1})
                self.assertEqual(win.statusBar().currentMessage(), "同步完成")
            finally:
                win.close()
                win.deleteLater()
                self._app.processEvents()
                import logging

                root_log = logging.getLogger()
                for h in list(root_log.handlers):
                    if getattr(h, "_fanicon_session_file", False) or type(h).__name__ == "QtLogHandler":
                        root_log.removeHandler(h)
                        try:
                            h.close()
                        except Exception:
                            pass
        finally:
            gp.app_root = orig_gp
            mw.app_root = orig_mw


    def test_gallery_reflows_502_items_and_keeps_the_partial_row_left_aligned(self) -> None:
        from PySide6.QtCore import Qt

        from gui.gallery_grid import GalleryGrid
        from gui.recent_tab import _CinemaGalleryDelegate
        from gui.styles import stylesheet_for

        grid = GalleryGrid()
        grid.setStyleSheet(stylesheet_for("dark"))
        grid.setItemDelegate(_CinemaGalleryDelegate(lambda: True, grid))
        grid.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(grid.deleteLater)
        self.addCleanup(grid.close)
        grid.addItems([f"item_{i:04d}.jpg" for i in range(502)])
        grid.show()
        seen_columns = set()
        seen_partial = set()
        for width in (425, 650, 912, 1080):
            with self.subTest(width=width):
                grid.resize(width, 500)
                for _ in range(4):
                    self._app.processEvents()
                # The queued reflow restores the previous scroll anchor.
                # Measure the first row only after that reflow has finished.
                grid.verticalScrollBar().setValue(0)
                self._app.processEvents()
                first = grid.visualItemRect(grid.item(0))
                columns = next(i for i in range(1, 10)
                               if grid.visualItemRect(grid.item(i)).top() != first.top())
                seen_columns.add(columns)
                for i in range(columns):
                    rect = grid.visualItemRect(grid.item(i))
                    self.assertEqual(rect.left(), first.left() + i * first.width())
                    self.assertTrue(grid.viewport().rect().contains(rect))
                gaps = grid.viewport().width() - grid.visualItemRect(grid.item(columns - 1)).right() - 1
                self.assertTrue(0 <= gaps <= columns + 4, (width, columns, gaps))
                self.assertEqual(grid.horizontalScrollBar().maximum(), 0)
                self.assertEqual(grid.visualItemRect(grid.item(columns)).left(), first.left())
                remainder = 502 % columns
                if remainder:
                    seen_partial.add(columns)
                    grid.verticalScrollBar().setValue(grid.verticalScrollBar().maximum())
                    self._app.processEvents()
                    tail = grid.visualItemRect(grid.item(502 - remainder))
                    for i in range(remainder):
                        rect = grid.visualItemRect(grid.item(502 - remainder + i))
                        self.assertEqual(rect.size(), first.size())
                        self.assertEqual(rect.top(), tail.top())
                        self.assertEqual(rect.left(), first.left() + i * first.width())
                        self.assertTrue(grid.viewport().rect().contains(rect))
        self.assertGreaterEqual(len(seen_columns), 3)
        self.assertGreaterEqual(len(seen_partial), 2)

    def test_gallery_uses_larger_thumbs_without_reusing_lower_size_cache(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QWidget

        from gui.recent_tab import _ROLE_IS_REAL_THUMB, _ROLE_PIXMAP, _ROLE_PLACEHOLDER, RecentSyncTab

        png = _make_sample_png(self._tmp / "large.png", 960, 684)
        broken = self._tmp / "broken.png"
        broken.write_bytes(b"not a PNG")
        owner = QWidget()
        owner.setAttribute(Qt.WA_DontShowOnScreen)
        owner.theme = "dark"
        tab = RecentSyncTab(owner)
        self.addCleanup(owner.deleteLater)
        self.addCleanup(tab.shutdown)
        loader = tab._thumb_loader

        def wait_for(predicate):
            deadline = time.monotonic() + 3
            while not predicate() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(predicate())

        old_size, new_size = QSize(240, 168), QSize(320, 228)
        self.assertIsNone(loader.request("old-size", png, old_size))
        wait_for(lambda: loader.get_cached(png, old_size) is not None)
        self.assertIsNone(loader.get_cached(png, new_size))
        tab._rows = [
            dict(id=i, _abs_path=path, _filename=path.name, _cat="image", status="ok",
                 media_kind="image", _exists=True)
            for i, path in enumerate((png, broken), start=1)
        ]
        with mock.patch("gui.recent_tab.find_ffmpeg", return_value=None):
            tab._apply_filter_and_render()
        good, bad = tab.grid.item(0), tab.grid.item(1)
        wait_for(lambda: good.data(_ROLE_IS_REAL_THUMB) and bad.data(_ROLE_PLACEHOLDER) == "unavailable")
        self.assertEqual(tab.grid.iconSize(), new_size)
        self.assertEqual(good.data(_ROLE_PIXMAP).size(), new_size)
        self.assertIsNotNone(loader.get_cached(png, old_size))
        self.assertIsNotNone(loader.get_cached(png, new_size))
        self.assertFalse(bad.data(_ROLE_IS_REAL_THUMB))
        self.assertEqual(bad.data(_ROLE_PIXMAP).size(), new_size)


if __name__ == "__main__":
    unittest.main()
