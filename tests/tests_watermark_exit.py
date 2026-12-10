"""Batch 3 (P0-003): partial-failure watermark gating, sync exit code, CLI retry-failed.

Covers the audit finding that a sync whose downloads all failed (e.g. expired
signed URLs returning 403) still stamped last_sync_at, so the run reported
success and the failed rows were never rescanned. The fix: a run with any
download failure or section failure ends as ``outcome=partial`` — the
last_sync_at/last_sync_mode display stamp is withheld, the summary says so,
and CLI sync exits 1. A new ``retry-failed`` CLI subcommand reaches the
existing Syncer.retry_failed_media re-download path without re-login.

Run: python tests/tests_watermark_exit.py  (offline; local loopback HTTP only)
"""

from __future__ import annotations

import http.server
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

checks: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    checks.append((bool(ok), label))
    print(("  ok   " if ok else "  FAIL ") + label)


_BODY = b"\x89PNG\r\n\x1a\n" + b"A" * 4096


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/ok.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_BODY)))
            self.end_headers()
            self.wfile.write(_BODY)
        else:
            self.send_response(403)
            self.end_headers()


def _cfg(tmp: Path) -> dict:
    return {
        "_root": str(tmp),
        "media_dir": str(tmp / "media"),
        "db_path": str(tmp / "test.db"),
        "session_path": str(tmp / "session.json"),
        "sync": {"profiles": False, "timeline": True, "group_chat": False, "talk": False, "topics": False},
        "download": {"max_retries": 1, "timeout_sec": 5, "workers": 2},
        "proxy": {},
    }


class _FakeClient:
    """Minimal client: one fanclub with two image cards pointing at loopback URLs."""

    def __init__(self, ok_url: str, bad_url: str) -> None:
        self._ok = ok_url
        self._bad = bad_url

    def list_my_fanclubs(self) -> list[dict]:
        return [{"id": 1001, "name": "SampleClub", "owners": [{"id": 1}], "heroImageUrl": ""}]

    def get_fanclub(self, fanclub_id: int) -> dict:
        return {"id": fanclub_id, "name": "SampleClub", "owners": [{"id": 1}], "heroImageUrl": ""}

    def iter_cards(self, fanclub_id: int, stop_at_id=None, page_limit=None):
        yield {
            "id": 902,
            "mediaType": 2,
            "createdAt": "2026-11-15T11:00:00Z",
            "media": {"images": [{"fileUrl": self._ok}]},
        }
        yield {
            "id": 901,
            "mediaType": 2,
            "createdAt": "2026-11-15T10:00:00Z",
            "media": {"images": [{"fileUrl": self._bad}]},
        }


def _run_sync(tmp: Path, ok_url: str, bad_url: str) -> dict:
    from fanicon_archive.db import Database
    from fanicon_archive.media import MediaStore
    from fanicon_archive.sync import Syncer

    cfg = _cfg(tmp)
    db = Database(Path(cfg["db_path"]), tool_root=tmp)
    store = MediaStore(cfg, db, requests.Session())
    result = Syncer(cfg, _FakeClient(ok_url, bad_url), db, store, full=False).run({"id": 1, "name": "u"})  # type: ignore[arg-type]
    summary = db.get_meta("last_sync_summary") or {}
    observed = {
        "result": result,
        "summary": summary,
        "last_sync_at": db.get_meta("last_sync_at"),
        "last_sync_mode": db.get_meta("last_sync_mode"),
        "max_card_id": db.max_card_id(1001),
    }
    db.close()
    return observed


