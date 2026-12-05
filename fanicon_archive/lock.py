"""Cross-process data-directory write lock and live recording ownership helpers."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

if sys.platform.startswith("win"):
    import ctypes
    from ctypes import wintypes
    import msvcrt
else:
    import fcntl

WRITE_LOCK_NAME = ".fanicon-write.lock"
PROCESS_OWNER_TOKEN = uuid.uuid4().hex


def is_pid_alive(pid: int) -> bool:
    """Return True if a process with ``pid`` appears to be running."""
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_i <= 0:
        return False
    if sys.platform.startswith("win"):
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_i)
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            code = wintypes.DWORD(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return int(code.value) == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_i, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class WriteLockError(RuntimeError):
    """Raised when another active writer holds the data-directory write lock."""

    def __init__(
        self,
        message: str,
        *,
        holder_pid: int | None = None,
        holder_role: str = "",
        lock_path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.holder_pid = holder_pid
        self.holder_role = holder_role
        self.lock_path = lock_path


class DataDirWriteLock:
    """Non-blocking OS file lock guarding writes to a data root directory."""

    def __init__(self, root: Path, *, role: str = "cli") -> None:
        self.root = Path(root).resolve()
        self.path = self.root / WRITE_LOCK_NAME
        self.info_path = self.root / f"{WRITE_LOCK_NAME}.info"
        self.role = role
        self._fd: int | None = None

    def _read_holder_info(self) -> tuple[int | None, str]:
        try:
            data = json.loads(self.info_path.read_text(encoding="utf-8"))
            pid = data.get("pid")
            role = str(data.get("role") or "")
            return (int(pid) if pid is not None else None), role
        except Exception:
            return None, ""

    def acquire(self) -> DataDirWriteLock:
        if self._fd is not None:
            return self
        self.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if sys.platform.startswith("win"):
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            pid, role = self._read_holder_info()
            who = f"PID {pid}" if pid else "另一个写入进程"
            if role:
                who += f" ({role})"
            raise WriteLockError(
                f"数据目录写锁正被占用（{who}，锁文件：{self.path}），请等待其结束或关闭后再试。",
                holder_pid=pid,
                holder_role=role,
                lock_path=self.path,
            ) from exc

        self._fd = fd
        try:
            payload = {
                "pid": os.getpid(),
                "token": PROCESS_OWNER_TOKEN,
                "role": self.role,
                "acquired_at": int(time.time()),
            }
            self.info_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return self

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            self.info_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if sys.platform.startswith("win"):
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def __enter__(self) -> DataDirWriteLock:
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
