"""What is written in each photo, in a file of its own beside the library.

It can be read from the photos again, so it is in no copy. Known by the SHA-256 of the file, as the small pictures are
(``infrastructure/made_pictures.py``). A text stays on this computer like everything else of the library.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path
from typing import NamedTuple

from infrastructure.made_file import MadeFile

_CREATE = (
    # pictures: how many were read for it, one for a photo and every moment of a video. text: a line for each line.
    "CREATE TABLE IF NOT EXISTS written (number INTEGER PRIMARY KEY AUTOINCREMENT, sha256 TEXT UNIQUE NOT NULL,"
    " pictures INTEGER NOT NULL, text TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS written_of ON written (sha256, pictures)",
)


class Written(NamedTuple):
    sha256: str
    pictures: int
    text: str


class Letters(MadeFile):
    def __init__(self, folder: Path | None = None) -> None:
        super().__init__(folder, "letters.sqlite", _CREATE)

    def how_many_pictures(self) -> dict[str, int]:
        """Of each that was read, also of those without letters."""
        with self._open() as db:
            return dict(db.execute("SELECT sha256, pictures FROM written INDEXED BY written_of"))

    def last(self) -> int:
        """Another one whenever a text was kept."""
        with self._open() as db:
            return db.execute("SELECT coalesce(max(number), 0) FROM written").fetchone()[0]

    def keep(self, some: Iterable[Written]) -> None:
        with self._open() as db:
            self._leave_room()
            with db:
                db.executemany("INSERT OR REPLACE INTO written (sha256, pictures, text) VALUES (?, ?, ?)", some)

    def all(self) -> dict[str, str]:
        """The texts, without those that are empty."""
        with self._open() as db:
            return dict(db.execute("SELECT sha256, text FROM written WHERE text <> ''"))

    def forget_others(self, wanted: Collection[str]) -> None:
        """Take away the texts of photos that are gone."""
        with self._open() as db:
            old = [(one,) for one, in db.execute("SELECT sha256 FROM written INDEXED BY written_of") if one not in wanted]
            with db:
                db.executemany("DELETE FROM written WHERE sha256 = ?", old)
            db.executescript("PRAGMA incremental_vacuum")
