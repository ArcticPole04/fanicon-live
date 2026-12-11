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

When DPAPI is unavailable (non-Windows), plaintext fallback round-trips
are asserted instead and the ciphertext assertions are skipped.

Run: python tests/tests_dpapi_secrets.py
"""

from __future__ import annotations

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


def main() -> int:
    print(f"dpapi_available={SS.dpapi_available()}")
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_dpapi_"))
    test_config_roundtrip(tmp)
    test_corrupt_ciphertext(tmp)
    test_session_roundtrip(tmp)
    test_legacy_session(tmp)
    print(f"\nPASS={PASS} FAIL={FAIL}")
    if FAILED:
        print("  failed: " + "; ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
