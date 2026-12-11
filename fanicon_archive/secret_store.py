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
import sys
from typing import Any

log = logging.getLogger("fanicon.secrets")

PREFIX = "dpapi:v1:"
SESSION_KEY = "_fanicon_dpapi_v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

_DPAPI_OK: bool | None = None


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
    """True when a protect/unprotect round-trip works on this machine."""
    global _DPAPI_OK
    if _DPAPI_OK is None:
        try:
            probe = _dpapi_protect(b"fanicon-probe")
            _DPAPI_OK = _dpapi_unprotect(probe) == b"fanicon-probe"
        except Exception:  # noqa: BLE001
            _DPAPI_OK = False
    return _DPAPI_OK


def is_protected(value: str) -> bool:
    return value.startswith(PREFIX)


def protect_secret(value: str) -> str:
    """``dpapi:v1:<b64>`` on success; plaintext passthrough when DPAPI is
    unavailable (warned loudly). Empty stays empty."""
    if not value:
        return value
    if is_protected(value):
        return value  # already ciphertext (e.g. re-saving a loaded raw cfg)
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
    corrupt/foreign ciphertext degrades to ``""``."""
    if not value or not is_protected(value):
        return value
    try:
        ct = base64.b64decode(value[len(PREFIX):], validate=True)
        return _dpapi_unprotect(ct).decode("utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning(
            "cannot decrypt stored secret (%s); treating as unset "
            "(config copied from another machine/user?)",
            e,
        )
        return ""


def encode_session_payload(obj: Any) -> str:
    """Session file text: DPAPI-wrapped JSON when available, legacy plain
    JSON otherwise."""
    if dpapi_available():
        try:
            inner = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            wrapped = base64.b64encode(_dpapi_protect(inner)).decode("ascii")
            return json.dumps({SESSION_KEY: wrapped}, ensure_ascii=False, indent=2)
        except Exception as e:  # noqa: BLE001
            log.warning("DPAPI session protect failed (%s); writing PLAINTEXT session", e)
    return json.dumps(obj, ensure_ascii=False, indent=2)


def decode_session_payload(text: str) -> Any:
    """Parse session file text (wrapped or legacy). Raises ValueError on
    corrupt/undecryptable content so callers apply their bad-file path."""
    data = json.loads(text)
    if isinstance(data, dict) and SESSION_KEY in data:
        ct = base64.b64decode(str(data[SESSION_KEY]), validate=True)
        return json.loads(_dpapi_unprotect(ct).decode("utf-8"))
    return data
