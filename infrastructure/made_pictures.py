"""The small pictures of the library, in a file of their own beside it.

Everything in here is made from the photos and can be made again, so it is in no copy. A picture is
known by the SHA-256 of the file it was made from: it outlives a moved file and a library that was
made again. About 36 KB for a photo, 1.1 GB for 31,000.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from contextlib import closing, contextmanager
import io
from pathlib import Path
import shutil
import sqlite3
import time
from typing import NamedTuple

from loguru import logger
from PIL import Image

from infrastructure.app_data import app_data_root
from infrastructure.library import is_damage

_CREATE = (
    "CREATE TABLE IF NOT EXISTS picture (sha256 TEXT PRIMARY KEY, width INTEGER NOT NULL, height INTEGER NOT NULL, jpeg BLOB NOT NULL)",
    # So that the sizes of all are read without the pictures.
    "CREATE INDEX IF NOT EXISTS picture_size ON picture (sha256, width, height)",
    # Files nobody here can make a picture of, and the day that was tried last.
    "CREATE TABLE IF NOT EXISTS without (sha256 TEXT PRIMARY KEY, day INTEGER NOT NULL) WITHOUT ROWID",
)
# A drive that failed for a moment, or a new decoder on this computer.
_TRY_AGAIN_DAYS = 3
# Other programs, and Windows itself, need room on this disk too.
_ROOM_LEFT = 3 * 1024**3


class DiskFull(Exception):
    """Too little room is left on the disk for more pictures."""


class Made(NamedTuple):
    sha256: str
    jpeg: bytes


class MadePictures:
    def __init__(self, folder: Path | None = None) -> None:
        self._path = (folder or app_data_root() / "library") / "pictures.sqlite"
        self._is_ready = False

    def get(self, sha256: str) -> bytes | None:
        """Empty for a file that nobody here can make a picture of, None when it was not tried."""
        with self._open() as db:
            row = db.execute(
                "SELECT jpeg FROM picture WHERE sha256 = ? UNION ALL SELECT x'' FROM without WHERE sha256 = ? AND day > ?",
                (sha256, sha256, _today() - _TRY_AGAIN_DAYS)).fetchone()
        return row[0] if row else None

    def sizes(self) -> dict[str, tuple[int, int]]:
        """Width and height of every picture, upright."""
        with self._open() as db:
            return {sha256: (width, height) for sha256, width, height in db.execute(
                "SELECT sha256, width, height FROM picture INDEXED BY picture_size")}

    def count(self) -> int:
        with self._open() as db:
            return db.execute("SELECT count(*) FROM picture INDEXED BY picture_size").fetchone()[0]

    def without(self) -> set[str]:
        """Those that nobody here can make, and that are not due to be tried again."""
        with self._open() as db:
            return {one for one, in db.execute("SELECT sha256 FROM without WHERE day > ?", (_today() - _TRY_AGAIN_DAYS,))}

    def keep(self, pictures: Iterable[Made], impossible: Collection[str] = ()) -> None:
        """Raises :class:`DiskFull` before the disk is."""
        rows = []
        for one in pictures:
            with Image.open(io.BytesIO(one.jpeg)) as image:
                rows.append((one.sha256, *image.size, one.jpeg))
        with self._open() as db:
            if rows and shutil.disk_usage(self._path.parent).free < _ROOM_LEFT:
                raise DiskFull
            with db:
                db.executemany("INSERT OR REPLACE INTO picture VALUES (?, ?, ?, ?)", rows)
                db.executemany("DELETE FROM without WHERE sha256 = ?", [(row[0],) for row in rows])
                db.executemany("INSERT OR REPLACE INTO without VALUES (?, ?)", [(one, _today()) for one in impossible])

    def forget_others(self, wanted: Collection[str]) -> None:
        """Take away the pictures of photos that are gone."""
        with self._open() as db:
            for table in ("picture", "without"):
                old = [(one,) for one, in db.execute(f"SELECT sha256 FROM {table}") if one not in wanted]  # noqa: S608
                with db:
                    db.executemany(f"DELETE FROM {table} WHERE sha256 = ?", old)  # noqa: S608
            # Not execute(): before Python 3.12 that gives back one page and stops.
            db.executescript("PRAGMA incremental_vacuum")

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """A damaged file is thrown away: whoever finds it fails, and the next one starts a new one."""
        try:
            with closing(self._connected()) as db:
                yield db
        except sqlite3.DatabaseError as error:
            if is_damage(error):
                logger.warning("The small pictures are damaged and are made again: {}", error)
                for end in ("-wal", "-shm", ""):
                    self._path.with_name(self._path.name + end).unlink(missing_ok=True)
            self._is_ready = False  # whatever it was, the next one looks whether all is there
            raise

    def _connected(self) -> sqlite3.Connection:
        """The file is made ready once: that writes, and a page asks for a hundred pictures."""
        if self._is_ready:
            try:
                return sqlite3.connect(f"{self._path.absolute().as_uri()}?mode=rw", uri=True, timeout=10)
            except sqlite3.OperationalError as error:
                logger.warning("The file of small pictures is not there any more: {}", error)
        db = self._made_ready()
        self._is_ready = True
        return db

    def _made_ready(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path, timeout=10)
        try:
            db.execute("PRAGMA auto_vacuum = INCREMENTAL")  # counts for a new file only
            # No WAL: a picture is read by itself, and each time the two files beside it would be made and deleted.
            with db:
                for sql in _CREATE:
                    db.execute(sql)
        except BaseException:
            db.close()
            raise
        return db


def _today() -> int:
    return int(time.time() // 86400)
