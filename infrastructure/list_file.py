"""How every part of the app opens a list file.

Two connections of the app can want the same list at the same time. While the last
connection to a list closes, the whole file is its own until the disk has everything, and a
connection that saves keeps the others from saving until then. On a network drive that takes
seconds when its disks were asleep or are busy. SQLite gives up after five with "database is
locked"; then a mark is not saved, or the list cannot be read, although nothing is wrong.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from contextvars import ContextVar
import os
from pathlib import Path
import sqlite3
import time
import uuid

# A disk takes about ten seconds to start, and closing a list waits for it twice.
WAIT_SECONDS = 30
# For what follows when that was not enough.
_WAIT_AGAIN_SECONDS = 1

_has_waited: ContextVar[bool] = ContextVar("has_waited", default=False)


def connect(path: str) -> sqlite3.Connection:
    return sqlite3.connect(path, timeout=_WAIT_AGAIN_SECONDS if _has_waited.get() else WAIT_SECONDS)


@contextmanager
def after(error: Exception | None) -> Iterator[None]:
    """What still has to be done after ``error``. When the list was held for the whole wait,
    nobody waits that long for it again."""
    is_held = isinstance(error, sqlite3.OperationalError) and "is locked" in str(error)
    before = _has_waited.set(is_held or _has_waited.get())
    try:
        yield
    finally:
        _has_waited.reset(before)


def open_list(path: str) -> sqlite3.Connection:
    """A connection for the review of a list, with performance pragmas.

    WAL mode is persisted in the DB file after the first write connection.
    synchronous=NORMAL is session-level (safe for local desktop use —
    survives OS crashes but not power loss mid-write, which is acceptable here).
    """
    conn = connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA cache_size = -32000")   # 32 MB page cache
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def copy_list(conn: sqlite3.Connection, target: str) -> None:
    """Copy the list of ``conn`` to ``target``: a new file, or another list. A copy that
    fails leaves no new file, and the other list as it was.

    SQLite makes it and not a copy of the file, because the newest marks stay in the
    ``-wal`` file while somebody reads the list.
    """
    if os.path.exists(target):
        _refuse_what_is_no_list(target)
        _copy(conn, target)
        return
    part = f"{target}.{uuid.uuid4().hex}.tmp"
    try:
        _copy(conn, part)
        # Left by an older list of that name, they would be taken for a part of the new one.
        # SQLite removes them, too, when it makes a list.
        for old in (f"{target}-journal", f"{target}-wal", f"{target}-shm"):
            Path(old).unlink(missing_ok=True)
        os.replace(part, target)
    finally:
        for left in (part, f"{part}-journal", f"{part}-wal", f"{part}-shm"):
            with suppress(OSError):
                Path(left).unlink(missing_ok=True)


def _refuse_what_is_no_list(path: str) -> None:
    try:
        with closing(connect(path)) as conn:
            conn.execute("PRAGMA query_only = 1")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'migration_manifest'").fetchone():
                return
    except sqlite3.OperationalError:  # it is held, or cannot be opened
        raise
    except sqlite3.DatabaseError:
        pass
    raise ValueError("target_is_no_list")


def _copy(conn: sqlite3.Connection, path: str) -> None:
    until = time.monotonic() + WAIT_SECONDS

    def stop_when_held(status: int, _left: int, _pages: int) -> None:
        # Python itself tries again without end.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= until:
            raise sqlite3.OperationalError("database is locked")

    with closing(connect(path)) as copy:
        conn.backup(copy, progress=stop_when_held)
