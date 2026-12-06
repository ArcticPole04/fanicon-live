"""Regression tests for 问题报告-代码审查-2026-11-21.md.

Every assertion here failed (or would have failed) before the fixes in this
round. No network, no ffmpeg spawn, no Qt window: pure unit level so it can
run anywhere.

    python tests_review_2026_11_21.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fanicon_archive import config as C  # noqa: E402
from fanicon_archive import live as L  # noqa: E402

FAILS: list[str] = []
PASSES = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASSES
    if cond:
        PASSES += 1
        print(f"  ok   {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {extra}")


# ---------------------------------------------------------------- 2.2 YAML `#`
def test_yaml_hash() -> None:
    print("[2.2] fallback YAML loader keeps '#' inside quotes")
    text = (
        'password: "p#ss:word"\n'
        "proxy:\n"
        '  url: "http://h/#frag"\n'
        "title: plain#c\n"
        "sq: 'it#s fine'\n"
        "note: value # real comment\n"
    )
    d = C._simple_yaml_load_v2(text)
    check("quoted password", d.get("password") == "p#ss:word", repr(d.get("password")))
    check("quoted url keeps fragment", (d.get("proxy") or {}).get("url") == "http://h/#frag")
    check("unspaced # is literal", d.get("title") == "plain#c")
    check("single quotes", d.get("sq") == "it#s fine")
    check("real comment still stripped", d.get("note") == "value")

    # the reverse trap: comment stripping must not swallow a following line
    d2 = C._simple_yaml_load_v2('a: 1 # c\nb: 2\n')
    check("comment does not eat next line", d2 == {"a": 1, "b": 2}, repr(d2))


# ------------------------------------------------------- 2.3 cookie fallback
def test_cookie_fallback() -> None:
    print("[2.3] expired cookies fall back instead of aborting")
    from fanicon_archive.client import ApiError, FaniconClient

    tmp = Path(tempfile.mkdtemp())
    cookie = tmp / "cookies.txt"
    cookie.write_text("# Netscape\nfanicon.net\tFALSE\t/\tFALSE\t0\tsess\tstale\n", encoding="utf-8")
    session = tmp / "session.json"
    session.write_text('{"cookies": {"sess": "fresh"}, "csrf_token": "abc"}', encoding="utf-8")

    cfg = {
        "base_url": "https://fanicon.net",
        "cookies_path": str(cookie),
        "session_path": str(session),
        "fanicon_id": "u",
        "password": "p",
    }
    calls: list[str] = []

    class Fake(FaniconClient):
        def __init__(self) -> None:  # bypass network-ish __init__
            self.cfg = cfg
            self.session = _Sess()
            self.csrf_token = ""
            self.base = "https://fanicon.net"

        def load_cookies_file(self, path):  # noqa: ANN001
            calls.append("cookies")
            self.session.cookies.set("sess", "stale", domain="fanicon.net")

        def refresh_csrf(self):
            calls.append("csrf")
            self.csrf_token = "abc"

        def get_me(self):
            calls.append("get_me")
            if self.session.cookies.get("sess") == "stale":
                raise ApiError("ログインしましょう。")
            return {"id": 1, "name": "ok"}

        def load_session(self, path):
            calls.append("session")
            return True

        def login_with_password(self, uid, pw):
            calls.append("password")
            return {"id": 2, "name": "pw"}

        def save_session(self, path):
            calls.append("save")

    class _Sess:
        class cookies:
            store: dict[str, str] = {}

            @classmethod
            def set(cls, k, v, domain=None):  # noqa: ANN001
                cls.store[k] = v

            @classmethod
            def get(cls, k, default=None):  # noqa: ANN001
                return cls.store.get(k, default)

    _Sess.cookies.store = {}
    me = Fake().ensure_login()
    check("did not abort on stale cookie", me.get("id") in (1, 2), repr(me))
    check("tried cookies first", calls[0] == "cookies", repr(calls))
    check("fell through to session or password", ("session" in calls) or ("password" in calls), repr(calls))


# ------------------------------------------------------ 2.1 proxy both ways
def test_proxy_modes() -> None:
    print("[2.1] proxy preference falls back in both directions")
    base = {
        "media_dir": "./media",
        "ffmpeg_path": sys.executable,
        "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_live": True},
    }
    r = L.LiveRecorder(base, None, fanclub_id=1, card_id="2", title="t", url="http://x")
    check("for_live=true -> proxy then direct", r._proxy_modes() == [True, False], repr(r._proxy_modes()))

    cfg2 = dict(base)
    cfg2["proxy"] = {"enabled": True, "url": "http://127.0.0.1:7897", "for_live": False}
    r2 = L.LiveRecorder(cfg2, None, fanclub_id=1, card_id="2", title="t", url="http://x")
    check("for_live=false -> direct then proxy", r2._proxy_modes() == [False, True], repr(r2._proxy_modes()))

    cfg3 = dict(base)
    cfg3["proxy"] = {"enabled": False, "url": "http://127.0.0.1:7897"}
    r3 = L.LiveRecorder(cfg3, None, fanclub_id=1, card_id="2", title="t", url="http://x")
    check("no proxy -> direct only", r3._proxy_modes() == [False], repr(r3._proxy_modes()))


# -------------------------------------------------- Consider: max_seconds wall
def test_wall_clock_limit() -> None:
    print("[Consider] max_record_seconds is also enforced on wall-clock")
    cfg = {
        "media_dir": "./media",
        "ffmpeg_path": sys.executable,
        "proxy": {},
        "live": {"max_record_seconds": 30},
    }
    r = L.LiveRecorder(cfg, None, fanclub_id=1, card_id="2", title="t", url="http://x")
    rec = L.Recording(
        rec_id=0, fanclub_id=1, card_id="2", title="t", url="http://x",
        parts_dir=r.parts_dir, ffmpeg=r.ffmpeg,
    )
    cmd = r._cmd(rec)
    i_pos = cmd.index("-i")
    t_pos = cmd.index("-t")
    check("-t sits after -i (output side)", t_pos > i_pos, f"i={i_pos} t={t_pos}")
    check("-t value", cmd[t_pos + 1] == "30")

    # Behavioral check: stalled process is terminated on wall-clock limit_seconds
    class _StalledProc:
        def __init__(self) -> None:
            self.returncode = 0
            self.stderr = None
            self.terminated = False

        def poll(self):
            return 0 if self.terminated else None

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

    r.max_seconds = 1
    r.parts_dir.mkdir(parents=True, exist_ok=True)
    proc = _StalledProc()
    mono_vals = iter([0.0, 0.0, 0.5, 2.0, 2.0])
    with (
        mock.patch.object(L.subprocess, "Popen", return_value=proc),
        mock.patch.object(L.time, "monotonic", side_effect=lambda: next(mono_vals, 2.0)),
        mock.patch.object(rec.stop_ev, "wait", return_value=False),
    ):
        r._attempt(rec, use_proxy=False)
    check("wall-clock stops stalled ffmpeg", proc.terminated and rec.stop_reason == "limit_seconds", rec.stop_reason)


# ------------------------------------------------------- Nit: dead code gone
def test_dead_code() -> None:
    print("[Nit] dead imports/functions removed")
    src = Path(L.__file__).read_text(encoding="utf-8")
    check("no 'import re'", "\nimport re\n" not in src)
    check("no is_realtime_playback_url import", "from .media import find_ffmpeg, is_realtime" not in src)
    check("no _dig", "_dig" not in src)
    cfg_src = Path(C.__file__).read_text(encoding="utf-8")
    check("v1 loader removed", "_simple_yaml_load(" not in cfg_src)


# --------------------------------------------- Nit: live_workers default match
def test_live_workers_default() -> None:
    print("[Nit] live_workers default agrees between load and save")
    tmp = Path(tempfile.mkdtemp())
    p = tmp / "default_cfg.yaml"
    p.write_text('fanicon_id: "u"\n', encoding="utf-8")
    loaded = C.load_config(p, root=tmp)
    check("load default live_workers == 2", loaded["download"]["live_workers"] == 2)
    C.save_config(loaded, p)
    reloaded = C.load_config(p, root=tmp)
    check("save+load preserves default live_workers == 2", reloaded["download"]["live_workers"] == 2)


# ------------------------------------------------- Nit: ffmpeg validated early
def test_ffmpeg_guard() -> None:
    print("[Nit] LiveRecorder rejects a missing ffmpeg with a readable error")
    saved = L.find_ffmpeg
    L.find_ffmpeg = lambda cfg: None  # type: ignore[assignment]
    try:
        L.LiveRecorder({"media_dir": "./media", "proxy": {}}, None,
                       fanclub_id=1, card_id="2", title="t", url="http://x")
        check("raised", False)
    except L.LiveError as e:
        check("raises LiveError", True)
        check("message names ffmpeg", "ffmpeg" in str(e))
    except Exception as e:  # noqa: BLE001
        check("raises LiveError", False, f"got {type(e).__name__}: {e}")
    finally:
        L.find_ffmpeg = saved  # type: ignore[assignment]


# ------------------------------------------------- Consider: toast non-block
def test_toast_nonblocking() -> None:
    print("[Consider] toast returns immediately")
    with mock.patch.object(L.subprocess, "Popen") as mp:
        ok = L._win_toast("Title", "Body")
    check("toast returns True via Popen", ok is True and mp.call_count == 1)
    kw = mp.call_args.kwargs
    check("toast passes env without blocking run()", kw.get("env", {}).get("FANICON_TOAST_TITLE") == "Title")


# ---------------------------------------- Consider: community list refresh
def test_community_refresh() -> None:
    print("[Consider] watcher re-reads the community list")
    events: list[dict] = []
    client = mock.Mock()
    w = L.LiveWatcher({"live": {"poll_seconds": 20}}, client, mock.Mock(), on_event=events.append)
    calls = {"n": 0}

    def _fake_fcs():
        calls["n"] += 1
        if calls["n"] == 1:
            return []
        w.cancel.cancel()
        return [{"id": 7, "name": "NewFC"}]

    with (
        mock.patch.object(w, "fanclubs", side_effect=_fake_fcs),
        mock.patch.object(w, "poll_once", return_value=[]),
        mock.patch.object(w.cancel, "wait", return_value=False),
    ):
        w.run()
    types = [e.get("type") for e in events]
    check("empties reported as watch_empty", "watch_empty" in types, repr(types))
    check("refreshed community list emits watch_start", types.count("watch_start") >= 2, repr(types))


# ---------------------------------------------- Nit: sync dead branch merged
def test_sync_branch() -> None:
    print("[Nit] sync live branch has no identical if/else")
    src = (Path(L.__file__).parent / "sync.py").read_text(encoding="utf-8")
    check("no duplicated pull in else", 'else:\n                # still register skip' not in src)


# ------------------------------------------------ config: live_via_proxy kept
def test_live_via_proxy_saved() -> None:
    print("[Consider] save_config keeps download.live_via_proxy")
    tmp = Path(tempfile.mkdtemp())
    p = tmp / "c.yaml"
    cfg = {
        "fanicon_id": "a", "password": "b",
        "session_path": str(tmp / "s.json"),
        "media_dir": "./media",
        "proxy": {"enabled": True, "url": "http://127.0.0.1:7897", "for_live": True},
        "download": {"live_via_proxy": True, "live_workers": 2, "workers": 4},
        "live": {"poll_seconds": 45},
        "notify": {"toast": False},
        "fanclub_ids": [],
    }
    C.save_config(cfg, p)
    text = p.read_text(encoding="utf-8")
    check("written to file", "live_via_proxy: true" in text)
    back = C.load_config(p)
    check("round-trips", back["download"]["live_via_proxy"] is True)


def main() -> int:
    for fn in (
        test_yaml_hash,
        test_cookie_fallback,
        test_proxy_modes,
        test_wall_clock_limit,
        test_dead_code,
        test_live_workers_default,
        test_ffmpeg_guard,
        test_toast_nonblocking,
        test_community_refresh,
        test_sync_branch,
        test_live_via_proxy_saved,
    ):
        fn()
        print()
    print(f"PASS={PASSES} FAIL={len(FAILS)}")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
