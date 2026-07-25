from __future__ import annotations

import json
import logging
import re
import time
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from .util import sleep_rate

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


class FaniconClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg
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
            log.info("API via proxy: %s", p)
        else:
            log.info(
                "API direct (no proxy)%s",
                "" if not px.get("enabled") else " — proxy.for_api=false",
            )

        self.csrf_token: str | None = None
        self.timeout = int(cfg.get("download", {}).get("timeout_sec") or 60)
        self.rate = float(cfg.get("rate_limit_sec") or 0.35)
        self._last_req = 0.0

    # ---------- session persistence ----------
    def save_session(self, path: Path) -> None:
        data = {
            "cookies": self.session.cookies.get_dict(),
            "csrf_token": self.csrf_token,
            "saved_at": int(time.time()),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("session saved: %s", path)

    def load_session(self, path: Path) -> bool:
        if not path.exists():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("bad session file: %s", e)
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
            obj = json.loads(text)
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
        now = time.time()
        wait = self.rate - (now - self._last_req)
        if wait > 0:
            time.sleep(wait)
        self._last_req = time.time()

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
        url = API + path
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

    def ensure_login(self) -> dict:
        """Load session/cookies then verify; fallback password login."""
        cfg = self.cfg
        session_path = Path(cfg["session_path"])
        cookies_path = cfg.get("cookies_path")

        if cookies_path and Path(cookies_path).exists():
            self.load_cookies_file(Path(cookies_path))
            try:
                self.refresh_csrf()
            except Exception as e:
                log.warning("csrf refresh after cookies: %s", e)
            me = self.get_me()
            self.save_session(session_path)
            return me

        if self.load_session(session_path):
            try:
                if not self.csrf_token:
                    self.refresh_csrf()
                me = self.get_me()
                return me
            except ApiError as e:
                log.warning("saved session invalid: %s", e)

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
        """
        data = self.get("/fan/cards", fanclubId=fanclub_id)
        cards = list(data.get("cards") or [])
        seen = set()
        pages = 0
        while cards:
            pages += 1
            hit_water = False
            for c in cards:
                cid = c.get("id")
                if cid in seen:
                    continue
                seen.add(cid)
                if stop_at_id is not None and cid is not None:
                    try:
                        if int(cid) <= int(stop_at_id):
                            hit_water = True
                            break
                    except (TypeError, ValueError):
                        pass
                yield c
            if hit_water:
                break
            if page_limit and pages >= page_limit:
                break
            last_id = cards[-1].get("id")
            if last_id is None:
                break
            data = self.get("/fan/cards", fanclubId=fanclub_id, maxId=last_id)
            cards = list(data.get("cards") or [])
            if not cards:
                break

    def get_card(self, card_id: int, fanclub_id: int) -> dict:
        data = self.get(f"/fan/cards/{card_id}", fanclubId=fanclub_id)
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
        pages = 0

        if since_id is not None and not full:
            # only fetch messages newer than watermark
            cursor = since_id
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
                newest = None
                for m in msgs:
                    mid = str(m.get("id"))
                    if mid in seen:
                        continue
                    seen.add(mid)
                    yield m
                    try:
                        iv = int(mid)
                        if newest is None or iv > newest:
                            newest = iv
                    except ValueError:
                        newest = mid
                if page_limit and pages >= page_limit:
                    break
                if newest is None or str(newest) == str(cursor):
                    break
                cursor = newest
            return

        # full backfill: newest page then older via maxId
        data = self.get("/chatMessages", fanclubId=fanclub_id, rowCount=row_count)
        msgs = list(data.get("chatMessages") or [])
        while msgs:
            pages += 1
            batch_ids = []
            for m in msgs:
                mid = str(m.get("id"))
                if mid in seen:
                    continue
                seen.add(mid)
                batch_ids.append(mid)
                yield m
            if page_limit and pages >= page_limit:
                break
            if not batch_ids:
                break
            try:
                oldest = min(int(x) for x in batch_ids if str(x).isdigit())
            except ValueError:
                oldest = batch_ids[0]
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
        pages = 0

        if since_id is not None and not full:
            cursor = since_id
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
                newest = None
                for m in msgs:
                    mid = str(m.get("id"))
                    if mid in seen:
                        continue
                    seen.add(mid)
                    yield m
                    try:
                        iv = int(mid)
                        if newest is None or iv > newest:
                            newest = iv
                    except ValueError:
                        newest = mid
                if page_limit and pages >= page_limit:
                    break
                if newest is None or str(newest) == str(cursor):
                    break
                cursor = newest
            return

        data = self.get(f"/messages/{message_id}/comments", rowCount=row_count)
        msgs = list(data.get("messages") or [])
        while msgs:
            pages += 1
            batch = []
            for m in msgs:
                mid = str(m.get("id"))
                if mid in seen:
                    continue
                seen.add(mid)
                batch.append(m)
                yield m
            if page_limit and pages >= page_limit:
                break
            if not batch:
                break
            max_id = batch[0].get("id")
            data = self.get(f"/messages/{message_id}/comments", maxId=max_id, rowCount=row_count)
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
