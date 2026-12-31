"""The files of a list that its scan did not read, and that may have changed all the same.

Some drives do not tell of every change (``scanner/file_stamp.py``). What an earlier scan
read of such a file is good enough to group it, and not to delete it: it is read right
before (``core/app_service/read_again.py``).
"""
from __future__ import annotations

from collections.abc import Collection
import sqlite3


def write_unread(conn: sqlite3.Connection, paths: Collection[str]) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS unread_files (path TEXT PRIMARY KEY) WITHOUT ROWID")
    conn.executemany("INSERT OR IGNORE INTO unread_files VALUES (?)", [(path,) for path in paths])


def read_unread(conn: sqlite3.Connection) -> set[str]:
    """None of them in a list of an older version, whose scan read every file."""
    sql = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unread_files'"
    if conn.execute(sql).fetchone() is None:
        return set()
    return {path for (path,) in conn.execute("SELECT path FROM unread_files")}
