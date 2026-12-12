"""DPAPI secret storage (audit P0 batch 6).

Invariants under test:
  A. save_config never writes the plaintext password / webhook_token to
     config.yaml on Windows (DPAPI ciphertext instead), and load_config
     transparently returns the plaintext again.
  B. Legacy plaintext config migrates on the next save.
  C. save_session never writes plaintext cookies/csrf to session.json on
     Windows, and load_session transparently restores them.
  D. Legacy plaintext session.json still loads.
  E. Corrupt dpapi:v1 ciphertext degrades to "" (never returned verbatim
     as a password, never crashes the load).
  F. Literal passwords starting with dpapi:v1: escape and round-trip (B1).
  G. Foreign ciphertext sentinel: untouched save preserves it verbatim
     for password + webhook_token; new input replaces it (B3).
  H. DPAPI negative cache retries after 60s via injectable clock (B2).
  I. Session plaintext fallback warns once; foreign session reports the
     other-machine cause instead of a generic bad file (B4).

When DPAPI is unavailable (non-Windows), plaintext fallback round-trips
are asserted instead and the ciphertext assertions are skipped.

Run: python tests/tests_dpapi_secrets.py
"""

from __future__ import annotations

import base64
import logging
import unittest.mock as mock
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive import secret_store as SS  # noqa: E402  (created by this batch)
from fanicon_archive.client import FaniconClient  # noqa: E402
from fanicon_archive.config import load_config, save_config  # noqa: E402

PASS = 0
FAIL = 0
FAILED: list[str] = []


