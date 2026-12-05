"""Regression tests for Feature 4:
  - Offline static HTML & Markdown archive export (pagination, XSS escaping,
    special-char URL encoding, video+thumb poster pairing, icon_only, cancellation)
  - Local full-text search (no false hits on JSON keys, snippet & linked media)
  - CLI `main.py export`
  - Headless GUI ArchiveTab construction, refresh, busy gating, and shutdown

Run either way:
    python tests_feature_4.py
    python -m unittest tests_feature_4 -v
"""

from __future__ import annotations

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

from PySide6.QtWidgets import QApplication

from fanicon_archive.cancel import CancelToken
from fanicon_archive.db import Database
from fanicon_archive.exporter import ArchiveExporter, ExportOptions
from fanicon_archive.search import SearchQuery, search_archive
from fanicon_archive.util import url_fingerprint


class TestFeature4(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="fanicon_f4_"))
        self.db = self._seed_db(self._tmp)

    def tearDown(self) -> None:
        try:
            self.db.close()
        except Exception:
            pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _seed_db(self, root: Path) -> Database:
        db = Database(root / "sqlite.db", tool_root=root)
        db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})

        # Prepare local media files (including special characters # % space & Japanese)
        img_special = root / "media" / "SampleClub" / "timeline" / "2025" / "11" / "101_写真 #1%test.png"
        img_special.parent.mkdir(parents=True, exist_ok=True)
        img_special.write_bytes(b"\x89PNG\r\n\x1a\n" + b"X" * 64)

        vid_file = root / "media" / "SampleClub" / "timeline" / "2025" / "11" / "102_clip.mp4"
        vid_file.write_bytes(b"\x00\x00\x00\x20ftypmp42" + b"V" * 128)
        thumb_file = root / "media" / "SampleClub" / "timeline" / "2025" / "11" / "102_thumb.jpg"
        thumb_file.write_bytes(b"\xff\xd8\xff\xe0" + b"T" * 64)

        chat_img = root / "media" / "SampleClub" / "group_chat" / "2025" / "11" / "m2_hi.png"
        chat_img.parent.mkdir(parents=True, exist_ok=True)
        chat_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"C" * 64)

        live_mp4 = root / "media" / "_live" / "1001-888.mp4"
        live_mp4.parent.mkdir(parents=True, exist_ok=True)
        live_mp4.write_bytes(b"\x00\x00\x00\x20ftypmp42" + b"L" * 128)

        # Cards (101: XSS + special img, 102: video + thumb, 103: javascript href)
        db.upsert_card(
            {
                "id": 101,
                "createdAt": "2025-11-15T10:00:00.000Z",
                "body": "Hello <script>alert(1)</script> 演唱会回忆",
                "user": {"name": "Artist<script>"},
                "likeCount": 12,
                "commentCount": 3,
                "media": {"title": "Day1 <b>Live</b>", "url": "https://example.com/post"},
            },
            1001,
        )
        db.upsert_card(
            {
                "id": 102,
                "createdAt": "2025-11-16T10:00:00.000Z",
                "body": "后台花絮视频",
                "user": {"name": "Staff"},
                "isManager": True,
                "media": {"title": "Backstage"},
            },
            1001,
        )
        db.upsert_card(
            {
                "id": 103,
                "createdAt": "2025-11-17T10:00:00.000Z",
                "body": "危险外链测试",
                "user": {"name": "Test"},
                "media": {"url": "javascript:alert(1)"},
            },
            1001,
        )

        # Messages: 2 icon/manager + 2 normal fans in same month for pagination test
        for mid, ts, body, is_icon, is_mgr in (
            ("m1", "2025-11-15T11:00:00.000Z", "艺人早安大家", True, False),
            ("m2", "2025-11-15T11:05:00.000Z", "粉丝回复早安", False, False),
            ("m3", "2025-11-15T11:10:00.000Z", "运营通知今晚直播", False, True),
            ("m4", "2025-11-15T11:15:00.000Z", "粉丝二号期待", False, False),
        ):
            db.upsert_message(
                mid,
                "group_chat",
                1001,
                "",
                0,
                {
                    "id": mid,
                    "createdAt": ts,
                    "body": body,
                    "isIcon": is_icon,
                    "isManager": is_mgr,
                    "user": {"name": "成员" + mid},
                },
            )
        db.upsert_message(
            "t1",
            "talk",
            1001,
            "",
            0,
            {"id": "t1", "createdAt": "2025-11-16T08:00:00.000Z", "body": "Talk 专属消息", "isIcon": True, "user": {"name": "Artist"}},
        )

        # Media rows
        for src, ref_id, kind, path_obj in (
            ("timeline", "101", "image", img_special),
            ("timeline", "102", "video", vid_file),
            ("timeline", "102", "thumb", thumb_file),
            ("group_chat", "m2", "image", chat_img),
        ):
            url = f"http://example.invalid/{path_obj.name}"
            db.upsert_media(
                source=src,
                fanclub_id=1001,
                ref_id=ref_id,
                url=url,
                url_fp=url_fingerprint(url),
                media_kind=kind,
                local_path=str(path_obj.relative_to(root)),
                status="ok",
            )

        rid = db.start_live_recording(
            fanclub_id=1001,
            card_id="888",
            title="Live Night",
            url="http://example.invalid/live.m3u8",
            url_fp="fp888",
            local_path="media/_live/1001-888.mp4",
        )
        db.finish_live_recording(rid, status="completed", local_path="media/_live/1001-888.mp4", bytes=128)
        return db

    def test_html_export_xss_encoding_poster_pagination_and_icon_only(self) -> None:
        out_dir = self._tmp / "exports_html"
        res = ArchiveExporter(self.db, self._tmp).export(
            ExportOptions(out_dir=out_dir, fmt="html", page_size=2)
        )
        self.assertEqual(res["format"], "html")
        self.assertEqual(res["fanclubs"], 1)
        self.assertEqual(res["cards"], 3)
        self.assertEqual(res["messages"], 5)
        self.assertEqual(res["live"], 1)

        self.assertTrue((out_dir / "index.html").is_file())
        self.assertTrue((out_dir / "assets" / "style.css").is_file())
        self.assertTrue((out_dir / "assets" / "app.js").is_file())
        fc_dir = out_dir / "SampleClub"
        self.assertTrue((fc_dir / "index.html").is_file())
        self.assertTrue((fc_dir / "talk" / "index.html").is_file())
        self.assertTrue((fc_dir / "live" / "index.html").is_file())

        # Timeline pagination (3 cards, page_size=2 -> p1 & p2)
        tl_p1 = (fc_dir / "timeline" / "2025-11-p1.html").read_text(encoding="utf-8")
        tl_p2 = (fc_dir / "timeline" / "2025-11-p2.html").read_text(encoding="utf-8")
        self.assertIn("2025-11-p2.html", tl_p1)
        self.assertIn("2025-11-p1.html", tl_p2)

        # XSS escaping & javascript: href blocked
        combined_tl = tl_p1 + tl_p2
        self.assertNotIn("<script>alert(1)</script>", combined_tl)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", combined_tl)
        self.assertNotIn("javascript:alert(1)", combined_tl)

        # Special char filename URL-encoded (# -> %23, % -> %25, space -> %20)
        self.assertIn("101_%E5%86%99%E7%9C%9F%20%231%25test.png", combined_tl)

        # Video + thumb paired as poster attribute without duplicate <img> for 102_thumb.jpg
        self.assertIn('<video class="media-video"', combined_tl)
        self.assertIn('poster="../../../media/SampleClub/timeline/2025/11/102_thumb.jpg"', combined_tl)
        self.assertNotIn('<img class="media-img" loading="lazy" src="../../../media/SampleClub/timeline/2025/11/102_thumb.jpg"', combined_tl)

        # Group chat pagination (4 msgs, page_size=2 -> p1 & p2)
        self.assertTrue((fc_dir / "group_chat" / "2025-11-p1.html").is_file())
        self.assertTrue((fc_dir / "group_chat" / "2025-11-p2.html").is_file())

        # icon_only=True filters out normal fan messages (m2, m4) in group_chat
        out_icon = self._tmp / "exports_icon"
        res_icon = ArchiveExporter(self.db, self._tmp).export(
            ExportOptions(out_dir=out_icon, fmt="html", icon_only=True)
        )
        self.assertEqual(res_icon["messages"], 3)  # m1 + m3 + t1
        gc_html = (out_icon / "SampleClub" / "group_chat" / "2025-11.html").read_text(encoding="utf-8")
        self.assertIn("艺人早安大家", gc_html)
        self.assertIn("运营通知今晚直播", gc_html)
        self.assertNotIn("粉丝回复早安", gc_html)

    def test_md_export_and_cancel(self) -> None:
        out_md = self._tmp / "exports_md"
        res = ArchiveExporter(self.db, self._tmp).export(ExportOptions(out_dir=out_md, fmt="md"))
        self.assertEqual(res["format"], "md")
        readme = (out_md / "README.md").read_text(encoding="utf-8")
        self.assertIn("SampleClub", readme)
        self.assertTrue((out_md / "SampleClub" / "timeline" / "2025-11.md").is_file())
        self.assertTrue((out_md / "SampleClub" / "group_chat" / "2025-11.md").is_file())
        self.assertTrue((out_md / "SampleClub" / "talk" / "talk.md").is_file())
        self.assertTrue((out_md / "SampleClub" / "live" / "live.md").is_file())

        # Cancellation raises InterruptedError
        tok = CancelToken()
        tok.cancel()
        with self.assertRaises(InterruptedError):
            ArchiveExporter(self.db, self._tmp, cancel=tok).export(ExportOptions(out_dir=self._tmp / "exp_c"))

    def test_search_archive_avoids_json_keys_and_attaches_media(self) -> None:
        # Must NOT match raw JSON keys like "isManager" or "commentCount"
        hits_key, _ = search_archive(self.db, SearchQuery(keyword="commentCount"))
        self.assertEqual(hits_key, [])

        # Match timeline body and attach special media
        hits_tl, trunc = search_archive(self.db, SearchQuery(keyword="演唱会回忆"))
        self.assertFalse(trunc)
        self.assertEqual(len(hits_tl), 1)
        self.assertEqual(hits_tl[0].source, "timeline")
        self.assertEqual(len(hits_tl[0].media), 1)
        self.assertTrue(hits_tl[0].media[0].exists)

        # Match group_chat with icon_only filter
        hits_all, _ = search_archive(self.db, SearchQuery(keyword="早安", source="group_chat", icon_only=False))
        self.assertEqual(len(hits_all), 2)
        hits_icon, _ = search_archive(self.db, SearchQuery(keyword="早安", source="group_chat", icon_only=True))
        self.assertEqual(len(hits_icon), 1)
        self.assertTrue(hits_icon[0].is_icon)

        # Limit truncation
        hits_lim, trunc_lim = search_archive(self.db, SearchQuery(keyword="粉丝", limit=1))
        self.assertEqual(len(hits_lim), 1)
        self.assertTrue(trunc_lim)

    def test_cli_export_and_gui_archive_tab(self) -> None:
        import main as cli_main
        from gui.archive_tab import ArchiveTab

        cfg_p = self._tmp / "config.yaml"
        cfg_p.write_text(
            f"media_dir: ./media\ndb_path: ./sqlite.db\n",
            encoding="utf-8",
        )
        out_cli = self._tmp / "cli_exp"
        rc = cli_main.main(["-c", str(cfg_p), "export", "--format", "html", "--out", str(out_cli)])
        self.assertEqual(rc, 0)
        self.assertTrue((out_cli / "index.html").is_file())

        class _DummyOwner:
            root = self._tmp
            cfg = {"db_path": self._tmp / "sqlite.db"}

            def on_export_archive(self, opts):
                pass

        tab = ArchiveTab(_DummyOwner())
        try:
            self.assertEqual(tab.cmb_export_fc.count(), 2)  # 全部社区 + SampleClub
            tab.set_busy(True)
            self.assertFalse(tab.btn_export.isEnabled())
            tab.set_busy(False)
            self.assertTrue(tab.btn_export.isEnabled())
        finally:
            tab.shutdown()
            tab.deleteLater()


if __name__ == "__main__":
    unittest.main()
