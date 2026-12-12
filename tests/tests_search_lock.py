"""Lock-invariant guard for archive search (audit P0: search lock bypass).

search.py used to iterate a bare ``db.conn.execute(...)`` cursor outside
``Database._lock``. On this CPython/sqlite3 build, interleaved cursors on one
connection do not raise, so the defect is not a reliably reproducible
ProgrammingError — it is a missing mutual-exclusion invariant: while a search
cursor was open, a sync writer on the same shared ``Database`` connection
could write between the search's cards / messages / media queries and produce
a cross-moment (inconsistent) result set.

Deterministic probe: replace ``Database._lock`` with a recording RLock and
pause the search thread mid-scan. The invariant under test is: while the scan
cursor is alive, the search thread holds the lock (owner == search thread)
and a concurrent writer is blocked instead of landing mid-scan.

Run: python tests/tests_search_lock.py
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fanicon_archive import search as search_mod
from fanicon_archive.db import Database
from fanicon_archive.search import SearchQuery, search_archive

PASS = 0
FAIL = 0
FAILED: list[str] = []


def check(cond: bool, label: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        print(f"  FAIL {label}")


class RecordingRLock:
    """Delegates to a real RLock while recording the owning thread stack."""

    def __init__(self, real: threading.RLock) -> None:
        self._real = real
        self._owners: list[int] = []

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        ok = self._real.acquire(blocking, timeout)
        if ok:
            self._owners.append(threading.get_ident())
        return ok

    def release(self) -> None:
        self._real.release()
        if self._owners:
            self._owners.pop()

    def locked(self) -> bool:
        return self._real.locked()

    def owner(self) -> int | None:
        return self._owners[-1] if self._owners else None

    def __enter__(self) -> "RecordingRLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> bool:
        self.release()
        return False


def _seed(root: Path) -> Database:
    db = Database(root / "sqlite.db", tool_root=root)
    db.upsert_fanclub(1001, "SampleClub", {"id": 1001, "name": "SampleClub"})
    for i in range(3):
        db.upsert_card(
            {
                "id": 201 + i,
                "createdAt": "2026-11-15T10:00:00.000Z",
                "body": f"target keyword card {i}",
                "user": {"name": "Artist"},
            },
            1001,
        )
    return db


def test_search_holds_lock_while_scanning() -> None:
    """While a search cursor is alive (paused mid-scan), the search thread
    must hold Database._lock and a concurrent writer must block."""
    tmp = Path(tempfile.mkdtemp(prefix="fanicon_searchlock_"))
    db = _seed(tmp)
    recording = RecordingRLock(db._lock)  # type: ignore[arg-type]
    db._lock = recording  # type: ignore[assignment]

    paused = threading.Event()
    proceed = threading.Event()
    orig_extract = search_mod.extract_card_fields
    pause_once = {"done": False}

    def pausing_extract(raw):  # type: ignore[no-untyped-def]
        fields = orig_extract(raw)
        if not pause_once["done"]:
            pause_once["done"] = True
            paused.set()
            proceed.wait(timeout=10)
        return fields

    search_mod.extract_card_fields = pausing_extract  # type: ignore[misc]

    search_errors: list[BaseException] = []
    search_hits: list = []

    def run_search() -> None:
        try:
            hits, _trunc = search_archive(db, SearchQuery(keyword="keyword", source="timeline"))
            search_hits.extend(hits)
        except BaseException as e:  # noqa: BLE001
            search_errors.append(e)

    search_thread = threading.Thread(target=run_search, daemon=True)
    search_thread.start()
    check(paused.wait(timeout=10), "search thread reached mid-scan pause")
    time.sleep(0.2)  # let any short lock take in setup fully release
    check(
        recording.owner() == search_thread.ident,
        f"search thread holds db._lock while scan cursor is alive (owner={recording.owner()}, search={search_thread.ident})",
    )

    write_errors: list[BaseException] = []

    def run_write() -> None:
        try:
            db.upsert_card(
                {
                    "id": 299,
                    "createdAt": "2026-11-16T10:00:00.000Z",
                    "body": "late arrival keyword",
                    "user": {"name": "Artist"},
                },
                1001,
            )
        except BaseException as e:  # noqa: BLE001
            write_errors.append(e)

    write_thread = threading.Thread(target=run_write, daemon=True)
    write_thread.start()
    # Probe instead of sleeping: a non-blocking acquire from this thread
    # must fail while the search thread holds the lock (RLock is per-thread,
    # and this thread is not the owner). No fixed-time wait needed.
    probe = db._lock.acquire(blocking=False)
    if probe:
        db._lock.release()
    check(probe is False, "lock probe refused while search scan is paused (lock held)")

    proceed.set()
    search_thread.join(timeout=10)
    write_thread.join(timeout=10)
    search_mod.extract_card_fields = orig_extract  # type: ignore[misc]

    check(not search_thread.is_alive(), "search thread finished")
    check(not write_thread.is_alive(), "write thread finished")
    check(not search_errors, f"search completed without error (got {search_errors!r})")
    check(not write_errors, f"writer completed without error (got {write_errors!r})")
    check(len(search_hits) == 3, f"search returned the 3 seeded hits (got {len(search_hits)})")
    rows = db.fetchall("SELECT id FROM cards WHERE id=299")
    check(len(rows) == 1, "concurrent write landed in DB after search")
    db.close()


def main() -> int:
    print("test_search_holds_lock_while_scanning")
    test_search_holds_lock_while_scanning()
    print(f"\nPASS={PASS} FAIL={FAIL}")
    if FAILED:
        print("  failed: " + "; ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
