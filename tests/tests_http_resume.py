"""Regression pins for ``MediaStore._download_http``'s Range resume.

The point of the rewrite is that a transfer killed at 99% no longer restarts
from byte 0. That is only true if four things hold, and none of them is
visible from reading the code:

1. a ``.part`` left on disk is actually resumed -- a ``Range`` header goes out
   and the server serves only the remainder,
2. the reassembled file is byte-identical to a single clean fetch (a resume
   that is fast but splices garbage is worse than no resume),
3. a server that ignores ``Range`` (200 instead of 206) restarts from zero
   without appending a second full copy,
4. a body shorter than its advertised total is rejected instead of being
   silently accepted as complete.

Assertions deliberately inspect *what the server saw*, not only the bytes on
disk: a resume and a full restart produce identical files, so a file-hash
check alone cannot tell the two behaviours apart (mutation-tested below, where
forcing ``offset = 0`` was initially "MISSED" for exactly this reason).

A local ``ThreadingHTTPServer`` provides all cases without touching the
network. Files are written under the project (``%TEMP%`` is not writable by
low-integrity child processes on this box).
"""

from __future__ import annotations

import hashlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fanicon_archive.media import MediaStore  # noqa: E402

PAYLOAD = bytes(range(256)) * 4096  # 1 MiB, deterministic
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()

FAILS: list[str] = []
CHECKS = 0


def check(cond: bool, label: str, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if cond:
        print(f"  PASS {label}")
    else:
        msg = f"{label}  {detail}".rstrip()
        print(f"  FAIL {msg}")
        FAILS.append(msg)


def _tmpdir() -> Path:
    p = ROOT / ".testout" / "resume"
    p.mkdir(parents=True, exist_ok=True)
    return p


class _Handler(BaseHTTPRequestHandler):
    """Serves PAYLOAD; behaviour is driven by the class attributes below."""

    support_range = True
    truncate_at: int | None = None
    short_range_only: int | None = None
    seen: list[dict] = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range") or ""
        start = 0
        if self.support_range and rng.startswith("bytes="):
            start = int(rng[6:].split("-")[0])
        if start >= len(PAYLOAD):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{len(PAYLOAD)}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            self._record(rng, 416, 0)
            return
        body = PAYLOAD[start:]
        status = 206 if (start > 0 and self.support_range) else 200
        self.send_response(status)
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}")
        self.send_header("Accept-Ranges", "bytes" if self.support_range else "none")
        self.send_header("Content-Type", "video/mp4")
        # A 206 that lies about its length must not carry Content-Length, so
        # that the client terminates on EOF instead of raising -- that is the
        # only way to reach the size-mismatch branch with a clean read.
        lie = self.short_range_only is not None and status == 206
        if not lie:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if lie:
            sent = min(self.short_range_only, len(body))
        elif self.truncate_at is not None:
            sent = min(self.truncate_at, len(body))
        else:
            sent = len(body)
        self.wfile.write(body[:sent])
        self.wfile.flush()
        self._record(rng, status, sent)
        if lie or self.truncate_at is not None:
            self.close_connection = True

    def _record(self, rng: str, status: int, sent: int) -> None:
        type(self).seen.append({"range": rng, "status": status, "sent": sent})


class server:
    def __init__(self, *, support_range: bool = True, truncate_at=None, short_range_only=None):
        self._attrs = {
            "support_range": support_range,
            "truncate_at": truncate_at,
            "short_range_only": short_range_only,
            "seen": [],
        }

    def __enter__(self) -> "server":
        self.handler = type("_H", (_Handler,), self._attrs)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/f.mp4"
        return self

    @property
    def seen(self) -> list[dict]:
        return self.handler.seen

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()


def _store(tmp: Path) -> MediaStore:
    import requests

    cfg = {
        "media_dir": str(tmp / "media"),
        "_root": str(ROOT),
        "proxy": {"enabled": False, "url": "", "for_media": False, "for_live": False},
        "download": {"workers": 2, "live_workers": 1, "max_retries": 1, "timeout_sec": 30},
    }
    (tmp / "media").mkdir(parents=True, exist_ok=True)
    return MediaStore(cfg, None, requests.Session())