def check(cond: bool, label: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        print(f"  FAIL {label}")


PW = "p#ss:word-XyZ9-secret"
TOKEN = "999:MY_BOT_SECRET_XyZ9"
COOKIE = "COOKIEVAL_XyZ9"
CSRF = "CSRFVAL_XyZ9"

MINIMAL = (
    'fanicon_id: "user1"\n'
    'password: "{pw}"\n'
    "notify:\n"
    "  toast: true\n"
    '  webhook_token: "{tok}"\n'
)


def test_config_roundtrip(tmp: Path) -> None:
    print("test_config_roundtrip")
    cfg_path = tmp / "config.yaml"
    cfg_path.write_text(MINIMAL.format(pw=PW, tok=TOKEN), encoding="utf-8")
    cfg = load_config(cfg_path, root=tmp)
    check(cfg.get("password") == PW, "legacy plaintext password loads verbatim")
    save_config(cfg, cfg_path)
    raw = cfg_path.read_text(encoding="utf-8")
    if SS.dpapi_available():
        check(PW not in raw, "password ciphertext on disk (no plaintext)")
        check(TOKEN not in raw, "webhook_token ciphertext on disk (no plaintext)")
        check(SS.PREFIX in raw, "config carries dpapi:v1 marker")
    else:
        print("  skip ciphertext assertions (DPAPI unavailable)")
    again = load_config(cfg_path, root=tmp)
    check(again.get("password") == PW, "password round-trips through save/load")
    check((again.get("notify") or {}).get("webhook_token") == TOKEN, "webhook_token round-trips")


def test_corrupt_ciphertext(tmp: Path) -> None:
    print("test_corrupt_ciphertext")
    cfg_path = tmp / "config_corrupt.yaml"
    cfg_path.write_text(MINIMAL.format(pw="dpapi:v1:!!!not-base64!!!", tok=""), encoding="utf-8")
    cfg = load_config(cfg_path, root=tmp)
    check(cfg.get("password") == "", f"corrupt ciphertext loads as empty (got {cfg.get('password')!r})")
    check(SS.unprotect_secret("dpapi:v1:!!!not-base64!!!") == "", "unprotect(garbage) == ''")
    check(SS.unprotect_secret("plain-value") == "plain-value", "unprotect(legacy plain) passes through")
    check(SS.protect_secret("") == "", "protect('') == ''")
    check(SS.protect_secret("x") != "" and SS.unprotect_secret(SS.protect_secret("x")) == "x", "protect/unprotect round-trip")


def test_session_roundtrip(tmp: Path) -> None:
    print("test_session_roundtrip")
    sess = tmp / "session.json"
    c1 = FaniconClient({})
    c1.session.cookies.set("sess", COOKIE, domain="fanicon.net")
    c1.csrf_token = CSRF
    c1.save_session(sess)
    raw = sess.read_text(encoding="utf-8")
    if SS.dpapi_available():
        check(COOKIE not in raw, "session cookie ciphertext on disk (no plaintext)")
        check(CSRF not in raw, "session csrf ciphertext on disk (no plaintext)")
    else:
        print("  skip ciphertext assertions (DPAPI unavailable)")
    c2 = FaniconClient({})
    check(c2.load_session(sess) is True, "encrypted session loads")
    check(c2.session.cookies.get_dict().get("sess") == COOKIE, "cookie restored after load")
    check(c2.csrf_token == CSRF, "csrf restored after load")


def _foreign_cipher() -> str:
    """PREFIX + valid b64 random bytes: looks encrypted, DPAPI cannot open it."""
    raw = b"\xde\xad\xbe\xef" * 8
    return SS.PREFIX + base64.b64encode(raw).decode("ascii")


def test_literal_prefix_password_escapes(tmp: Path) -> None:
    print("test_literal_prefix_password_escapes (a)(b)(c)")
    lit = "dpapi:v1:hunter2"
    # (a) literal password starting with PREFIX round-trips and is not stored plain
    stored = SS.protect_secret(lit)
    check(SS.unprotect_secret(stored) == lit, "(a) literal dpapi:v1: password round-trips")
    if SS.dpapi_available():
        check(stored != lit, "(a) stored value is not the literal plaintext (DPAPI)")
        check(stored.startswith(SS.PREFIX), "(a) stored value is DPAPI-wrapped")
    # (b) a literal password that is itself double-prefixed must ALSO
    #     escape on protect (deepening the escape), or unprotect would
    #     strip a layer and corrupt it. Unprotect of a stored double-
    #     prefixed escaped value drops exactly one layer.
    double_lit = SS.PREFIX + lit
    stored2 = SS.protect_secret(double_lit)
    check(stored2 != double_lit, "(b) double-prefixed literal stored escaped, not verbatim")
    check(SS.unprotect_secret(stored2) == double_lit, "(b) double-prefixed literal round-trips exactly")
    saved_ok = SS._DPAPI_OK
    try:
        with mock.patch.object(SS, "_DPAPI_OK", False):
            check(SS.unprotect_secret(SS.PREFIX + lit) == lit, "(b) double-prefix unescapes to literal (no DPAPI)")
    finally:
        SS._DPAPI_OK = saved_ok
    check(SS.unprotect_secret(SS.PREFIX + lit) == lit, "(b) stored double-prefix unescapes one layer")
    # config-level: literal password survives save/load, disk is not plaintext
    cfg_path = tmp / "config_literal.yaml"
    cfg_path.write_text(MINIMAL.format(pw=lit, tok=TOKEN), encoding="utf-8")
    cfg = load_config(cfg_path, root=tmp)
    # A hand-written single-prefix literal is indistinguishable from
    # foreign ciphertext on load (accepted limitation, plan B1 table):
    # the sentinel stashes it so the save below preserves it verbatim
    # in sentinel state; entering it via save_config escapes it properly.
    check(cfg.get("password") == "", "(a) hand-written single-prefix literal takes sentinel state on load")
    check(cfg.get("_password_ciphertext") == lit, "(a) sentinel stashes the single-prefix literal verbatim")
    save_config(cfg, cfg_path)
    raw = cfg_path.read_text(encoding="utf-8")
    check(f'password: "{lit}"' in raw, "(a) untouched save preserves single-prefix literal via sentinel")
    # Entered as a fresh value, save_config escapes it: not stored as the
    # literal line, and load_config restores the literal password.
    cfg2 = load_config(cfg_path, root=tmp)
    cfg2["password"] = lit
    save_config(cfg2, cfg_path)
    raw2 = cfg_path.read_text(encoding="utf-8")
    if SS.dpapi_available():
        check(f'password: "{lit}"' not in raw2 and f"password: {lit}" not in raw2, "(a) entered literal stored escaped, not verbatim")
    check(load_config(cfg_path, root=tmp).get("password") == lit, "(a) entered literal password round-trips through save/load")
    # (c) real ciphertext re-protect is idempotent (raw direct-store path)
    ct = SS.protect_secret("hello")
    check(SS.protect_secret(ct) == ct, "(c) real ciphertext protect is idempotent")


def test_foreign_ciphertext_sentinel(tmp: Path) -> None:
    print("test_foreign_ciphertext_sentinel (d)(e)(f)")
    fpw = _foreign_cipher()
    ftok = _foreign_cipher()
    check(SS.unprotect_secret(fpw) == "", "(d) foreign ciphertext unprotects to '' (precondition)")
    cfg_path = tmp / "config_foreign.yaml"
    cfg_path.write_text(MINIMAL.format(pw=fpw, tok=ftok), encoding="utf-8")
    cfg = load_config(cfg_path, root=tmp)
    check(cfg.get("password") == "", "(d) load_config password is empty (sentinel state)")
    check((cfg.get("notify") or {}).get("webhook_token") == "", "(d) load_config webhook_token is empty (sentinel state)")
    # (d) untouched save writes the sentinels back verbatim
    save_config(cfg, cfg_path)
    raw = cfg_path.read_text(encoding="utf-8")
    check(fpw in raw, "(d) untouched save preserves password ciphertext verbatim")
    check(ftok in raw, "(d) untouched save preserves webhook ciphertext verbatim")
    # (f) sentinel keys never land in the yaml on disk
    check("_password_ciphertext" not in raw, "(f) sentinel key _password_ciphertext not on disk")
    check("_webhook_token_ciphertext" not in raw, "(f) sentinel key _webhook_token_ciphertext not on disk")
    # (e) typing a new password replaces it; webhook sentinel stays
    cfg2 = load_config(cfg_path, root=tmp)
    cfg2["password"] = "new-password-42"
    save_config(cfg2, cfg_path)
    raw2 = cfg_path.read_text(encoding="utf-8")
    check(load_config(cfg_path, root=tmp).get("password") == "new-password-42", "(e) new password replaces sentinel")
    check(ftok in raw2, "(e) webhook sentinel still preserved after password replace")


def test_dpapi_negative_cache(tmp: Path) -> None:
    print("test_dpapi_negative_cache (B2)")
    saved_ok = SS._DPAPI_OK
    saved_fail_ts = getattr(SS, "_DPAPI_FAIL_TS", None)
    saved_now = getattr(SS, "_now", None)
    # NOTE: _now/_DPAPI_FAIL_TS do not exist on unpatched code -> red on old code.
    clock = [1000.0]
    SS._now = lambda: clock[0]  # type: ignore[attr-defined]
    SS._DPAPI_OK = None
    SS._DPAPI_FAIL_TS = None  # type: ignore[attr-defined]
    probes = {"n": 0}

    real_protect = SS._dpapi_protect

    def flaky_protect(data: bytes) -> bytes:
        probes["n"] += 1
        if probes["n"] == 1:
            raise OSError("simulated crypt32 failure")
        return real_protect(data)

    orig_protect = SS._dpapi_protect
    try:
        with mock.patch.object(SS, "_dpapi_protect", flaky_protect):
            check(SS.dpapi_available() is False, "B2 first probe fails -> False")
            n_after_fail = probes["n"]
            check(SS.dpapi_available() is False, "B2 immediate recheck still False")
            check(probes["n"] == n_after_fail, "B2 no re-probe within 60s (count unchanged)")
            clock[0] += 61.0
            check(SS.dpapi_available() is True, "B2 after 60s re-probe succeeds -> True")
            check(probes["n"] > n_after_fail, "B2 re-probe actually ran after expiry")
    finally:
        SS._DPAPI_OK = saved_ok
        if hasattr(SS, "_DPAPI_FAIL_TS"):
            SS._DPAPI_FAIL_TS = saved_fail_ts  # type: ignore[attr-defined]
        if saved_now is not None:
            SS._now = saved_now  # type: ignore[attr-defined]
        elif hasattr(SS, "_now"):
            delattr(SS, "_now")
        SS._dpapi_protect = orig_protect


def test_session_plaintext_warn_once(tmp: Path) -> None:
    print("test_session_plaintext_warn_once (B4-1)")
    saved_ok = SS._DPAPI_OK
    try:
        with mock.patch.object(SS, "_DPAPI_OK", False):
            SS._SESSION_PLAINTEXT_WARNED = False  # type: ignore[attr-defined]
            logger = logging.getLogger("fanicon.secrets")
            records: list[logging.LogRecord] = []

            class _H(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    records.append(record)

            h = _H(level=logging.WARNING)
            logger.addHandler(h)
            old_level = logger.level
            logger.setLevel(logging.WARNING)
            try:
                SS.encode_session_payload({"a": 1})
                SS.encode_session_payload({"a": 2})
            finally:
                logger.removeHandler(h)
                logger.setLevel(old_level)
            plain = [r for r in records if "明文" in r.getMessage() or "PLAINTEXT" in r.getMessage()]
            check(len(plain) == 1, f"B4 encode twice warns once (got {len(plain)})")
    finally:
        SS._DPAPI_OK = saved_ok
        if hasattr(SS, "_SESSION_PLAINTEXT_WARNED"):
            SS._SESSION_PLAINTEXT_WARNED = False  # type: ignore[attr-defined]


def test_session_foreign_value_error(tmp: Path) -> None:
    print("test_session_foreign_value_error (B4-2)")
    saved_ok = SS._DPAPI_OK
    try:
        payload = json.dumps({SS.SESSION_KEY: base64.b64encode(b"\x01\x02\x03" * 8).decode("ascii")})
        raised = None
        try:
            SS.decode_session_payload(payload)
        except ValueError as e:
            raised = e
        except Exception as e:  # noqa: BLE001
            raised = e
        check(isinstance(raised, ValueError), f"B4 foreign session decode raises ValueError (got {type(raised).__name__})")
        check(raised is not None and "another machine" in str(raised), "B4 ValueError message mentions another machine")
        # load_session: returns False, log mentions the other machine, not generic bad-file
        sess = tmp / "session_foreign.json"
        sess.write_text(payload, encoding="utf-8")
        logger = logging.getLogger("fanicon.client")
        records: list[logging.LogRecord] = []

        class _H(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        h = _H(level=logging.WARNING)
        logger.addHandler(h)
        old_level = logger.level
        logger.setLevel(logging.WARNING)
        try:
            c = FaniconClient({})
            ok = c.load_session(sess)
        finally:
            logger.removeHandler(h)
            logger.setLevel(old_level)
        check(ok is False, "B4 load_session(foreign) returns False")
        msgs = " | ".join(r.getMessage() for r in records)
        check("另一台电脑" in msgs or "another machine" in msgs, f"B4 load_session log is specific (got: {msgs!r})")
        check("bad session file" not in msgs, "B4 load_session log is not generic bad session file")
    finally:
        SS._DPAPI_OK = saved_ok


def test_legacy_session(tmp: Path) -> None:
    print("test_legacy_session")
    sess = tmp / "session_legacy.json"
    sess.write_text(
        json.dumps({"cookies": {"sess": COOKIE}, "csrf_token": CSRF, "saved_at": 1}),
        encoding="utf-8",
    )
    c = FaniconClient({})
    check(c.load_session(sess) is True, "legacy plaintext session loads")
    check(c.session.cookies.get_dict().get("sess") == COOKIE, "legacy cookie restored")
    check(c.csrf_token == CSRF, "legacy csrf restored")


def test_chmod600_on_posix(tmp: Path) -> None:
    print("test_chmod600_on_posix (B5)")
    import fanicon_archive.client as client_mod
    import fanicon_archive.config as config_mod

    cfg_path = tmp / "config_chmod.yaml"
    cfg_path.write_text(MINIMAL.format(pw=PW, tok=TOKEN), encoding="utf-8")
    cfg = load_config(cfg_path, root=tmp)
    sess = tmp / "session_chmod.json"
    client = FaniconClient({})
    client.session.cookies.set("sess", COOKIE, domain="fanicon.net")
    client.csrf_token = CSRF

    def _calls_for(mock_chmod, suffix: str) -> list:
        return [
            c for c in mock_chmod.call_args_list
            if c.args and f".{suffix}." in str(c.args[0])
        ]

    # POSIX-simulated: helper must chmod the temp file 0o600 before replace.
    # The helper lives in secret_store and reads sys.platform from there;
    # secret_store.sys is the global sys module, so one patch covers it.
    with mock.patch.object(SS.sys, "platform", "linux"), \
         mock.patch("os.chmod") as m_chmod:
        save_config(cfg, cfg_path)
        client.save_session(sess)
        cfg_calls = _calls_for(m_chmod, cfg_path.name)
        sess_calls = _calls_for(m_chmod, sess.name)
        check(len(cfg_calls) == 1, f"B5 linux: save_config chmod once on tmp (got {len(cfg_calls)})")
        check(len(sess_calls) == 1, f"B5 linux: save_session chmod once on tmp (got {len(sess_calls)})")
        check(bool(cfg_calls) and cfg_calls[0].args[1] == 0o600, "B5 linux: config chmod mode 0o600")
        check(bool(sess_calls) and sess_calls[0].args[1] == 0o600, "B5 linux: session chmod mode 0o600")
    # Windows path must stay untouched (no chmod at all).
    with mock.patch.object(SS.sys, "platform", "win32"), \
         mock.patch("os.chmod") as m_chmod_win:
        save_config(cfg, cfg_path)
        client.save_session(sess)
        check(m_chmod_win.call_count == 0, f"B5 win32: no chmod calls (got {m_chmod_win.call_count})")
    check(cfg_path.exists() and sess.exists(), "B5: files still written")


def main() -> int:
    print(f"dpapi_available={SS.dpapi_available()}")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_dpapi_"))
    test_config_roundtrip(tmp)
    test_corrupt_ciphertext(tmp)
    test_session_roundtrip(tmp)
    test_literal_prefix_password_escapes(tmp)
    test_foreign_ciphertext_sentinel(tmp)
    test_dpapi_negative_cache(tmp)
    test_session_plaintext_warn_once(tmp)
    test_session_foreign_value_error(tmp)
    test_legacy_session(tmp)
    test_chmod600_on_posix(tmp)
    print(f"\nPASS={PASS} FAIL={FAIL}")
    if FAILED:
        print("  failed: " + "; ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
