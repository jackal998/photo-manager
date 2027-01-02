"""What the search model saw in each photo, in a file of its own beside the library.

The traces of a picture are numbers, and no picture can be made from them. They are known by the SHA-256 of the file, as the
small pictures are (``infrastructure/made_pictures.py``). About 9 KB for a photo, 290 MB for 31,000.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

import numpy as np

from infrastructure.made_file import MadeFile
from infrastructure.search_model import WIDTH

WHOLE, PARTS = 1, 2

_CREATE = (
    "CREATE TABLE IF NOT EXISTS about (model TEXT PRIMARY KEY) WITHOUT ROWID",
    # look: WHOLE or PARTS. vectors: the picture as a whole, then each part of it, as 16-bit numbers.
    "CREATE TABLE IF NOT EXISTS trace (sha256 TEXT PRIMARY KEY, look INTEGER NOT NULL, colours BLOB NOT NULL, vectors BLOB NOT NULL)",
    "CREATE INDEX IF NOT EXISTS trace_look ON trace (sha256, look)",
)
_ROWS = 200


class Trace(NamedTuple):
    sha256: str
    look: int
    colours: np.ndarray
    vectors: np.ndarray  # one row for the whole, and one for each part


class Traces(MadeFile):
    def __init__(self, model: str, folder: Path | None = None) -> None:
        """``model`` names the one that makes them: the traces of another cannot be compared with these, and are thrown away."""
        super().__init__(folder, "traces.sqlite", _CREATE)
        self._model = model

    def looks(self) -> dict[str, int]:
        """How closely each picture was looked at."""
        with self._open() as db:
            if db.execute("SELECT model FROM about").fetchall() != [(self._model,)]:
                with db:
                    db.execute("DELETE FROM trace")
                    db.execute("DELETE FROM about")
                    db.execute("INSERT INTO about VALUES (?)", (self._model,))
            return dict(db.execute("SELECT sha256, look FROM trace INDEXED BY trace_look"))

    def how_many_vectors(self, pictures: Iterable[str]) -> dict[str, int]:
        with self._open() as db:
            return {sha256: size // (2 * WIDTH) for one in pictures
                    for sha256, size in db.execute("SELECT sha256, length(vectors) FROM trace WHERE sha256 = ?", (one,))}

    def looked(self) -> tuple[int, int, int]:
        """Something else whenever pictures were looked at, or looked at more closely."""
        with self._open() as db:
            return db.execute("SELECT coalesce(max(rowid), 0), count(*), coalesce(sum(look), 0) FROM trace INDEXED BY trace_look").fetchone()

    def is_empty(self) -> bool:
        with self._open() as db:
            return db.execute("SELECT NOT EXISTS (SELECT 1 FROM trace)").fetchone()[0] == 1

    def keep(self, traces: Iterable[Trace]) -> None:
        rows = [(one.sha256, one.look, one.colours.astype(np.float16).tobytes(), one.vectors.astype(np.float16).tobytes()) for one in traces]
        with self._open() as db:
            self._leave_room()
            with db:
                db.executemany("INSERT OR REPLACE INTO trace VALUES (?, ?, ?, ?)", rows)

    def whole_of(self, sha256: str) -> tuple[np.ndarray, np.ndarray] | None:
        """The colours and the first row of the vectors."""
        with self._open() as db:
            row = db.execute("SELECT colours, vectors FROM trace WHERE sha256 = ? AND look = ?", (sha256, WHOLE)).fetchone()
        return (np.frombuffer(row[0], np.float16), np.frombuffer(row[1], np.float16)) if row else None

    def all(self) -> Iterator[Trace]:
        """Those of this model."""
        with self._open() as db:
            # Not as one long question: nothing could be kept until its end. One that is kept anew meanwhile may come twice.
            last = 0
            while some := db.execute(
                "SELECT rowid, sha256, look, colours, vectors FROM trace WHERE rowid > ? AND EXISTS (SELECT 1 FROM about WHERE model = ?)"
                " ORDER BY rowid LIMIT ?", (last, self._model, _ROWS)).fetchall():
                last = some[-1][0]
                for _, sha256, look, colours, vectors in some:
                    yield Trace(sha256, look, np.frombuffer(colours, np.float16), np.frombuffer(vectors, np.float16).reshape(-1, WIDTH))

    def forget_others(self, wanted: Collection[str]) -> None:
        """Take away the traces of photos that are gone."""
        with self._open() as db:
            old = [(one,) for one, in db.execute("SELECT sha256 FROM trace INDEXED BY trace_look") if one not in wanted]
            with db:
                db.executemany("DELETE FROM trace WHERE sha256 = ?", old)
            db.executescript("PRAGMA incremental_vacuum")
