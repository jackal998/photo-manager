"""What scans have read of each file, so that the next scan does not read it again.

One SQLite file in the app's own folder, about 20 KB for each photo. It holds paths and two
tiny pictures of each photo, and never leaves this computer. It can be deleted at any time:
the next scan then reads everything, as the first one did. Whatever is wrong with it costs
time and nothing else.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
import hashlib
import json
import shutil
import sqlite3
import time
from typing import NamedTuple

from loguru import logger

from infrastructure.app_data import app_data_root

# What two pictures are to one another, each named by its SHA-256.
SIMILARITY = "similarity"  # how alike they look: 0 to 99
SMALL_COPIES = "small_copies"  # 1: the other is a smaller copy of the first
SAME_PIXELS = "same_pixels"  # 1: the first shows exactly what the other shows

_CREATE = (
    "CREATE TABLE IF NOT EXISTS about (recipe TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS files (
        id        INTEGER PRIMARY KEY,
        path      TEXT    NOT NULL UNIQUE,
        stamp     TEXT    NOT NULL,
        file_type TEXT    NOT NULL,
        facts     TEXT    NOT NULL,
        extract   TEXT    NOT NULL,
        proof     BLOB    NOT NULL
    )""",
    # Apart from the table above, so that noting the day does not write these again.
    "CREATE TABLE IF NOT EXISTS pictures (id INTEGER PRIMARY KEY, rgb32 BLOB, grey128 BLOB)",
    # The day a scan last asked for it.
    "CREATE TABLE IF NOT EXISTS used (id INTEGER PRIMARY KEY, day INTEGER NOT NULL)",
    *(f"""CREATE TABLE IF NOT EXISTS {table} (
        ref    TEXT    NOT NULL,
        other  TEXT    NOT NULL,
        recipe INTEGER NOT NULL,
        number INTEGER NOT NULL,
        day    INTEGER NOT NULL,
        proof  BLOB    NOT NULL,
        PRIMARY KEY (ref, other)
    ) WITHOUT ROWID""" for table in (SIMILARITY, SMALL_COPIES, SAME_PIXELS)),
    # How well two pictures fit on one another (scanner/camera_moved.py), by a hash of both.
    """CREATE TABLE IF NOT EXISTS scenes (
        pictures BLOB    PRIMARY KEY,
        recipe   INTEGER NOT NULL,
        number   REAL    NOT NULL,
        day      INTEGER NOT NULL,
        proof    BLOB    NOT NULL
    ) WITHOUT ROWID""",
    # All that stands in the notes of a video (scanner/movie_notes.py), by its SHA-256.
    """CREATE TABLE IF NOT EXISTS movie_notes (
        video  TEXT    PRIMARY KEY,
        recipe INTEGER NOT NULL,
        facts  TEXT    NOT NULL,
        day    INTEGER NOT NULL,
        proof  BLOB    NOT NULL
    ) WITHOUT ROWID""",
)
_UNUSED_DAYS = 90
# Other programs, and Windows itself, need room on this disk too.
_ROOM_LEFT = 3 * 1024**3


class ReadFile(NamedTuple):
    path: str
    stamp: str
    file_type: str
    facts: str
    extract: str
    rgb32: bytes | None
    grey128: bytes | None


