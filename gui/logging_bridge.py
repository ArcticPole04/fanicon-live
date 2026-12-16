from __future__ import annotations

import logging
import logging.handlers
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from fanicon_archive.util import RedactingFormatter

# Sessions used to pile up forever: one file per window open, never pruned.
# `session_20261122_120047.log` etc. were 198-byte stubs (window opened, no task
# run) sitting next to the real logs and making the directory unreadable.
FRAGMENT_BYTES = 512

# A real session writes ~105 KB/h (measured: 121,988 B over 70 min), so 8 MB is
# ~76 h of continuous syncing. The cap exists for "left it running for a week",
# not for normal use - do not lower it to something a busy day would trip.
DEFAULT_MAX_MB = 8
DEFAULT_BACKUP_COUNT = 3
DEFAULT_KEEP_SESSIONS = 20

_SESSION_RE = re.compile(r"^session_(\d{8}_\d{6})(?:_(\d+))?\.log$")


class LogEmitter(QObject):
    """Thread-safe log bridge: logging handler -> Qt signal -> GUI."""

    message = Signal(str, str)  # levelname, text


class QtLogHandler(logging.Handler):
    def __init__(self, emitter: LogEmitter):
        super().__init__()
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.emitter.message.emit(record.levelname, msg)
        except Exception:
            self.handleError(record)


def make_session_log_path(root: Path, *, pid: int | None = None) -> Path:
    """`logs/session_<stamp>_<pid>.log`.

    The pid is not decoration: two windows started within the same second used to
    produce the identical filename, and both handles then appended to one file.
    The single-instance lock makes that rare rather than impossible (its
    ``tryLock(0)`` is one non-atomic check), so the name carries the pid anyway.
    """
    logs = Path(root) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return logs / f"session_{stamp}_{os.getpid() if pid is None else pid}.log"


def prune_session_logs(
    root: Path,
    *,
    keep: int = DEFAULT_KEEP_SESSIONS,
    current: Path | None = None,
) -> list[Path]:
    """Delete stale session logs. Returns the paths actually removed.

    Two rules, both deterministic:
    1. A log smaller than ``FRAGMENT_BYTES`` that is not the current session was
       produced by opening a window and closing it without running a task -
       there is nothing in it but two startup lines.
    2. Beyond ``keep`` real sessions, the oldest go, so the directory stays
       scannable no matter how often the app is launched.

    ``current`` is never deleted: it is the file about to be written.
    """
    logs = Path(root) / "logs"
    if not logs.is_dir():
        return []

    cur = Path(current).resolve() if current is not None else None
    sessions: list[tuple[str, Path]] = []
    for p in logs.glob("session_*.log"):
        m = _SESSION_RE.match(p.name)
        if not m:
            continue
        sessions.append((m.group(1), p))

    def _remove_with_backups(path: Path) -> None:
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            return
        # Clean rotated backups (session_x.log.1 .. .3) alongside the parent log.
        for bak in path.parent.glob(f"{path.name}.*"):
            suffix = bak.name[len(path.name) + 1 :]
            if suffix.isdigit():
                try:
                    bak.unlink()
                    removed.append(bak)
                except OSError:
                    pass

    removed: list[Path] = []
    real: list[tuple[str, Path]] = []
    for stamp, p in sessions:
        if cur is not None and p.resolve() == cur:
            real.append((stamp, p))
            continue
        try:
            small = p.stat().st_size < FRAGMENT_BYTES
        except OSError:
            continue
        if small:
            _remove_with_backups(p)
        else:
            real.append((stamp, p))

    if keep > 0 and len(real) > keep:
        real.sort(key=lambda t: t[0])
        to_drop = len(real) - keep
        dropped = 0
        for _stamp, p in real:
            if dropped >= to_drop:
                break
            if cur is not None and p.resolve() == cur:
                continue
            _remove_with_backups(p)
            dropped += 1
    return sorted(removed)


def install_qt_logging(
    emitter: LogEmitter,
    *,
    level: int = logging.INFO,
    log_file: Path | None = None,
    on_line: Callable[[str, str], None] | None = None,
    max_mb: int = 0,
    backup_count: int = DEFAULT_BACKUP_COUNT,
) -> tuple[QtLogHandler, Path | None]:
    """Install the Qt panel handler plus (optionally) one session file.

    ``max_mb`` > 0 swaps ``FileHandler`` for ``RotatingFileHandler``, so a
    forgotten window cannot grow one file without bound. Deliberately not
    ``TimedRotatingFileHandler``: sessions are already one-per-launch, and mixing
    both schemes yields names like ``session_x.log.2026-11-23`` that nobody can
    match against the panel.
    """
    # Panel + console format carries the month-day: a watch session left running
    # overnight used to be unreadable because only the clock was shown.
    fmt = RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)

    # drop previous qt / session file handlers we own
    for h in list(root.handlers):
        if isinstance(h, QtLogHandler):
            root.removeHandler(h)
        elif getattr(h, "_fanicon_session_file", False):
            root.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

    handler = QtLogHandler(emitter)
    handler.setLevel(level)
    handler.setFormatter(fmt)
    root.addHandler(handler)

    file_path: Path | None = None
    if log_file is not None:
        file_path = Path(log_file)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_fmt = RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        if max_mb and max_mb > 0:
            fh: logging.Handler = logging.handlers.RotatingFileHandler(
                file_path,
                maxBytes=int(max_mb) * 1024 * 1024,
                backupCount=max(1, int(backup_count)),
                encoding="utf-8",
            )
        else:
            fh = logging.FileHandler(file_path, encoding="utf-8")
        fh.setLevel(level)
        fh.setFormatter(file_fmt)
        fh._fanicon_session_file = True  # type: ignore[attr-defined]
        root.addHandler(fh)

    # also keep a simple stream for debug when launched from console
    if not any(
        isinstance(h, logging.StreamHandler)
        and not isinstance(h, QtLogHandler)
        and not getattr(h, "_fanicon_session_file", False)
        for h in root.handlers
    ):
        sh = logging.StreamHandler()
        sh.setLevel(level)
        sh.setFormatter(fmt)
        root.addHandler(sh)

    if on_line is not None:
        emitter.message.connect(on_line)
    return handler, file_path
