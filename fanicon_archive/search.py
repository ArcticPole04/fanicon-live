"""Local full-text search and shared JSON field extraction for Fanicon archives."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .db import Database
from .util import resolve_under_root


@dataclass
class SearchQuery:
    keyword: str
    source: str = "all"  # all | timeline | group_chat | talk | topic
    fanclub_id: int | None = None
    icon_only: bool = False
    limit: int = 200


@dataclass
class SearchMedia:
    id: int
    media_kind: str
    local_path: str
    abs_path: Path | None
    exists: bool
    filename: str


@dataclass
class SearchHit:
    source: str
    ref_id: str
    fanclub_id: int
    fanclub_name: str
    created_at_str: str
    created_ts: float
    author: str
    is_icon: bool
    is_manager: bool
    title: str
    body: str
    snippet: str
    media: list[SearchMedia] = field(default_factory=list)


def parse_ts(raw_ts: Any) -> tuple[float, str, str]:
    """Convert ISO-8601 UTC string or unix sec/ms into (epoch, local_str, 'YYYY-MM')."""
    if raw_ts is None or raw_ts == "":
        return 0.0, "", "unknown"
    try:
        if isinstance(raw_ts, (int, float)):
            val = float(raw_ts)
            if val > 1e12:
                val /= 1000.0
            if val <= 0:
                return 0.0, "", "unknown"
            d = dt.datetime.fromtimestamp(val)
            return d.timestamp(), d.strftime("%Y-%m-%d %H:%M:%S"), d.strftime("%Y-%m")
        s = str(raw_ts).strip()
        if not s:
            return 0.0, "", "unknown"
        if s.isdigit():
            val = float(s)
            if val > 1e12:
                val /= 1000.0
            d = dt.datetime.fromtimestamp(val)
            return d.timestamp(), d.strftime("%Y-%m-%d %H:%M:%S"), d.strftime("%Y-%m")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.astimezone()
        return d.timestamp(), d.strftime("%Y-%m-%d %H:%M:%S"), d.strftime("%Y-%m")
    except Exception:
        return 0.0, str(raw_ts or ""), "unknown"


def extract_card_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized display fields from a Fanicon card JSON payload."""
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    media = raw.get("media") if isinstance(raw.get("media"), dict) else {}
    title = str(media.get("title") or "").strip()
    body = str(raw.get("body") or media.get("body") or "").strip()
    ext_url = str(media.get("url") or "").strip()
    tags_raw = raw.get("tags")
    tags: list[str] = []
    if isinstance(tags_raw, list):
        for t in tags_raw:
            if isinstance(t, str) and t.strip():
                tags.append(t.strip())
            elif isinstance(t, dict) and t.get("name"):
                tags.append(str(t["name"]).strip())
    return {
        "author": str(user.get("name") or "").strip(),
        "is_icon": False,
        "is_manager": bool(raw.get("isManager")),
        "is_fixed": bool(raw.get("isFixed")),
        "title": title,
        "body": body,
        "ext_url": ext_url,
        "like_count": int(raw.get("likeCount") or 0),
        "comment_count": int(raw.get("commentCount") or 0),
        "tags": tags,
    }


