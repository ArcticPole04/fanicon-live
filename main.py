#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from fanicon_archive.client import ApiError, FaniconClient
from fanicon_archive.config import load_config
from fanicon_archive.db import Database
from fanicon_archive.lock import DataDirWriteLock, WriteLockError
from fanicon_archive.media import MediaStore
from fanicon_archive.sync import Syncer


def setup_log(verbose: bool = False) -> None:
    from fanicon_archive.util import RedactingFormatter

    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    # Remove only previously installed CLI handlers so foreign test/GUI handlers
    # (e.g. unittest.assertLogs, caplog, QtLogHandler) stay intact.
    for h in list(root.handlers):
        if getattr(h, "_fanicon_cli_handler", False):
            root.removeHandler(h)
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(level)
        handler.setFormatter(
            RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        handler._fanicon_cli_handler = True  # type: ignore[attr-defined]
        root.addHandler(handler)


def cmd_login(cfg: dict) -> int:
    client = FaniconClient(cfg)
    # force password / cookies login without deleting existing session before verification
    me = client.ensure_login(ignore_saved_session=True)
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
        summary = Syncer(cfg, client, db, store, full=full).run(me)
    finally:
        db.close()
        # refresh saved session cookies after run
        client.save_session(Path(cfg["session_path"]))
    if summary.get("outcome") == "partial":
        print(
            f"同步部分失败: 下载失败 {summary.get('fail', 0)} 项, "
            f"失败板块 {len(summary.get('failures') or [])} 个 — 已入库内容保留, "
            "失败媒体可用 retry-failed 重试",
            file=sys.stderr,
        )
        return 1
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


def cmd_retry_failed(cfg: dict, args: argparse.Namespace) -> int:
    """重新下载此前失败/取消的媒体（不重扫 API）。--ids 只重试指定行。"""
    raw_ids = getattr(args, "ids", None)
    media_ids: list[int] | None = None
    if raw_ids is not None:
        try:
            media_ids = [int(x) for x in str(raw_ids).replace(",", " ").split()]
            if not media_ids or any(mid <= 0 for mid in media_ids):
                raise ValueError
        except ValueError:
            print(f"错误: --ids 必须是非空的正整数列表: {raw_ids!r}", file=sys.stderr)
            return 2

    client = FaniconClient(cfg)
    # ensure_login 会保存新登录的会话。匿名重试结束时不得覆盖原会话。
    try:
        me = client.ensure_login()
        logging.getLogger("fanicon").info("user id=%s name=%s", me.get("id"), me.get("name"))
    except Exception as e:
        logging.getLogger("fanicon").warning("login optional for retry-failed CDN: %s", e)

    db = Database(Path(cfg["db_path"]), tool_root=Path(cfg["_root"]))
    store = MediaStore(cfg, db, client.session)
    try:
        res = Syncer(cfg, client, db, store).retry_failed_media(media_ids=media_ids)
    finally:
        db.close()
    print(f"retry-failed: total={res.get('total', 0)} ok={res.get('ok', 0)} fail={res.get('fail', 0)} skip={res.get('skip', 0)}")
    return 1 if int(res.get("fail") or 0) > 0 else 0


def cmd_watch(cfg: dict, args: argparse.Namespace) -> int:
    """常驻守望：轮询社区，直播一开就通知 + 录制。"""
    from fanicon_archive.live import LiveWatcher

    if getattr(args, "interval", None):
        cfg.setdefault("live", {})["poll_seconds"] = int(args.interval)
    if getattr(args, "no_record", False):
        cfg.setdefault("live", {})["auto_record"] = False
    if getattr(args, "fanclub_id", None):
        cfg["fanclub_ids"] = list(args.fanclub_id)

    client = FaniconClient(cfg)
    me = client.ensure_login()
    logging.getLogger("fanicon").info("watch as id=%s name=%s", me.get("id"), me.get("name"))

    db = Database(Path(cfg["db_path"]), tool_root=Path(cfg["_root"]))
    # A previous run that was killed mid-recording leaves rows stuck on
    # 'recording', which makes live_already_recorded() refuse the card forever.
    fixed = db.mark_live_interrupted()
    if fixed:
        logging.getLogger("fanicon").info("reconciled %s stale recording row(s)", fixed)
    watcher = LiveWatcher(cfg, client, db)
    try:
        watcher.run()
    except KeyboardInterrupt:
        logging.getLogger("fanicon").info("watch interrupted")
    finally:
        db.close()
        try:
            client.save_session(Path(cfg["session_path"]))
        except Exception:
            pass
    return 0


def cmd_record(cfg: dict, args: argparse.Namespace) -> int:
    """手动录制：给定卡片 id，或 --on-air 自动找当前在播的流；支持 --probe-only 仅预检。"""
    from fanicon_archive.live import (
        LiveError,
        LiveRecorder,
        probe_live_targets,
        refresh_live_target,
    )

    probe_only = bool(getattr(args, "probe_only", False))
    on_air = bool(getattr(args, "on_air", False))
    has_card = bool(getattr(args, "card_id", None))
    has_fc = getattr(args, "fanclub_id", None) is not None

    if has_card and not has_fc:
        print("指定 --card-id 时必须同时提供 --fanclub-id。", file=sys.stderr)
        return 2
    if not (on_air or probe_only or (has_card and has_fc)):
        print("需要 --card-id 与 --fanclub-id，或使用 --on-air / --probe-only", file=sys.stderr)
        return 2

    client = FaniconClient(cfg)
    me = client.ensure_login()
    logging.getLogger("fanicon").info("record as id=%s name=%s", me.get("id"), me.get("name"))

    targets: list[dict] = []
    if has_card and has_fc:
        try:
            targets.append(
                refresh_live_target(
                    client,
                    fanclub_id=int(args.fanclub_id),
                    card_id=str(args.card_id),
                )
            )
        except LiveError as e:
            print(f"该卡片当前不在直播中或目标刷新失败：{e}", file=sys.stderr)
            return 1
    else:
        probe_fids = [int(args.fanclub_id)] if has_fc else (cfg.get("fanclub_ids") or None)
        targets = probe_live_targets(
            client,
            fanclub_ids=probe_fids,
            page_limit=2,
        )
        if not targets:
            print("当前没有正在直播的流。")
            return 0

    if probe_only:
        now = time.time()
        print(f"预检发现 {len(targets)} 场正在直播（仅探测，未启动录制）：")
        for idx, t in enumerate(targets, 1):
            st_ts = t.get("started_at")
            if isinstance(st_ts, (int, float)) and st_ts > 0:
                mins = max(0, int((now - float(st_ts)) // 60))
                age_txt = f"已播约 {mins} 分钟"
            else:
                age_txt = "开播时间未知"
            print(
                f"  {idx}. [{t.get('fanclub_name') or t['fanclub_id']}] {t['title']} "
                f"(card={t['card_id']}, fanclub={t['fanclub_id']}, {age_txt})"
            )
        return 0

    db = Database(Path(cfg["db_path"]), tool_root=Path(cfg["_root"]))
    fixed = db.mark_live_interrupted()
    if fixed:
        logging.getLogger("fanicon").info("reconciled %s stale recording row(s)", fixed)
    try:
        recs = []
        for t in targets:
            final_t = t
            if getattr(args, "on_air", False) and callable(getattr(client, "get_card", None)):
                try:
                    final_t = refresh_live_target(
                        client,
                        fanclub_id=int(t["fanclub_id"]),
                        card_id=str(t["card_id"]),
                        fanclub_name=str(t.get("fanclub_name") or ""),
                    )
                except LiveError as e:
                    print(f"跳过已失效目标: {e}", file=sys.stderr)
                    continue
            print(f"录制中: {final_t['title']} (card {final_t['card_id']}) – Ctrl+C 停止")
            r = LiveRecorder(
                cfg,
                db,
                fanclub_id=final_t["fanclub_id"],
                card_id=final_t["card_id"],
                title=final_t["title"],
                url=final_t["url"],
            )
            r.start()
            recs.append(r)
        if not recs:
            print("未启动任何录制（目标可能均已下播或失效）。", file=sys.stderr)
            return 1
        try:
            while any(r.is_alive() for r in recs):
                for _ in range(5):
                    if not any(r.is_alive() for r in recs):
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            print("停止录制...", file=sys.stderr)
            for r in recs:
                r.stop()
    finally:
        db.close()
        try:
            client.save_session(Path(cfg["session_path"]))
        except Exception:
            pass
    return 0


def cmd_export(cfg: dict, args: argparse.Namespace) -> int:
    """导出离线 HTML 或 Markdown 归档。"""
    from fanicon_archive.exporter import ArchiveExporter, ExportOptions

    db_path = Path(cfg["db_path"])
    if not db_path.exists():
        print("尚无数据库，先运行: python main.py sync", file=sys.stderr)
        return 1
    root = Path(cfg["_root"])
    out_raw = Path(args.out)
    out_dir = out_raw if out_raw.is_absolute() else (root / out_raw).resolve()
    fids = [int(x) for x in args.fanclub_id] if getattr(args, "fanclub_id", None) else None
    opts = ExportOptions(
        out_dir=out_dir,
        fmt=args.format,
        fanclub_ids=fids,
        include_timeline=not getattr(args, "no_timeline", False),
        include_group_chat=not getattr(args, "no_chat", False),
        include_talk=not getattr(args, "no_chat", False),
        include_topic=not getattr(args, "no_chat", False),
        include_live=not getattr(args, "no_live", False),
        icon_only=bool(getattr(args, "icon_only", False)),
    )
    db = Database(db_path, tool_root=root)
    try:
        res = ArchiveExporter(db, root).export(opts)
    finally:
        db.close()
    print(
        f"导出完成 ({res['format']}): 社区={res['fanclubs']} 帖子={res['cards']} "
        f"消息={res['messages']} 直播={res['live']} 入口={res['entry']}"
    )
    return 0


def cmd_doctor(cfg: dict, args: argparse.Namespace) -> int:
    """扫描本地归档空间占用、残留临时文件与缺失记录。"""
    from fanicon_archive.doctor import (
        clean_residuals,
        export_diagnostic_report,
        mark_missing_for_retry,
        recover_cancelled_skips,
        scan_archive_health,
    )
    from fanicon_archive.errors import error_meta

    db_path = Path(cfg["db_path"])
    if not db_path.exists():
        print("尚无数据库，先运行: python main.py sync", file=sys.stderr)
        return 1
    root = Path(cfg["_root"])
    db = Database(db_path, tool_root=root)
    try:
        rep = scan_archive_health(db, cfg)
        print(f"空间统计: {len(rep.storage)} 个社区, {rep.total_files} 个文件, 总计 {rep.total_bytes} bytes")
        for st in rep.storage:
            print(
                f"  - {st.name}: files={st.file_count} total={st.total_bytes} "
                f"(img={st.image_bytes} vid={st.video_bytes} live={st.live_bytes} voice={st.voice_bytes})"
            )
        print(f"残留项: {len(rep.residuals)} ({rep.residual_bytes} bytes)")
        print(f"缺失项: {len(rep.missing)}")
        if rep.error_counts:
            parts = [f"{code}({error_meta(code)['label']})={cnt}" for code, cnt in rep.error_counts.items()]
            print(f"错误分类汇总: {', '.join(parts)}")
        if getattr(args, "clean", False) and rep.residuals:
            c_res = clean_residuals(rep.residuals, rep.media_root)
            print(f"已清理: files={c_res['removed_files']} dirs={c_res['removed_dirs']} freed={c_res['freed_bytes']}")
        if getattr(args, "mark_missing", False) and rep.missing:
            n = mark_missing_for_retry(db, [m.id for m in rep.missing])
            print(f"已标记待补拉: {n}")
        rec_dry = recover_cancelled_skips(db, dry_run=True)
        print(f"历史取消可恢复项: {rec_dry['candidates']}")
        if getattr(args, "recover_cancelled", False) and rec_dry["candidates"] > 0:
            rec_res = recover_cancelled_skips(db, dry_run=False)
            print(f"已恢复历史取消记录为待补拉: {rec_res['updated']}")
        export_diag = getattr(args, "export_diag", None)
        if export_diag is not None:
            if str(export_diag).strip():
                raw_out = Path(str(export_diag).strip())
                out_p = raw_out if raw_out.is_absolute() else (root / raw_out).resolve()
            else:
                stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
                out_p = (root / "exports" / f"diagnostic_{stamp}.json").resolve()
            written = export_diagnostic_report(db, cfg, out_p)
            print(f"已导出脱敏诊断摘要: {written}")
    finally:
        db.close()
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
    s.add_argument("--workers", type=int, default=None, help="图片并发线程数（默认 config 4）")
    s.add_argument("--live-workers", type=int, default=None, help="直播 ffmpeg 并发（默认 config 2）")
    s.add_argument(
        "--full",
        action="store_true",
        help="全量重扫历史（默认只从上次最大 id 之后增量）",
    )

    fl = sub.add_parser("fix-live", help="把 live HLS 回放用 ffmpeg 收成 mp4")
    fl.add_argument("--force", action="store_true", help="已有 mp4 也重新下载")
    fl.add_argument("--workers", type=int, default=None, help="ffmpeg 并发数（同 --live-workers）")
    fl.add_argument("--live-workers", type=int, default=None, help="ffmpeg 并发数")

    rf = sub.add_parser("retry-failed", help="重新下载失败/取消的媒体（不重扫 API）")
    rf.add_argument("--ids", default=None, help="只重试指定 media_files 行 id，逗号分隔")  # noqa: B008 - argparse default

    w = sub.add_parser("watch", help="常驻守望：直播一开就通知并录制")
    w.add_argument("--interval", type=int, default=None, help="轮询间隔秒（默认 config live.poll_seconds）")
    w.add_argument("--no-record", action="store_true", help="只通知不录制")
    w.add_argument(
        "--fanclub-id", action="append", dest="fanclub_id", help="只看指定 fanclubId，可重复"
    )

    r = sub.add_parser("record", help="手动录制指定卡片 / 当前在播流")
    r.add_argument("--card-id", default=None, help="卡片 id")
    r.add_argument("--fanclub-id", dest="fanclub_id", type=int, default=None, help="社区 id")
    r.add_argument("--on-air", action="store_true", dest="on_air", help="自动找当前正在直播的流")
    r.add_argument("--probe-only", action="store_true", dest="probe_only", help="仅预检并列出当前在播流，不启动录制")

    ex = sub.add_parser("export", help="导出离线 HTML 或 Markdown 归档")
    ex.add_argument("--format", choices=("html", "md"), default="html", help="导出格式（默认 html）")
    ex.add_argument("--out", default="./exports", help="输出目录（默认 ./exports）")
    ex.add_argument("--fanclub-id", action="append", dest="fanclub_id", help="只导出指定 fanclubId，可重复")
    ex.add_argument("--icon-only", action="store_true", help="群聊/话题板仅导出艺人或运营发言")
    ex.add_argument("--no-chat", action="store_true", help="不导出群聊/Talk/话题板")
    ex.add_argument("--no-timeline", action="store_true", help="不导出时间线")
    ex.add_argument("--no-live", action="store_true", help="不导出直播录播")

    doc = sub.add_parser("doctor", help="归档体检与空间占用分析")
    doc.add_argument("--clean", action="store_true", help="清理残留 .part/.tmp 文件与空分片目录")
    doc.add_argument("--mark-missing", action="store_true", help="将本地缺失的 ok 记录标记为待补拉")
    doc.add_argument("--recover-cancelled", action="store_true", help="将历史误标 skip 的取消记录恢复为待补拉")
    doc.add_argument(
        "--export-diag",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="导出脱敏结构化诊断摘要（支持 .json/.md，默认写入 exports/diagnostic_*.json）",
    )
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
            with DataDirWriteLock(Path(cfg["_root"]), role="cli:sync"):
                return cmd_sync(cfg, args)
        if args.cmd == "fix-live":
            with DataDirWriteLock(Path(cfg["_root"]), role="cli:fix-live"):
                return cmd_fix_live(cfg, args)
        if args.cmd == "retry-failed":
            with DataDirWriteLock(Path(cfg["_root"]), role="cli:retry-failed"):
                return cmd_retry_failed(cfg, args)
        if args.cmd == "watch":
            with DataDirWriteLock(Path(cfg["_root"]), role="cli:watch"):
                return cmd_watch(cfg, args)
        if args.cmd == "record":
            if getattr(args, "probe_only", False):
                return cmd_record(cfg, args)
            with DataDirWriteLock(Path(cfg["_root"]), role="cli:record"):
                return cmd_record(cfg, args)
        if args.cmd == "export":
            return cmd_export(cfg, args)
        if args.cmd == "doctor":
            if getattr(args, "clean", False) or getattr(args, "mark_missing", False) or getattr(args, "recover_cancelled", False):
                with DataDirWriteLock(Path(cfg["_root"]), role="cli:doctor"):
                    return cmd_doctor(cfg, args)
            return cmd_doctor(cfg, args)
        parser.error(f"unknown cmd {args.cmd}")
        return 2
    except WriteLockError as e:
        logging.getLogger("fanicon").error("%s", e)
        print(f"错误: {e}", file=sys.stderr)
        return 3
    except ApiError as e:
        logging.getLogger("fanicon").error("%s", e)
        print(f"错误: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
