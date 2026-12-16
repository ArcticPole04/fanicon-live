from __future__ import annotations

import copy
import logging
import time
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from fanicon_archive.cancel import CancelToken
from fanicon_archive.util import redact_text

log = logging.getLogger("fanicon.gui")

_ORPHAN_WORKERS: set[QThread] = set()


def retain_orphan_worker(worker: QThread | None) -> None:
    """Keep a still-running QThread alive until ``finished`` fires."""
    if worker is None:
        return
    try:
        if not worker.isRunning():
            return
    except RuntimeError:
        return
    _ORPHAN_WORKERS.add(worker)

    def _release(w=worker) -> None:
        _ORPHAN_WORKERS.discard(w)
        try:
            w.deleteLater()
        except RuntimeError:
            pass

    try:
        worker.finished.connect(_release)
    except RuntimeError:
        _ORPHAN_WORKERS.discard(worker)


class BaseWorker(QThread):
    """Background job base. Emits ok/fail; never touches Qt widgets directly."""

    ok = Signal(object)
    fail = Signal(str)
    status = Signal(str)
    # percent 0-100, message, detail dict
    progress = Signal(int, str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = False
        self.token = CancelToken()

    def request_cancel(self) -> None:
        self._cancel = True
        try:
            self.token.cancel()
        except Exception:
            pass
        self.status.emit("正在停止…")

    def _check_cancel(self) -> None:
        if self._cancel or self.token.is_cancelled():
            raise InterruptedError("用户取消")

    def _on_progress(self, payload: dict[str, Any]) -> None:
        """Prefer explicit percent from Syncer (scan 0-8, download 8-100)."""
        try:
            msg = str(payload.get("message") or "")
            if payload.get("percent") is not None:
                pct = int(max(0, min(100, int(payload["percent"]))))
            else:
                job_done = payload.get("job_done")
                job_total = payload.get("job_total")
                if job_total and int(job_total) > 0 and job_done is not None:
                    pct = int(min(100, 100.0 * float(job_done) / float(job_total)))
                    msg = msg or f"下载 {job_done}/{job_total}"
                else:
                    pct = 0
                    msg = msg or "处理中…"
            if payload.get("phase") == "done":
                pct = 100
            self.progress.emit(pct, msg, payload)
            if msg:
                self.status.emit(msg)
        except Exception:
            pass

    def _finish_cancelled(self, store=None) -> None:
        if store is not None:
            try:
                n = store.cleanup_incomplete()
                log.info("已取消，清理未完成文件 %s 个", n)
            except Exception:
                pass
        else:
            log.info("已取消")
        self.progress.emit(0, "已取消", {"cancelled": True})
        self.status.emit("已取消")
        self.ok.emit({"cancelled": True})


class LoginWorker(BaseWorker):
    """Login / refresh session. force=True clears saved session first."""

    def __init__(self, cfg: dict[str, Any], *, force: bool = False, parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.force = force

    def run(self) -> None:
        try:
            from fanicon_archive.client import FaniconClient

            self.status.emit("正在登录…")
            self.progress.emit(10, "登录中…", {})
            session_path = Path(self.cfg["session_path"])
            client = FaniconClient(self.cfg)
            me = client.ensure_login(ignore_saved_session=bool(self.force))
            client.save_session(session_path)
            self.progress.emit(100, "登录成功", {})
            self.status.emit(
                f"登录成功: {me.get('name') or ''} (id={me.get('id')})"
            )
            self.ok.emit(me)
        except InterruptedError as e:
            self.fail.emit(str(e))
        except Exception as e:
            log.error("login failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class CommunitiesWorker(BaseWorker):
    """Fetch joined communities (requires valid session)."""

    def __init__(self, cfg: dict[str, Any], parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)

    def run(self) -> None:
        try:
            from fanicon_archive.client import FaniconClient

            self.status.emit("拉取社区列表…")
            self.progress.emit(20, "拉取社区…", {})
            client = FaniconClient(self.cfg)
            me = client.ensure_login()
            items = client.list_my_fanclubs()
            rows: list[dict[str, Any]] = []
            for it in items:
                fc = it.get("fanclub") if isinstance(it, dict) and "fanclub" in it else it
                if not isinstance(fc, dict):
                    continue
                fid = fc.get("id") or (it.get("fanclubId") if isinstance(it, dict) else None)
                if fid is None:
                    continue
                name = (
                    fc.get("name")
                    or (fc.get("owner") or {}).get("name")
                    or (fc.get("user") or {}).get("name")
                    or str(fid)
                )
                rows.append(
                    {
                        "id": int(fid),
                        "name": str(name),
                        "raw": fc,
                    }
                )
            client.save_session(Path(self.cfg["session_path"]))
            self.progress.emit(100, f"社区 {len(rows)} 个", {})
            self.ok.emit({"me": me, "communities": rows})
        except InterruptedError as e:
            self.fail.emit(str(e))
        except Exception as e:
            log.error("list communities failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class StatusWorker(BaseWorker):
    """Read local DB stats + cached fanclubs (no network)."""

    def __init__(self, cfg: dict[str, Any], parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)

    def run(self) -> None:
        try:
            from fanicon_archive.db import Database

            db_path = Path(self.cfg["db_path"])
            root = Path(self.cfg["_root"])
            payload: dict[str, Any] = {
                "stats": {},
                "fanclubs": [],
                "user": None,
                "last_sync_at": None,
                "last_sync_mode": None,
                "last_sync_summary": None,
                "db_exists": db_path.exists(),
            }
            if not db_path.exists():
                self.ok.emit(payload)
                return
            db = Database(db_path, tool_root=root)
            try:
                payload["stats"] = db.stats()
                payload["user"] = db.get_meta("user")
                payload["last_sync_at"] = db.get_meta("last_sync_at")
                payload["last_sync_mode"] = db.get_meta("last_sync_mode")
                # Lets the label tell a partial attempt apart from the last
                # successful sync (partial runs never stamp last_sync_at).
                payload["last_sync_summary"] = db.get_meta("last_sync_summary")
                rows = db.fetchall(
                    "SELECT fanclub_id, name, synced_at FROM fanclubs ORDER BY name COLLATE NOCASE"
                )
                payload["fanclubs"] = [
                    {
                        "id": int(r["fanclub_id"]),
                        "name": r["name"] or str(r["fanclub_id"]),
                        "synced_at": r["synced_at"],
                    }
                    for r in rows
                ]
            finally:
                db.close()
            self.ok.emit(payload)
        except Exception as e:
            log.error("status failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class SyncWorker(BaseWorker):
    """Run Syncer (incremental or full). fanclub_ids empty = all."""

    def __init__(
        self,
        cfg: dict[str, Any],
        *,
        full: bool = False,
        fanclub_ids: list[Any] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.full = full
        if fanclub_ids is not None:
            self.cfg["fanclub_ids"] = list(fanclub_ids)

    def run(self) -> None:
        try:
            from fanicon_archive.client import FaniconClient
            from fanicon_archive.db import Database
            from fanicon_archive.media import MediaStore
            from fanicon_archive.sync import Syncer

            mode = "FULL" if self.full else "INCREMENTAL"
            self.status.emit(f"开始同步（{mode}）…")
            self.progress.emit(0, f"开始同步（{mode}）", {})
            client = FaniconClient(self.cfg)
            me = client.ensure_login()
            self._check_cancel()
            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            store = MediaStore(
                self.cfg,
                db,
                client.session,
                cancel=self.token,
                on_progress=self._on_progress,
            )
            try:
                try:
                    Syncer(
                        self.cfg,
                        client,
                        db,
                        store,
                        full=self.full,
                        cancel=self.token,
                        on_progress=self._on_progress,
                    ).run(me)
                except InterruptedError:
                    self._finish_cancelled(store)
                    return
                self._check_cancel()
                st = db.stats()
                summary = db.get_meta("last_sync_summary") or {}
                st["_summary"] = summary
                if isinstance(summary, dict) and summary.get("outcome") == "partial":
                    done_text = f"同步部分完成（{mode}）"
                else:
                    done_text = f"同步完成（{mode}）"
                self.progress.emit(100, done_text, {})
                self.status.emit(done_text)
                self.ok.emit(st)
            finally:
                db.close()
                try:
                    client.save_session(Path(self.cfg["session_path"]))
                except Exception:
                    pass
        except InterruptedError:
            self._finish_cancelled()
        except Exception as e:
            log.error("sync failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class WatcherWorker(QThread):
    """Long-running live watcher (poll -> notify -> auto record).

    Unlike BaseWorker this is a *service*, not a job: it is meant to run for
    hours, so it never drives the global busy/progress bar. It emits events
    and only finishes when the user stops it.
    """

    event = Signal(str, object)  # kind, payload
    done = Signal(object)  # final summary
    failed = Signal(str)

    def __init__(self, cfg: dict[str, Any], *, fanclub_ids: list[Any] | None = None, parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        if fanclub_ids:
            self.cfg["fanclub_ids"] = list(fanclub_ids)
        self._token = CancelToken()
        self._watcher: Any = None

    def request_cancel(self) -> None:
        try:
            self._token.cancel()
        except Exception:
            pass

    def _on_event(self, payload: dict[str, Any]) -> None:
        """Called from the watch thread; Qt queues the signal for the GUI."""
        if not isinstance(payload, dict):
            return
        kind = str(payload.get("type") or "info")
        try:
            self.event.emit(kind, payload)
        except RuntimeError:
            pass

    def run(self) -> None:
        try:
            from fanicon_archive.client import ApiError, FaniconClient
            from fanicon_archive.db import Database
            from fanicon_archive.live import LiveWatcher

            client = FaniconClient(self.cfg, cancel=self._token)
            try:
                me = client.ensure_login()
            except ApiError as e:
                self.failed.emit(f"登录失败：{redact_text(e)}")
                return
            self.event.emit("login", {"user": me.get("name") or me.get("id")})

            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            try:
                watcher = LiveWatcher(
                    self.cfg,
                    client,
                    db,
                    cancel=self._token,
                    on_event=self._on_event,
                )
                self._watcher = watcher
                try:
                    watcher.run()
                finally:
                    self._watcher = None
                summary = {"cancelled": self._token.is_cancelled()}
                try:
                    summary["live_stats"] = db.live_stats()
                except Exception:
                    pass
                if not self._token.is_cancelled():
                    self.done.emit(summary)
                    return
                self.done.emit(summary)
            finally:
                db.close()
                try:
                    client.save_session(Path(self.cfg["session_path"]))
                except Exception:
                    pass
        except InterruptedError:
            self.done.emit({"cancelled": True})
        except Exception as e:
            log.error("watch failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.failed.emit(redact_text(e))


class LiveProbeWorker(QThread):
    """Pre-flight probe of currently on-air streams in GUI (never writes DB or spawns ffmpeg;
    refreshes session cache on success while the GUI holds DataDirWriteLock)."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, cfg: dict[str, Any], *, fanclub_ids: list[Any] | None = None, parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        if fanclub_ids:
            self.cfg["fanclub_ids"] = list(fanclub_ids)
        self._token = CancelToken()

    def request_cancel(self) -> None:
        try:
            self._token.cancel()
        except Exception:
            pass

    def run(self) -> None:
        try:
            from fanicon_archive.client import ApiError, FaniconClient
            from fanicon_archive.live import probe_live_targets

            client = FaniconClient(self.cfg, cancel=self._token)
            try:
                client.ensure_login()
            except ApiError as e:
                self.failed.emit(f"登录失败：{redact_text(e)}")
                return
            self._token.check()
            raw_targets = probe_live_targets(
                client,
                fanclub_ids=self.cfg.get("fanclub_ids") or None,
                page_limit=2,
                cancel=self._token,
            )
            # Strip playback URLs/raw cards from pre-flight UI payload; formal
            # recording always refreshes the live URL right before launch.
            preview = [
                {
                    "fanclub_id": int(t["fanclub_id"]),
                    "fanclub_name": str(t.get("fanclub_name") or t["fanclub_id"]),
                    "card_id": str(t["card_id"]),
                    "title": str(t.get("title") or ""),
                    "started_at": t.get("started_at"),
                }
                for t in raw_targets
            ]
            try:
                client.save_session(Path(self.cfg["session_path"]))
            except Exception:
                pass
            self.done.emit({"cancelled": False, "targets": preview})
        except InterruptedError:
            self.done.emit({"cancelled": True, "targets": []})
        except Exception as e:
            log.error("live probe failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.failed.emit(redact_text(e))


class RecordNowWorker(QThread):
    """Scan the selected communities once (or use confirmed pre-flight targets),
    record every stream on air, hold it until the user stops.
    """

    event = Signal(str, object)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        cfg: dict[str, Any],
        *,
        fanclub_ids: list[Any] | None = None,
        selected_targets: list[dict[str, Any]] | None = None,
        verify_targets: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        if fanclub_ids:
            self.cfg["fanclub_ids"] = list(fanclub_ids)
        self._selected_targets = (
            [dict(t) for t in selected_targets] if selected_targets is not None else None
        )
        self._verify_targets = bool(verify_targets)
        self._token = CancelToken()
        self._recorders: list[Any] = []

    def request_cancel(self) -> None:
        try:
            self._token.cancel()
        except Exception:
            pass

    def run(self) -> None:
        try:
            from fanicon_archive.client import ApiError, FaniconClient
            from fanicon_archive.db import Database
            from fanicon_archive.live import (
                LiveError,
                LiveRecorder,
                probe_live_targets,
                refresh_live_target,
            )

            client = FaniconClient(self.cfg, cancel=self._token)
            try:
                me = client.ensure_login()
            except ApiError as e:
                self.failed.emit(f"登录失败：{redact_text(e)}")
                return
            self.event.emit("login", {"user": me.get("name") or me.get("id")})

            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            try:
                if self._selected_targets is not None:
                    targets = list(self._selected_targets)
                else:
                    targets = probe_live_targets(
                        client,
                        fanclub_ids=self.cfg.get("fanclub_ids") or None,
                        page_limit=2,
                        cancel=self._token,
                    )
                if not targets:
                    self.done.emit({"empty": True})
                    return
                refresh_errors: list[str] = []
                for t in targets:
                    self._token.check()
                    final_t = t
                    if self._verify_targets:
                        try:
                            final_t = refresh_live_target(
                                client,
                                fanclub_id=int(t["fanclub_id"]),
                                card_id=str(t["card_id"]),
                                fanclub_name=str(t.get("fanclub_name") or ""),
                            )
                        except LiveError as e:
                            msg = redact_text(e)
                            refresh_errors.append(msg)
                            log.warning("target refresh rejected %s: %s", t.get("card_id"), msg)
                            continue
                    if not final_t.get("url"):
                        msg = f"目标缺少有效播放地址（card {final_t.get('card_id')}），已取消启动。"
                        refresh_errors.append(msg)
                        continue
                    rec = LiveRecorder(
                        self.cfg,
                        db,
                        fanclub_id=int(final_t["fanclub_id"]),
                        card_id=str(final_t["card_id"]),
                        title=str(final_t.get("title") or f"live-{final_t['card_id']}"),
                        url=str(final_t["url"]),
                        cancel=self._token,
                    )
                    try:
                        rec.start()
                    except Exception as e:  # noqa: BLE001
                        log.warning("record start failed %s: %s", final_t["card_id"], redact_text(e))
                        refresh_errors.append(redact_text(e))
                        continue
                    self._recorders.append(rec)
                    self.event.emit("record_start", final_t)
                if not self._recorders:
                    err_text = "；".join(refresh_errors) if refresh_errors else "目标直播已下播或无法启动录制。"
                    self.failed.emit(err_text)
                    return
                if refresh_errors:
                    self.event.emit(
                        "record_partial_warning",
                        {"error": "部分目标已失效未启动：" + "；".join(refresh_errors)},
                    )
                # hold: live streams have no natural end for us to detect here
                while not self._token.is_cancelled():
                    if not any(r.is_alive() for r in self._recorders):
                        break
                    self._token_wait(1.0)
                for rec in self._recorders:
                    try:
                        rec.stop()
                    except Exception:
                        pass
                self.done.emit({"cancelled": self._token.is_cancelled(), "n": len(self._recorders)})
            finally:
                db.close()
                try:
                    client.save_session(Path(self.cfg["session_path"]))
                except Exception:
                    pass
        except InterruptedError:
            self.done.emit({"cancelled": True})
        except Exception as e:
            log.error("record failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.failed.emit(redact_text(e))

    def _token_wait(self, seconds: float) -> None:
        """Sleep in small slices so cancel is felt quickly."""
        waited = 0.0
        while waited < seconds and not self._token.is_cancelled():
            time.sleep(0.1)
            waited += 0.1


class FixLiveWorker(BaseWorker):
    """Re-download live HLS archives to mp4."""

    def __init__(self, cfg: dict[str, Any], *, force: bool = False, parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.force = force

    def run(self) -> None:
        try:
            from fanicon_archive.client import ApiError, FaniconClient
            from fanicon_archive.db import Database
            from fanicon_archive.media import MediaStore
            from fanicon_archive.sync import Syncer

            self.status.emit("修复直播回放（HLS → mp4）…")
            self.progress.emit(0, "fix-live…", {})
            client = FaniconClient(self.cfg)
            try:
                me = client.ensure_login()
                log.info("user id=%s name=%s", me.get("id"), me.get("name"))
            except ApiError as e:
                log.warning("login optional for fix-live CDN: %s", e)

            self._check_cancel()
            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            store = MediaStore(
                self.cfg,
                db,
                client.session,
                cancel=self.token,
                on_progress=self._on_progress,
            )
            try:
                try:
                    Syncer(
                        self.cfg,
                        client,
                        db,
                        store,
                        cancel=self.token,
                        on_progress=self._on_progress,
                    ).fix_live_archives(force=self.force)
                except InterruptedError:
                    self._finish_cancelled(store)
                    return
                self._check_cancel()
                st = db.stats()
                self.progress.emit(100, "fix-live 完成", {})
                self.status.emit("fix-live 完成")
                self.ok.emit(st)
            finally:
                db.close()
                try:
                    client.save_session(Path(self.cfg["session_path"]))
                except Exception:
                    pass
        except InterruptedError:
            self._finish_cancelled()
        except Exception as e:
            log.error("fix-live failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class RetryFailedWorker(BaseWorker):
    """Retry failed media_files rows (all or specific IDs)."""

    def __init__(
        self,
        cfg: dict[str, Any],
        *,
        media_ids: list[int] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.media_ids = list(media_ids) if media_ids is not None else None

    def run(self) -> None:
        try:
            from fanicon_archive.client import ApiError, FaniconClient
            from fanicon_archive.db import Database
            from fanicon_archive.media import MediaStore
            from fanicon_archive.sync import Syncer

            self.status.emit("正在重试失败媒体…")
            self.progress.emit(0, "准备重试…", {})
            import requests as _requests

            client = FaniconClient(self.cfg)
            try:
                client.ensure_login()
            except (ApiError, _requests.RequestException) as e:
                log.warning("login optional for retry-failed CDN: %s", e)

            self._check_cancel()
            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            store = MediaStore(
                self.cfg,
                db,
                client.session,
                cancel=self.token,
                on_progress=self._on_progress,
            )
            try:
                try:
                    summary = Syncer(
                        self.cfg,
                        client,
                        db,
                        store,
                        cancel=self.token,
                        on_progress=self._on_progress,
                    ).retry_failed_media(media_ids=self.media_ids)
                except InterruptedError:
                    self._finish_cancelled(store)
                    return
                self._check_cancel()
                st = db.stats()
                self.progress.emit(100, "重试完成", {})
                self.status.emit(
                    f"重试完成：成功 {summary.get('ok', 0)} / 仍失败 {summary.get('fail', 0)}"
                )
                self.ok.emit({"stats": st, "retry": summary})
            finally:
                db.close()
        except InterruptedError:
            self._finish_cancelled()
        except Exception as e:
            log.error("retry-failed error: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class MergeLiveWorker(BaseWorker):
    """Merge a partial live recording's TS segments into an MP4 in background."""

    def __init__(self, cfg: dict[str, Any], rec_row: dict[str, Any], parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.rec_row = dict(rec_row)

    def run(self) -> None:
        try:
            from fanicon_archive.db import Database
            from fanicon_archive.live import merge_live_parts

            title = str(self.rec_row.get("title") or self.rec_row.get("card_id") or "")
            self.status.emit(f"正在合并分片：{title}…")
            self.progress.emit(20, f"合并中：{title}", {})
            db = Database(Path(self.cfg["db_path"]), tool_root=Path(self.cfg["_root"]))
            try:
                out = merge_live_parts(self.cfg, db, self.rec_row, cancel=self.token)
                self.progress.emit(100, f"合并完成：{out.name}", {})
                self.status.emit(f"分片已合并：{out.name}")
                self.ok.emit({"path": str(out), "name": out.name, "rec_id": self.rec_row.get("id")})
            finally:
                db.close()
        except InterruptedError:
            self._finish_cancelled()
        except Exception as e:
            log.error("merge live parts failed: %s\n%s", redact_text(e), redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class ProxyTestWorker(QThread):
    """Lightweight cancellable connectivity probe for Settings tab."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, cfg: dict[str, Any], parent=None):
        super().__init__(parent)
        import threading

        self.cfg = copy.deepcopy(cfg)
        self._cancel_ev = threading.Event()
        self._lock = threading.Lock()
        self._active_session: Any = None

    def request_cancel(self) -> None:
        self._cancel_ev.set()
        with self._lock:
            s = self._active_session
        if s is not None:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def _set_session(self, session: Any) -> None:
        close_now = False
        with self._lock:
            if session is not None and self._cancel_ev.is_set():
                self._active_session = None
                close_now = True
            else:
                self._active_session = session
        if close_now:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass

    def run(self) -> None:
        try:
            from fanicon_archive.client import probe_connectivity

            res = probe_connectivity(
                self.cfg,
                timeout=8.0,
                cancel_ev=self._cancel_ev,
                on_session=self._set_session,
            )
            if not self._cancel_ev.is_set():
                self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            if not self._cancel_ev.is_set():
                self.failed.emit(redact_text(e))


class ExportArchiveWorker(BaseWorker):
    """Export offline HTML / Markdown archive from local SQLite database."""

    def __init__(self, cfg: dict[str, Any], opts: dict[str, Any], parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.opts = dict(opts)

    def run(self) -> None:
        try:
            from fanicon_archive.db import Database
            from fanicon_archive.exporter import ArchiveExporter, ExportOptions

            root = Path(self.cfg["_root"])
            db_path = Path(self.cfg["db_path"])
            if not db_path.exists():
                raise FileNotFoundError("尚无本地数据库，请先执行一次同步。")
            out_raw = str(self.opts.get("out_dir") or "exports").strip() or "exports"
            out_dir = Path(out_raw)
            if not out_dir.is_absolute():
                out_dir = (root / out_dir).resolve()

            fids_raw = self.opts.get("fanclub_ids")
            fids = [int(x) for x in fids_raw] if fids_raw else None
            options = ExportOptions(
                out_dir=out_dir,
                fmt=str(self.opts.get("fmt") or "html"),
                fanclub_ids=fids,
                include_timeline=bool(self.opts.get("include_timeline", True)),
                include_group_chat=bool(self.opts.get("include_group_chat", True)),
                include_talk=bool(self.opts.get("include_talk", True)),
                include_topic=bool(self.opts.get("include_topic", True)),
                include_live=bool(self.opts.get("include_live", True)),
                icon_only=bool(self.opts.get("icon_only", False)),
                page_size=int(self.opts.get("page_size") or 2000),
            )
            db = Database(db_path, tool_root=root)
            try:
                exporter = ArchiveExporter(
                    db,
                    root,
                    cancel=self.token,
                    on_progress=self._on_progress,
                )
                summary = exporter.export(options)
            finally:
                db.close()
            self.ok.emit(summary)
        except InterruptedError:
            self._finish_cancelled()
        except Exception as e:  # noqa: BLE001
            log.debug("export archive error\n%s", redact_text(traceback.format_exc()))
            self.fail.emit(redact_text(e))


class ArchiveSearchWorker(QThread):
    """Background local archive search worker (no Qt parent)."""

    done = Signal(int, object, bool)
    failed = Signal(int, str)

    def __init__(self, db_path: Path, tool_root: Path, query: Any, seq_id: int, parent=None):
        super().__init__(parent)
        self.db_path = Path(db_path)
        self.tool_root = Path(tool_root)
        self.query = query
        self.seq_id = int(seq_id)

    def run(self) -> None:
        try:
            from fanicon_archive.db import Database
            from fanicon_archive.search import search_archive

            if not self.db_path.exists():
                self.done.emit(self.seq_id, [], False)
                return
            db = Database(self.db_path, tool_root=self.tool_root)
            try:
                hits, truncated = search_archive(db, self.query, tool_root=self.tool_root)
            finally:
                db.close()
            self.done.emit(self.seq_id, hits, truncated)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(self.seq_id, redact_text(e))


class DoctorScanWorker(QThread):
    """Background archive health & storage scan worker (no Qt parent)."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, cfg: dict[str, Any], parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)

    def run(self) -> None:
        try:
            from fanicon_archive.db import Database
            from fanicon_archive.doctor import scan_archive_health

            root = Path(self.cfg.get("_root") or ".")
            db_path = Path(self.cfg.get("db_path") or (root / "sqlite.db"))
            if not db_path.exists():
                raise FileNotFoundError("尚无本地数据库，请先执行一次同步。")
            db = Database(db_path, tool_root=root)
            try:
                report = scan_archive_health(db, self.cfg)
            finally:
                db.close()
            self.done.emit(report)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(redact_text(e))
