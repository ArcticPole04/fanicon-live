from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Callable, Iterable

from .cancel import CancelToken
from .client import FaniconClient
from .db import Database
from .media import MediaStore, is_hls_url, is_realtime_playback_url
from .util import dig, resolve_under_root, safe_name, url_fingerprint

log = logging.getLogger("fanicon.sync")

ProgressCb = Callable[[dict[str, Any]], None]

# bootstrap Media types from web config
MEDIA = {
    "Text": 0,
    "Image": 2,
    "Video": 3,
    "Youtube": 5,
    "Ogp": 9,
    "Live": 10,
    "Voice": 11,
    "ReservedLive": 12,
    "Questionnaire": 13,
    "QALive": 14,
    "QALiveArchive": 15,
    "LiveGuest": 16,
}

# talk message types (from Talk.vue)
TALK_TYPE = {
    "TEXT": 0,
    "IMAGE": 1,  # may vary; we also inspect payload fields
    "STAMP": 3,
    "GIFT": 4,
    "MOVIE": 5,
    "TELEPHONE": 6,
    "VOICE": 7,
}

# group chat
GC_TYPE = {
    "TEXT": 0,
    "IMAGE": 1,
    "STAMP": 3,
    "GIFT": 4,
}


def _bucket_for(source: str, media_kind: str) -> str:
    """Reconstruct target bucket name from (source, media_kind)."""
    s = (source or "").lower()
    k = (media_kind or "").lower()
    if s == "profile":
        return "profile"
    if s == "group_chat":
        return "group_chat"
    if s == "talk":
        return "talk"
    if s == "topic":
        return "video" if k == "video" else "topic"
    if k == "live":
        return "live"
    if k == "video":
        return "video"
    if k == "voice":
        return "voice"
    return "timeline"


