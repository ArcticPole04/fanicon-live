"""Windows DPAPI-backed secret storage (audit P0 batch 6).

Secrets at rest today: ``password`` + ``notify.webhook_token`` in
config.yaml, and cookies/csrf in session.json -- all plaintext. This
module wraps them with DPAPI (CryptProtectData, current-user scope) via
ctypes stdlib only, no new dependencies:

  * Inline format: ``dpapi:v1:<base64 ciphertext>`` for config values.
  * session.json wrapper: ``{"_fanicon_dpapi_v1": "<base64>"}`` around the
    UTF-8 JSON payload.

Degradation contract (never lose the app over a secret):
  * protect on non-Windows / DPAPI failure -> plaintext passthrough with a
    warning (the file stays usable; it is no more exposed than before).
  * unprotect of corrupt or foreign-machine ciphertext -> ``""`` with a
    warning, so auth falls back to cookies / re-login instead of trying
    to log in with the ciphertext itself.
  * Legacy plaintext values pass through untouched, so existing installs
    migrate automatically on the next save.

DPAPI binds ciphertext to the Windows user profile: copying config.yaml
or session.json to another machine/user yields undecryptable secrets by
design.
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import sys
import time
from typing import Any

log = logging.getLogger("fanicon.secrets")

PREFIX = "dpapi:v1:"
SESSION_KEY = "_fanicon_dpapi_v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

_DPAPI_OK: bool | None = None
_DPAPI_FAIL_TS: float | None = None
_DPAPI_RETRY_SEC = 60.0
_SESSION_PLAINTEXT_WARNED = False


def _now() -> float:
    return time.monotonic()


def chmod600_if_posix(path: str | os.PathLike) -> None:
    """Restrict a just-written secret-bearing temp file to owner-only.

    On non-Windows platforms DPAPI is unavailable and config/session files
    may carry plaintext secrets, so tighten the temp file to 0o600 before
    the atomic ``os.replace`` publishes it. Windows keeps ACL semantics and
    does nothing. A chmod failure is logged as a warning (the file stays
    usable; it is no more exposed than before the call, mirroring the
    plaintext-fallback contract above).
    """
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except OSError as e:
        log.warning("could not chmod 0o600 on %s (%s)", path, e)


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _crypt32() -> Any | None:
    if sys.platform != "win32":
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.c_wchar_p,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = ctypes.c_int
        crypt32.CryptUnprotectData.argtypes = crypt32.CryptProtectData.argtypes
        crypt32.CryptUnprotectData.restype = ctypes.c_int
        return crypt32
    except Exception:  # noqa: BLE001 - any ctypes/platform surprise -> unavailable
        return None


def _blob(data: bytes) -> tuple[Any, _DataBlob]:
    buf = ctypes.create_string_buffer(data, max(len(data), 1))
    return buf, _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))


def _dpapi_protect(data: bytes) -> bytes:
    crypt32 = _crypt32()
    if crypt32 is None:
        raise OSError("DPAPI unavailable")
    _buf, in_blob = _blob(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(f"CryptProtectData failed (GetLastError={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    crypt32 = _crypt32()
    if crypt32 is None:
        raise OSError("DPAPI unavailable")
    _buf, in_blob = _blob(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed (GetLastError={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def dpapi_available() -> bool:
    """True when a protect/unprotect round-trip works on this machine.

    Success is cached permanently; failure is cached for
    ``_DPAPI_RETRY_SEC`` seconds (injectable via :func:`_now`) so a
    transient probe failure does not silently pin plaintext fallback
    for the whole process lifetime.
    """
    global _DPAPI_OK, _DPAPI_FAIL_TS
    if _DPAPI_OK is True:
        return True
    if _DPAPI_OK is False and _DPAPI_FAIL_TS is not None and _now() - _DPAPI_FAIL_TS < _DPAPI_RETRY_SEC:
        return False
    # expired (or never probed): fall through and probe once
    if _DPAPI_OK is None or _DPAPI_FAIL_TS is not None:
        try:
            probe = _dpapi_protect(b"fanicon-probe")
            ok = _dpapi_unprotect(probe) == b"fanicon-probe"
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            _DPAPI_OK = True
            _DPAPI_FAIL_TS = None
            return True
        _DPAPI_OK = False
        _DPAPI_FAIL_TS = _now()
        return False
    # _DPAPI_OK is False with no timestamp (externally pinned, e.g. tests)
    return False


def is_protected(value: str) -> bool:
    return value.startswith(PREFIX)


def _is_double_prefixed(value: str) -> bool:
    return value.startswith(PREFIX + PREFIX)


def protect_secret(value: str) -> str:
    """``dpapi:v1:<b64>`` on success; plaintext passthrough when DPAPI is
    unavailable (warned loudly). Empty stays empty.

    A literal password that itself starts with ``dpapi:v1:`` must not be
    mistaken for ciphertext: any value carrying the marker that does not
    decrypt gets one extra prefix layer, then the escaped text is
    encrypted as a whole when DPAPI is available (unavailable DPAPI
    stores the escaped plaintext). The check is symmetric for every
    prefix depth on purpose: a double-prefixed value that decrypts as a
    real ciphertext stays unchanged (idempotence), one that does not is
    an escaped-literal collision and gains one more escape layer, so
    arbitrarily prefixed literal passwords round-trip exactly. A
    prefixed value that decrypts is a real ciphertext and is returned
    unchanged (raw direct-store idempotence).
    """
    if not value:
        return value
    if is_protected(value):
        # Single prefix: real ciphertext (decrypts) stays; anything else
        # is a literal password colliding with the marker -> escape it.
        try:
            ct = base64.b64decode(value[len(PREFIX):], validate=True)
            _dpapi_unprotect(ct)
            return value
        except Exception:  # noqa: BLE001 - not ours; treat as literal below
            escaped = PREFIX + value
            if not dpapi_available():
                log.warning("DPAPI unavailable; storing secret in PLAINTEXT")
                return escaped
            try:
                ct2 = _dpapi_protect(escaped.encode("utf-8"))
            except Exception as e:  # noqa: BLE001
                log.warning("DPAPI protect failed (%s); storing secret in PLAINTEXT", e)
                return escaped
            return PREFIX + base64.b64encode(ct2).decode("ascii")
    if not dpapi_available():
        log.warning("DPAPI unavailable; storing secret in PLAINTEXT")
        return value
    try:
        ct = _dpapi_protect(value.encode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log.warning("DPAPI protect failed (%s); storing secret in PLAINTEXT", e)
        return value
    return PREFIX + base64.b64encode(ct).decode("ascii")


def unprotect_secret(value: str) -> str:
    """Inverse of :func:`protect_secret`. Legacy plaintext passes through;
    corrupt/foreign ciphertext degrades to ``""``.

    Double-prefixed (escaped) values drop one layer first; a decrypted
    result that again carries the prefix drops one more layer, restoring
    literal passwords that start with ``dpapi:v1:``.
    """
    if not value or not is_protected(value):
        return value
    was_double = _is_double_prefixed(value)
    if was_double:
        value = value[len(PREFIX):]
        # ``value`` is still single-prefixed: fall through to the
        # single-prefix handling below (it may be escaped plaintext).
    try:
        ct = base64.b64decode(value[len(PREFIX):], validate=True)
        plain = _dpapi_unprotect(ct).decode("utf-8")
    except Exception as e:  # noqa: BLE001
        if was_double:
            # Escaped literal stored without DPAPI: the remaining
            # single prefix is data, not a ciphertext marker.
            return value
        log.warning(
            "cannot decrypt stored secret (%s); treating as unset "
            "(config copied from another machine/user?)",
            e,
        )
        return ""
    return plain.removeprefix(PREFIX)


def _warn_session_plaintext_once() -> None:
    global _SESSION_PLAINTEXT_WARNED
    if not _SESSION_PLAINTEXT_WARNED:
        _SESSION_PLAINTEXT_WARNED = True
        log.warning("DPAPI unavailable; writing session in PLAINTEXT (明文)")


def encode_session_payload(obj: Any) -> str:
    """Session file text: DPAPI-wrapped JSON when available, legacy plain
    JSON otherwise. Plaintext fallback warns once per process."""
    if dpapi_available():
        try:
            inner = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            wrapped = base64.b64encode(_dpapi_protect(inner)).decode("ascii")
            return json.dumps({SESSION_KEY: wrapped}, ensure_ascii=False, indent=2)
        except Exception as e:  # noqa: BLE001
            log.warning("DPAPI session protect failed (%s); writing PLAINTEXT session", e)
            _warn_session_plaintext_once()
            return json.dumps(obj, ensure_ascii=False, indent=2)
    _warn_session_plaintext_once()
    return json.dumps(obj, ensure_ascii=False, indent=2)


def decode_session_payload(text: str) -> Any:
    """Parse session file text (wrapped or legacy).

    Raises ``ValueError("session encrypted for another machine or user")``
    for a structurally valid DPAPI wrapper that cannot be decrypted here
    (foreign machine/user or corruption); plain JSON ``ValueError`` from
    ``json.loads`` propagates for genuinely malformed files.
    """
    data = json.loads(text)
    if isinstance(data, dict) and SESSION_KEY in data:
        try:
            ct = base64.b64decode(str(data[SESSION_KEY]), validate=True)
            plain = _dpapi_unprotect(ct)
        except Exception as e:
            raise ValueError("session encrypted for another machine or user") from e
        return json.loads(plain.decode("utf-8"))
    return data
