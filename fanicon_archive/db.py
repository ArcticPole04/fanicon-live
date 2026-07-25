from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .util import to_rel_under_root

log = logging.getLogger("fanicon.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fanclubs (
    fanclub_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '',
    synced_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    fanclub_id INTEGER NOT NULL,
    media_type INTEGER,
    created_at TEXT,
    is_locked INTEGER NOT NULL DEFAULT 0,
    raw_json TEXT NOT NULL DEFAULT '',
    synced_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    fanclub_id INTEGER NOT NULL,
    thread_id TEXT NOT NULL DEFAULT '',
    msg_type INTEGER,
    created_at TEXT,
    raw_json TEXT NOT NULL DEFAULT '',
    synced_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS media_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    fanclub_id INTEGER NOT NULL,
    ref_id TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    url_fp TEXT NOT NULL,
    local_path TEXT NOT NULL DEFAULT '',
    media_kind TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0,
    UNIQUE(url_fp, source, ref_id)
);

CREATE INDEX IF NOT EXISTS idx_cards_fc ON cards(fanclub_id);
CREATE INDEX IF NOT EXISTS idx_messages_fc ON messages(fanclub_id, source);
CREATE INDEX IF NOT EXISTS idx_media_status ON media_files(status);
"""


class Database:
    def __init__(self, path: Path, tool_root: Path | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.tool_root = Path(tool_root).resolve() if tool_root else self.path.parent.resolve()
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=60)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self.migrate_local_paths_to_relative()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def migrate_local_paths_to_relative(self) -> int:
        """Rewrite absolute local_path rows to paths relative to tool_root (portable across drives)."""
        root = self.tool_root
        updated = 0
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, local_path FROM media_files WHERE local_path IS NOT NULL AND local_path != ''"
            ).fetchall()
            for row in rows:
                stored = row["local_path"] or ""
                p = Path(stored)
                # already relative?
                if not p.is_absolute() and ":" not in stored[:3]:
                    continue
                rel = to_rel_under_root(stored, root)
                # normalize: avoid leaving drive letters
                if Path(rel).is_absolute() or (len(rel) >= 2 and rel[1] == ":"):
                    # force media tail
                    s = str(stored).replace("/", "\\")
                    low = s.lower()
                    idx = low.find("\\media\\")
                    if idx >= 0:
                        rel = s[idx + 1 :]
                    else:
                        continue
                if rel != stored:
                    self.conn.execute(
                        "UPDATE media_files SET local_path=? WHERE id=?",
                        (rel, row["id"]),
                    )
                    updated += 1
            if updated:
                self.conn.commit()
                log.info("migrated %s local_path rows -> relative to %s", updated, root)
        return updated

    def execute(self, sql: str, params=()):
        with self._lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql: str, seq):
        with self._lock:
            return self.conn.executemany(sql, seq)

    def set_meta(self, key: str, value: Any) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value),
            )
            self.conn.commit()

    def get_meta(self, key: str, default=None):
        with self._lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def upsert_fanclub(self, fanclub_id: int, name: str, raw: dict) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO fanclubs(fanclub_id, name, raw_json, synced_at)
                VALUES(?,?,?,?)
                ON CONFLICT(fanclub_id) DO UPDATE SET
                  name=excluded.name,
                  raw_json=excluded.raw_json,
                  synced_at=excluded.synced_at
                """,
                (int(fanclub_id), name or "", json.dumps(raw, ensure_ascii=False), int(time.time())),
            )
            self.conn.commit()

    def upsert_card(self, card: dict, fanclub_id: int) -> None:
        cid = int(card.get("id"))
        locked = 1 if (
            card.get("isLocked") is True
            or card.get("isVisible") is False
            or card.get("isPlanRestricted") is True
        ) else 0
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO cards(id, fanclub_id, media_type, created_at, is_locked, raw_json, synced_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                  media_type=excluded.media_type,
                  created_at=excluded.created_at,
                  is_locked=excluded.is_locked,
                  raw_json=excluded.raw_json,
                  synced_at=excluded.synced_at
                """,
                (
                    cid,
                    int(fanclub_id),
                    card.get("mediaType"),
                    str(card.get("createdAt") or ""),
                    locked,
                    json.dumps(card, ensure_ascii=False),
                    int(time.time()),
                ),
            )
            self.conn.commit()

    def upsert_message(self, msg_id: str, source: str, fanclub_id: int, thread_id: str, msg_type, raw: dict) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO messages(id, source, fanclub_id, thread_id, msg_type, created_at, raw_json, synced_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                  msg_type=excluded.msg_type,
                  created_at=excluded.created_at,
                  raw_json=excluded.raw_json,
                  synced_at=excluded.synced_at
                """,
                (
                    str(msg_id),
                    source,
                    int(fanclub_id),
                    str(thread_id or ""),
                    msg_type,
                    str(raw.get("createdAt") or raw.get("updatedAt") or ""),
                    json.dumps(raw, ensure_ascii=False),
                    int(time.time()),
                ),
            )
            self.conn.commit()

    def upsert_media(
        self,
        *,
        source: str,
        fanclub_id: int,
        ref_id: str,
        url: str,
        url_fp: str,
        media_kind: str,
        local_path: str = "",
        status: str = "pending",
        error: str = "",
    ) -> int:
        with self._lock:
            cur = self.conn.execute(
                """
                INSERT INTO media_files(source, fanclub_id, ref_id, url, url_fp, local_path, media_kind, status, error, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(url_fp, source, ref_id) DO UPDATE SET
                  url=excluded.url,
                  media_kind=excluded.media_kind,
                  local_path=CASE WHEN excluded.local_path!='' THEN excluded.local_path ELSE media_files.local_path END,
                  status=CASE
                    WHEN media_files.status='ok' AND excluded.status IN ('pending','skip') THEN media_files.status
                    ELSE excluded.status
                  END,
                  error=excluded.error,
                  updated_at=excluded.updated_at
                """,
                (
                    source,
                    int(fanclub_id),
                    str(ref_id),
                    url,
                    url_fp,
                    local_path,
                    media_kind,
                    status,
                    error,
                    int(time.time()),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def mark_media(self, url_fp: str, source: str, ref_id: str, *, status: str, local_path: str = "", error: str = "") -> None:
        with self._lock:
            self.conn.execute(
                """
                UPDATE media_files
                SET status=?, local_path=CASE WHEN ?!='' THEN ? ELSE local_path END,
                    error=?, updated_at=?
                WHERE url_fp=? AND source=? AND ref_id=?
                """,
                (status, local_path, local_path, error, int(time.time()), url_fp, source, str(ref_id)),
            )
            self.conn.commit()

    def media_done(self, url_fp: str, source: str, ref_id: str) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT status, local_path FROM media_files WHERE url_fp=? AND source=? AND ref_id=?",
                (url_fp, source, str(ref_id)),
            ).fetchone()
        if not row:
            return False
        if row["status"] not in {"ok", "skip"}:
            return False
        if row["status"] == "skip":
            return True
        path = row["local_path"] or ""
        if not path:
            return False
        from .util import resolve_under_root

        p = resolve_under_root(path, self.tool_root)
        if p is None or not p.exists() or p.stat().st_size <= 0:
            return False
        if p.suffix.lower() == ".m3u8" and p.stat().st_size < 20_000:
            return False
        if p.suffix.lower() == ".mp4" and p.stat().st_size < 50_000:
            return False
        return True

    def fetchall(self, sql: str, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def fetchone(self, sql: str, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def max_card_id(self, fanclub_id: int) -> int | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT MAX(id) AS m FROM cards WHERE fanclub_id=?",
                (int(fanclub_id),),
            ).fetchone()
        if not row or row["m"] is None:
            return None
        try:
            return int(row["m"])
        except (TypeError, ValueError):
            return None

    def max_message_id(self, fanclub_id: int, source: str, thread_id: str | None = None) -> int | None:
        """Largest numeric message id for incremental sinceId sync."""
        with self._lock:
            if thread_id:
                row = self.conn.execute(
                    """
                    SELECT id FROM messages
                    WHERE fanclub_id=? AND source=? AND thread_id=?
                      AND id GLOB '[0-9]*'
                    ORDER BY CAST(id AS INTEGER) DESC
                    LIMIT 1
                    """,
                    (int(fanclub_id), source, str(thread_id)),
                ).fetchone()
            else:
                row = self.conn.execute(
                    """
                    SELECT id FROM messages
                    WHERE fanclub_id=? AND source=?
                      AND id GLOB '[0-9]*'
                    ORDER BY CAST(id AS INTEGER) DESC
                    LIMIT 1
                    """,
                    (int(fanclub_id), source),
                ).fetchone()
        if not row or row["id"] is None:
            return None
        try:
            return int(str(row["id"]))
        except (TypeError, ValueError):
            return None

    def stats(self) -> dict[str, int]:
        with self._lock:
            def cnt(sql: str) -> int:
                return int(self.conn.execute(sql).fetchone()[0])

            return {
                "fanclubs": cnt("SELECT COUNT(*) FROM fanclubs"),
                "cards": cnt("SELECT COUNT(*) FROM cards"),
                "messages": cnt("SELECT COUNT(*) FROM messages"),
                "media_ok": cnt("SELECT COUNT(*) FROM media_files WHERE status='ok'"),
                "media_fail": cnt("SELECT COUNT(*) FROM media_files WHERE status='fail'"),
                "media_skip": cnt("SELECT COUNT(*) FROM media_files WHERE status='skip'"),
                "media_pending": cnt("SELECT COUNT(*) FROM media_files WHERE status='pending'"),
                "live_mp4": cnt(
                    "SELECT COUNT(*) FROM media_files WHERE media_kind='live' AND status='ok' "
                    "AND local_path LIKE '%.mp4'"
                ),
                "live_m3u8_only": cnt(
                    "SELECT COUNT(*) FROM media_files WHERE media_kind='live' AND status='ok' "
                    "AND local_path LIKE '%.m3u8'"
                ),
            }
