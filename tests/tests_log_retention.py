"""Log retention: fragments are pruned, rotation is wired, and the retention
settings survive a GUI save.

Why these assertions exist: the project has one prior bug where `save_config`
did not write a section back, so pressing "save settings" erased it. The
`logging` section is new and must not repeat that.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        FAILS.append(name)


def _tmpdir() -> Path:
    """Project-local scratch dir.

    ffmpeg and friends run at low integrity on this box and cannot write %TEMP%;
    keeping every fixture under the project root avoids permission surprises.
    """
    d = ROOT / ".testout" / f"log_{os.getpid()}_{len(FAILS)}"
    shutil.rmtree(d, ignore_errors=True)
    (d / "logs").mkdir(parents=True, exist_ok=True)
    return d


def test_fragments_are_pruned() -> None:
    print("\n[1] 198-byte stubs are deleted, real sessions are kept")
    from gui.logging_bridge import prune_session_logs

    d = _tmpdir()
    try:
        logs = d / "logs"
        (logs / "session_20261122_112759_1000.log").write_text(
            "2026-11-22 11:27:59 INFO fanicon.gui: session log file: x\n", encoding="utf-8"
        )
        (logs / "session_20261122_120047_1001.log").write_text("", encoding="utf-8")
        real = logs / "session_20261122_120912_1002.log"
        real.write_text("x" * 4096, encoding="utf-8")
        cur = logs / "session_20261122_130000_1003.log"
        cur.write_text("", encoding="utf-8")  # current is a stub but must survive

        removed = prune_session_logs(d, keep=10, current=cur)
        names = sorted(p.name for p in removed)
        check("both stubs removed", len([n for n in names if "112759" in n or "120047" in n]) == 2, str(names))
        check("real session kept", real.exists())
        check("current session never deleted", cur.exists())
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_old_sessions_capped() -> None:
    print("\n[2] beyond keep=N the oldest sessions go")
    from gui.logging_bridge import prune_session_logs

    d = _tmpdir()
    try:
        logs = d / "logs"
        made = []
        for i in range(6):
            p = logs / f"session_2026112{i}_120000_{2000 + i}.log"
            p.write_text("y" * 2048, encoding="utf-8")
            made.append(p)
        removed = prune_session_logs(d, keep=3)
        left = sorted(p.name for p in logs.glob("session_*.log"))
        check("only keep survived", len(left) == 3, str(left))
        check("removed the oldest three", len(removed) == 3, str([p.name for p in removed]))
        check("newest kept", made[5].name in left, str(left))
        check("oldest gone", not made[0].exists())
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_rotation_handler_installed() -> None:
    print("\n[3] max_mb swaps FileHandler for a rotating one")
    from gui.logging_bridge import LogEmitter, install_qt_logging

    d = _tmpdir()
    try:
        target = d / "logs" / "session_20261122_140000_9000.log"
        install_qt_logging(LogEmitter(), log_file=target, max_mb=1)
        root = logging.getLogger()
        fhs = [h for h in root.handlers if getattr(h, "_fanicon_session_file", False)]
        check("exactly one session file handler", len(fhs) == 1, str(fhs))
        check(
            "handler is rotating",
            isinstance(fhs[0], logging.handlers.RotatingFileHandler) if fhs else False,
            type(fhs[0]).__name__ if fhs else "none",
        )
        check("maxBytes is 1 MiB", getattr(fhs[0], "maxBytes", None) == 1024 * 1024, str(getattr(fhs[0], "maxBytes", None)))
        check("backupCount >= 1", getattr(fhs[0], "backupCount", 0) >= 1, str(getattr(fhs[0], "backupCount", None)))

        # max_mb=0 means "no cap": plain FileHandler, not Rotating with maxBytes=0
        other = d / "logs" / "session_20261122_140001_9001.log"
        install_qt_logging(LogEmitter(), log_file=other, max_mb=0)
        fhs2 = [h for h in root.handlers if getattr(h, "_fanicon_session_file", False)]
        check(
            "max_mb=0 disables rotation",
            bool(fhs2) and not isinstance(fhs2[0], logging.handlers.RotatingFileHandler),
            type(fhs2[0]).__name__ if fhs2 else "none",
        )
    finally:
        logging.getLogger().handlers = [h for h in logging.getLogger().handlers if not getattr(h, "_fanicon_session_file", False)]
        shutil.rmtree(d, ignore_errors=True)


def test_session_name_carries_pid() -> None:
    print("\n[4] two windows in the same second cannot share a filename")
    from gui.logging_bridge import make_session_log_path

    d = _tmpdir()
    try:
        a = make_session_log_path(d, pid=1111)
        b = make_session_log_path(d, pid=2222)
        check("names differ by pid", a.name != b.name, f"{a.name} vs {b.name}")
        check("real pid embedded by default", str(os.getpid()) in make_session_log_path(d).name)
        check("still matches the session pattern", a.name.startswith("session_") and a.suffix == ".log")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_config_roundtrip_keeps_logging() -> None:
    print("\n[5] saving settings does not erase the logging section")
    from fanicon_archive.config import load_config, save_config

    d = _tmpdir()
    try:
        cfg_file = d / "config.yaml"
        shutil.copy(ROOT / "config.example.yaml", cfg_file)
        cfg = load_config(cfg_file, root=d)
        check("logging section is normalized on load", isinstance(cfg.get("logging"), dict), repr(cfg.get("logging")))
        check("default keep_sessions", int((cfg.get("logging") or {}).get("keep_sessions") or 0) == 20, str(cfg.get("logging")))

        cfg["logging"] = {"keep_sessions": 42, "max_mb": 16}
        save_config(cfg, cfg_file)
        text = cfg_file.read_text(encoding="utf-8")
        check("written to disk", "logging:" in text and "keep_sessions: 42" in text, text[text.find("logging:") :][:60])

        again = load_config(cfg_file, root=d)
        check("survives reload", again["logging"] == {"keep_sessions": 42, "max_mb": 16}, repr(again["logging"]))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_config_clamps_bad_values() -> None:
    print("\n[6] hostile values cannot disable protection entirely")
    from fanicon_archive.config import load_config

    d = _tmpdir()
    try:
        cfg_file = d / "config.yaml"
        shutil.copy(ROOT / "config.example.yaml", cfg_file)
        cfg_file.write_text(
            cfg_file.read_text(encoding="utf-8") + "\nlogging:\n  keep_sessions: 0\n  max_mb: -5\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_file, root=d)
        check("keep_sessions clamped to >= 1", cfg["logging"]["keep_sessions"] >= 1, str(cfg["logging"]))
        check("max_mb clamped to >= 0", cfg["logging"]["max_mb"] >= 0, str(cfg["logging"]))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_qt_panel_formatter_has_date() -> None:
    print("\n[7] the on-screen panel can tell days apart")
    from gui.logging_bridge import LogEmitter, install_qt_logging

    d = _tmpdir()
    try:
        target = d / "logs" / "session_20261122_140002_9002.log"
        install_qt_logging(LogEmitter(), log_file=target)
        root = logging.getLogger()
        qt = [h for h in root.handlers if type(h).__name__ == "QtLogHandler"]
        fh = [h for h in root.handlers if getattr(h, "_fanicon_session_file", False)]
        # datefmt lives on the Formatter, not in _fmt (which is just the template)
        panel_df = (qt[0].formatter.datefmt if qt and qt[0].formatter else "") or ""
        file_df = (fh[0].formatter.datefmt if fh and fh[0].formatter else "") or ""
        check("panel datefmt includes month-day", "%m-%d" in panel_df, panel_df)
        check("file datefmt includes full date", "%Y-%m-%d" in file_df, file_df)
    finally:
        logging.getLogger().handlers = [
            h for h in logging.getLogger().handlers if not getattr(h, "_fanicon_session_file", False)
        ]
        shutil.rmtree(d, ignore_errors=True)


def main() -> int:
    test_fragments_are_pruned()
    test_old_sessions_capped()
    test_rotation_handler_installed()
    test_session_name_carries_pid()
    test_config_roundtrip_keeps_logging()
    test_config_clamps_bad_values()
    test_qt_panel_formatter_has_date()
    print(f"\n{'ALL PASS' if not FAILS else 'FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
