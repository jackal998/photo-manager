"""How every part of the app opens a list file.

Two connections of the app can want the same list at the same time. While the last
connection to a list closes, the whole file is its own until the disk has everything, and a
connection that saves keeps the others from saving until then. On a network drive that takes
seconds when its disks were asleep or are busy. SQLite gives up after five with "database is
locked"; then a mark is not saved, or the list cannot be read, although nothing is wrong.
"""

from __future__ import annotations

import sqlite3

# A disk takes about ten seconds to start, and closing a list waits for it twice.
WAIT_SECONDS = 30


def connect(path: str) -> sqlite3.Connection:
    return sqlite3.connect(path, timeout=WAIT_SECONDS)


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
