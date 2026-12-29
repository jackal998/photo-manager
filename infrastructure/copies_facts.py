"""Which files of a list are sure copies, and of which file; stored in the list itself.

Written by the scan, which compared the two files. Later nobody has to guess the pair
from the list: two screenshots that differ in the clock look the same there.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, NamedTuple

from infrastructure.list_file import connect
from infrastructure.list_settings import write_value

SAME_FILE = "same_file"  # every byte is equal
SAME_PHOTO = "same_photo"  # the same picture, with other data around it
SMALLER = "smaller"  # a smaller or converted version of the picture
_FROM_BEST = (SAME_FILE, SAME_PHOTO, SMALLER)

# One more for each change that makes a copy harder to prove (core.services.auto_select
# ``_same_picture`` and what it asks): the simple cleanup deletes nothing that was only proven
# by an earlier one. Lists from before ratings, captions and clips counted have no number.
PROOF = 1


class Copy(NamedTuple):
    """``path`` shows what ``of`` shows. ``is_marked``: the scan marked it for delete;
    otherwise it only suggests it."""

    path: str
    of: str
    why: str
    is_marked: bool = True


_CREATE = """
CREATE TABLE IF NOT EXISTS copies (
    path      TEXT PRIMARY KEY,
    of        TEXT NOT NULL,
    why       TEXT NOT NULL,
    is_marked INTEGER NOT NULL
) WITHOUT ROWID
"""

# The copies that the user wants to keep too. A new scan takes them over.
_CREATE_KEPT = "CREATE TABLE IF NOT EXISTS kept_copies (path TEXT PRIMARY KEY) WITHOUT ROWID"

# In list_settings, as JSON: where and when the scan looked, and what became of the clearing.
_SCANNED = "scanned"
_CLEARED = "cleared"


def write_copies(
    conn: sqlite3.Connection, copies: Iterable[Copy], kept: Collection[str], folders: Collection[str] = ()
) -> None:
    """Also for a list without any copy: then it is known that it has none."""
    conn.execute(_CREATE)
    conn.executemany(
        "INSERT OR REPLACE INTO copies VALUES (?, ?, ?, ?)",
        [(one.path, one.of, one.why, int(one.is_marked)) for one in copies],
    )
    conn.execute(_CREATE_KEPT)
    conn.executemany("INSERT OR IGNORE INTO kept_copies VALUES (?)", [(path,) for path in kept])
    scanned = {"folders": list(folders), "at": datetime.now().isoformat(timespec="seconds"), "proof": PROOF}
    write_value(conn, _SCANNED, json.dumps(scanned))


def read_copies(list_path: str) -> dict[str, Copy] | None:
    """The copies by path. None for a list whose scan did not look for them."""
    with closing(open_to_read(list_path)) as conn:
        return copies_in(conn)


def copies_in(conn: sqlite3.Connection) -> dict[str, Copy] | None:
    if not has_copies(conn):
        return None
    rows = conn.execute("SELECT path, of, why, is_marked FROM copies").fetchall()
    return {row[0]: Copy._make(row) for row in rows}


def end_of_copies(path: str, copies: Mapping[str, Copy], leaving: Collection[str]) -> tuple[str, str] | None:
    """The file that stays in place of ``path``, and why: a file may be a copy of one that is
    itself a copy that goes. It is as much like it as the least of these steps says. None when
    no such file is known."""
    _, of, why, _ = copies[path]
    if of not in leaving:
        return of, why
    seen, path = {path}, of
    while path in leaving:
        if path in seen or path not in copies:
            return None
        seen.add(path)
        why = max(why, copies[path].why, key=_FROM_BEST.index)
        path = copies[path].of
    return path, why


def read_kept(list_path: Path | str) -> set[str]:
    """Empty when there is no such list, or the file is none."""
    if not Path(list_path).is_file():
        return set()
    try:
        with closing(open_to_read(str(list_path))) as conn:
            return kept_in(conn)
    except sqlite3.OperationalError:  # in use: a new list must not forget what the user kept
        raise
    except sqlite3.DatabaseError:  # the user chose another file as the place for the list
        return set()


def kept_in(conn: sqlite3.Connection) -> set[str]:
    if not _has(conn, "kept_copies"):
        return set()
    return {path for (path,) in conn.execute("SELECT path FROM kept_copies")}


def write_kept(list_path: str, paths: Collection[str], keep: bool) -> None:
    sql = "INSERT OR IGNORE INTO kept_copies VALUES (?)" if keep else "DELETE FROM kept_copies WHERE path = ?"
    with closing(connect(list_path)) as conn, conn:
        conn.execute(_CREATE_KEPT)
        conn.executemany(sql, [(path,) for path in paths])


def read_scanned(list_path: str) -> dict[str, Any]:
    """``folders`` and ``at`` of the scan that wrote the list, and ``proof``: see :data:`PROOF`."""
    with closing(open_to_read(list_path)) as conn:
        return scanned_in(conn)


def scanned_in(conn: sqlite3.Connection) -> dict[str, Any]:
    return _json_in(conn, _SCANNED) or {"folders": [], "at": None}


def read_cleared(list_path: str) -> dict[str, Any] | None:
    """What ``core.app_service.cleaning`` wrote down after its last clearing."""
    with closing(open_to_read(list_path)) as conn:
        return cleared_in(conn)


def cleared_in(conn: sqlite3.Connection) -> dict[str, Any] | None:
    return _json_in(conn, _CLEARED)


def write_cleared(list_path: str, value: dict[str, Any]) -> None:
    with closing(connect(list_path)) as conn, conn:
        write_value(conn, _CLEARED, json.dumps(value))


def _json_in(conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    if not _has(conn, "list_settings"):
        return None
    row = conn.execute("SELECT value FROM list_settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def open_to_read(list_path: str) -> sqlite3.Connection:
    """By its plain path: SQLite takes no address of a network folder (``file://nas/...``)."""
    if not Path(list_path).is_file():  # SQLite would make an empty one
        raise FileNotFoundError(list_path)
    conn = connect(list_path)
    conn.execute("PRAGMA query_only = 1")
    return conn


def has_copies(conn: sqlite3.Connection) -> bool:
    return _has(conn, "copies")


def _has(conn: sqlite3.Connection, table: str) -> bool:
    sql = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return conn.execute(sql, (table,)).fetchone() is not None
