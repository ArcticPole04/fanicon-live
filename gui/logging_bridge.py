from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal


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


def make_session_log_path(root: Path) -> Path:
    logs = Path(root) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return logs / f"session_{stamp}.log"


def install_qt_logging(
    emitter: LogEmitter,
    *,
    level: int = logging.INFO,
    log_file: Path | None = None,
    on_line: Callable[[str, str], None] | None = None,
) -> tuple[QtLogHandler, Path | None]:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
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
        fh = logging.FileHandler(file_path, encoding="utf-8")
        fh.setLevel(level)
        fh.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        fh._fanicon_session_file = True  # type: ignore[attr-defined]
        root.addHandler(fh)

    # also keep a simple stream for debug when launched from console
    if not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, QtLogHandler) and not getattr(h, "_fanicon_session_file", False)
        for h in root.handlers
    ):
        sh = logging.StreamHandler()
        sh.setLevel(level)
        sh.setFormatter(fmt)
        root.addHandler(sh)

    if on_line is not None:
        emitter.message.connect(on_line)
    return handler, file_path