def main() -> int:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    ok_url, bad_url = f"{base}/ok.png", f"{base}/gone.png"
    try:
        # --- Partial failure: one media ok, one 403 -----------------------
        with tempfile.TemporaryDirectory(prefix="fanicon_wm_") as td:
            out = _run_sync(Path(td), ok_url, bad_url)
            s = out["summary"]
            check(out["result"] is not None, "run() returns the summary outcome dict")
            check(
                isinstance(out["result"], dict) and out["result"].get("outcome") == "partial",
                f"partial failure -> outcome=partial (got {out['result']!r})",
            )
            check(s.get("outcome") == "partial", "stored summary carries outcome=partial")
            check(s.get("partial") is True, "stored summary carries partial=True")
            check(s.get("fail") == 1 and s.get("ok") == 1, f"summary counts ok/fail: ok={s.get('ok')} fail={s.get('fail')}")
            check(out["last_sync_at"] is None, "partial run does NOT stamp last_sync_at")
            check(out["last_sync_mode"] is None, "partial run does NOT stamp last_sync_mode")
            check(out["max_card_id"] == 902, "cards were still scanned and stored (rescan converges on rows)")

        # --- All downloads fail -------------------------------------------
        with tempfile.TemporaryDirectory(prefix="fanicon_wm_") as td:
            out = _run_sync(Path(td), bad_url, bad_url)
            check(out["summary"].get("outcome") == "partial", "all-fail run -> outcome=partial")
            check(out["last_sync_at"] is None, "all-fail run leaves last_sync_at unset")

        # --- Clean run -----------------------------------------------------
        with tempfile.TemporaryDirectory(prefix="fanicon_wm_") as td:
            out = _run_sync(Path(td), ok_url, ok_url)
            check(
                isinstance(out["result"], dict) and out["result"].get("outcome") == "ok",
                f"clean run -> outcome=ok (got {out['result']!r})",
            )
            check(out["last_sync_at"] is not None, "clean run stamps last_sync_at")
            check(out["summary"].get("partial") is False, "clean summary partial=False")

        # --- CLI retry-failed reaches the retry path and reports failure ---
        with tempfile.TemporaryDirectory(prefix="fanicon_wm_") as td:
            tmp = Path(td)
            from fanicon_archive.db import Database
            from fanicon_archive.util import url_fingerprint

            cfg = _cfg(tmp)
            db = Database(Path(cfg["db_path"]), tool_root=tmp)
            db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})
            db.upsert_card({"id": 900, "mediaType": 2, "createdAt": "2026-11-15T10:00:00Z"}, 1001)
            db.upsert_card({"id": 901, "mediaType": 2, "createdAt": "2026-11-15T11:00:00Z"}, 1001)
            mid_ok = db.upsert_media(
                source="timeline", fanclub_id=1001, ref_id="900", url=ok_url,
                url_fp=url_fingerprint(ok_url), media_kind="image", status="fail", error="403",
            )
            mid_bad = db.upsert_media(
                source="timeline", fanclub_id=1001, ref_id="901", url=bad_url,
                url_fp=url_fingerprint(bad_url), media_kind="image", status="fail", error="403",
            )
            db.close()

            import main as cli

            # Call cmd directly (load_config is not under test here).
            rc = cli.cmd_retry_failed(cfg, cli.build_parser().parse_args(["retry-failed", "--ids", "999999"]))
            check(rc == 0, "retry-failed with no matching ids exits 0")
            rc = cli.cmd_retry_failed(cfg, cli.build_parser().parse_args(["retry-failed", "--ids", f"{mid_ok},{mid_bad}"]))
            check(rc == 1, f"retry-failed exits 1 while a failure remains (got {rc})")

            db = Database(Path(cfg["db_path"]), tool_root=tmp)
            row_ok = db.fetchone("SELECT status FROM media_files WHERE id=?", (mid_ok,))
            row_bad = db.fetchone("SELECT status FROM media_files WHERE id=?", (mid_bad,))
            check(row_ok["status"] == "ok", "retry-failed recovered the ok row")
            check(row_bad["status"] == "fail", "retry-failed left the 403 row failed")
            db.close()
    finally:
        srv.shutdown()
        srv.server_close()

    failed = [label for ok, label in checks if not ok]
    print(f"\nPASS={len(checks) - len(failed)} FAIL={len(failed)}")
    if failed:
        for label in failed:
            print("  failed:", label)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