class ReadFiles:
    """The memory of earlier scans. ``recipe``: how this version reads a file; what another
    one read is thrown away."""

    def __init__(self, recipe: str) -> None:
        self._path = app_data_root() / "read_files.sqlite"
        self._recipe = recipe

    def find(self, wanted: Iterable[tuple[str, str]]) -> Iterable[ReadFile]:
        """What is known of the files (path, stamp) that still have this stamp."""
        try:
            with closing(self._open()) as conn:
                self._forget_unused(conn)
                day, asked = _today(), []
                for path, stamp in wanted:
                    row = conn.execute(
                        "SELECT id, proof, path, stamp, file_type, facts, extract, rgb32, grey128"
                        " FROM files JOIN pictures USING (id) WHERE path = ? AND stamp = ?", (path, stamp)
                    ).fetchone()
                    if row is not None and row[1] == _proof(row[2:]):
                        asked.append((row[0], day))
                        yield ReadFile._make(row[2:])
                with conn:
                    conn.executemany("INSERT OR REPLACE INTO used VALUES (?, ?)", asked)
        except (OSError, sqlite3.Error) as error:
            self._give_up("What earlier scans read cannot be used", error)

    def keep(self, files: Iterable[ReadFile]) -> bool:
        """False when nothing more can be saved, so that nobody tries again."""
        try:
            if not self._has_room():
                return False
            day = _today()
            with closing(self._open()) as conn, conn:
                for one in files:
                    (number,) = conn.execute(
                        "INSERT INTO files (path, stamp, file_type, facts, extract, proof) VALUES (?, ?, ?, ?, ?, ?)"
                        " ON CONFLICT (path) DO UPDATE SET stamp = excluded.stamp, file_type = excluded.file_type,"
                        " facts = excluded.facts, extract = excluded.extract, proof = excluded.proof RETURNING id",
                        (*one[:5], _proof(one)),
                    ).fetchone()
                    conn.execute("INSERT OR REPLACE INTO pictures VALUES (?, ?, ?)", (number, *one[5:]))
                    conn.execute("INSERT OR REPLACE INTO used VALUES (?, ?)", (number, day))
        except (OSError, sqlite3.Error) as error:
            self._give_up("What this scan reads cannot be saved for the next one", error)
            return False
        return True

    def numbers(self, recipe: int, table: str = SIMILARITY) -> dict[tuple[str, str], int]:
        """What earlier scans found about two pictures (the kept one or the Ref, the other)."""
        try:
            with closing(self._open()) as conn:
                rows = conn.execute(f"SELECT ref, other, number, proof FROM {table} WHERE recipe = ?", (recipe,))  # noqa: S608
                return {
                    (ref, other): number for ref, other, number, proof in rows
                    if proof == _proof((ref, other, recipe, number))
                }
        except (OSError, sqlite3.Error) as error:
            self._give_up("The numbers of earlier scans cannot be used", error)
            return {}

    def keep_numbers(self, numbers: Mapping[tuple[str, str], int], recipe: int, table: str = SIMILARITY) -> None:
        """All that a scan asked for, also those that were known."""
        day = _today()
        try:
            if not self._has_room():
                return
            with closing(self._open()) as conn, conn:
                conn.executemany(
                    f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?, ?, ?, ?)",  # noqa: S608
                    [(*pair, recipe, number, day, _proof((*pair, recipe, number))) for pair, number in numbers.items()],
                )
                conn.execute(
                    f"DELETE FROM {table} WHERE recipe <> ? OR day < ?", (recipe, day - _UNUSED_DAYS)  # noqa: S608
                )
        except (OSError, sqlite3.Error) as error:
            self._give_up("The numbers for the next scan cannot be saved", error)

    def scenes(self, recipe: int) -> dict[bytes, float]:
        """How well pictures fit, for ``scanner.camera_moved.Answers``."""
        try:
            with closing(self._open()) as conn:
                rows = conn.execute("SELECT pictures, number, proof FROM scenes WHERE recipe = ?", (recipe,))
                return {key: number for key, number, proof in rows if proof == _proof((key, recipe, number))}
        except (OSError, sqlite3.Error) as error:
            self._give_up("The comparisons of earlier scans cannot be used", error)
            return {}

    def keep_scenes(self, numbers: Mapping[bytes, float], recipe: int, most: int) -> None:
        """All that a scan asked for, also those that were known. These are written again only
        once in a while, to note that they are still in use. Above ``most`` the oldest go: with
        two large libraries in turn, each scan would load the numbers of both."""
        day = _today()
        try:
            if not self._has_room():
                return
            with closing(self._open()) as conn, conn:
                conn.executemany(
                    "INSERT INTO scenes VALUES (?, ?, ?, ?, ?) ON CONFLICT (pictures) DO UPDATE SET"
                    " recipe = excluded.recipe, number = excluded.number, day = excluded.day, proof = excluded.proof"
                    " WHERE proof <> excluded.proof OR number <> excluded.number OR day < excluded.day - 7",
                    ((key, recipe, number, day, _proof((key, recipe, number))) for key, number in numbers.items()),
                )
                conn.execute("DELETE FROM scenes WHERE recipe <> ? OR day < ?", (recipe, day - _UNUSED_DAYS))
                conn.execute(
                    "DELETE FROM scenes WHERE pictures IN"
                    " (SELECT pictures FROM scenes ORDER BY day DESC LIMIT -1 OFFSET ?)", (most,)
                )
        except (OSError, sqlite3.Error) as error:
            self._give_up("The comparisons for the next scan cannot be saved", error)

    def _has_room(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self._path.parent).free >= _ROOM_LEFT:
            return True
        logger.warning("The disk is too full to save for the next scan what this one finds out")
        return False

    def movie_notes(self, recipe: int) -> dict[str, frozenset]:
        """What earlier scans found in the notes of videos."""
        try:
            with closing(self._open()) as conn:
                rows = conn.execute("SELECT video, facts, proof FROM movie_notes WHERE recipe = ?", (recipe,))
                return {
                    video: frozenset((kind, value) for kind, value in json.loads(facts))
                    for video, facts, proof in rows if proof == _proof((video, recipe, facts))
                }
        except (OSError, sqlite3.Error) as error:
            self._give_up("The notes of videos that earlier scans read cannot be used", error)
            return {}

    def keep_movie_notes(self, notes: Mapping[str, Iterable[tuple[str, float | str]]], recipe: int) -> None:
        """All that a scan asked for, also those that were known."""
        day = _today()
        rows = [(video, recipe, json.dumps(sorted(facts, key=repr))) for video, facts in notes.items()]
        try:
            if not self._has_room():
                return
            with closing(self._open()) as conn, conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO movie_notes VALUES (?, ?, ?, ?, ?)", [(*row, day, _proof(row)) for row in rows]
                )
                conn.execute("DELETE FROM movie_notes WHERE recipe <> ? OR day < ?", (recipe, day - _UNUSED_DAYS))
        except (OSError, sqlite3.Error) as error:
            self._give_up("The notes of videos cannot be saved for the next scan", error)

    def _forget_unused(self, conn: sqlite3.Connection) -> None:
        with conn:
            old = conn.execute("SELECT id FROM used WHERE day < ?", (_today() - _UNUSED_DAYS,)).fetchall()
            for table in ("files", "pictures", "used"):
                conn.executemany(f"DELETE FROM {table} WHERE id = ?", old)  # noqa: S608
        if old:
            # Not execute(): before Python 3.12 that gives back one page and stops.
            conn.executescript("PRAGMA incremental_vacuum")

    def _give_up(self, what: str, error: Exception) -> None:
        logger.warning("{}: {}", what, error)
        # Not when it is only in use by another scan, or the disk is full.
        if isinstance(error, sqlite3.DatabaseError) and not isinstance(error, sqlite3.OperationalError):
            try:
                self._path.unlink()  # damaged: the next scan starts a new one
            except OSError as trouble:
                logger.warning("The damaged file stays: {}", trouble)

    def _open(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connected()
        if conn is None:
            self._path.unlink()
            conn = self._connected()
        if conn is None:  # another version of the app is at work and made it again
            raise sqlite3.OperationalError("made by another version")
        return conn

    def _connected(self) -> sqlite3.Connection | None:
        """None when another recipe made the file."""
        conn = sqlite3.connect(self._path)
        try:
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")  # counts for a new file only
            with conn:
                for sql in _CREATE:
                    conn.execute(sql)
                known = conn.execute("SELECT recipe FROM about").fetchone()
                if known is None:
                    conn.execute("INSERT INTO about VALUES (?)", (self._recipe,))
        except BaseException:
            conn.close()
            raise
        if known is None or known[0] == self._recipe:
            return conn
        conn.close()
        return None


def forget(path: str) -> None:
    """The next scan reads this file: what is known of it is wrong."""
    memory = app_data_root() / "read_files.sqlite"
    if not memory.is_file():
        return
    try:
        with closing(sqlite3.connect(memory)) as conn, conn:
            conn.execute("UPDATE files SET stamp = '' WHERE path = ?", (path,))
    except (sqlite3.Error, UnicodeEncodeError) as error:
        logger.warning("The next scan will still trust what it knows of a changed file: {}", error)


def _proof(values: Iterable[object]) -> bytes:
    """A damaged disk can change a digit, and it is still a number. Nobody would notice."""
    proof = hashlib.blake2b(digest_size=8)
    for value in values:
        data = value if isinstance(value, bytes) else repr(value).encode()
        proof.update(b"%d:" % len(data))
        proof.update(data)
    return proof.digest()


def _today() -> int:
    return int(time.time() // 86400)
