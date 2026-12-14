"""Archive health check (residuals & missing files) and per-fanclub storage analytics."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .db import Database
from .util import resolve_under_root


@dataclass
class FanclubStorage:
    fanclub_id: int
    name: str
    image_bytes: int = 0
    video_bytes: int = 0
    live_bytes: int = 0
    voice_bytes: int = 0
    other_bytes: int = 0
    file_count: int = 0
    total_bytes: int = 0


@dataclass
class ResidualItem:
    kind: str  # "part_file" | "empty_live_dir"
    path: Path
    bytes: int = 0


@dataclass
class MissingMediaItem:
    id: int
    fanclub_id: int
    fanclub_name: str
    source: str
    media_kind: str
    local_path: str
    url: str


@dataclass
class DoctorReport:
    media_root: Path
    storage: list[FanclubStorage] = field(default_factory=list)
    total_bytes: int = 0
    total_files: int = 0
    residuals: list[ResidualItem] = field(default_factory=list)
    residual_bytes: int = 0
    missing: list[MissingMediaItem] = field(default_factory=list)
    missing_live: list[dict[str, Any]] = field(default_factory=list)


def _is_under_any(path: Path, parents: set[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for par in parents:
        if rp == par or par in rp.parents:
            return True
    return False


def scan_archive_health(db: Database, cfg: dict[str, Any]) -> DoctorReport:
    """Scan local storage breakdown, residual temp files/empty live dirs, and missing ok files."""
    tool_root = Path(cfg.get("_root") or db.tool_root).resolve()
    raw_media = Path(cfg.get("media_dir") or (tool_root / "media"))
    media_root = raw_media.resolve() if raw_media.is_absolute() else (tool_root / raw_media).resolve()

    fc_names: dict[int, str] = {}
    for r in db.fetchall("SELECT fanclub_id, name FROM fanclubs"):
        fc_names[int(r["fanclub_id"])] = str(r["name"] or f"fanclub_{r['fanclub_id']}")

    buckets: dict[int, FanclubStorage] = {}

    def _bucket(fid: int) -> FanclubStorage:
        st = buckets.get(fid)
        if st is None:
            st = FanclubStorage(fanclub_id=fid, name=fc_names.get(fid, f"fanclub_{fid}"))
            buckets[fid] = st
        return st

    seen_files: set[Path] = set()
    missing: list[MissingMediaItem] = []

    rows = db.fetchall(
        "SELECT id, fanclub_id, source, media_kind, local_path, url "
        "FROM media_files WHERE status='ok' ORDER BY id ASC"
    )
    for r in rows:
        fid = int(r["fanclub_id"])
        lp = str(r["local_path"] or "")
        abs_p = resolve_under_root(lp, tool_root) if lp else None
        is_valid = False
        if abs_p is not None and abs_p.is_file():
            try:
                is_valid = abs_p.stat().st_size > 0
            except OSError:
                is_valid = False
        if not is_valid:
            missing.append(
                MissingMediaItem(
                    id=int(r["id"]),
                    fanclub_id=fid,
                    fanclub_name=fc_names.get(fid, str(fid)),
                    source=str(r["source"] or ""),
                    media_kind=str(r["media_kind"] or ""),
                    local_path=lp,
                    url=str(r["url"] or ""),
                )
            )
            continue

        resolved_p = abs_p.resolve()
        if resolved_p in seen_files:
            continue
        seen_files.add(resolved_p)
        try:
            sz = int(resolved_p.stat().st_size)
        except OSError:
            sz = 0

        st = _bucket(fid)
        st.file_count += 1
        st.total_bytes += sz
        kind = str(r["media_kind"] or "").lower()
        if kind in ("image", "thumb", "profile", "cover", "avatar", "ogp"):
            st.image_bytes += sz
        elif kind == "video":
            st.video_bytes += sz
        elif kind == "live":
            st.live_bytes += sz
        elif kind == "voice":
            st.voice_bytes += sz
        else:
            st.other_bytes += sz

    # Also include completed live_recordings MP4s not already counted via media_files
    missing_live: list[dict[str, Any]] = []
    for rr in db.fetchall(
        "SELECT id, fanclub_id, local_path FROM live_recordings WHERE status='completed' AND local_path != ''"
    ):
        fid = int(rr["fanclub_id"])
        abs_p = resolve_under_root(str(rr["local_path"]), tool_root)
        live_ok = False
        if abs_p is not None and abs_p.is_file():
            try:
                live_ok = abs_p.stat().st_size > 0
            except OSError:
                live_ok = False
        if not live_ok:
            missing_live.append(
                {"id": int(rr["id"]), "fanclub_id": fid, "local_path": str(rr["local_path"])}
            )
            continue
        assert abs_p is not None
        resolved_p = abs_p.resolve()
        if resolved_p in seen_files:
            continue
        seen_files.add(resolved_p)
        try:
            sz = int(resolved_p.stat().st_size)
        except OSError:
            sz = 0
        st = _bucket(fid)
        st.file_count += 1
        st.total_bytes += sz
        st.live_bytes += sz

    # Active recording directories must never be touched as residuals
    active_dirs: set[Path] = set()
    for ar in db.fetchall(
        "SELECT local_path FROM live_recordings WHERE status='recording' AND local_path != ''"
    ):
        ap = resolve_under_root(str(ar["local_path"]), tool_root)
        if ap is not None:
            active_dirs.add(ap.resolve())

    residuals: list[ResidualItem] = []
    if media_root.exists() and media_root.is_dir():
        for dirpath, _dirnames, filenames in os.walk(media_root):
            cur_dir = Path(dirpath)
            if _is_under_any(cur_dir, active_dirs):
                continue
            for fn in filenames:
                low = fn.lower()
                if (
                    low.endswith(".part")
                    or low.endswith(".part.mp4")
                    or low.endswith(".tmp")
                    or low.endswith(".aria2")
                ):
                    fp = cur_dir / fn
                    try:
                        sz = int(fp.stat().st_size)
                    except OSError:
                        sz = 0
                    residuals.append(ResidualItem(kind="part_file", path=fp, bytes=sz))

        live_root = media_root / "_live"
        if live_root.exists() and live_root.is_dir():
            for child in live_root.iterdir():
                if not child.is_dir():
                    continue
                if child.resolve() in active_dirs:
                    continue
                try:
                    if not any(child.iterdir()):
                        residuals.append(ResidualItem(kind="empty_live_dir", path=child, bytes=0))
                except OSError:
                    continue

    storage_list = sorted(buckets.values(), key=lambda x: x.total_bytes, reverse=True)
    total_bytes = sum(s.total_bytes for s in storage_list)
    total_files = sum(s.file_count for s in storage_list)
    residual_bytes = sum(it.bytes for it in residuals)

    return DoctorReport(
        media_root=media_root,
        storage=storage_list,
        total_bytes=total_bytes,
        total_files=total_files,
        residuals=residuals,
        residual_bytes=residual_bytes,
        missing=missing,
        missing_live=missing_live,
    )


def clean_residuals(items: list[ResidualItem], media_root: Path) -> dict[str, int]:
    """Safely delete residual temp files and empty live dirs strictly inside media_root."""
    root_resolved = Path(media_root).resolve()
    removed_files = 0
    removed_dirs = 0
    freed_bytes = 0
    skipped = 0

    for it in items:
        try:
            p = Path(it.path).resolve()
            if p == root_resolved or not p.is_relative_to(root_resolved):
                skipped += 1
                continue
            if it.kind == "part_file":
                if p.is_file():
                    sz = int(p.stat().st_size)
                    p.unlink(missing_ok=True)
                    removed_files += 1
                    freed_bytes += sz
            elif it.kind == "empty_live_dir":
                if p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
                    removed_dirs += 1
        except OSError:
            skipped += 1

    return {
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "freed_bytes": freed_bytes,
        "skipped": skipped,
    }


def mark_missing_for_retry(db: Database, media_ids: list[int]) -> int:
    """Mark missing ok rows as 'fail' so Feature 1 retry can re-download them."""
    ids = [int(x) for x in media_ids if x is not None]
    if not ids:
        return 0
    updated = 0
    for i in range(0, len(ids), 400):
        chunk = ids[i : i + 400]
        placeholders = ",".join("?" for _ in chunk)
        cur = db.execute(
            f"UPDATE media_files SET status='fail', error='本地文件缺失（体检标记待补拉）' "
            f"WHERE status='ok' AND id IN ({placeholders})",
            chunk,
        )
        updated += int(cur.rowcount or 0)
    db.commit()
    return updated


def find_recoverable_cancelled_skips(db: Database) -> list[dict[str, Any]]:
    """Locate legacy 'skip' rows caused by user cancellation (never expired live URLs)."""
    rows = db.fetchall(
        """
        SELECT id, source, fanclub_id, ref_id, url, media_kind, error, updated_at
        FROM media_files
        WHERE status='skip' AND error LIKE '%取消%'
        ORDER BY updated_at DESC, id DESC
        """
    )
    return [dict(r) for r in rows]


def recover_cancelled_skips(db: Database, *, dry_run: bool = True) -> dict[str, int]:
    """Re-mark legacy cancelled-skip rows as 'fail' so they can be retried; no-op in dry_run."""
    rows = find_recoverable_cancelled_skips(db)
    candidates = len(rows)
    if dry_run or candidates == 0:
        return {"candidates": candidates, "updated": 0}
    cur = db.execute(
        "UPDATE media_files SET status='fail', error='历史取消记录（体检恢复待补拉）' "
        "WHERE status='skip' AND error LIKE '%取消%'"
    )
    db.commit()
    return {"candidates": candidates, "updated": int(cur.rowcount or 0)}
