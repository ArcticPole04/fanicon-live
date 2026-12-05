"""Single-instance guard.

Why this exists: nothing stopped two windows from running at once, and both
would then write the same ``sqlite.db``, ``config.yaml`` and ``gui_prefs.json``.
``gui/prefs.py`` does read-modify-write with no lock, so the last window to save
a theme silently discarded the other one's change.

QLockFile was chosen over QSharedMemory / QLocalServer because it needs no IPC
and writes the holder's identity into the lock file, so the conflict dialog can
name the pid instead of saying "something is already running".

Safety of the stale path was measured, not assumed: killing the holder with
``Process.kill()`` (no ``unlock()``, lock file left on disk) still lets the next
process acquire instantly, because QLockFile checks that the recorded pid is
gone. ``staleLockTime`` only matters for a holder that is alive but wedged.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("fanicon.gui")

# Name is deliberately tied to the tool, not to a pid/port: the lock belongs to
# the data directory, so "copy the folder and run a second independent copy"
# keeps working while "double-click the same icon twice" does not.
LOCK_NAME = "fanicon-archive.lock"

# A wedged-but-alive holder is far less likely than a killed one, and the killed
# case is detected immediately anyway. 30 s keeps the number small enough that a
# genuinely stuck instance does not block the user for a whole minute.
DEFAULT_STALE_MS = 30_000


def lock_path(root: Path) -> Path:
    return Path(root) / LOCK_NAME


def acquire(root: Path, *, stale_ms: int = DEFAULT_STALE_MS) -> tuple[QLockFile | None, dict[str, Any]]:
    """Become the single instance, or report who already is.

    Returns ``(lock, info)``. ``lock`` is ``None`` when another live process
    owns it; ``info`` always describes the outcome and is safe to log/show.
    """
    path = lock_path(root)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(int(stale_ms))
    if lock.tryLock(0):
        return lock, {"acquired": True, "path": str(path), "pid": os.getpid()}

    pid: int | None = None
    host = ""
    app = ""
    try:
        pid, host, app = lock.getLockInfo()
    except Exception:  # noqa: BLE001 - info is best-effort, never fatal
        pass
    return None, {
        "acquired": False,
        "path": str(path),
        "pid": pid,
        "host": host,
        "app": app,
    }


def conflict_message(info: dict[str, Any]) -> str:
    """Human text for the "already running" case."""
    pid = info.get("pid")
    host = str(info.get("host") or "")
    me = os.environ.get("COMPUTERNAME") or ""
    parts = ["Fanicon Archive 已经有一个实例在运行。", ""]
    if pid:
        parts.append(f"占用者：PID {pid}" + (f"（{host}）" if host and host != me else ""))
    parts.append(f"锁文件：{info.get('path')}")
    parts.append("")
    parts.append("请先关闭正在运行的那个窗口再启动。")
    parts.append("（如已最小化到系统托盘，请点击右下角托盘图标还原窗口。）")
    return "\n".join(parts)


def wake_server_name(root: Path) -> str:
    """Per-data-dir local IPC name so independent copies stay isolated."""
    norm = str(Path(root).resolve()).lower().encode("utf-8")
    return f"fanicon-archive-{hashlib.sha1(norm).hexdigest()[:12]}"


def try_activate_existing(root: Path, *, timeout_ms: int = 400) -> bool:
    """Ask a running instance for the same ``root`` to restore its window."""
    name = wake_server_name(root)
    sock = QLocalSocket()
    try:
        sock.connectToServer(name)
        if not sock.waitForConnected(timeout_ms):
            return False
        sock.write(b"ACTIVATE\n")
        sock.flush()
        if sock.bytesToWrite() > 0 and not sock.waitForBytesWritten(timeout_ms):
            return False
        if not sock.waitForReadyRead(timeout_ms):
            return False
        reply = bytes(sock.readAll())
        return reply.startswith(b"OK")
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            sock.disconnectFromServer()
            sock.close()
        except Exception:  # noqa: BLE001
            pass


class WakeServer(QObject):
    """Listen for secondary-launch activation requests and emit ``activated``."""

    activated = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server: QLocalServer | None = None
        self._name: str = ""

    def start(self, root: Path) -> bool:
        self.stop()
        name = wake_server_name(root)
        try:
            QLocalServer.removeServer(name)
        except Exception:  # noqa: BLE001
            pass
        srv = QLocalServer(self)
        if not srv.listen(name):
            log.debug("wake server listen failed (%s): %s", name, srv.errorString())
            srv.deleteLater()
            return False
        srv.newConnection.connect(self._on_connection)
        self._server = srv
        self._name = name
        return True

    def _on_connection(self) -> None:
        srv = self._server
        if srv is None:
            return
        while srv.hasPendingConnections():
            sock = srv.nextPendingConnection()
            if sock is None:
                continue
            try:
                if not sock.bytesAvailable():
                    sock.waitForReadyRead(200)
                data = bytes(sock.read(64))
                if data.startswith(b"ACTIVATE"):
                    sock.write(b"OK\n")
                    sock.flush()
                    sock.waitForBytesWritten(200)
                    self.activated.emit()
                    sock.disconnected.connect(sock.deleteLater)

                    def _safe_close(s=sock) -> None:
                        try:
                            s.close()
                        except RuntimeError:
                            pass

                    QTimer.singleShot(1000, _safe_close)
                    continue
            except Exception:  # noqa: BLE001
                pass
            try:
                sock.disconnectFromServer()
                sock.deleteLater()
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.close()
                srv.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        if self._name:
            try:
                QLocalServer.removeServer(self._name)
            except Exception:  # noqa: BLE001
                pass
            self._name = ""


def show_conflict(info: dict[str, Any]) -> None:
    """Tell the user without creating a QApplication.

    ``gui.app.run()`` builds the QApplication itself; instantiating a second one
    here would abort the process. So use a native message box where available and
    fall back to stderr (``run_gui.bat`` keeps the console open on error).
    """
    msg = conflict_message(info)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
                None, msg, "Fanicon Archive", 0x00000030 | 0x00040000  # MB_ICONWARNING | MB_SETFOREGROUND
            )
            return
        except Exception:  # noqa: BLE001 - console fallback below
            pass
    print(msg, file=sys.stderr)
