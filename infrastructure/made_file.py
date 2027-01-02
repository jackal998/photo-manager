"""A SQLite file of things that the app made from the photos and can make again.

So it is in no copy, and a damaged one is thrown away.
"""
from __future__ import annotations

from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import shutil
import sqlite3

from loguru import logger

from infrastructure.app_data import app_data_root
from infrastructure.library import is_damage

# Other programs, and Windows itself, need room on this disk too.
ROOM_LEFT = 3 * 1024**3


class DiskFull(Exception):
    """Too little room is left on the disk for more."""


class MadeFile:
    def __init__(self, folder: Path | None, name: str, create: Collection[str]) -> None:
        self._path = (folder or app_data_root() / "library") / name
        self._create = create
        self._is_ready = False

    def _leave_room(self) -> None:
        """Raises :class:`DiskFull` before the disk is."""
        if shutil.disk_usage(self._path.parent).free < ROOM_LEFT:
            raise DiskFull

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """A damaged file is thrown away: whoever finds it fails, and the next one starts a new one."""
        try:
            with closing(self._connected()) as db:
                yield db
        except sqlite3.DatabaseError as error:
            if is_damage(error):
                logger.warning("{} is damaged and is made again: {}", self._path.name, error)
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
                logger.warning("{} is not there any more: {}", self._path.name, error)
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
                for sql in self._create:
                    db.execute(sql)
        except BaseException:
            db.close()
            raise
        return db
