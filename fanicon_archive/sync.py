from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Iterable

from .cancel import CancelToken
from .client import FaniconClient
from .db import Database
from .media import MediaStore, is_hls_url, is_realtime_playback_url
from .util import dig, resolve_under_root, safe_name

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

    def _enqueue(self, **job) -> None:
        self._check()
        if not job.get("url"):
            return
        self._job_q.append(job)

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

    def run(self, me: dict) -> None:
        import time

        self.db.set_meta("user", me)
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
        scanned = 0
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
                self._check()
                self._sync_profiles(fc)

            if self.sync_cfg.get("timeline", True):
                self._check()
                self._sync_timeline(fc)

            if self.sync_cfg.get("group_chat", True):
                self._check()
                self._sync_group_chat(fc)

            if self.sync_cfg.get("talk", True):
                self._check()
                self._sync_talk(fc)

            if self.sync_cfg.get("topics", False):
                self._check()
                self._sync_topics(fc)

        self._check()
        jobs = list(self._job_q)
        self._job_q = []
        self._defer_download = False
        log.info("scan done: queued_jobs=%s", len(jobs))

        # ---- Phase 2: download with known total ----
        try:
            self._download_all(jobs, label="sync")
        except InterruptedError:
            try:
                self.store.cleanup_incomplete()
            except Exception:
                pass
            raise

        self.db.set_meta("last_sync_at", int(time.time()))
        self.db.set_meta("last_sync_mode", "full" if self.full else "incremental")
        st = self.db.stats()
        self._emit(
            phase="done",
            message=f"同步完成 · 本批 {len(jobs)} 项",
            percent=100,
            job_done=len(jobs),
            job_total=len(jobs),
        )
        log.info("done (%s). queued=%s stats=%s", mode, len(jobs), st)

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
        stop_at = None if self.full else self.db.max_card_id(fid)
        if stop_at is not None:
            log.info("timeline %s incremental stop_at_id=%s", name, stop_at)
        else:
            log.info("timeline %s full scan (no watermark)", name)
        n = 0
        for card in self.client.iter_cards(fid, stop_at_id=stop_at):
            self._check()
            n += 1
            self.db.upsert_card(card, fid)
            self._download_card_media(fc, card)
            if n % 20 == 0:
                log.info("timeline %s progress new_cards=%s queued=%s", name, n, len(self._job_q))
                self._emit(
                    phase="scan",
                    message=f"时间线 {name}: 已扫 {n} 条",
                    cards_scanned=n,
                )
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
                    dmedia = (detail.get("media") if isinstance(detail, dict) else None) or detail or {}
                    if isinstance(dmedia, dict) and dmedia.get("media"):
                        dmedia = dmedia["media"]
                    pull(dig(dmedia, "fileUrl") or dig(dmedia, "playbackUrl"), "video", "video")
                    pull(dig(dmedia, "thumbnailUrl"), "thumb", "timeline")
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
            if media.get("isOnLive"):
                pull(media.get("playbackUrl"), "live", "live")
            else:
                # still register skip so it won't warn as fail
                pull(media.get("playbackUrl"), "live", "live")
            pull(media.get("thumbnailUrl") or media.get("imgUrl"), "thumb", "timeline")
            try:
                detail = self.client.get_card(int(cid), fid)
                d = detail if isinstance(detail, dict) else {}
                dmedia = d.get("media") or {}
                pull(dmedia.get("fileUrl"), "live", "live")
                pull(dmedia.get("playbackUrl"), "live", "live")
                pull(dmedia.get("thumbnailUrl"), "thumb", "timeline")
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
        since_id = None if self.full else self.db.max_message_id(fid, "group_chat")
        if since_id is not None:
            log.info("group_chat %s incremental since_id=%s", name, since_id)
        else:
            log.info("group_chat %s full scan (no watermark)", name)
        n = 0
        try:
            iterator = self.client.iter_group_chat(
                fid,
                since_id=since_id,
                full=self.full or since_id is None,
            )
        except Exception as e:
            log.warning("group chat unavailable %s: %s", name, e)
            return
        for msg in iterator:
            n += 1
            mid = msg.get("id")
            self.db.upsert_message(str(mid), "group_chat", fid, "", msg.get("type"), msg)
            self._download_message_media(
                fc,
                msg,
                source="group_chat",
                bucket="group_chat",
                type_map=GC_TYPE,
            )
            if n % 50 == 0:
                log.info("group_chat %s progress new=%s queued=%s", name, n, len(self._job_q))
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
            if not isinstance(owner, dict):
                continue
            oid = owner.get("id")
            if oid is None:
                continue
            try:
                thread = self.client.find_talk_thread(fid, int(oid))
            except Exception as e:
                log.warning("talk findByIds fc=%s owner=%s: %s", fid, oid, e)
                continue
            if not thread:
                log.info("talk no thread fc=%s owner=%s", fid, oid)
                continue
            message_id = thread.get("id")
            if message_id is None:
                continue
            since_id = None if self.full else self.db.max_message_id(fid, "talk", thread_id=str(message_id))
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
                    n += 1
                    mid = msg.get("id")
                    self.db.upsert_message(str(mid), "talk", fid, str(message_id), msg.get("type"), msg)
                    self._download_message_media(
                        fc,
                        msg,
                        source="talk",
                        bucket="talk",
                        type_map=TALK_TYPE,
                    )
                    if n % 50 == 0:
                        log.info("talk %s owner=%s progress new=%s queued=%s", name, oid, n, len(self._job_q))
            except Exception as e:
                log.warning("talk messages fc=%s owner=%s: %s", fid, oid, e)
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
        for topic in self.client.iter_topics(fid):
            n += 1
            tid = topic.get("id") or topic.get("topicId") or n
            self.db.upsert_message(str(tid), "topic", fid, "", topic.get("type"), topic)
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
                r"  ffmpeg_path: C:\驱动\ffmpeg-master-latest-win64-gpl-shared\bin\ffmpeg.exe"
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
                    if m3u.stat().st_size < 20_000 and mp4.stem.split("_")[0] in m3u.name:
                        m3u.unlink()
                        cleaned += 1
                except OSError:
                    pass
        log.info("fix-live done: %s cleaned_m3u8=%s", stats, cleaned)
        log.info("stats=%s", self.db.stats())
