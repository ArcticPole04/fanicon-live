#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from fanicon_archive.client import ApiError, FaniconClient
from fanicon_archive.config import load_config
from fanicon_archive.db import Database
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer


def setup_log(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def cmd_login(cfg: dict) -> int:
    client = FaniconClient(cfg)
    # force password / cookies login
    session_path = Path(cfg["session_path"])
    if session_path.exists():
        session_path.unlink()
    me = client.ensure_login()
    print(f"登录成功: id={me.get('id')} name={me.get('name')} email={me.get('email')}")
    print(f"会话已保存: {cfg['session_path']}")
    return 0


def cmd_sync(cfg: dict, args: argparse.Namespace) -> int:
    # CLI overrides
    if args.timeline_only:
        cfg["sync"].update(
            {"timeline": True, "group_chat": False, "talk": False, "profiles": True, "topics": False}
        )
    if args.no_chat:
        cfg["sync"]["group_chat"] = False
        cfg["sync"]["talk"] = False
    if args.with_topics:
        cfg["sync"]["topics"] = True
    if args.fanclub_id:
        cfg["fanclub_ids"] = list(args.fanclub_id)
    if getattr(args, "workers", None):
        cfg["download"]["workers"] = int(args.workers)
    if getattr(args, "live_workers", None):
        cfg["download"]["live_workers"] = int(args.live_workers)

    full = bool(getattr(args, "full", False))

    client = FaniconClient(cfg)
    me = client.ensure_login()
    logging.getLogger("fanicon").info(
        "user id=%s name=%s | mode=%s",
        me.get("id"),
        me.get("name"),
        "FULL" if full else "INCREMENTAL",
    )

    db = Database(Path(cfg["db_path"]), tool_root=Path(cfg["_root"]))
    store = MediaStore(cfg, db, client.session)
    try:
        Syncer(cfg, client, db, store, full=full).run(me)
    finally:
        db.close()
        # refresh saved session cookies after run
        client.save_session(Path(cfg["session_path"]))
    return 0


def cmd_status(cfg: dict) -> int:
    db_path = Path(cfg["db_path"])
    if not db_path.exists():
        print("尚无数据库，先运行: python main.py sync")
        return 1
    db = Database(db_path, tool_root=Path(cfg["_root"]))
    try:
        st = db.stats()
        user = db.get_meta("user") or {}
        print("user:", user.get("id"), user.get("name"))
        for k, v in st.items():
            print(f"{k}: {v}")
        print("media_dir:", cfg["media_dir"])
        print("db_path:", cfg["db_path"])
        last = db.get_meta("last_sync_at")
        mode = db.get_meta("last_sync_mode")
        if last:
            import datetime as dt

            try:
                ts = int(last)
                print("last_sync_at:", dt.datetime.fromtimestamp(ts).isoformat(sep=" ", timespec="seconds"))
            except Exception:
                print("last_sync_at:", last)
        if mode:
            print("last_sync_mode:", mode)
    finally:
        db.close()
    return 0


def cmd_whoami(cfg: dict) -> int:
    client = FaniconClient(cfg)
    me = client.ensure_login()
    print(me)
    return 0


def cmd_fix_live(cfg: dict, args: argparse.Namespace) -> int:
    """把已入库的 live HLS 回放重新拉成 mp4（不重跑群聊）。"""
    if getattr(args, "workers", None):
        # fix-live 的 --workers 直接控制 ffmpeg 并发
        cfg["download"]["live_workers"] = int(args.workers)
    if getattr(args, "live_workers", None):
        cfg["download"]["live_workers"] = int(args.live_workers)

    client = FaniconClient(cfg)
    # session enough; no need full re-login if session valid
    try:
        me = client.ensure_login()
        logging.getLogger("fanicon").info("user id=%s name=%s", me.get("id"), me.get("name"))
    except ApiError as e:
        logging.getLogger("fanicon").warning("login optional for fix-live CDN: %s", e)

    db = Database(Path(cfg["db_path"]), tool_root=Path(cfg["_root"]))
    store = MediaStore(cfg, db, client.session)
    try:
        Syncer(cfg, client, db, store).fix_live_archives(force=bool(args.force))
    finally:
        db.close()
        try:
            client.save_session(Path(cfg["session_path"]))
        except Exception:
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fanicon-archive",
        description="Fanicon 个人媒体归档（仅自己的账号/已加入社区）",
    )
    p.add_argument("-c", "--config", default=None, help="config.yaml 路径")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("login", help="登录并保存 session")
    sub.add_parser("whoami", help="显示当前登录用户")
    sub.add_parser("status", help="本地库统计")

    s = sub.add_parser("sync", help="同步媒体到本地")
    s.add_argument("--timeline-only", action="store_true", help="只同步时间线+资料图")
    s.add_argument("--no-chat", action="store_true", help="不同步 talk/群聊")
    s.add_argument("--with-topics", action="store_true", help="额外同步话题板")
    s.add_argument(
        "--fanclub-id",
        action="append",
        dest="fanclub_id",
        help="只同步指定 fanclubId，可重复",
    )
    s.add_argument("--workers", type=int, default=None, help="图片并发线程数（默认 config 8）")
    s.add_argument("--live-workers", type=int, default=None, help="直播 ffmpeg 并发（默认 config 3）")
    s.add_argument(
        "--full",
        action="store_true",
        help="全量重扫历史（默认只从上次最大 id 之后增量）",
    )

    fl = sub.add_parser("fix-live", help="把 live HLS 回放用 ffmpeg 收成 mp4")
    fl.add_argument("--force", action="store_true", help="已有 mp4 也重新下载")
    fl.add_argument("--workers", type=int, default=None, help="ffmpeg 并发数（同 --live-workers）")
    fl.add_argument("--live-workers", type=int, default=None, help="ffmpeg 并发数")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_log(args.verbose)
    try:
        cfg = load_config(args.config)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2

    try:
        if args.cmd == "login":
            return cmd_login(cfg)
        if args.cmd == "whoami":
            return cmd_whoami(cfg)
        if args.cmd == "status":
            return cmd_status(cfg)
        if args.cmd == "sync":
            return cmd_sync(cfg, args)
        if args.cmd == "fix-live":
            return cmd_fix_live(cfg, args)
        parser.error(f"unknown cmd {args.cmd}")
        return 2
    except ApiError as e:
        logging.getLogger("fanicon").error("%s", e)
        print(f"错误: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