def test_resume_from_partial():
    """A .part file is continued, not restarted, and the result is identical."""
    print("[1] a partial file is resumed from where it stopped")
    tmp = _tmpdir()
    with server() as s:
        store = _store(tmp)
        dest = tmp / "resume1.mp4"
        for p in (dest, dest.with_suffix(".mp4.part")):
            p.unlink(missing_ok=True)
        dest.with_suffix(".mp4.part").write_bytes(PAYLOAD[: 700 * 1024])
        out = store._download_http(s.url, dest)
        got = out.read_bytes()
        check(len(got) == len(PAYLOAD), "resumed file has the full length", f"{len(got)} vs {len(PAYLOAD)}")
        check(hashlib.sha256(got).hexdigest() == PAYLOAD_SHA, "resumed file is byte-identical")
        check(not dest.with_suffix(".mp4.part").exists(), "partial file cleaned up after success")
        # The behavioural assertion: the server must have been asked for the
        # tail only. Without this, "offset = 0" passes just as happily.
        check(bool(s.seen and s.seen[0]["range"]), "client sent a Range header",
              f"seen={s.seen}")
        check(bool(s.seen and s.seen[0]["status"] == 206), "server answered 206",
              f"status={s.seen[0]['status'] if s.seen else None}")
        served = sum(r["sent"] for r in s.seen)
        check(served < len(PAYLOAD), "only the remainder crossed the wire",
              f"served={served} of {len(PAYLOAD)}")


def test_resume_after_connection_drop():
    """The connection dies mid-body; the retry continues instead of restarting."""
    print("[2] a dropped connection does not discard the partial")
    tmp = _tmpdir()
    dest = tmp / "resume2.mp4"
    for p in (dest, dest.with_suffix(".mp4.part")):
        p.unlink(missing_ok=True)
    with server(truncate_at=400 * 1024) as s:
        store = _store(tmp)
        try:
            store._download_http(s.url, dest)
        except Exception:
            pass  # expected: body shorter than its Content-Length
    part = dest.with_suffix(".mp4.part")
    check(part.exists() and part.stat().st_size > 0, "partial survived the failure",
          f"exists={part.exists()} size={part.stat().st_size if part.exists() else 0}")
    kept = part.stat().st_size if part.exists() else 0
    with server() as s2:
        store = _store(tmp)
        out = store._download_http(s2.url, dest)
        got = out.read_bytes()
        check(len(got) == len(PAYLOAD), "recovered file has the full length", f"{len(got)}")
        check(hashlib.sha256(got).hexdigest() == PAYLOAD_SHA, "recovered file is byte-identical")
        check(kept > 0, "the retry had bytes to resume from", f"kept={kept}")
        check(bool(s2.seen and s2.seen[0]["status"] == 206), "recovery resumed, did not restart",
              f"seen={s2.seen}")


def test_ignored_range_restarts_cleanly():
    """A host that answers 200 to a Range request must not get doubled up."""
    print("[3] a host ignoring Range restarts from zero")
    tmp = _tmpdir()
    dest = tmp / "ignore.mp4"
    for p in (dest, dest.with_suffix(".mp4.part")):
        p.unlink(missing_ok=True)
    dest.with_suffix(".mp4.part").write_bytes(PAYLOAD[: 300 * 1024])
    with server(support_range=False) as s:
        store = _store(tmp)
        out = store._download_http(s.url, dest)
        got = out.read_bytes()
        check(len(got) == len(PAYLOAD), "no duplicated prefix", f"{len(got)} vs {len(PAYLOAD)}")
        check(hashlib.sha256(got).hexdigest() == PAYLOAD_SHA, "content is byte-identical")
        check(len(s.seen) == 2, "one rejected attempt then one clean restart",
              f"requests={len(s.seen)}")
        check(s.seen[0]["status"] == 200 and s.seen[1]["status"] == 200,
              "both attempts were 200", f"{[r['status'] for r in s.seen]}")


