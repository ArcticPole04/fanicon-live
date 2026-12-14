"""Form <-> config mapping helpers extracted from MainWindow (TASK-024)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .logging_bridge import DEFAULT_KEEP_SESSIONS, DEFAULT_MAX_MB


def apply_cfg_to_window(win: Any, cfg: dict[str, Any]) -> None:
    """Populate MainWindow form widgets from a loaded config dictionary."""
    win.ed_id.setText(str(cfg.get("fanicon_id") or ""))
    win.ed_pw.setText(str(cfg.get("password") or ""))
    cookies = cfg.get("cookies_path")
    win.ed_cookies.setText(win._rel_display(cookies, "") if cookies else "")

    px = cfg.get("proxy") or {}
    win.chk_proxy.setChecked(bool(px.get("enabled")))
    win.ed_proxy.setText(str(px.get("url") or ""))
    win.chk_px_api.setChecked(bool(px.get("for_api", True)))
    win.chk_px_media.setChecked(bool(px.get("for_media", False)))
    win.chk_px_live.setChecked(bool(px.get("for_live", False)))

    win.ed_media.setText(win._rel_display(cfg.get("media_dir"), "media"))
    win.ed_db.setText(win._rel_display(cfg.get("db_path"), "sqlite.db"))
    win.ed_ffmpeg.setText(str(cfg.get("ffmpeg_path") or ""))

    dl = cfg.get("download") or {}
    win.sp_workers.setValue(int(dl.get("workers") or 4))
    win.sp_live_workers.setValue(int(dl.get("live_workers") or 2))
    a2 = dl.get("aria2") if isinstance(dl.get("aria2"), dict) else {}
    if hasattr(win, "chk_aria2_enabled"):
        enabled = bool(a2.get("enabled", False))
        win.chk_aria2_enabled.setChecked(enabled)
        win.ed_aria2_path.setText(str(a2.get("path") or ""))
        mode_val = str(a2.get("mode") or "auto").strip().lower()
        idx = win.cmb_aria2_mode.findData(mode_val)
        win.cmb_aria2_mode.setCurrentIndex(idx if idx >= 0 else 0)
        win.sp_aria2_split.setValue(max(1, min(16, int(a2.get("split") or 4))))
        win.sp_aria2_conc.setValue(max(1, min(8, int(a2.get("max_concurrent") or 2))))
        if hasattr(win, "_on_aria2_toggled"):
            win._on_aria2_toggled(enabled)

    syn = cfg.get("sync") or {}
    win.chk_def_timeline.setChecked(bool(syn.get("timeline", True)))
    win.chk_def_group.setChecked(bool(syn.get("group_chat", True)))
    win.chk_def_talk.setChecked(bool(syn.get("talk", True)))
    win.chk_def_profiles.setChecked(bool(syn.get("profiles", True)))
    win.chk_def_topics.setChecked(bool(syn.get("topics", False)))

    win.chk_def_tl_image.setChecked(bool(syn.get("timeline_image", True)))
    win.chk_def_tl_video.setChecked(bool(syn.get("timeline_video", True)))
    win.chk_def_tl_live.setChecked(bool(syn.get("timeline_live", True)))
    win.chk_def_tl_voice.setChecked(bool(syn.get("timeline_voice", True)))
    win.chk_def_tl_other.setChecked(bool(syn.get("timeline_other", True)))

    live = cfg.get("live") or {}
    win.sp_live_poll.setValue(int(live.get("poll_seconds") or 30))
    win.sp_live_pages.setValue(int(live.get("page_limit") or 1))
    win.sp_live_seg.setValue(int(live.get("segment_seconds") or 10))
    win.chk_live_auto.setChecked(bool(live.get("auto_record", True)))

    ntf = cfg.get("notify") or {}
    win.chk_live_toast.setChecked(bool(ntf.get("toast", True)))
    win.ed_webhook.setText(str(ntf.get("webhook_url") or ""))
    chat = str(ntf.get("webhook_chat_id") or "")
    win.chk_webhook_telegram.setChecked(bool(chat))
    win.ed_webhook_chat.setText(chat)
    win.ed_webhook_chat.setEnabled(bool(chat))

    logc = cfg.get("logging") or {}
    win.sp_log_keep.setValue(int(logc.get("keep_sessions") or DEFAULT_KEEP_SESSIONS))
    raw_mb = logc.get("max_mb")
    win.sp_log_mb.setValue(DEFAULT_MAX_MB if (raw_mb is None or raw_mb == "") else max(0, int(raw_mb)))

    asyn = cfg.get("auto_sync") or {}
    if hasattr(win, "chk_auto_sync"):
        win.chk_auto_sync.setChecked(bool(asyn.get("enabled", False)))
        win.sp_auto_sync_min.setValue(max(15, min(1440, int(asyn.get("interval_minutes") or 120))))
        win.chk_auto_sync_pause_rec.setChecked(bool(asyn.get("pause_when_recording", True)))
        win.chk_auto_sync_notify.setChecked(bool(asyn.get("notify_on_new", True)))
    win._apply_auto_sync_cfg()

    win.chk_timeline.setChecked(win.chk_def_timeline.isChecked())
    win.chk_group.setChecked(win.chk_def_group.isChecked())
    win.chk_talk.setChecked(win.chk_def_talk.isChecked())
    win.chk_profiles.setChecked(win.chk_def_profiles.isChecked())
    if hasattr(win, "live_tab"):
        win.live_tab.sync_from_cfg(cfg)
    win.chk_topics.setChecked(win.chk_def_topics.isChecked())
    win.chk_tl_image.setChecked(win.chk_def_tl_image.isChecked())
    win.chk_tl_video.setChecked(win.chk_def_tl_video.isChecked())
    win.chk_tl_live.setChecked(win.chk_def_tl_live.isChecked())
    win.chk_tl_voice.setChecked(win.chk_def_tl_voice.isChecked())
    win._on_timeline_master_toggled(win.chk_timeline.isChecked())


def collect_cfg_from_window(win: Any, base_cfg: dict[str, Any]) -> dict[str, Any]:
    """Read MainWindow form widgets into a config dict based on ``base_cfg``."""
    cfg = dict(base_cfg)
    cfg["fanicon_id"] = win.ed_id.text().strip()
    # Sentinel-aware password: when load_config stashed an undecryptable
    # ciphertext (_password_ciphertext) the box is empty; an untouched
    # empty box must not clobber the sentinel (it rides along in the
    # base dict and save_config writes it back verbatim).
    if cfg.get("_password_ciphertext") and not win.ed_pw.text():
        cfg["password"] = ""
    else:
        cfg["password"] = win.ed_pw.text()

    cookies = win.ed_cookies.text().strip()
    if cookies:
        cfg["cookies_path"] = win._resolve_user_path(cookies, "cookies.txt")
    else:
        cfg["cookies_path"] = None

    cfg["proxy"] = {
        "enabled": win.chk_proxy.isChecked(),
        "url": win.ed_proxy.text().strip(),
        "for_api": win.chk_px_api.isChecked(),
        "for_media": win.chk_px_media.isChecked(),
        "for_live": win.chk_px_live.isChecked(),
    }

    cfg["media_dir"] = win._resolve_user_path(win.ed_media.text(), "media")
    cfg["db_path"] = win._resolve_user_path(win.ed_db.text(), "sqlite.db")
    cfg["ffmpeg_path"] = win.ed_ffmpeg.text().strip()
    dl = dict(cfg.get("download") or {})
    dl["workers"] = int(win.sp_workers.value())
    dl["live_workers"] = int(win.sp_live_workers.value())
    prev_a2 = dl.get("aria2") if isinstance(dl.get("aria2"), dict) else {}
    if hasattr(win, "chk_aria2_enabled"):
        split_v = max(1, min(16, int(win.sp_aria2_split.value())))
        dl["aria2"] = {
            "enabled": win.chk_aria2_enabled.isChecked(),
            "path": win.ed_aria2_path.text().strip(),
            "mode": str(win.cmb_aria2_mode.currentData() or "auto"),
            "max_concurrent": max(1, min(8, int(win.sp_aria2_conc.value()))),
            "split": split_v,
            "max_connection_per_server": split_v,
            "min_split_size": str(prev_a2.get("min_split_size") or "1M"),
            "max_overall_download_limit": str(prev_a2.get("max_overall_download_limit") or "0"),
        }
    else:
        dl["aria2"] = dict(prev_a2)
    cfg["download"] = dl

    cfg["live"] = {
        "poll_seconds": int(win.sp_live_poll.value()),
        "page_limit": int(win.sp_live_pages.value()),
        "auto_record": win.chk_live_auto.isChecked(),
        "segment_seconds": int(win.sp_live_seg.value()),
        # 页面上不暴露；保留文件里的既有值
        "max_bytes": int((cfg.get("live") or {}).get("max_bytes") or 0),
        "max_record_seconds": int((cfg.get("live") or {}).get("max_record_seconds") or 0),
    }
    tg = win.chk_webhook_telegram.isChecked()
    url = win.ed_webhook.text().strip()
    cfg["notify"] = {
        "toast": win.chk_live_toast.isChecked(),
        "webhook_url": url,
        "webhook_token": str((cfg.get("notify") or {}).get("webhook_token") or ""),
        "webhook_chat_id": win.ed_webhook_chat.text().strip() if tg else "",
    }
    cfg["sync"] = {
        "timeline": win.chk_def_timeline.isChecked(),
        "timeline_image": win.chk_def_tl_image.isChecked(),
        "timeline_video": win.chk_def_tl_video.isChecked(),
        "timeline_live": win.chk_def_tl_live.isChecked(),
        "timeline_voice": win.chk_def_tl_voice.isChecked(),
        "timeline_other": win.chk_def_tl_other.isChecked(),
        "group_chat": win.chk_def_group.isChecked(),
        "talk": win.chk_def_talk.isChecked(),
        "profiles": win.chk_def_profiles.isChecked(),
        "topics": win.chk_def_topics.isChecked(),
    }
    prev_log = cfg.get("logging") or {}
    prev_mb = prev_log.get("max_mb")
    cfg["logging"] = {
        "keep_sessions": int(getattr(win, "sp_log_keep", None).value())
        if getattr(win, "sp_log_keep", None) is not None
        else int(prev_log.get("keep_sessions") or DEFAULT_KEEP_SESSIONS),
        "max_mb": int(getattr(win, "sp_log_mb", None).value())
        if getattr(win, "sp_log_mb", None) is not None
        else (DEFAULT_MAX_MB if (prev_mb is None or prev_mb == "") else max(0, int(prev_mb))),
    }
    prev_as = cfg.get("auto_sync") or {}
    if hasattr(win, "chk_auto_sync"):
        cfg["auto_sync"] = {
            "enabled": win.chk_auto_sync.isChecked(),
            "interval_minutes": max(15, min(1440, int(win.sp_auto_sync_min.value()))),
            "pause_when_recording": win.chk_auto_sync_pause_rec.isChecked(),
            "notify_on_new": win.chk_auto_sync_notify.isChecked(),
        }
    else:
        cfg["auto_sync"] = dict(prev_as)
    cfg["_root"] = win.root
    cfg["_config_path"] = win.cfg_path
    if not cfg.get("session_path"):
        cfg["session_path"] = (Path(win.root) / "session.json").resolve()
    return cfg


def collect_job_sync_flags(win: Any) -> dict[str, bool]:
    """Read the home-tab sync toggle checkboxes for an immediate sync job."""
    return {
        "timeline": win.chk_timeline.isChecked(),
        "timeline_image": win.chk_tl_image.isChecked(),
        "timeline_video": win.chk_tl_video.isChecked(),
        "timeline_live": win.chk_tl_live.isChecked(),
        "timeline_voice": win.chk_tl_voice.isChecked(),
        "timeline_other": win.chk_def_tl_other.isChecked(),
        "group_chat": win.chk_group.isChecked(),
        "talk": win.chk_talk.isChecked(),
        "profiles": win.chk_profiles.isChecked(),
        "topics": win.chk_topics.isChecked(),
    }