class Syncer:
    def __init__(
        self,
        cfg: dict,
        client: FaniconClient,
        db: Database,
        store: MediaStore,
        *,
        full: bool = False,
        cancel: CancelToken | None = None,
        on_progress: ProgressCb | None = None,
    ):
        self.cfg = cfg
        self.client = client
        self.db = db
        self.store = store
        self.sync_cfg = cfg.get("sync") or {}
        self.try_locked = bool(cfg.get("download", {}).get("try_locked_thumbnails", True))
        # full=True: rescan entire history; False: only after last saved id
        self.full = bool(full)
        self.cancel = cancel or getattr(store, "cancel", None) or CancelToken()
        self.on_progress = on_progress or getattr(store, "on_progress", None)
        self._job_q: list[dict] = []
        # Per-section failures from the current run (scan-phase isolation);
        # surfaced in the last_sync_summary meta as "failures".
        self._section_failures: list[dict] = []
        # (url, source, ref_id) triples already queued, so one card never
        # queues the same file twice and races itself in the worker pool.
        self._enqueued: set[tuple[str, str, str]] = set()
        # True: only collect jobs (scan phase); download happens once at end
        self._defer_download = False
        self._fc_index = 0
        self._fc_total = 0
        self._fc_name = ""

    def _emit(self, **payload: Any) -> None:
        if not self.on_progress:
            return
        data = {
            "fanclub_index": self._fc_index,
            "fanclub_total": self._fc_total,
            "fanclub_name": self._fc_name,
            **payload,
        }
        try:
            self.on_progress(data)
        except Exception:
            pass

    def _check(self) -> None:
        self.cancel.check()

    def _run_section(self, section: str, fc: dict, fn: Callable[[dict], None]) -> None:
        """Run one scan section for one fanclub, isolating its failures.

        The section iterators are generators: their bodies (and any ApiError
        from the API) only raise when iterated, so a try around iterator
        *creation* cannot catch them. Wrapping the whole section here —
        same pattern Talk already uses per owner — keeps one failing
        section (e.g. one fanclub's /chatMessages 401) from aborting the
        remaining fanclubs and the download phase. Cancellation always
        propagates; every other failure is recorded in the run summary.
        """
        try:
            self._check()
            fn(fc)
        except InterruptedError:
            raise
        except Exception as e:
            self._record_failure(section, fc, e)

    def _record_failure(self, section: str, fc: dict, exc: Exception, *, owner_id=None) -> None:
        entry = {
            "section": section,
            "fanclub_id": fc.get("id"),
            "fanclub_name": fc.get("name"),
            "error": f"{type(exc).__name__}: {exc}",
        }
        if owner_id is not None:
            entry["owner_id"] = owner_id
        self._section_failures.append(entry)
        log.error("section failed: %s fanclub=%s owner=%s: %s", section, fc.get("id"), owner_id, entry["error"])

    def _begin_scan(self, key: str, current_max: Callable[[], int | None]) -> int | None:
        # Persist the starting point BEFORE any page commits. JSON null means
        # unfinished backfill, distinct from a legacy database with no key.
        missing = object()
        saved = self.db.get_meta(key, missing)
        if self.full or saved is missing:
            saved = None if self.full else current_max()
            self.db.set_meta(key, saved)
        return saved

    def _enqueue(self, **job) -> None:
        self._check()
        if not job.get("url"):
            return
        # Deduplicate on (url, source, ref_id): the same card grows enqueued twice
        # when its list payload and its detail payload carry the same fileUrl
        # (see the Live branch below). Two jobs for one URL used to race on the
        # very same .part.mp4 and interleave two ffmpeg muxers into one file,
        # producing an unplayable archive ("Invalid NAL unit size").
        key = (
            str(job.get("url") or ""),
            str(job.get("source") or ""),
            str(job.get("ref_id") or ""),
        )
        if key in self._enqueued:
            log.debug("skip duplicate media job: %s", key[0][:120])
            return
        self._enqueued.add(key)
        self._job_q.append(job)
        u = key[0]
        if u.startswith("http") and not is_realtime_playback_url(u):
            self.db.upsert_media(
                source=key[1],
                fanclub_id=int(job.get("fanclub_id") or 0),
                ref_id=key[2],
                url=u,
                url_fp=url_fingerprint(u),
                media_kind=str(job.get("media_kind") or ""),
                status="pending",
                commit=False,
            )

    def _flush_jobs(self, label: str = "media") -> None:
        """No-op while deferring; real download is run() phase-2."""
        if self._defer_download:
            return
        if not self._job_q:
            return
        self._check()
        batch = self._job_q
        self._job_q = []
        self.store.download_many(batch, label=label)

    def _download_all(self, jobs: list[dict], *, label: str = "download") -> dict[str, int]:
        """Download full queue with accurate 8%..100% progress."""
        total = len(jobs)
        if total <= 0:
            self._emit(
                phase="download",
                percent=100,
                job_done=0,
                job_total=0,
                message="无新文件需要下载",
            )
            return {"total": 0, "ok": 0, "skip": 0, "fail": 0}

        self._emit(
            phase="download_start",
            percent=8,
            job_done=0,
            job_total=total,
            message=f"扫描完成，开始下载 0/{total}",
        )

        def _wrap(p: dict[str, Any]) -> None:
            # Ignore per-file byte/speed heartbeats that lack batch job counters
            # so the global progress bar never jumps backward to 0/total.
            if "job_done" not in p:
                return
            d = int(p.get("job_done") or 0)
            t = int(p.get("job_total") or total) or total
            # 扫描占 0–8%，下载占 8–100%
            pct = 8 + int(92.0 * min(d, t) / max(1, t))
            if d >= t:
                pct = 100
            msg = f"下载 {d}/{t}"
            self._emit(
                phase="download",
                percent=pct,
                job_done=d,
                job_total=t,
                message=msg,
                label=p.get("label") or label,
            )

        old_cb = self.store.on_progress
        self.store.on_progress = _wrap
        try:
            return self.store.download_many(jobs, label=label)
        finally:
            self.store.on_progress = old_cb

    def run(self, me: dict) -> dict[str, Any]:
        import time

        started_at = int(time.time())
        before_stats = self.db.stats()
        self.db.set_meta("user", me)
        self.db.set_meta("last_sync_started_at", started_at)
        fanclubs = self._resolve_fanclubs()
        mode = "FULL history" if self.full else "INCREMENTAL (from last id)"
        self._fc_total = len(fanclubs)
        log.info(
            "sync mode: %s | fanclubs=%s | workers http=%s live=%s | timeline kinds image=%s video=%s live=%s voice=%s",
            mode,
            len(fanclubs),
            self.store.http_workers,
            self.store.live_workers,
            self.sync_cfg.get("timeline_image", True),
            self.sync_cfg.get("timeline_video", True),
            self.sync_cfg.get("timeline_live", True),
            self.sync_cfg.get("timeline_voice", True),
        )
        self._emit(
            phase="scan_start",
            message=f"扫描阶段（{mode}）社区 {len(fanclubs)} 个",
            percent=0,
            job_done=0,
            job_total=0,
        )

        # ---- Phase 1: scan & enqueue only ----
        self._defer_download = True
        self._job_q = []
        self._enqueued = set()
        self._section_failures = []
        scanned = 0
        jobs: list[dict] = []
        try:
            for i, item in enumerate(fanclubs):
                self._check()
                fc = self._normalize_fanclub(item)
                if not fc:
                    continue
                fid = fc["id"]
                name = fc["name"]
                self._fc_index = i
                self._fc_name = name
                scanned += 1
                # 扫描进度 0–8%
                pct = int(8.0 * scanned / max(1, len(fanclubs)))
                self._emit(
                    phase="scan",
                    message=f"扫描 {scanned}/{len(fanclubs)}: {name} · 已发现 {len(self._job_q)} 项",
                    percent=pct,
                    job_done=0,
                    job_total=0,
                )
                log.info("==== scan fanclub %s (%s) ====", name, fid)
                self.db.upsert_fanclub(fid, name, fc.get("raw") or item)

                if self.sync_cfg.get("profiles", True):
                    self._run_section("profiles", fc, self._sync_profiles)

                if self.sync_cfg.get("timeline", True):
                    self._run_section("timeline", fc, self._sync_timeline)

                if self.sync_cfg.get("group_chat", True):
                    self._run_section("group_chat", fc, self._sync_group_chat)

                if self.sync_cfg.get("talk", True):
                    self._run_section("talk", fc, self._sync_talk)

                if self.sync_cfg.get("topics", False):
                    self._run_section("topics", fc, self._sync_topics)

            self._check()
            jobs = list(self._job_q)
            self._job_q = []
            self._defer_download = False
            log.info("scan done: queued_jobs=%s", len(jobs))

            # ---- Phase 2: download with known total ----
            dl_stats = self._download_all(jobs, label="sync")
        except InterruptedError:
            self._defer_download = False
            try:
                self.store.cleanup_incomplete()
            except Exception:
                pass
            cur_st = self.db.stats()
            # A cancelled run is never a "last successful sync" either:
            # leave last_sync_at untouched and say so in the summary.
            self.db.set_meta(
                "last_sync_summary",
                {
                    "started_at": started_at,
                    "finished_at": int(time.time()),
                    "mode": "full" if self.full else "incremental",
                    "outcome": "cancelled",
                    "partial": True,
                    "queued": len(jobs) or len(self._job_q),
                    "new_cards": max(0, int(cur_st.get("cards", 0)) - int(before_stats.get("cards", 0))),
                    "new_messages": max(0, int(cur_st.get("messages", 0)) - int(before_stats.get("messages", 0))),
                    "new_media": max(0, int(cur_st.get("media_ok", 0)) - int(before_stats.get("media_ok", 0))),
                    "cancelled": True,
                    "failures": list(self._section_failures),
                },
            )
            raise

        finished_at = int(time.time())
        st = self.db.stats()
        new_cards = max(0, int(st.get("cards", 0)) - int(before_stats.get("cards", 0)))
        new_messages = max(0, int(st.get("messages", 0)) - int(before_stats.get("messages", 0)))
        new_media = max(0, int(st.get("media_ok", 0)) - int(before_stats.get("media_ok", 0)))
        dl_ok = int(dl_stats.get("ok") or 0)
        dl_skip = int(dl_stats.get("skip") or 0)
        dl_fail = int(dl_stats.get("fail") or 0)
        # A run is only a clean "last sync" when every section scanned and
        # every download landed. Successful scans advance their own keys
        # even if downloads fail. Incomplete scans retain the starting key.
        partial = dl_fail > 0 or bool(self._section_failures)
        summary: dict[str, Any] = {
            "started_at": started_at,
            "finished_at": finished_at,
            "mode": "full" if self.full else "incremental",
            "outcome": "partial" if partial else "ok",
            "partial": partial,
            "queued": len(jobs),
            "ok": dl_ok,
            "skip": dl_skip,
            "fail": dl_fail,
            "new_cards": new_cards,
            "new_messages": new_messages,
            "new_media": new_media,
            "cancelled": False,
            "failures": list(self._section_failures),
        }
        if not partial:
            self.db.set_meta("last_sync_at", finished_at)
            self.db.set_meta("last_sync_mode", "full" if self.full else "incremental")
        self.db.set_meta("last_sync_summary", summary)
        if dl_fail > 0 or self._section_failures:
            log.warning(
                "sync finished PARTIAL: %s failed download(s), %s failed section(s): %s",
                dl_fail,
                len(self._section_failures),
                [(f["section"], f["fanclub_id"]) for f in self._section_failures],
            )
        self._emit(
            phase="done",
            message=(
                f"同步部分完成 · 新帖 {new_cards} · 新消息 {new_messages} · 媒体 {dl_ok} 成功 / {dl_fail} 失败"
                if partial
                else f"同步完成 · 新帖 {new_cards} · 新消息 {new_messages} · 媒体 {dl_ok}"
            ),
            percent=100,
            job_done=len(jobs),
            job_total=len(jobs),
        )
        log.info("done (%s). queued=%s stats=%s", mode, len(jobs), st)
        return summary

    def _resolve_fanclubs(self) -> list[dict]:
        items = self.client.list_my_fanclubs()
        allow = set(str(x) for x in (self.cfg.get("fanclub_ids") or []))
        out = []
        for it in items:
            fc = it.get("fanclub") if isinstance(it, dict) and "fanclub" in it else it
            if not isinstance(fc, dict):
                continue
            fid = fc.get("id") or it.get("fanclubId")
            if fid is None:
                continue
            if allow and str(fid) not in allow:
                continue
            # keep wrapper info
            merged = dict(fc)
            merged["_wrapper"] = {k: v for k, v in it.items() if k != "fanclub"} if it is not fc else {}
            out.append(merged)
        return out

    def _normalize_fanclub(self, fc: dict) -> dict | None:
        fid = fc.get("id")
        if fid is None:
            return None
        name = (
            fc.get("name")
            or dig(fc, "owner", "name")
            or dig(fc, "user", "name")
            or dig(fc, "owner", "displayName")
            or f"fanclub_{fid}"
        )
        owners = fc.get("owners") or []
        # detail fetch for owners/avatars if thin
        detail = None
        if not owners or not fc.get("heroImageUrl"):
            try:
                detail = self.client.get_fanclub(int(fid))
            except Exception as e:
                log.warning("get_fanclub %s failed: %s", fid, e)
        if detail:
            owners = detail.get("owners") or owners
            name = detail.get("name") or name
            fc = {**fc, **detail}
        return {
            "id": int(fid),
            "name": safe_name(str(name)),
            "owners": owners or [],
            "raw": fc,
            "heroImageUrl": fc.get("heroImageUrl") or "",
            "managerAvatarUrl": fc.get("managerAvatarUrl") or "",
            "owner": fc.get("owner") or {},
        }

    # ---------- profiles ----------
    def _sync_profiles(self, fc: dict) -> None:
        fid, name = fc["id"], fc["name"]
        urls: list[tuple[str, str]] = []
        if fc.get("heroImageUrl"):
            urls.append((fc["heroImageUrl"], "hero"))
        if fc.get("managerAvatarUrl"):
            urls.append((fc["managerAvatarUrl"], "manager_avatar"))
        owner = fc.get("owner") or {}
        if owner.get("avatarUrl"):
            urls.append((owner["avatarUrl"], "owner_avatar"))
        for o in fc.get("owners") or []:
            if isinstance(o, dict) and o.get("avatarUrl"):
                urls.append((o["avatarUrl"], f"owner_{o.get('id')}_avatar"))
        for url, kind in urls:
            self._enqueue(
                url=url,
                fanclub_id=fid,
                fanclub_name=name,
                source="profile",
                ref_id=kind,
                media_kind="profile",
                bucket="profile",
                created_at=None,
            )

    # ---------- timeline ----------
    def _sync_timeline(self, fc: dict) -> None:
        fid, name = fc["id"], fc["name"]
        key = f"scan:timeline:{fid}"
        stop_at = self._begin_scan(key, lambda: self.db.max_card_id(fid))
        if stop_at is not None:
            log.info("timeline %s incremental stop_at_id=%s", name, stop_at)
        else:
            log.info("timeline %s full scan (no watermark)", name)
        n = 0
        seen_cids: set[str] = set()
        try:
            for card in self.client.iter_cards(fid, stop_at_id=stop_at):
                self._check()
                n += 1
                if card.get("id") is not None:
                    seen_cids.add(str(card.get("id")))
                self.db.upsert_card(card, fid, commit=False)
                self._download_card_media(fc, card)
                if n % 20 == 0:
                    self.db.commit()
                    log.info("timeline %s progress new_cards=%s queued=%s", name, n, len(self._job_q))
                    self._emit(
                        phase="scan",
                        message=f"时间线 {name}: 已扫 {n} 条",
                        cards_scanned=n,
                    )
            if not self.full and self._want_timeline_kind("live"):
                for pending_card in self.db.list_recent_live_cards_without_replay(fid, days=7):
                    self._check()
                    pcid = str(pending_card["id"])
                    if pcid in seen_cids:
                        continue
                    try:
                        detail = self.client.get_card(int(pcid), fid)
                    except InterruptedError:
                        raise
                    except Exception as e:
                        log.debug("recheck live replay %s: %s", pcid, e)
                        continue
                    if isinstance(detail, dict) and detail.get("id") is not None:
                        self.db.upsert_card(detail, fid, commit=False)
                        dmedia = detail.get("media") or {}
                        if isinstance(dmedia, dict) and dmedia.get("fileUrl"):
                            self._download_card_media(fc, detail)
        finally:
            self.db.commit()
        self.db.set_meta(key, self.db.max_card_id(fid))
        self._flush_jobs(label=f"timeline-{name}")
        log.info("timeline %s new_cards=%s", name, n)

    def _is_locked(self, card: dict) -> bool:
        return bool(
            card.get("isLocked") is True
            or card.get("isVisible") is False
            or card.get("isPlanRestricted") is True
        )

    def _want_timeline_kind(self, kind: str) -> bool:
        """kind: image|video|live|voice|other — gated by sync.timeline_* flags."""
        sc = self.sync_cfg
        if not sc.get("timeline", True):
            return False
        mapping = {
            "image": "timeline_image",
            "video": "timeline_video",
            "live": "timeline_live",
            "voice": "timeline_voice",
            "other": "timeline_other",
        }
        key = mapping.get(kind, "timeline_other")
        # defaults: image/video/live/voice on; other on
        default = True
        return bool(sc.get(key, default))

    def _download_card_media(self, fc: dict, card: dict) -> None:
        fid, name = fc["id"], fc["name"]
        cid = card.get("id")
        media = card.get("media") or {}
        mtype = card.get("mediaType")
        created = card.get("createdAt")
        locked = self._is_locked(card)

        if locked and not self.try_locked:
            log.info("skip locked card %s", cid)
            return

        def pull(url: str, kind: str, bucket: str, index: int | None = None):
            if not url:
                return
            self._enqueue(
                url=url,
                fanclub_id=fid,
                fanclub_name=name,
                source="timeline",
                ref_id=str(cid),
                media_kind=kind,
                bucket=bucket,
                created_at=created,
                index=index,
            )

        if mtype == MEDIA["Image"] or (not mtype and media.get("images")):
            if not self._want_timeline_kind("image"):
                return
            images = media.get("images") or []
            if images:
                for i, img in enumerate(images):
                    pull(dig(img, "fileUrl") or dig(img, "url"), "image", "timeline", i)
            else:
                pull(media.get("fileUrl") or media.get("imgUrl"), "image", "timeline")
            return

        if mtype == MEDIA["Video"]:
            if not self._want_timeline_kind("video"):
                return
            pull(media.get("fileUrl"), "video", "video")
            pull(media.get("thumbnailUrl"), "thumb", "timeline")
            # detail may have better playback
            if not media.get("fileUrl"):
                try:
                    detail = self.client.get_card(int(cid), fid)
                    if isinstance(detail, dict) and detail.get("id") is not None:
                        self.db.upsert_card(detail, fid, commit=False)
                    dmedia = (detail.get("media") if isinstance(detail, dict) else None) or detail or {}
                    if isinstance(dmedia, dict) and dmedia.get("media"):
                        dmedia = dmedia["media"]
                    pull(dig(dmedia, "fileUrl") or dig(dmedia, "playbackUrl"), "video", "video")
                    pull(dig(dmedia, "thumbnailUrl"), "thumb", "timeline")
                except InterruptedError:
                    raise
                except Exception as e:
                    log.warning("card detail %s: %s", cid, e)
            return

        if mtype == MEDIA["Voice"]:
            if not self._want_timeline_kind("voice"):
                return
            pull(media.get("fileUrl"), "voice", "voice")
            return

        if mtype in {MEDIA["Live"], MEDIA["LiveGuest"], MEDIA["QALive"], MEDIA["QALiveArchive"]}:
            if not self._want_timeline_kind("live"):
                return
            # fileUrl = CloudFront HLS archive -> ffmpeg mp4 during sync
            # playbackUrl = realtime IVS channel (expires after live; skip inside MediaStore)
            pull(media.get("fileUrl"), "live", "live")
            # Hand the playbackUrl over unconditionally: MediaStore records an
            # explicit "skip" row for it, which keeps it out of the failure list.
            pull(media.get("playbackUrl"), "live", "live")
            pull(media.get("thumbnailUrl") or media.get("imgUrl"), "thumb", "timeline")
            if not media.get("fileUrl"):
                try:
                    detail = self.client.get_card(int(cid), fid)
                    d = detail if isinstance(detail, dict) else {}
                    if d.get("id") is not None:
                        self.db.upsert_card(d, fid, commit=False)
                    dmedia = d.get("media") or {}
                    pull(dmedia.get("fileUrl"), "live", "live")
                    pull(dmedia.get("playbackUrl"), "live", "live")
                    pull(dmedia.get("thumbnailUrl"), "thumb", "timeline")
                except InterruptedError:
                    raise
                except Exception as e:
                    log.debug("live detail %s: %s", cid, e)
            return

        if not self._want_timeline_kind("other"):
            return

        if mtype == MEDIA["Ogp"]:
            pull(media.get("imgUrl") or media.get("fileUrl"), "ogp", "timeline")
            return

        # fallback generic
        pull(media.get("fileUrl"), "file", "timeline")
        pull(media.get("thumbnailUrl"), "thumb", "timeline")
        images = media.get("images") or []
        for i, img in enumerate(images):
            pull(dig(img, "fileUrl"), "image", "timeline", i)

    # ---------- group chat ----------
    def _sync_group_chat(self, fc: dict) -> None:
        fid, name = fc["id"], fc["name"]
        key = f"scan:group_chat:{fid}"
        since_id = self._begin_scan(key, lambda: self.db.max_message_id(fid, "group_chat"))
        if since_id is not None:
            log.info("group_chat %s incremental since_id=%s", name, since_id)
        else:
            log.info("group_chat %s full scan (no watermark)", name)
        n = 0
        try:
            for msg in self.client.iter_group_chat(fid, since_id=since_id, full=since_id is None):
                self._check()
                n += 1
                mid = msg.get("id")
                self.db.upsert_message(str(mid), "group_chat", fid, "", msg.get("type"), msg, commit=False)
                self._download_message_media(
                    fc,
                    msg,
                    source="group_chat",
                    bucket="group_chat",
                    type_map=GC_TYPE,
                )
                if n % 50 == 0:
                    self.db.commit()
                    log.info("group_chat %s progress new=%s queued=%s", name, n, len(self._job_q))
        finally:
            self.db.commit()
        self.db.set_meta(key, self.db.max_message_id(fid, "group_chat"))
        self._flush_jobs(label=f"group_chat-{name}")
        log.info("group_chat %s new_messages=%s", name, n)

    # ---------- talk ----------
    def _sync_talk(self, fc: dict) -> None:
        fid, name = fc["id"], fc["name"]
        owners = fc.get("owners") or []
        if not owners:
            # single owner field
            o = fc.get("owner")
            if o:
                owners = [o]
        if not owners:
            log.info("talk skip %s: no owners", name)
            return

        for owner in owners:
            self._check()
            if not isinstance(owner, dict):
                continue
            oid = owner.get("id")
            if oid is None:
                continue
            try:
                thread = self.client.find_talk_thread(fid, int(oid))
            except InterruptedError:
                raise
            except Exception as e:
                self._record_failure("talk", fc, e, owner_id=oid)
                continue
            if not thread:
                log.info("talk no thread fc=%s owner=%s", fid, oid)
                continue
            message_id = thread.get("id")
            if message_id is None:
                continue
            key = f"scan:talk:{fid}:{message_id}"
            since_id = self._begin_scan(key, lambda tid=str(message_id): self.db.max_message_id(fid, "talk", tid))
            log.info(
                "talk thread fc=%s owner=%s messageId=%s %s",
                name,
                oid,
                message_id,
                f"since_id={since_id}" if since_id is not None else "full",
            )
            n = 0
            try:
                for msg in self.client.iter_talk_messages(
                    message_id,
                    since_id=since_id,
                    full=self.full or since_id is None,
                ):
                    self._check()
                    n += 1
                    mid = msg.get("id")
                    self.db.upsert_message(
                        str(mid), "talk", fid, str(message_id), msg.get("type"), msg, commit=False
                    )
                    self._download_message_media(
                        fc,
                        msg,
                        source="talk",
                        bucket="talk",
                        type_map=TALK_TYPE,
                    )
                    if n % 50 == 0:
                        self.db.commit()
                        log.info("talk %s owner=%s progress new=%s queued=%s", name, oid, n, len(self._job_q))
            except InterruptedError:
                raise
            except Exception as e:
                self._record_failure("talk", fc, e, owner_id=oid)
            else:
                self.db.set_meta(key, self.db.max_message_id(fid, "talk", str(message_id)))
            finally:
                self.db.commit()
            self._flush_jobs(label=f"talk-{name}-{oid}")
            log.info("talk %s owner=%s new_messages=%s", name, oid, n)

    def _download_message_media(
        self,
        fc: dict,
        msg: dict,
        *,
        source: str,
        bucket: str,
        type_map: dict[str, int],
    ) -> None:
        fid, name = fc["id"], fc["name"]
        mid = msg.get("id")
        created = msg.get("createdAt") or msg.get("updatedAt")
        mtype = msg.get("type")

        def pull(url: str | None, kind: str, index: int | None = None):
            if not url:
                return
            self._enqueue(
                url=url,
                fanclub_id=fid,
                fanclub_name=name,
                source=source,
                ref_id=str(mid),
                media_kind=kind,
                bucket=bucket,
                created_at=created,
                index=index,
            )

        # field-based is more reliable than type enums across versions
        image = msg.get("image") or {}
        movie = msg.get("movie") or {}
        voice = msg.get("voice") or {}
        telephone = msg.get("telephone") or {}
        stamp = msg.get("stamp") or {}
        gift = msg.get("gift") or {}

        pull(image.get("fileUrl"), "image")
        pull(movie.get("fileUrl") or movie.get("url"), "video")
        pull(movie.get("thumbnailUrl"), "thumb")
        pull(voice.get("fileUrl"), "voice")
        pull(telephone.get("fileUrl"), "voice")
        # usually no need stamps/gifts; still optional small assets
        # pull(stamp.get("imageUrl"), "stamp")
        # pull(gift.get("imageUrl"), "gift")

        # if type says image but nested missing
        if mtype == type_map.get("IMAGE") and not image:
            pull(msg.get("fileUrl"), "image")

    # ---------- topics ----------
    def _sync_topics(self, fc: dict) -> None:
        fid, name = fc["id"], fc["name"]
        n = 0
        try:
            for topic in self.client.iter_topics(fid):
                self._check()
                n += 1
                raw_tid = topic.get("id") or topic.get("topicId")
                if raw_tid is None or str(raw_tid).strip() == "":
                    digest = hashlib.sha1(
                        json.dumps(topic, sort_keys=True, ensure_ascii=False).encode("utf-8")
                    ).hexdigest()[:16]
                    tid = f"topic_{digest}"
                else:
                    tid = str(raw_tid)
                self.db.upsert_message(str(tid), "topic", fid, "", topic.get("type"), topic, commit=False)
                # best-effort extract urls
                urls = list(self._extract_urls(topic))
                for i, url in enumerate(urls):
                    kind = "video" if any(x in url.lower() for x in [".mp4", "video", "m3u8"]) else "image"
                    bucket = "video" if kind == "video" else "topic"
                    self._enqueue(
                        url=url,
                        fanclub_id=fid,
                        fanclub_name=name,
                        source="topic",
                        ref_id=str(tid),
                        media_kind=kind,
                        bucket=bucket,
                        created_at=topic.get("createdAt"),
                        index=i,
                    )
                if n % 50 == 0:
                    self.db.commit()
        finally:
            self.db.commit()
        self._flush_jobs(label=f"topics-{name}")
        log.info("topics %s total=%s", name, n)

    def _extract_urls(self, obj: Any, found: list[str] | None = None) -> Iterable[str]:
        if found is None:
            found = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                lk = str(k).lower()
                if isinstance(v, str) and v.startswith("http") and any(
                    x in lk for x in ["url", "image", "file", "thumb", "video", "media"]
                ):
                    found.append(v)
                else:
                    self._extract_urls(v, found)
        elif isinstance(obj, list):
            for it in obj:
                self._extract_urls(it, found)
        return found

    def fix_live_archives(self, *, force: bool = False) -> None:
        """Re-download timeline live archives as mp4 via ffmpeg (from DB card JSON)."""
        self._check()
        if not self.store.ffmpeg:
            raise RuntimeError(
                "未找到 ffmpeg。请在 config.yaml 设置 ffmpeg_path，例如:\n"
                r"  ffmpeg_path: C:\ffmpeg\bin\ffmpeg.exe"
            )

        names = {
            int(r["fanclub_id"]): r["name"]
            for r in self.db.fetchall("SELECT fanclub_id, name FROM fanclubs")
        }

        n_skip = 0
        for r in self.db.fetchall(
            "SELECT url, url_fp, source, ref_id FROM media_files WHERE media_kind='live'"
        ):
            if is_realtime_playback_url(r["url"]):
                self.db.mark_media(
                    r["url_fp"],
                    r["source"],
                    r["ref_id"],
                    status="skip",
                    error="realtime IVS playbackUrl (expired after live)",
                )
                n_skip += 1
        log.info("marked expired playbackUrl as skip: %s", n_skip)

        dl_jobs: list[dict] = []
        seen_url: set[str] = set()
        for r in self.db.fetchall("SELECT id, fanclub_id, created_at, raw_json FROM cards"):
            self._check()
            try:
                card = json.loads(r["raw_json"])
            except Exception:
                continue
            mtype = card.get("mediaType")
            media = card.get("media") or {}
            if mtype not in {
                MEDIA["Live"],
                MEDIA["LiveGuest"],
                MEDIA["QALive"],
                MEDIA["QALiveArchive"],
            } and not is_hls_url(str(media.get("fileUrl") or "")):
                continue
            file_url = media.get("fileUrl") or ""
            if not file_url or is_realtime_playback_url(file_url):
                continue
            if not is_hls_url(file_url) and ".m3u8" not in file_url.lower():
                if "/ivs/" not in file_url and "/hls/" not in file_url:
                    continue
            if file_url in seen_url:
                continue
            seen_url.add(file_url)
            fid = int(r["fanclub_id"])
            name = names.get(fid) or f"fanclub_{fid}"
            dl_jobs.append(
                {
                    "url": file_url,
                    "fanclub_id": fid,
                    "fanclub_name": name,
                    "source": "timeline",
                    "ref_id": str(r["id"]),
                    "media_kind": "live",
                    "bucket": "live",
                    "created_at": r["created_at"] or card.get("createdAt"),
                    "force": force,
                }
            )

        log.info(
            "live archives to process: %s | live_workers=%s",
            len(dl_jobs),
            self.store.live_workers,
        )
        stats = self.store.download_many(
            dl_jobs,
            workers=self.store.live_workers,
            label="fix-live",
        )

        cleaned = 0
        tool_root = Path(self.cfg.get("_root") or ".").resolve()
        for r in self.db.fetchall(
            "SELECT local_path FROM media_files WHERE media_kind='live' AND status='ok' AND local_path LIKE '%.mp4'"
        ):
            mp4 = resolve_under_root(r["local_path"], tool_root)
            if mp4 is None or not mp4.exists():
                continue
            for m3u in mp4.parent.glob("*.m3u8"):
                try:
                    prefix = mp4.stem.split("_")[0]
                    if m3u.stat().st_size < 20_000 and prefix and m3u.name.startswith(prefix + "_"):
                        m3u.unlink()
                        cleaned += 1
                except OSError:
                    pass
        log.info("fix-live done: %s cleaned_m3u8=%s", stats, cleaned)
        log.info("stats=%s", self.db.stats())

    def retry_failed_media(self, *, media_ids: list[int] | None = None) -> dict[str, int]:
        """Retry previously failed media_files rows without rescanning APIs."""
        self._check()
        # Freeze membership before retries change updated_at and status.
        # Only IDs are materialized up front, never an unbounded list of jobs.
        if media_ids is None:
            ids = [r["id"] for r in self.db.fetchall(
                "SELECT id FROM media_files WHERE status IN ('fail','cancelled','pending') "
                "ORDER BY updated_at DESC, id DESC"
            )]
        else:
            ids = list(dict.fromkeys(media_ids))
        summary = {"total": 0, "ok": 0, "fail": 0, "skip": 0}
        reserved_paths: set[Path] = set()
        if ids:
            for ok_r in self.db.fetchall("SELECT local_path FROM media_files WHERE status='ok' AND local_path != ''"):
                abs_p = self.store._abs_path(ok_r["local_path"])
                if abs_p is not None:
                    reserved_paths.add(abs_p.resolve())

        for start in range(0, len(ids), 500):
            self._check()
            rows = self.db.list_failed_media(media_ids=ids[start:start + 500])
            if not rows:
                continue
            counts = self._retry_batch(rows, reserved_paths)
            for field in summary:
                summary[field] += counts[field]
        total = summary["total"]
        self._emit(
            phase="done", percent=100, job_done=total, job_total=total,
            message=(f"失败重试完成 · 成功 {summary['ok']} / 仍失败 {summary['fail']}"
                     if total else "没有需要重试的失败项"),
        )
        log.info("retry-failed done: %s", summary)
        return summary

    def _retry_batch(self, rows: list[dict], reserved_paths: set[Path]) -> dict[str, int]:
        jobs: list[dict[str, Any]] = []
        row_ids: list[int] = []
        for r in rows:
            self._check()
            url = str(r.get("url") or "")
            if not url.startswith("http"):
                continue
            fid = int(r["fanclub_id"])
            fc_name = safe_name(str(r.get("fanclub_name") or f"fanclub_{fid}"))
            src = str(r.get("source") or "timeline")
            kind = str(r.get("media_kind") or "file")
            ref_id = str(r.get("ref_id") or "")
            bucket = _bucket_for(src, kind)
            created_at = r.get("ref_created_at") or None

            idx: int | None = None
            for attempt in range(0, 1000):
                cand_idx = None if attempt == 0 else attempt
                cand = self.store.target_path(
                    fanclub_name=fc_name,
                    bucket=bucket,
                    created_at=created_at,
                    url=url,
                    ref_id=ref_id,
                    index=cand_idx,
                    force_ext=".mp4" if is_hls_url(url) else None,
                ).resolve()
                if cand not in reserved_paths:
                    idx = cand_idx
                    reserved_paths.add(cand)
                    break
            else:
                idx = int(r["id"])

            jobs.append(
                {
                    "url": url,
                    "fanclub_id": fid,
                    "fanclub_name": fc_name,
                    "source": src,
                    "ref_id": ref_id,
                    "media_kind": kind,
                    "bucket": bucket,
                    "created_at": created_at,
                    "index": idx,
                    "force": True,
                    "cancel_status": "fail",
                }
            )
            row_ids.append(int(r["id"]))

        if not jobs:
            return {"total": len(rows), "ok": 0, "fail": len(rows), "skip": 0}

        try:
            self._download_all(jobs, label="retry-failed")
        except InterruptedError:
            try:
                self.store.cleanup_incomplete()
            except Exception:
                pass
            # Restore any rows left in 'pending' (not yet started) back to 'fail'
            # so cancelling a retry never loses failed items from future retries.
            try:
                placeholders = ",".join("?" for _ in row_ids)
                self.db.execute(
                    f"UPDATE media_files SET status='fail', error='重试已取消' "
                    f"WHERE id IN ({placeholders}) AND status='pending'",
                    tuple(row_ids),
                )
                self.db.commit()
            except Exception:
                pass
            raise

        # Compute exact post-retry outcome directly from DB status.
        placeholders = ",".join("?" for _ in row_ids)
        after = self.db.fetchall(
            f"SELECT status FROM media_files WHERE id IN ({placeholders})",
            tuple(row_ids),
        )
        ok_n = sum(1 for a in after if a["status"] == "ok")
        skip_n = sum(1 for a in after if a["status"] == "skip")
        # Invalid URLs and unresolved pending/cancelled rows are not successes.
        return {"total": len(rows), "ok": ok_n, "fail": len(rows) - ok_n - skip_n, "skip": skip_n}
