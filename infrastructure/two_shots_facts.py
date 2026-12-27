"""Which photos were compared as two shots, by content: a moved or renamed photo is known,
an edited one is not (scanner/two_shots.py).

Two places. A list file holds the pairs that are two shots, for the review of that list.
The app's own folder holds every answer, so that the next scan opens only new photos.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextlib import closing
import sqlite3
import time

from loguru import logger

from infrastructure.app_data import app_data_root
from scanner.two_shots import TWO_SHOTS_RECIPE

# The SHA-256 of both files, the lower one first.
Pair = tuple[str, str]

_CREATE = """
CREATE TABLE IF NOT EXISTS two_shots (
    one   TEXT NOT NULL,
    other TEXT NOT NULL,
    PRIMARY KEY (one, other)
) WITHOUT ROWID
"""

_CREATE_ANSWERS = """
CREATE TABLE IF NOT EXISTS answers (
    one       TEXT    NOT NULL,
    other     TEXT    NOT NULL,
    recipe    INTEGER NOT NULL,
    two_shots INTEGER NOT NULL,
    used      INTEGER NOT NULL,  -- the day a scan last asked for it
    PRIMARY KEY (one, other)
) WITHOUT ROWID
"""
_UNUSED_DAYS = 365


def pair_of(one: str, other: str) -> Pair:
    return (one, other) if one <= other else (other, one)


# --------------------------------------------------------------- in a list file


def write_two_shots(conn: sqlite3.Connection, pairs: Iterable[Pair]) -> None:
    conn.execute(_CREATE)
    conn.executemany("INSERT OR IGNORE INTO two_shots (one, other) VALUES (?, ?)", pairs)


def read_two_shots(conn: sqlite3.Connection) -> dict[str, frozenset[str]]:
    """For the content of each photo, that of the photos it is another shot than. Empty
    for a list of an older version."""
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'two_shots'"
    ).fetchone()
    if has_table is None:
        return {}
    found: dict[str, set[str]] = defaultdict(set)
    for one, other in conn.execute("SELECT one, other FROM two_shots"):
        found[one].add(other)
        found[other].add(one)
    return {content: frozenset(others) for content, others in found.items()}


# --------------------------------------------------------------- between scans


class TwoShotsMemory:
    """The answers of earlier scans. When its file cannot be used, a scan compares anew."""

    def __init__(self) -> None:
        self._path = app_data_root() / "two_shots.sqlite"

    def read(self) -> dict[Pair, bool]:
        try:
            with closing(self._open()) as conn, conn:
                rows = conn.execute("SELECT one, other, two_shots FROM answers").fetchall()
        except (OSError, sqlite3.Error) as error:
            logger.warning("The answers of earlier scans cannot be read: {}", error)
            return {}
        return {(one, other): bool(two) for one, other, two in rows}

    def keep(self, answers: Mapping[Pair, bool]) -> None:
        """Save new answers, and note that the ones already there were asked for."""
        today = int(time.time() // 86400)
        rows = [(*pair, TWO_SHOTS_RECIPE, int(two), today) for pair, two in answers.items()]
        try:
            with closing(self._open()) as conn, conn:
                conn.executemany("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?)", rows)
        except (OSError, sqlite3.Error) as error:
            logger.warning("The answers for the next scan cannot be saved: {}", error)

    def _open(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            return self._connected()
        except sqlite3.OperationalError:  # in use by another scan, or the disk is full
            raise
        except sqlite3.DatabaseError as error:
            logger.warning("The answers of earlier scans are damaged and start anew: {}", error)
            self._path.unlink()
            return self._connected()

    def _connected(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        try:
            conn.execute(_CREATE_ANSWERS)
            oldest = int(time.time() // 86400) - _UNUSED_DAYS
            conn.execute("DELETE FROM answers WHERE recipe <> ? OR used < ?", (TWO_SHOTS_RECIPE, oldest))
        except BaseException:
            conn.close()
            raise
        return conn
