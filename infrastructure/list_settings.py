"""How the user wants to see a list, stored in the list file itself.

A scan stores two ways of grouping at once, one inside the other, so changing the way
needs no new scan: ``group_id`` holds the wider groups, and scanner/look_alikes.py says
which part of such a group a file belongs to. The way in use is one value in the file.
It goes along when the list is saved under another name.
"""

from __future__ import annotations

import sqlite3

# Pictures that look almost the same.
LOOK_ALIKES = "look_alikes"
# And also the shots of one burst, and of a camera that moved a little.
LOOK_ALIKES_AND_BURSTS = "look_alikes_and_bursts"

# From strict to wide: every group of one way lies inside one group of the next.
GROUPING_WAYS = (LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS)
DEFAULT_GROUPING = LOOK_ALIKES_AND_BURSTS

# The group of a row in each way. A name from this table only, never from a request.
_GROUP_KEY = {
    LOOK_ALIKES: "COALESCE(look_alike_group_id, content_group_id, group_id)",
    LOOK_ALIKES_AND_BURSTS: "group_id",
}

# How alike a row and the Ref of its group look, in each way. A look-alike group with the
# Ref of the whole group has no number of its own, nor has a list of an older version.
_SIMILARITY = {
    LOOK_ALIKES: "COALESCE(look_alike_similarity, similarity)",
    LOOK_ALIKES_AND_BURSTS: "similarity",
}

_CREATE = """
CREATE TABLE IF NOT EXISTS list_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""


def ensure_list_settings(conn: sqlite3.Connection) -> None:
    """Add the table to a list that a version before it has written."""
    conn.execute(_CREATE)


def read_grouping(conn: sqlite3.Connection) -> str:
    """The way in use. A list without one, or with one that only a newer version
    knows, shows the default."""
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'list_settings'"
    ).fetchone()
    if has_table is None:
        return DEFAULT_GROUPING
    row = conn.execute("SELECT value FROM list_settings WHERE key = 'grouping'").fetchone()
    return row[0] if row is not None and row[0] in GROUPING_WAYS else DEFAULT_GROUPING


def write_grouping(conn: sqlite3.Connection, way: str) -> None:
    """Change the way in use; no row of the list changes."""
    if way not in GROUPING_WAYS:
        raise ValueError(f"Unknown way of grouping {way!r}. Known: {GROUPING_WAYS}")
    write_value(conn, "grouping", way)


def write_value(conn: sqlite3.Connection, key: str, value: str) -> None:
    ensure_list_settings(conn)
    conn.execute(
        "INSERT INTO list_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def group_key(way: str) -> str:
    """The SQL expression that names a row's group in this way."""
    return _GROUP_KEY[way]


def similarity_column(way: str) -> str:
    """The SQL expression for a row's similarity in this way."""
    return _SIMILARITY[way]
