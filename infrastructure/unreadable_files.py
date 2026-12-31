"""The files that a scan found and could not read, kept in its list.

They are in no group and have no row in the list, so nothing marks, offers or deletes them.
The user learns here that they exist: a file that cannot be read may be broken.

Not the same as ``infrastructure/unread_files.py``: those can be read, and were not.
"""
from __future__ import annotations

from collections.abc import Iterable
import sqlite3
from typing import NamedTuple

DAMAGED = "damaged"  # it was read, and no picture came out: broken, or of a kind the app does not know
NOT_READ = "not_read"  # reading it failed: no permission, in use, gone by then, or its disk has trouble


class Unreadable(NamedTuple):
    path: str
    why: str


def write_unreadable(conn: sqlite3.Connection, files: Iterable[Unreadable]) -> None:
    """Also when there is none: then the list says so. A file that lies in two of the places
    that were searched counts once."""
    conn.execute("CREATE TABLE IF NOT EXISTS unreadable_files (path TEXT PRIMARY KEY, why TEXT NOT NULL) WITHOUT ROWID")
    conn.executemany("INSERT OR IGNORE INTO unreadable_files VALUES (?, ?)", ((_text(path), why) for path, why in files))


def count_unreadable(conn: sqlite3.Connection) -> int | None:
    """None for a list whose scan did not write them down: nobody knows how many there were."""
    if not _is_known(conn):
        return None
    return conn.execute("SELECT COUNT(*) FROM unreadable_files").fetchone()[0]


def read_unreadable(conn: sqlite3.Connection) -> list[Unreadable]:
    """In the order of their paths."""
    if not _is_known(conn):
        return []
    return [Unreadable(*row) for row in conn.execute("SELECT path, why FROM unreadable_files ORDER BY path COLLATE NOCASE")]


def _is_known(conn: sqlite3.Connection) -> bool:
    sql = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unreadable_files'"
    return conn.execute(sql).fetchone() is not None


def _text(path: str) -> str:
    """A name can hold half a character, which a database does not take."""
    return path.encode(errors="replace").decode()
