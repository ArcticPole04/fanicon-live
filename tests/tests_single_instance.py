"""Single-instance lock: second holder must be refused, killed holder must not
wedge the app forever.

No QApplication and no network: QLockFile is pure QtCore file locking, verified
to work in a bare interpreter (probe measured `tryLock(0)` at 0.0 ms).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        FAILS.append(name)


HOLDER = r"""
import sys, time
from PySide6.QtCore import QLockFile
lock = QLockFile(sys.argv[1])
print(lock.tryLock(0), flush=True)
time.sleep(60)
"""


def test_second_instance_refused() -> None:
    print("\n[1] a second live instance is refused")
    from gui.single_instance import acquire

    tmp = Path(tempfile.mkdtemp(prefix="si_"))
    try:
        script = tmp / "holder.py"
        script.write_text(HOLDER, encoding="utf-8")
        holder = subprocess.Popen(
            [sys.executable, str(script), str(tmp / "fanicon-archive.lock")],
            stdout=subprocess.PIPE,
            text=True,
        )
        holder.stdout.readline()  # wait until the child actually holds it
        try:
            lock, info = acquire(tmp)
            check("second acquire returns no lock", lock is None, repr(lock))
            check("second acquire does not claim success", info.get("acquired") is False, repr(info))
            check("the holder pid is reported", bool(info.get("pid")), f"pid={info.get('pid')}")
            check("holder pid is not our pid", info.get("pid") != os.getpid(), repr(info))
            msg = (info.get("path") or "").endswith("fanicon-archive.lock")
            check("lock path is inside the data root", msg, str(info.get("path")))
        finally:
            holder.kill()
            holder.wait(timeout=15)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_first_instance_exclusive() -> None:
    print("\n[2] the first instance gets exactly one lock")
    from gui.single_instance import acquire

    tmp = Path(tempfile.mkdtemp(prefix="si_"))
    try:
        a, info_a = acquire(tmp)
        check("first acquire succeeds", a is not None, repr(info_a))
        try:
            b, info_b = acquire(tmp)
            # Same process, second QLockFile on the same path: measured False.
            check("same-process second acquire refused", b is None, repr(info_b))
        finally:
            if a is not None:
                a.unlock()
        c, _ = acquire(tmp)
        check("lock is reusable after unlock", c is not None)
        if c is not None:
            c.unlock()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_killed_holder_does_not_wedge() -> None:
    """The safety property that justifies using a lock file at all."""
    print("\n[3] a hard-killed holder does not block the next launch")
    from gui.single_instance import acquire

    tmp = Path(tempfile.mkdtemp(prefix="si_"))
    try:
        script = tmp / "holder.py"
        script.write_text(HOLDER, encoding="utf-8")
        holder = subprocess.Popen(
            [sys.executable, str(script), str(tmp / "fanicon-archive.lock")],
            stdout=subprocess.PIPE,
            text=True,
        )
        holder.stdout.readline()
        lock_path = tmp / "fanicon-archive.lock"
        check("lock file exists while held", lock_path.exists(), str(lock_path))

        holder.kill()  # no unlock(), file left behind on purpose
        holder.wait(timeout=15)
        check("stale lock file is still on disk", lock_path.exists(), "simulating a crash")

        t0 = time.monotonic()
        lock, info = acquire(tmp)
        took = round((time.monotonic() - t0) * 1000, 1)
        check("next launch acquires despite the crash", lock is not None, repr(info))
        check("acquisition is not a blocking wait", took < 2000, f"{took} ms")
        if lock is not None:
            lock.unlock()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_message_names_the_conflict() -> None:
    print("\n[4] the conflict text says who holds the lock")
    from gui.single_instance import conflict_message

    msg = conflict_message({"acquired": False, "path": r"C:\data\fanicon-archive.lock", "pid": 4242})
    check("mentions it is already running", "已经有一个实例" in msg, msg.splitlines()[0])
    check("names the pid", "4242" in msg)
    check("names the lock file", "fanicon-archive.lock" in msg)


def main() -> int:
    test_second_instance_refused()
    test_first_instance_exclusive()
    test_killed_holder_does_not_wedge()
    test_message_names_the_conflict()
    print(f"\n{'ALL PASS' if not FAILS else 'FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
