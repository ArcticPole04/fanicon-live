from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger("fanicon.cancel")


class CancelToken:
    """Cooperative cancel + kill tracked child processes (ffmpeg)."""

    def __init__(self) -> None:
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._procs: list[Any] = []

    def cancel(self) -> None:
        self._ev.set()
        procs: list[Any]
        with self._lock:
            procs = list(self._procs)
            self._procs.clear()
        for p in procs:
            self._kill_proc(p)
        if procs:
            log.info("cancelled: killed %s child process(es)", len(procs))

    def is_cancelled(self) -> bool:
        return self._ev.is_set()

    def wait(self, timeout: float) -> bool:
        """Sleep up to ``timeout`` seconds, waking immediately on cancel."""
        return self._ev.wait(timeout=max(0.0, float(timeout)))

    def check(self) -> None:
        if self._ev.is_set():
            raise InterruptedError("用户取消")

    def kill_child(self, proc: Any) -> None:
        """Public wrapper so other modules need not reach into ``_kill_proc``."""
        self._kill_proc(proc)

    def register(self, proc: Any) -> None:
        with self._lock:
            if self._ev.is_set():
                self._kill_proc(proc)
                raise InterruptedError("用户取消")
            self._procs.append(proc)

    def unregister(self, proc: Any) -> None:
        with self._lock:
            try:
                self._procs.remove(proc)
            except ValueError:
                pass

    @staticmethod
    def _kill_proc(proc: Any) -> None:
        try:
            if proc.poll() is not None:
                return
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except Exception:
                pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        except Exception as e:
            log.debug("kill proc: %s", e)
            try:
                time.sleep(0.05)
            except Exception:
                pass
