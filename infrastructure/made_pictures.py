"""The small pictures of the library, in a file of their own beside it.

Everything in here is made from the photos and can be made again, so it is in no copy. A picture is
known by the SHA-256 of the file it was made from: it outlives a moved file and a library that was
made again. About 36 KB for a photo, 1.1 GB for 31,000. For the search by words there are also some moments of each video,
about 100 KB together.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
import io
from pathlib import Path
import time
from typing import NamedTuple

from PIL import Image

from infrastructure.made_file import MadeFile

_CREATE = (
    "CREATE TABLE IF NOT EXISTS picture (sha256 TEXT PRIMARY KEY, width INTEGER NOT NULL, height INTEGER NOT NULL, jpeg BLOB NOT NULL)",
    # So that the sizes of all are read without the pictures.
    "CREATE INDEX IF NOT EXISTS picture_size ON picture (sha256, width, height)",
    # Files nobody here can make a picture of, and the day that was tried last.
    "CREATE TABLE IF NOT EXISTS without (sha256 TEXT PRIMARY KEY, day INTEGER NOT NULL) WITHOUT ROWID",
    # Pictures from the course of a video. One that is empty: nobody here could make any on that day.
    "CREATE TABLE IF NOT EXISTS moment (sha256 TEXT NOT NULL, number INTEGER NOT NULL, day INTEGER NOT NULL, jpeg BLOB NOT NULL)",
    "CREATE INDEX IF NOT EXISTS moment_of ON moment (sha256, number, day)",
)
# A drive that failed for a moment, or a new decoder on this computer.
_TRY_AGAIN_DAYS = 3


class Made(NamedTuple):
    sha256: str
    jpeg: bytes


class MadePictures(MadeFile):
    def __init__(self, folder: Path | None = None) -> None:
        super().__init__(folder, "pictures.sqlite", _CREATE)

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
            if rows:
                self._leave_room()
            with db:
                db.executemany("INSERT OR REPLACE INTO picture VALUES (?, ?, ?, ?)", rows)
                db.executemany("DELETE FROM without WHERE sha256 = ?", [(row[0],) for row in rows])
                db.executemany("INSERT OR REPLACE INTO without VALUES (?, ?)", [(one, _today()) for one in impossible])

    def with_moments(self) -> set[str]:
        """The videos whose moments are here. Those that miss some are among them until they are due to be tried again."""
        with self._open() as db:
            return {one for one, in db.execute(
                "SELECT sha256 FROM moment INDEXED BY moment_of GROUP BY sha256 HAVING min(number) > 0 OR max(day) > ?",
                (_today() - _TRY_AGAIN_DAYS,))}

    def how_many_moments(self) -> dict[str, int]:
        """Of each video that was read for them."""
        with self._open() as db:
            return dict(db.execute("SELECT sha256, sum(number > 0) FROM moment INDEXED BY moment_of GROUP BY sha256"))

    def moments(self, sha256: str) -> list[bytes]:
        """In their order. Empty when there can be none."""
        with self._open() as db:
            return [jpeg for jpeg, in db.execute("SELECT jpeg FROM moment WHERE sha256 = ? AND number > 0 ORDER BY number", (sha256,))]

    def keep_moments(self, sha256: str, jpegs: Sequence[bytes]) -> None:
        """An empty one leaves what an earlier try brought. While any is missing, it is tried again after some days.

        Raises :class:`DiskFull` before the disk is."""
        rows = [(sha256, number, _today(), jpeg) for number, jpeg in enumerate(jpegs, 1) if jpeg]
        with self._open() as db:
            self._leave_room()
            with db:
                db.executemany("DELETE FROM moment WHERE sha256 = ? AND number = ?", [(sha256, 0), *(row[:2] for row in rows)])
                db.executemany("INSERT INTO moment VALUES (?, ?, ?, ?)", rows)
                there, = db.execute("SELECT count(*) FROM moment WHERE sha256 = ?", (sha256,)).fetchone()
                if not jpegs or there < len(jpegs):
                    db.execute("INSERT INTO moment VALUES (?, 0, ?, ?)", (sha256, _today(), b""))

    def forget_others(self, wanted: Collection[str]) -> None:
        """Take away the pictures of photos that are gone."""
        with self._open() as db:
            for table in ("picture", "without", "moment"):
                old = [(one,) for one, in db.execute(f"SELECT DISTINCT sha256 FROM {table}") if one not in wanted]  # noqa: S608
                with db:
                    db.executemany(f"DELETE FROM {table} WHERE sha256 = ?", old)  # noqa: S608
            # Not execute(): before Python 3.12 that gives back one page and stops.
            db.executescript("PRAGMA incremental_vacuum")


def _today() -> int:
    return int(time.time() // 86400)
