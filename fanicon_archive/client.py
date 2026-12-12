from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from .secret_store import chmod600_if_posix, decode_session_payload, encode_session_payload
from .util import sleep_rate, redact_url

log = logging.getLogger("fanicon.client")

BASE = "https://fanicon.net"
API = BASE + "/api"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class ApiError(RuntimeError):
    def __init__(self, message: str, *, code: Any = None, payload: dict | None = None):
        super().__init__(message)
        self.code = code
        self.payload = payload or {}


def _numeric_id(value: Any) -> int | None:
    """Return int(value) for numeric ids, else None (never raises)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _oldest_numeric_id(items: list[dict]) -> int | None:
    """Smallest numeric id in a newest-first batch (the next maxId cursor)."""
    nums = [n for n in (_numeric_id(x.get("id")) for x in items) if n is not None]
    return min(nums) if nums else None


def _newest_numeric_id(items: list[dict]) -> int | None:
    """Largest numeric id in a batch (the next sinceId cursor)."""
    nums = [n for n in (_numeric_id(x.get("id")) for x in items) if n is not None]
    return max(nums) if nums else None


class FaniconClient:
    def __init__(self, cfg: dict, *, cancel: Any = None):
        self.cfg = cfg
        self.cancel = cancel
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "ja,en-US;q=0.9,en;q=0.8,zh-CN;q=0.7",
                "Origin": BASE,
                "Referer": BASE + "/web/",
            }
        )
        px = cfg.get("proxy") or {}
        if px.get("enabled") and px.get("url") and px.get("for_api", True):
            p = px["url"]
            self.session.proxies.update({"http": p, "https": p})
            log.info("API via proxy: %s", redact_url(str(p)))
        else:
            self.session.trust_env = False
            log.info(
                "API direct (no proxy)%s",
                "" if not px.get("enabled") else " — proxy.for_api=false",
            )

        self.csrf_token: str | None = None
        self.timeout = int(cfg.get("download", {}).get("timeout_sec") or 60)
        raw_rate = cfg.get("rate_limit_sec")
        self.rate = 0.35 if (raw_rate is None or raw_rate == "") else max(0.0, float(raw_rate))
        self._last_req = 0.0
        self._throttle_lock = threading.Lock()

    # ---------- session persistence ----------
    def save_session(self, path: Path) -> None:
        data = {
            "cookies": self.session.cookies.get_dict(),
            "csrf_token": self.csrf_token,
            "saved_at": int(time.time()),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        # DPAPI-wrapped at rest on Windows (cookies/csrf are credentials);
        # plaintext JSON only when DPAPI is unavailable. load_session
        # transparently accepts both shapes (legacy files migrate on save).
        tmp.write_text(encode_session_payload(data), encoding="utf-8")
        chmod600_if_posix(tmp)
        os.replace(str(tmp), str(path))
        log.info("session saved: %s", path)

    def load_session(self, path: Path) -> bool:
        if not path.exists():
            return False
        try:
            data = decode_session_payload(path.read_text(encoding="utf-8"))
        except ValueError as e:
            if "another machine" in str(e):
                # DPAPI wrapper this machine/user cannot open: not a
                # corrupt JSON file, so say what actually happened.
                log.warning("会话为另一台电脑/账号加密，请重新登录: %s", e)
            else:
                log.warning("bad session file: %s", e)
            return False
        except Exception as e:  # noqa: BLE001 - genuinely unreadable file
            log.warning("bad session file: %s", e)
            return False
        if not isinstance(data, dict):
            log.warning("bad session file: %s", path)
            return False
        for k, v in (data.get("cookies") or {}).items():
            self.session.cookies.set(k, v, domain="fanicon.net")
        self.csrf_token = data.get("csrf_token")
        log.info("session loaded: %s", path)
        return True

    def load_cookies_file(self, path: Path) -> None:
        """Support Netscape cookies.txt or JSON list/dict."""
        text = path.read_text(encoding="utf-8", errors="ignore").strip()
        if not text:
            raise ApiError("cookies file empty")
        if text.startswith("[") or text.startswith("{"):
            try:
                obj = json.loads(text)
            except ValueError as e:
                raise ApiError(f"cookies json invalid: {e}") from e
            items = obj if isinstance(obj, list) else obj.get("cookies") or [obj]
            for c in items:
                if not isinstance(c, dict):
                    continue
                name = c.get("name") or c.get("Name")
                value = c.get("value") or c.get("Value")
                domain = c.get("domain") or c.get("Domain") or "fanicon.net"
                if name and value is not None:
                    self.session.cookies.set(name, value, domain=domain.lstrip("."))
            log.info("loaded %s cookies from json", len(self.session.cookies))
            return

        # Netscape
        jar = MozillaCookieJar()
        # MozillaCookieJar needs a file path
        tmp = path
        try:
            jar.load(str(tmp), ignore_discard=True, ignore_expires=True)
            self.session.cookies.update(jar)
            log.info("loaded netscape cookies: %s", path)
        except Exception:
            # fallback simple parse
            n = 0
            for line in text.splitlines():
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    domain, _flag, _path, _secure, _exp, name, value = parts[:7]
                    self.session.cookies.set(name, value, domain=domain.lstrip("."))
                    n += 1
            log.info("loaded %s cookies from txt", n)

    # ---------- low-level http ----------
    def _throttle(self) -> None:
        if self.rate <= 0:
            return
        with self._throttle_lock:
            now = time.monotonic()
            wait = self.rate - (now - self._last_req)
            if wait > 0:
                if self.cancel is not None and hasattr(self.cancel, "wait"):
                    if self.cancel.wait(wait):
                        self.cancel.check()
                else:
                    time.sleep(wait)
            self._last_req = time.monotonic()

    def refresh_csrf(self) -> str:
        self._throttle()
        r = self.session.get(BASE + "/web/signin", timeout=self.timeout)
        r.raise_for_status()
        m = re.search(r'name="csrf-token"\s+content="([^"]+)"', r.text)
        if not m:
            m = re.search(r'csrf-token" content="([^"]+)"', r.text)
        if not m:
            raise ApiError("无法从登录页解析 csrf-token")
        self.csrf_token = m.group(1)
        return self.csrf_token

    def _headers(self, json_body: bool = False) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.csrf_token:
            h["X-CSRF-Token"] = self.csrf_token
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    def request(self, method: str, path: str, *, params: dict | None = None, json_body: dict | None = None) -> dict:
        if not path.startswith("/"):
            path = "/" + path
        # Most endpoints live under /api, but the newer web bundle builds URLs
        # as baseUrl + path with baseUrl = window.location.origin, so its
        # timeline routes sit at the site root (/v2/timeline/...). Hitting
        # /api/v2/timeline/... returns 404 "このページは存在しないようです".
        url = (BASE + path) if path.startswith("/v2/") else (API + path)
        if params:
            url = url + ("&" if "?" in url else "?") + urlencode(params, doseq=True)

        last_err: Exception | None = None
        retries = int(self.cfg.get("download", {}).get("max_retries") or 3)
        for attempt in range(1, retries + 1):
            try:
                self._throttle()
                kw: dict[str, Any] = {
                    "headers": self._headers(json_body=json_body is not None),
                    "timeout": self.timeout,
                }
                if json_body is not None:
                    kw["data"] = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
                r = self.session.request(method.upper(), url, **kw)
                if r.status_code in {429, 500, 502, 503, 504}:
                    if attempt < retries:
                        log.warning(
                            "transient HTTP %s on %s %s attempt=%s/%s",
                            r.status_code,
                            method,
                            path,
                            attempt,
                            retries,
                        )
                        backoff = min(2.0 * attempt, 6.0)
                        if r.status_code == 429:
                            ra_raw = (r.headers.get("Retry-After") or "").strip()
                            if ra_raw:
                                try:
                                    backoff = max(1.0, min(120.0, float(ra_raw)))
                                except ValueError:
                                    pass
                        if self.cancel is not None and hasattr(self.cancel, "wait"):
                            if self.cancel.wait(backoff):
                                self.cancel.check()
                        else:
                            sleep_rate(backoff)
                        continue
                    raise ApiError(f"HTTP {r.status_code}: {r.text[:200]}", code=r.status_code)
                # some endpoints return 401 json
                try:
                    data = r.json()
                except Exception:
                    raise ApiError(f"non-json response HTTP {r.status_code}: {r.text[:200]}")

                if isinstance(data, dict) and data.get("ok"):
                    # normalize ok flag
                    out = dict(data)
                    out["ok"] = 1
                    return out
                if isinstance(data, dict) and data.get("ng"):
                    err = data.get("error") or {}
                    msg = err.get("message") or err.get("messages") or str(err)
                    if isinstance(msg, list):
                        msg = msg[0] if msg else "error"
                    code = err.get("code")
                    # auth expired
                    if str(code) in {"-401", "unauthorized"} or "ログイン" in str(msg):
                        raise ApiError(f"未登录或会话失效: {msg}", code=code, payload=data)
                    raise ApiError(f"API error {code}: {msg}", code=code, payload=data)
                # v2 style
                if r.status_code == 401:
                    raise ApiError("Authentication required", code=401, payload=data if isinstance(data, dict) else {})
                if r.status_code >= 400:
                    raise ApiError(f"HTTP {r.status_code}: {data}", code=r.status_code, payload=data if isinstance(data, dict) else {})
                # bare success object
                if isinstance(data, dict):
                    data = dict(data)
                    data.setdefault("ok", 1)
                    return data
                return {"ok": 1, "data": data}
            except ApiError:
                raise
            except Exception as e:
                last_err = e
                log.warning("request failed %s %s attempt=%s: %s", method, path, attempt, e)
                sleep_rate(min(2.0 * attempt, 6.0))
        raise ApiError(f"request failed after retries: {last_err}")

    def get(self, path: str, **params) -> dict:
        return self.request("GET", path, params=params or None)

    def post(self, path: str, body: dict | None = None) -> dict:
        return self.request("POST", path, json_body=body or {})

    # ---------- auth ----------
    def login_with_password(self, fanicon_id: str, password: str) -> dict:
        if not fanicon_id or not password:
            raise ApiError("config 里需要 fanicon_id 和 password")
        self.refresh_csrf()
        log.info("login as %s ...", fanicon_id)
        data = self.post(
            "/fan/accounts/findFromFaniconId",
            {"faniconId": fanicon_id, "password": password},
        )
        # refresh csrf after login (cookie may rotate)
        try:
            self.refresh_csrf()
        except Exception:
            pass
        me = self.get_me()
        log.info("login ok: id=%s name=%s", dig_user(me, "id"), dig_user(me, "name"))
        return me

    def _clear_auth(self) -> None:
        clear = getattr(self.session.cookies, "clear", None)
        if callable(clear):
            clear()
        self.csrf_token = None

    def ensure_login(self, *, ignore_saved_session: bool = False) -> dict:
        """Load session/cookies then verify; fallback password login."""
        cfg = self.cfg
        session_path = Path(cfg["session_path"])
        cookies_path = cfg.get("cookies_path")

        if cookies_path and Path(cookies_path).exists():
            try:
                self.load_cookies_file(Path(cookies_path))
                try:
                    self.refresh_csrf()
                except Exception as e:
                    log.warning("csrf refresh after cookies: %s", e)
                me = self.get_me()
                self.save_session(session_path)
                return me
            except ApiError as e:
                # An expired/corrupt cookies.txt used to abort here, locking the
                # user out even when a valid password or session.json existed.
                log.warning("cookies.txt unusable (%s); falling back to session/password", e)
                self._clear_auth()

        if not ignore_saved_session and self.load_session(session_path):
            try:
                if not self.csrf_token:
                    self.refresh_csrf()
                me = self.get_me()
                return me
            except ApiError as e:
                log.warning("saved session invalid: %s", e)
                self._clear_auth()

        me = self.login_with_password(cfg.get("fanicon_id") or "", cfg.get("password") or "")
        self.save_session(session_path)
        return me

    def get_me(self) -> dict:
        data = self.get("/fan/users/me")
        user = data.get("user") or data
        if not user or not (user.get("id") if isinstance(user, dict) else None):
            raise ApiError("get_me failed: no user", payload=data)
        return user if isinstance(user, dict) else {"raw": user}

    # ---------- domain APIs ----------
    def list_my_fanclubs(self) -> list[dict]:
        data = self.get("/fan/users/me/fanclubs")
        items = data.get("userFanclubs") or data.get("fanclubs") or []
        return list(items)

    def get_fanclub(self, fanclub_id: int) -> dict:
        data = self.get(f"/fan/fanclubs/{fanclub_id}")
        return data.get("fanclub") or data

    def iter_cards(
        self,
        fanclub_id: int,
        *,
        page_limit: int | None = None,
        stop_at_id: int | None = None,
    ):
        """Yield cards from newest to older via maxId pagination.

        stop_at_id: if set (incremental), stop when reaching cards already in DB
        (assumes larger id = newer).

        Endpoint note: ``/api/fan/cards`` is retired. Since the web timeline was
        gated behind a forced app upgrade, that route returns a single hardcoded
        placeholder card (id 999999999) telling you to update the app -- real
        posts never come back. The live route is ``/v2/timeline/fan/cards``,
        which is *not* under ``/api`` (the web client builds URLs as
        ``baseUrl + path`` with baseUrl = window.location.origin). It keeps the
        legacy shape ({"cards": [...]}) so everything downstream is unchanged.
        """
        data = self.get_timeline(fanclub_id)
        cards = list(data.get("cards") or [])
        seen: set[Any] = set()
        seen_cursors: set[Any] = set()
        pages = 0
        old_streak = 0
        while cards:
            pages += 1
            hit_water = False
            page_new = 0
            page_added = 0
            page_old_seen = False
            for c in cards:
                cid = c.get("id")
                if cid in seen:
                    continue
                seen.add(cid)
                page_added += 1
                # Defensive: never surface the app-upgrade placeholder as content.
                if str(cid) == "999999999":
                    log.debug("skipping placeholder card 999999999 (app upgrade gate)")
                    continue
                if stop_at_id is not None and cid is not None:
                    try:
                        if int(cid) <= int(stop_at_id):
                            old_streak += 1
                            page_old_seen = True
                            if old_streak >= 5:
                                hit_water = True
                                break
                            continue
                    except (TypeError, ValueError):
                        pass
                old_streak = 0
                page_new += 1
                yield c
            if hit_water or (stop_at_id is not None and page_old_seen and page_new == 0):
                break
            if page_limit and pages >= page_limit:
                break
            # Same cursor convention as the other paginators: min numeric id
            # of the raw page (position-independent), with a stall guard.
            last_id = _oldest_numeric_id(cards)
            if last_id is None or last_id in seen_cursors or page_added == 0:
                if last_id in seen_cursors:
                    log.warning("iter_cards fanclub=%s cursor stalled at maxId=%s, stopping", fanclub_id, last_id)
                break
            seen_cursors.add(last_id)
            data = self.get_timeline(fanclub_id, max_id=last_id)
            cards = list(data.get("cards") or [])
            if not cards:
                break

    TIMELINE_PATH = "/v2/timeline/fan/cards"

    def get_timeline(self, fanclub_id: int, *, max_id: int | None = None, row_count: int = 10) -> dict:
        """One page of the live timeline endpoint (newest first)."""
        params: dict = {"fanclubId": fanclub_id, "rowCount": row_count}
        if max_id is not None:
            params["maxId"] = max_id
        return self.get(self.TIMELINE_PATH, **params)

    def get_card(self, card_id: int, fanclub_id: int) -> dict:
        # Same story as the list: /fan/cards/{id} is gone, the v2 timeline
        # detail route needs fanclubId as a query param (without it: HTTP 400).
        data = self.get(f"{self.TIMELINE_PATH}/{card_id}", fanclubId=fanclub_id)
        return data.get("card") or data

    def iter_group_chat(
        self,
        fanclub_id: int,
        *,
        row_count: int = 50,
        page_limit: int | None = None,
        since_id: int | str | None = None,
        full: bool = False,
    ):
        """Yield group chat messages.

        Incremental (default when since_id set): only newer via sinceId.
        Full history: page older via maxId.
        """
        seen: set[str] = set()
        seen_cursors: set[Any] = set()
        pages = 0

        if since_id is not None and not full:
            # only fetch messages newer than watermark
            cursor = since_id
            bad_ids = 0
            while True:
                pages += 1
                data = self.get(
                    "/chatMessages",
                    fanclubId=fanclub_id,
                    sinceId=cursor,
                    rowCount=row_count,
                )
                msgs = list(data.get("chatMessages") or [])
                if not msgs:
                    break
                fresh = []
                for m in msgs:
                    mid = str(m.get("id"))
                    if mid in seen:
                        continue
                    seen.add(mid)
                    if _numeric_id(m.get("id")) is None:
                        bad_ids += 1
                    fresh.append(m)
                    yield m
                if page_limit and pages >= page_limit:
                    break
                newest = _newest_numeric_id(fresh)
                if newest is None or str(newest) == str(cursor):
                    if fresh and newest is None:
                        log.warning(
                            "iter_group_chat fanclub=%s: %s non-numeric ids skipped for cursor",
                            fanclub_id,
                            bad_ids,
                        )
                    break
                cursor = newest
            return

        # full backfill: newest page then older via maxId
        data = self.get("/chatMessages", fanclubId=fanclub_id, rowCount=row_count)
        msgs = list(data.get("chatMessages") or [])
        while msgs:
            pages += 1
            fresh = []
            for m in msgs:
                mid = str(m.get("id"))
                if mid in seen:
                    continue
                seen.add(mid)
                fresh.append(m)
                yield m
            if page_limit and pages >= page_limit:
                break
            if not fresh:
                break
            oldest = _oldest_numeric_id(fresh)
            if oldest is None:
                log.warning("iter_group_chat fanclub=%s: no numeric ids in batch, stopping", fanclub_id)
                break
            if oldest in seen_cursors:
                log.warning("iter_group_chat fanclub=%s cursor stalled at maxId=%s, stopping", fanclub_id, oldest)
                break
            seen_cursors.add(oldest)
            data = self.get(
                "/chatMessages",
                fanclubId=fanclub_id,
                maxId=oldest,
                rowCount=row_count,
            )
            msgs = list(data.get("chatMessages") or [])
            if not msgs:
                break

    def find_talk_thread(self, fanclub_id: int, owner_user_id: int) -> dict | None:
        data = self.get("/messages/findByIds", userId=owner_user_id, fanclubId=fanclub_id)
        if not data.get("ok") and "message" not in data:
            return None
        return data.get("message")

    def iter_talk_messages(
        self,
        message_id: int | str,
        *,
        row_count: int = 50,
        page_limit: int | None = None,
        since_id: int | str | None = None,
        full: bool = False,
    ):
        """Yield talk thread messages. Incremental uses sinceId when possible."""
        seen: set[str] = set()
        seen_cursors: set[Any] = set()
        pages = 0

        if since_id is not None and not full:
            cursor = since_id
            bad_ids = 0
            while True:
                pages += 1
                data = self.get(
                    f"/messages/{message_id}/comments",
                    sinceId=cursor,
                    rowCount=row_count,
                )
                msgs = list(data.get("messages") or [])
                if not msgs:
                    break
                fresh = []
                for m in msgs:
                    mid = str(m.get("id"))
                    if mid in seen:
                        continue
                    seen.add(mid)
                    if _numeric_id(m.get("id")) is None:
                        bad_ids += 1
                    fresh.append(m)
                    yield m
                if page_limit and pages >= page_limit:
                    break
                newest = _newest_numeric_id(fresh)
                if newest is None or str(newest) == str(cursor):
                    if fresh and newest is None:
                        log.warning(
                            "iter_talk_messages message=%s: %s non-numeric ids skipped for cursor",
                            message_id,
                            bad_ids,
                        )
                    break
                cursor = newest
            return

        data = self.get(f"/messages/{message_id}/comments", rowCount=row_count)
        msgs = list(data.get("messages") or [])
        while msgs:
            pages += 1
            fresh = []
            for m in msgs:
                mid = str(m.get("id"))
                if mid in seen:
                    continue
                seen.add(mid)
                fresh.append(m)
                yield m
            if page_limit and pages >= page_limit:
                break
            if not fresh:
                break
            # Newest-first batches: the next maxId must be the OLDEST id of
            # this page. Using batch[0] (the newest) re-requests the same
            # page, dedupe empties the next batch, and history is lost.
            oldest = _oldest_numeric_id(fresh)
            if oldest is None:
                log.warning("iter_talk_messages message=%s: no numeric ids in batch, stopping", message_id)
                break
            if oldest in seen_cursors:
                log.warning("iter_talk_messages message=%s cursor stalled at maxId=%s, stopping", message_id, oldest)
                break
            seen_cursors.add(oldest)
            data = self.get(f"/messages/{message_id}/comments", maxId=oldest, rowCount=row_count)
            msgs = list(data.get("messages") or [])
            if not msgs:
                break

    def iter_topics(self, fanclub_id: int, *, page_limit: int | None = None):
        """Best-effort v2 topics list."""
        path = f"/v2/fanclubs/{fanclub_id}/timeline/topics"
        try:
            data = self.get(path)
        except ApiError as e:
            log.warning("topics not available for %s: %s", fanclub_id, e)
            return
        # unknown shape; try common keys
        items = data.get("topics") or data.get("items") or data.get("data") or []
        if isinstance(items, dict):
            items = items.get("items") or items.get("topics") or []
        for it in items:
            yield it


def dig_user(user: dict, key: str):
    if not isinstance(user, dict):
        return None
    return user.get(key)


def is_auth_error(err: BaseException) -> bool:
    """Return True when an ApiError indicates expired/missing login session."""
    if not isinstance(err, ApiError):
        return False
    code = str(err.code or "").strip().lower()
    if code in {"-401", "401", "unauthorized"}:
        return True
    msg = str(err).lower()
    return any(tok in msg for tok in ("未登录", "会话失效", "authentication required", "ログイン"))


def probe_connectivity(
    cfg: dict,
    *,
    timeout: float = 8.0,
    cancel_ev: threading.Event | None = None,
    on_session: Any = None,
) -> dict[str, Any]:
    """Probe fanicon.net API reachability under current proxy config (+ direct comparison)."""
    px = cfg.get("proxy") or {}
    enabled = bool(px.get("enabled"))
    proxy_url = str(px.get("url") or "").strip()
    for_api = bool(px.get("for_api", True))
    use_proxy = bool(enabled and proxy_url and for_api)

    def _hit(*, via_proxy: str | None, t_sec: float) -> tuple[bool, int | None, int, str]:
        if cancel_ev is not None and cancel_ev.is_set():
            return False, None, 0, "已取消"
        s = requests.Session()
        s.trust_env = False
        s.headers.update({"User-Agent": UA})
        if via_proxy:
            s.proxies.update({"http": via_proxy, "https": via_proxy})
        if callable(on_session):
            on_session(s)
        t0 = time.monotonic()
        try:
            if cancel_ev is not None and cancel_ev.is_set():
                return False, None, 0, "已取消"
            r = s.get(BASE + "/web/signin", timeout=t_sec)
            ms = int((time.monotonic() - t0) * 1000)
            ok = 200 <= r.status_code < 400
            return ok, int(r.status_code), ms, "" if ok else f"HTTP {r.status_code}"
        except requests.RequestException as e:
            ms = int((time.monotonic() - t0) * 1000)
            return False, None, ms, str(e)[:200]
        finally:
            if callable(on_session):
                on_session(None)
            s.close()

    ok, status, ms, err = _hit(via_proxy=proxy_url if use_proxy else None, t_sec=timeout)
    result: dict[str, Any] = {
        "route": "proxy" if use_proxy else "direct",
        "proxy_url": proxy_url if use_proxy else "",
        "ok": ok,
        "status": status,
        "ms": ms,
        "error": err,
        "direct_ok": None,
        "direct_ms": None,
    }
    if use_proxy and not (cancel_ev is not None and cancel_ev.is_set()):
        d_ok, _d_st, d_ms, _d_err = _hit(via_proxy=None, t_sec=min(timeout, 5.0))
        result["direct_ok"] = d_ok
        result["direct_ms"] = d_ms
    return result
