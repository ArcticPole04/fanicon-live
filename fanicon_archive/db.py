from __future__ import annotations

import datetime as dt
import json
import logging
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .lock import PROCESS_OWNER_TOKEN, is_pid_alive
from .util import MIN_MP4_BYTES, to_rel_under_root

log = logging.getLogger("fanicon.db")

CURRENT_SCHEMA_VERSION = 2

LIVE_COVERAGE_VALUES = frozenset({"unknown", "partial", "proven"})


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
    id TEXT NOT NULL,
    source TEXT NOT NULL,
    fanclub_id INTEGER NOT NULL,
    thread_id TEXT NOT NULL DEFAULT '',
    msg_type INTEGER,
    created_at TEXT,
    raw_json TEXT NOT NULL DEFAULT '',
    synced_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, fanclub_id, id)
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

CREATE TABLE IF NOT EXISTS live_recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fanclub_id INTEGER NOT NULL,
    card_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    url_fp TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'recording',
    error TEXT NOT NULL DEFAULT '',
    bytes INTEGER NOT NULL DEFAULT 0,
    started_at INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0,
    owner_pid INTEGER NOT NULL DEFAULT 0,
    owner_token TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    attempt_seq INTEGER NOT NULL DEFAULT 1,
    coverage TEXT NOT NULL DEFAULT 'unknown',
    segments_count INTEGER NOT NULL DEFAULT 0,
    media_duration_sec REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_cards_fc ON cards(fanclub_id);