def extract_message_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized display fields from a group_chat / talk / topic message."""
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    author = str(user.get("name") or "").strip()
    if not author and raw.get("isAnonymous"):
        author = "匿名"
    body = str(raw.get("body") or "").strip()
    if not body:
        if raw.get("stampId") is not None:
            body = f"[贴纸 #{raw.get('stampId')}]"
        elif raw.get("giftId") is not None:
            body = f"[礼物 #{raw.get('giftId')}]"
        elif raw.get("voiceId") is not None:
            body = "[语音消息]"
        elif raw.get("movieId") is not None:
            body = "[视频消息]"
        elif raw.get("imageId") is not None or raw.get("chatMessageImageId") is not None:
            body = "[图片]"
    return {
        "author": author,
        "is_icon": bool(raw.get("isIcon")),
        "is_manager": bool(raw.get("isManager")),
        "is_anonymous": bool(raw.get("isAnonymous")),
        "body": body,
        "reply_to": raw.get("replyTargetMessageId"),
    }


def _escape_like(kw: str) -> str:
    return kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _make_snippet(text: str, kw_lower: str, radius: int = 45) -> str:
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    idx = flat.lower().find(kw_lower)
    if idx < 0:
        return flat[: radius * 2] + ("…" if len(flat) > radius * 2 else "")
    start = max(0, idx - radius)
    end = min(len(flat), idx + len(kw_lower) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return f"{prefix}{flat[start:end]}{suffix}"


def search_archive(
    db: Database,
    query: SearchQuery,
    *,
    tool_root: Path | None = None,
) -> tuple[list[SearchHit], bool]:
    """Search timeline cards and chat messages by real text fields (never raw JSON keys).

    注意：本函数持 _lock 仅对同一 Database 实例的同连接写有效；GUI 搜索使用
    独立连接（gui/workers.py），不受此锁约束，跨表一致性靠 WAL 快照
    （边际不一致）；每表各持一段锁、媒体附件查询在锁外，函数级持锁与读事务
    另行立项。
    """
    kw = (query.keyword or "").strip()
    if not kw:
        return [], False
    kw_lower = kw.lower()
    src_filter = (query.source or "all").strip().lower()
    limit = max(1, min(1000, int(query.limit or 200)))
    root = Path(tool_root).resolve() if tool_root is not None else db.tool_root

    fc_names: dict[int, str] = {}
    for r in db.fetchall("SELECT fanclub_id, name FROM fanclubs"):
        fc_names[int(r["fanclub_id"])] = str(r["name"] or f"fanclub_{r['fanclub_id']}")

    like_pat = f"%{_escape_like(kw)}%"
    hits: list[SearchHit] = []
    has_more = False

    if src_filter in ("all", "timeline"):
        sql = "SELECT id, fanclub_id, created_at, raw_json FROM cards WHERE raw_json LIKE ? ESCAPE '\\'"
        params: list[Any] = [like_pat]
        if query.fanclub_id is not None:
            sql += " AND fanclub_id=?"
            params.append(int(query.fanclub_id))
        sql += " ORDER BY created_at DESC, id DESC"
        table_hits = 0
        # Hold the Database lock for the cursor's whole lifetime: a writer on
        # the same shared connection must not interleave with this scan
        # (cross-moment inconsistent results). The lock is an RLock, so any
        # db call made from within the loop stays safe.
        with db._lock:
            cur = db.conn.execute(sql, params)
            try:
                while not has_more:
                    batch = cur.fetchmany(500)
                    if not batch:
                        break
                    for row in batch:
                        try:
                            raw = json.loads(row["raw_json"] or "{}")
                            if not isinstance(raw, dict):
                                continue
                        except Exception:
                            continue
                        fields = extract_card_fields(raw)
                        title = fields["title"]
                        body = fields["body"]
                        author = fields["author"]
                        if (
                            kw_lower not in title.lower()
                            and kw_lower not in body.lower()
                            and kw_lower not in author.lower()
                        ):
                            continue
                        table_hits += 1
                        if table_hits > limit:
                            has_more = True
                            break
                        fid = int(row["fanclub_id"])
                        ts_val, ts_str, _ = parse_ts(row["created_at"] or raw.get("createdAt"))
                        combined = f"{title} {body}".strip() or author
                        hits.append(
                            SearchHit(
                                source="timeline",
                                ref_id=str(row["id"]),
                                fanclub_id=fid,
                                fanclub_name=fc_names.get(fid, str(fid)),
                                created_at_str=ts_str,
                                created_ts=ts_val,
                                author=author or fc_names.get(fid, ""),
                                is_icon=False,
                                is_manager=fields["is_manager"],
                                title=title,
                                body=body,
                                snippet=_make_snippet(combined, kw_lower),
                            )
                        )
            finally:
                cur.close()

    if src_filter in ("all", "group_chat", "talk", "topic"):
        sql = "SELECT id, source, fanclub_id, created_at, raw_json FROM messages WHERE raw_json LIKE ? ESCAPE '\\'"
        params = [like_pat]
        if src_filter != "all":
            sql += " AND source=?"
            params.append(src_filter)
        if query.fanclub_id is not None:
            sql += " AND fanclub_id=?"
            params.append(int(query.fanclub_id))
        sql += " ORDER BY created_at DESC, id DESC"
        table_hits = 0
        msg_has_more = False
        # Same lock discipline as the cards scan above: the cursor lives and
        # dies inside Database._lock.
        with db._lock:
            cur = db.conn.execute(sql, params)
            try:
                while not msg_has_more:
                    batch = cur.fetchmany(500)
                    if not batch:
                        break
                    for row in batch:
                        try:
                            raw = json.loads(row["raw_json"] or "{}")
                            if not isinstance(raw, dict):
                                continue
                        except Exception:
                            continue
                        fields = extract_message_fields(raw)
                        if query.icon_only and not (fields["is_icon"] or fields["is_manager"]):
                            continue
                        body = fields["body"]
                        author = fields["author"]
                        if kw_lower not in body.lower() and kw_lower not in author.lower():
                            continue
                        table_hits += 1
                        if table_hits > limit:
                            msg_has_more = True
                            has_more = True
                            break
                        fid = int(row["fanclub_id"])
                        ts_val, ts_str, _ = parse_ts(row["created_at"] or raw.get("createdAt"))
                        hits.append(
                            SearchHit(
                                source=str(row["source"]),
                                ref_id=str(row["id"]),
                                fanclub_id=fid,
                                fanclub_name=fc_names.get(fid, str(fid)),
                                created_at_str=ts_str,
                                created_ts=ts_val,
                                author=author,
                                is_icon=fields["is_icon"],
                                is_manager=fields["is_manager"],
                                title="",
                                body=body,
                                snippet=_make_snippet(body or author, kw_lower),
                            )
                        )
            finally:
                cur.close()

    hits.sort(key=lambda h: (h.created_ts, h.ref_id), reverse=True)
    truncated = has_more or (len(hits) > limit)
    hits = hits[:limit]

    # Attach linked local media files for the returned hits
    if hits:
        by_src: dict[str, set[str]] = {}
        for h in hits:
            by_src.setdefault(h.source, set()).add(h.ref_id)
        media_map: dict[tuple[str, str], list[SearchMedia]] = {}
        for src, ref_ids in by_src.items():
            ref_list = list(ref_ids)
            for i in range(0, len(ref_list), 400):
                chunk = ref_list[i : i + 400]
                placeholders = ",".join("?" for _ in chunk)
                mrows = db.fetchall(
                    f"SELECT id, source, ref_id, media_kind, local_path "
                    f"FROM media_files WHERE status='ok' AND source=? AND ref_id IN ({placeholders}) "
                    f"ORDER BY id ASC",
                    [src, *chunk],
                )
                for mr in mrows:
                    lp = str(mr["local_path"] or "")
                    abs_p = resolve_under_root(lp, root) if lp else None
                    exists = bool(abs_p and abs_p.is_file())
                    fname = abs_p.name if abs_p is not None else Path(lp).name
                    sm = SearchMedia(
                        id=int(mr["id"]),
                        media_kind=str(mr["media_kind"] or ""),
                        local_path=lp,
                        abs_path=abs_p,
                        exists=exists,
                        filename=fname,
                    )
                    media_map.setdefault((src, str(mr["ref_id"])), []).append(sm)
        for h in hits:
            h.media = media_map.get((h.source, h.ref_id), [])

    return hits, truncated
