from __future__ import annotations

import copy
import logging
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from fanicon_archive.cancel import CancelToken

log = logging.getLogger("fanicon.gui")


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
            if self.force and session_path.exists():
                session_path.unlink()
                self.status.emit("已清除旧 session，重新登录…")

            client = FaniconClient(self.cfg)
            me = client.ensure_login()
            client.save_session(session_path)
            self.progress.emit(100, "登录成功", {})
            self.status.emit(
                f"登录成功: {me.get('name') or ''} (id={me.get('id')})"
            )
            self.ok.emit(me)
        except InterruptedError as e:
            self.fail.emit(str(e))
        except Exception as e:
            log.error("login failed: %s\n%s", e, traceback.format_exc())
            self.fail.emit(str(e))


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
            log.error("list communities failed: %s\n%s", e, traceback.format_exc())
            self.fail.emit(str(e))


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
            log.error("status failed: %s\n%s", e, traceback.format_exc())
            self.fail.emit(str(e))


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
                self.progress.emit(100, f"同步完成（{mode}）", {})
                self.status.emit(f"同步完成（{mode}）")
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
            log.error("sync failed: %s\n%s", e, traceback.format_exc())
            self.fail.emit(str(e))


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
            log.error("fix-live failed: %s\n%s", e, traceback.format_exc())
            self.fail.emit(str(e))