CREATE INDEX IF NOT EXISTS idx_messages_fc ON messages(fanclub_id, source);
CREATE INDEX IF NOT EXISTS idx_media_status ON media_files(status);
CREATE INDEX IF NOT EXISTS idx_media_updated ON media_files(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_card ON live_recordings(card_id, status);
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
        self._run_schema_migrations()
        # The path migration is a full-table scan; running it on every open was
        # multiplied by each component that opens the DB (LiveTab, StatusWorker,
        # SyncWorker), so record completion in meta and skip it afterwards.
        # get_meta() runs the value through json.loads, so store a non-numeric
        # marker: "1" would come back as int 1 and never match.
        if self.get_meta("local_paths_relative") != "done":
            try:
                self.migrate_local_paths_to_relative()
            except Exception as e:  # noqa: BLE001
                log.warning("local path migration failed: %s", e)
            else:
                self.set_meta("local_paths_relative", "done")

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def commit(self) -> None:
        with self._lock:
            self.conn.commit()

    def _backup_before_migration(self, tag: str) -> Path | None:
        """Create a WAL-consistent single-file SQLite backup prior to schema changes."""
        if str(self.path) == ":memory:":
            return None
        backup_dir = self.path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dst_path = backup_dir / f"{self.path.stem}_{tag}_{stamp}.db"
        dst_conn = sqlite3.connect(dst_path)
        try:
            with self._lock:
                self.conn.backup(dst_conn)
        finally:
            dst_conn.close()
        log.info("created WAL-consistent DB backup: %s", dst_path)
        return dst_path

    def _run_schema_migrations(self) -> None:
        with self._lock:
            ver = int(self.conn.execute("PRAGMA user_version").fetchone()[0])
            if ver >= CURRENT_SCHEMA_VERSION:
                return

            if ver < 1:
                msg_cols = self.conn.execute("PRAGMA table_info(messages)").fetchall()
                msg_pk_cols = [c for c in msg_cols if int(c["pk"] or 0) > 0]
                need_msg_pk = len(msg_pk_cols) == 1

                live_cols = {c["name"] for c in self.conn.execute("PRAGMA table_info(live_recordings)").fetchall()}
                missing_v1_cols = [
                    (col, ddl)
                    for col, ddl in (
                        ("owner_pid", "INTEGER NOT NULL DEFAULT 0"),
                        ("owner_token", "TEXT NOT NULL DEFAULT ''"),
                        ("stop_reason", "TEXT NOT NULL DEFAULT ''"),
                        ("attempt_seq", "INTEGER NOT NULL DEFAULT 1"),
                    )
                    if col not in live_cols
                ]

                has_rows = False
                if need_msg_pk or missing_v1_cols:
                    cnt_m = int(self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
                    cnt_l = int(self.conn.execute("SELECT COUNT(*) FROM live_recordings").fetchone()[0])
                    has_rows = (cnt_m + cnt_l) > 0

                if has_rows:
                    self._backup_before_migration("pre_v1")

                try:
                    self.conn.execute("BEGIN")
                    if need_msg_pk:
                        self.conn.execute(
                            """
                            CREATE TABLE messages_v1 (
                                id TEXT NOT NULL,
                                source TEXT NOT NULL,
                                fanclub_id INTEGER NOT NULL,
                                thread_id TEXT NOT NULL DEFAULT '',
                                msg_type INTEGER,
                                created_at TEXT,
                                raw_json TEXT NOT NULL DEFAULT '',
                                synced_at INTEGER NOT NULL DEFAULT 0,
                                PRIMARY KEY (source, fanclub_id, id)
                            )
                            """
                        )
                        self.conn.execute(
                            """
                            INSERT OR REPLACE INTO messages_v1(id, source, fanclub_id, thread_id, msg_type, created_at, raw_json, synced_at)
                            SELECT id, source, fanclub_id, thread_id, msg_type, created_at, raw_json, synced_at FROM messages
                            """
                        )
                        self.conn.execute("DROP TABLE messages")
                        self.conn.execute("ALTER TABLE messages_v1 RENAME TO messages")
                        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_fc ON messages(fanclub_id, source)")

                    for col, ddl in missing_v1_cols:
                        self.conn.execute(f"ALTER TABLE live_recordings ADD COLUMN {col} {ddl}")

                    self.conn.execute(
                        "UPDATE live_recordings SET stop_reason='legacy' WHERE status='completed' AND (stop_reason IS NULL OR stop_reason='')"
                    )
                    self.conn.execute("PRAGMA user_version = 1")
                    self.conn.commit()
                except Exception:
                    self.conn.rollback()
                    raise
                ver = 1

            if ver < 2:
                live_cols = {c["name"] for c in self.conn.execute("PRAGMA table_info(live_recordings)").fetchall()}
                missing_v2_cols = [
                    (col, ddl)
                    for col, ddl in (
                        ("coverage", "TEXT NOT NULL DEFAULT 'unknown'"),
                        ("segments_count", "INTEGER NOT NULL DEFAULT 0"),
                        ("media_duration_sec", "REAL NOT NULL DEFAULT 0"),
                    )
                    if col not in live_cols
                ]

                if missing_v2_cols:
                    cnt_l = int(self.conn.execute("SELECT COUNT(*) FROM live_recordings").fetchone()[0])
                    if cnt_l > 0:
                        self._backup_before_migration("pre_v2")

                try:
                    self.conn.execute("BEGIN")
                    for col, ddl in missing_v2_cols:
                        self.conn.execute(f"ALTER TABLE live_recordings ADD COLUMN {col} {ddl}")
                    # Existing interrupted/stopped/reconnected rows are known partial;
                    # historical 'completed' rows stay 'unknown' because full-broadcast
                    # boundaries were never proven.
                    self.conn.execute(
                        """
                        UPDATE live_recordings
                        SET coverage='partial'
                        WHERE (coverage IS NULL OR coverage='' OR coverage='unknown')
                          AND (status != 'failed' OR bytes > 0)
                          AND (
                            status IN ('partial', 'stopped')
                            OR stop_reason IN ('manual_stop', 'limit_seconds', 'limit_bytes', 'error_exit', 'stall_timeout', 'interrupted', 'manual_merge')
                            OR attempt_seq > 1
                          )
                        """
                    )
                    self.conn.execute("PRAGMA user_version = 2")
                    self.conn.commit()
                except Exception:
                    self.conn.rollback()
                    raise

    def migrate_local_paths_to_relative(self) -> int:
        """Rewrite absolute local_path rows under tool_root to relative paths, preserving external paths."""
        root = self.tool_root
        updated = 0
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, local_path FROM media_files WHERE local_path IS NOT NULL AND local_path != ''"
            ).fetchall()
            for row in rows:
                stored = row["local_path"] or ""
                p = Path(stored)
                if not p.is_absolute() and ":" not in stored[:3]:
                    continue
                rel = to_rel_under_root(stored, root)
                if Path(rel).is_absolute() or (len(rel) >= 2 and rel[1] == ":"):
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

    def upsert_card(self, card: dict, fanclub_id: int, *, commit: bool = True) -> None:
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
            if commit:
                self.conn.commit()

    def upsert_message(
        self,
        msg_id: str,
        source: str,
        fanclub_id: int,
        thread_id: str,
        msg_type,
        raw: dict,
        *,
        commit: bool = True,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO messages(id, source, fanclub_id, thread_id, msg_type, created_at, raw_json, synced_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(source, fanclub_id, id) DO UPDATE SET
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
            if commit:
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
        commit: bool = True,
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
                    WHEN media_files.status='skip' AND excluded.status='pending' THEN media_files.status
                    ELSE excluded.status
                  END,
                  error=CASE
                    WHEN media_files.status IN ('ok','skip') AND excluded.status='pending' THEN media_files.error
                    ELSE excluded.error
                  END,
                  updated_at=CASE
                    WHEN media_files.status IN ('ok','skip') AND excluded.status='pending' THEN media_files.updated_at
                    ELSE excluded.updated_at
                  END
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
            if commit:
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
        if p.suffix.lower() == ".mp4" and p.stat().st_size < MIN_MP4_BYTES:
            return False
        return True

    def fetchall(self, sql: str, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def list_recent_media(
        self,
        *,
        since_ts: int | None = None,
        limit: int = 200,
        include_skipped: bool = False,
    ) -> list[dict[str, Any]]:
        """Newest-first media rows joined with fanclub name for the GUI recent-sync tab."""
        status_clause = "" if include_skipped else "m.status IN ('ok', 'fail', 'cancelled')"
        with self._lock:
            if since_ts is not None and int(since_ts) > 0:
                where = f"m.updated_at >= ? AND {status_clause}" if status_clause else "m.updated_at >= ?"
                rows = self.conn.execute(
                    f"""
                    SELECT m.id, m.source, m.fanclub_id,
                           COALESCE(f.name, '') AS fanclub_name,
                           m.ref_id, m.url, m.local_path, m.media_kind,
                           m.status, m.error, m.updated_at
                    FROM media_files m
                    LEFT JOIN fanclubs f ON f.fanclub_id = m.fanclub_id
                    WHERE {where}
                    ORDER BY m.updated_at DESC, m.id DESC
                    LIMIT ?
                    """,
                    (int(since_ts), int(limit)),
                ).fetchall()
            else:
                where = f"WHERE {status_clause}" if status_clause else ""
                rows = self.conn.execute(
                    f"""
                    SELECT m.id, m.source, m.fanclub_id,
                           COALESCE(f.name, '') AS fanclub_name,
                           m.ref_id, m.url, m.local_path, m.media_kind,
                           m.status, m.error, m.updated_at
                    FROM media_files m
                    LEFT JOIN fanclubs f ON f.fanclub_id = m.fanclub_id
                    {where}
                    ORDER BY m.updated_at DESC, m.id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    def list_failed_media(
        self,
        *,
        media_ids: list[int] | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return failed media rows joined with fanclub name and original created_at."""
        if media_ids is not None:
            ids = [int(x) for x in media_ids]
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            sql = f"""
                SELECT m.id, m.source, m.fanclub_id,
                       COALESCE(f.name, '') AS fanclub_name,
                       m.ref_id, m.url, m.url_fp, m.local_path, m.media_kind,
                       m.status, m.error, m.updated_at,
                       COALESCE(c.created_at, msg.created_at, '') AS ref_created_at
                FROM media_files m
                LEFT JOIN fanclubs f ON f.fanclub_id = m.fanclub_id
                LEFT JOIN cards c ON m.source = 'timeline' AND m.ref_id GLOB '[0-9]*' AND c.id = CAST(m.ref_id AS INTEGER)
                LEFT JOIN messages msg ON m.source IN ('group_chat', 'talk', 'topic')
                    AND msg.source = m.source AND msg.fanclub_id = m.fanclub_id AND msg.id = m.ref_id
                WHERE m.status IN ('fail', 'cancelled', 'pending') AND m.id IN ({placeholders})
                ORDER BY m.updated_at DESC, m.id DESC
                LIMIT ?
            """
            params: tuple[Any, ...] = (*ids, int(limit))
        else:
            sql = """
                SELECT m.id, m.source, m.fanclub_id,
                       COALESCE(f.name, '') AS fanclub_name,
                       m.ref_id, m.url, m.url_fp, m.local_path, m.media_kind,
                       m.status, m.error, m.updated_at,
                       COALESCE(c.created_at, msg.created_at, '') AS ref_created_at
                FROM media_files m
                LEFT JOIN fanclubs f ON f.fanclub_id = m.fanclub_id
                LEFT JOIN cards c ON m.source = 'timeline' AND m.ref_id GLOB '[0-9]*' AND c.id = CAST(m.ref_id AS INTEGER)
                LEFT JOIN messages msg ON m.source IN ('group_chat', 'talk', 'topic')
                    AND msg.source = m.source AND msg.fanclub_id = m.fanclub_id AND msg.id = m.ref_id
                WHERE m.status IN ('fail', 'cancelled', 'pending')
                ORDER BY m.updated_at DESC, m.id DESC
                LIMIT ?
            """
            params = (int(limit),)
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------- live records
    def start_live_recording(
        self,
        *,
        fanclub_id: int,
        card_id: str,
        title: str,
        url: str,
        url_fp: str,
        local_path: str = "",
        owner_pid: int = 0,
        owner_token: str = "",
        attempt_seq: int | None = None,
    ) -> int:
        with self._lock:
            if attempt_seq is None:
                row = self.conn.execute(
                    "SELECT COALESCE(MAX(attempt_seq), 0) AS m FROM live_recordings WHERE card_id=?",
                    (str(card_id),),
                ).fetchone()
                seq = int((row["m"] if row else 0) or 0) + 1
            else:
                seq = int(attempt_seq)
            cur = self.conn.execute(
                "INSERT INTO live_recordings"
                " (fanclub_id, card_id, title, url, url_fp, local_path, status, started_at,"
                " owner_pid, owner_token, attempt_seq)"
                " VALUES (?,?,?,?,?,?,'recording',?,?,?,?)",
                (
                    int(fanclub_id),
                    str(card_id),
                    title,
                    url,
                    url_fp,
                    str(local_path or ""),
                    int(time.time()),
                    int(owner_pid or 0),
                    str(owner_token or ""),
                    seq,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def finish_live_recording(
        self,
        rec_id: int,
        *,
        status: str,
        local_path: str = "",
        bytes: int = 0,
        error: str = "",
        finished_at: int | None = None,
        stop_reason: str = "",
        coverage: str | None = None,
        segments_count: int | None = None,
        media_duration_sec: float | None = None,
    ) -> None:
        fin = int(time.time()) if finished_at is None else int(finished_at)
        cov_val: str | None = None
        if coverage is not None:
            cand = str(coverage).strip().lower()
            cov_val = cand if cand in LIVE_COVERAGE_VALUES else "unknown"
        elif status in {"partial", "stopped"}:
            cov_val = "partial"
        with self._lock:
            sets = [
                "status=?",
                "local_path=?",
                "bytes=?",
                "error=?",
                "finished_at=?",
                "stop_reason=?",
            ]
            params: list[Any] = [status, local_path, int(bytes), error[:500], fin, str(stop_reason or "")]
            if cov_val is not None:
                sets.append("coverage=?")
                params.append(cov_val)
            if segments_count is not None:
                sets.append("segments_count=?")
                params.append(max(0, int(segments_count)))
            if media_duration_sec is not None:
                try:
                    dur_v = float(media_duration_sec)
                except (TypeError, ValueError):
                    dur_v = 0.0
                if not math.isfinite(dur_v) or dur_v < 0.0:
                    dur_v = 0.0
                sets.append("media_duration_sec=?")
                params.append(dur_v)
            params.append(int(rec_id))
            self.conn.execute(
                f"UPDATE live_recordings SET {', '.join(sets)} WHERE id=?",
                tuple(params),
            )
            self.conn.commit()

    def list_recent_live_cards_without_replay(
        self, fanclub_id: int, *, days: int = 7
    ) -> list[dict[str, Any]]:
        """Return recent live cards that lack a replay fileUrl and completed live media."""
        cutoff = int(time.time()) - max(1, int(days)) * 86400
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT c.id, c.fanclub_id, c.media_type, c.created_at, c.raw_json, c.synced_at
                FROM cards c
                WHERE c.fanclub_id=?
                  AND c.media_type IN (10, 14, 15, 16)
                  AND c.synced_at >= ?
                  AND (
                      c.raw_json NOT LIKE '%"fileUrl"%'
                      OR c.raw_json LIKE '%"fileUrl": null%'
                      OR c.raw_json LIKE '%"fileUrl": ""%'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM media_files m
                      WHERE m.source='timeline'
                        AND m.fanclub_id=c.fanclub_id
                        AND m.ref_id=CAST(c.id AS TEXT)
                        AND m.media_kind='live'
                        AND m.status='ok'
                  )
                ORDER BY c.id DESC
                """,
                (int(fanclub_id), cutoff),
            ).fetchall()
        return [dict(r) for r in rows]

    def live_already_recorded(self, card_id: str) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM live_recordings WHERE card_id=?"
                " AND status IN ('completed','recording') LIMIT 1",
                (str(card_id),),
            ).fetchone()
        return row is not None

    def live_stats(self) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) AS n, COALESCE(SUM(bytes),0) AS b"
                " FROM live_recordings GROUP BY status"
            ).fetchall()
        out: dict[str, int] = {}
        for r in rows:
            out[str(r["status"])] = int(r["n"])
            out["bytes"] = out.get("bytes", 0) + int(r["b"] or 0)
        return out

    def list_live_recordings(self, limit: int = 200) -> list[dict[str, Any]]:
        """Newest-first list for the GUI live table."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, fanclub_id, card_id, title, url, local_path, status, error,"
                " bytes, started_at, finished_at, stop_reason, attempt_seq,"
                " coverage, segments_count, media_duration_sec"
                " FROM live_recordings ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_live_interrupted(self, *, current_token: str | None = None, force: bool = False) -> int:
        """Rows left as 'recording' by a dead process become 'partial'.

        Respects active owners: rows belonging to ``current_token`` or to an
        alive ``owner_pid`` are left untouched unless ``force=True``.
        """
        now = int(time.time())
        with self._lock:
            if force:
                cur = self.conn.execute(
                    "UPDATE live_recordings SET status='partial', coverage='partial',"
                    " stop_reason=CASE WHEN stop_reason='' THEN 'interrupted' ELSE stop_reason END,"
                    " error=?, finished_at=? WHERE status='recording'",
                    ("interrupted (app closed mid-recording)", now),
                )
                self.conn.commit()
                return int(cur.rowcount or 0)

            rows = self.conn.execute(
                "SELECT id, owner_pid, owner_token FROM live_recordings WHERE status='recording'"
            ).fetchall()
            tok = current_token or PROCESS_OWNER_TOKEN
            to_fix: list[int] = []
            for r in rows:
                row_tok = str(r["owner_token"] or "")
                row_pid = int(r["owner_pid"] or 0)
                if row_tok and row_tok == tok:
                    continue
                if row_pid > 0 and is_pid_alive(row_pid):
                    continue
                to_fix.append(int(r["id"]))
            if not to_fix:
                return 0
            placeholders = ",".join("?" for _ in to_fix)
            cur = self.conn.execute(
                f"UPDATE live_recordings SET status='partial', coverage='partial',"
                f" stop_reason=CASE WHEN stop_reason='' THEN 'interrupted' ELSE stop_reason END,"
                f" error=?, finished_at=? "
                f"WHERE id IN ({placeholders}) AND status='recording'",
                ("interrupted (app closed mid-recording)", now, *to_fix),
            )
            self.conn.commit()
            return int(cur.rowcount or 0)

    def fetchone(self, sql: str, params=()):
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    # The retired /fan/cards route answered with one hardcoded placeholder card
    # (id 999999999, body "update the app"). A sync that ran while the route was
    # gated stored that id, which then became max_card_id() -> the incremental
    # watermark -- and every real card is smaller, so "incremental" sync would
    # return nothing forever. Skip the sentinel when computing the watermark.
    SENTINEL_CARD_ID = 999999999

    def max_card_id(self, fanclub_id: int) -> int | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT MAX(id) AS m FROM cards WHERE fanclub_id=? AND id<?",
                (int(fanclub_id), self.SENTINEL_CARD_ID),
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
                      AND id != '' AND id NOT GLOB '*[^0-9]*'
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
                      AND id != '' AND id NOT GLOB '*[^0-9]*'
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
                "media_pending": cnt("SELECT COUNT(*) FROM media_files WHERE status IN ('pending', 'cancelled')"),
                "live_mp4": cnt(
                    "SELECT COUNT(*) FROM media_files WHERE media_kind='live' AND status='ok' "
                    "AND local_path LIKE '%.mp4'"
                ),
                "live_m3u8_only": cnt(
                    "SELECT COUNT(*) FROM media_files WHERE media_kind='live' AND status='ok' "
                    "AND local_path LIKE '%.m3u8'"
                ),
            }