def test_short_body_is_rejected():
    """A 206 that delivers less than its Content-Range claims is not accepted.

    The invariant is not "the call fails" -- retrying from zero and succeeding
    is the *desired* outcome. The invariant is that no file with the wrong
    byte count is ever handed back as complete. With the size check removed,
    the 800 KiB spliced file is returned and accepted, and this test catches
    exactly that.
    """
    print("[4] a short body is never accepted as a complete file")
    tmp = _tmpdir()
    dest = tmp / "short.mp4"
    for p in (dest, dest.with_suffix(".mp4.part")):
        p.unlink(missing_ok=True)
    dest.with_suffix(".mp4.part").write_bytes(PAYLOAD[: 700 * 1024])
    # The resume answers 206 claiming 1 MiB total but delivers only 100 KiB.
    with server(short_range_only=100 * 1024) as s:
        store = _store(tmp)
        out = None
        try:
            out = store._download_http(s.url, dest)
        except RuntimeError:
            out = None
        if out is not None and out.exists():
            got = out.read_bytes()
            check(hashlib.sha256(got).hexdigest() == PAYLOAD_SHA,
                  "any returned file is the real content, never the splice",
                  f"size={len(got)} expected={len(PAYLOAD)}")
            check(len(got) == len(PAYLOAD), "returned file has the full length", f"{len(got)}")
        else:
            check(True, "the truncated body was rejected (raised instead of returning junk)")
        # Either way it must have tried again instead of giving up on the
        # first mismatch, so a transient CDN hiccup does not abandon the file.
        check(len(s.seen) >= 2, "retried after the mismatch", f"requests={len(s.seen)}")


def test_range_beyond_end_restarts():
    """A partial longer than the object yields 416; handle it, don't hang."""
    print("[5] a partial past the end of the object is discarded")
    tmp = _tmpdir()
    dest = tmp / "overshoot.mp4"
    for p in (dest, dest.with_suffix(".mp4.part")):
        p.unlink(missing_ok=True)
    dest.with_suffix(".mp4.part").write_bytes(PAYLOAD + b"junk")
    with server() as s:
        store = _store(tmp)
        # An unhandled 416 surfaces here as an exception; report it as a FAIL
        # so a broken build shows up as a red assertion rather than aborting
        # the rest of the suite.
        got = None
        try:
            out = store._download_http(s.url, dest)
            got = hashlib.sha256(out.read_bytes()).hexdigest()
        except Exception as e:
            check(False, "416 on resume is handled, not raised", f"{type(e).__name__}: {e}")
        if got is not None:
            check(got == PAYLOAD_SHA, "oversized partial was re-fetched cleanly")
        check(s.seen and s.seen[0]["status"] == 416, "first attempt was answered 416",
              f"{s.seen[0]['status'] if s.seen else None}")


def test_adapter_is_mounted():
    """The session carries a pool sized for the worker count and no retries."""
    print("[6] the http session has a pool and no urllib3 retries")
    from requests.adapters import HTTPAdapter

    tmp = _tmpdir()
    store = _store(tmp)
    s = store._http()
    https = s.get_adapter("https://example.com/")
    check(isinstance(https, HTTPAdapter), "https adapter is an HTTPAdapter")
    check(https._pool_maxsize >= 4, "pool_maxsize >= 4", str(https._pool_maxsize))
    check(https.max_retries.total == 0, "urllib3 retries are disabled", str(https.max_retries.total))


def test_no_timeout_flag_in_argv():
    """ffmpeg must be given -rw_timeout: -timeout is rejected on proxied HTTP."""
    print("[7] ffmpeg argv uses -rw_timeout, not -timeout")
    src = (ROOT / "fanicon_archive" / "media.py").read_text(encoding="utf-8")
    check('"-rw_timeout"' in src, "-rw_timeout is present")
    check('"-timeout",' not in src.replace('"-rw_timeout",', ""), "the RTMP-only -timeout is gone")


def main() -> int:
    print("== http resume / pool ==")
    for fn in (
        test_resume_from_partial,
        test_resume_after_connection_drop,
        test_ignored_range_restarts_cleanly,
        test_short_body_is_rejected,
        test_range_beyond_end_restarts,
        test_adapter_is_mounted,
        test_no_timeout_flag_in_argv,
    ):
        fn()
    print(f"\nchecks={CHECKS} FAILS={len(FAILS)}")
    for f in FAILS:
        print(f"  - {f}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
