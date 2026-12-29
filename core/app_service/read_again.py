"""Reads files right before a delete that the scan of the list did not read.

A scan takes over what an earlier one read of a file that has not changed. On some drives a
change can go unnoticed (``scanner/file_stamp.py``). Then the list may say that a file is a
copy while it holds something by now that no other file holds, or that a file stays which
is damaged. So both are read, and compared with what the list was made from.
"""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import threading
from typing import NamedTuple

from loguru import logger

from core.app_service.deleted_files import staying_of
from infrastructure.copies_facts import open_to_read
from infrastructure.deleted_places import AWAY
from infrastructure.read_files import forget
from infrastructure.unread_files import read_unread
from scanner.hasher import ReadCancelled, compute_sha256, init_hash_worker

# Why a file stays.
FILE_CHANGED = "file_changed"
STAYING_FILE_GONE = "staying_file_gone"

# A server hands out several files at once in the time of one or two.
_READERS = 4
_AHEAD = 8

_ROWS_SQL = """
SELECT source_path, source_hash, group_id, COALESCE(look_alike_group_id, content_group_id, group_id),
       COALESCE(score, 0), COALESCE(outcome, ''), COALESCE(user_decision, '')
FROM migration_manifest
"""


class _Found(NamedTuple):
    seen: tuple[int, int, int]  # before it was read
    sha256: str


class ReadAgain:
    """For the files ``order``, which are to go in that order.

    ``stays`` names for a file the one that stays in its place, and why. None: the list says
    it. For a file of which the list does not know, it is the one of its group with the same
    bytes, or else the best that stays, if one does."""

    def __init__(
        self, list_path: str, order: Sequence[str], stays: Mapping[str, tuple[str, str]] | None = None
    ) -> None:
        self._turn = {path: at for at, path in enumerate(order)}
        self._hashes: dict[str, str] = {}
        self._stays: dict[str, str] = {}
        self._reads: dict[str, Future[_Found]] = {}
        self._coming: list[tuple[int, str]] = []
        self._stop = threading.Event()
        self._pool: ThreadPoolExecutor | None = None
        with closing(open_to_read(list_path)) as conn:
            unread = read_unread(conn)
            if not unread:
                return
            rows = {path: row for path, *row in conn.execute(_ROWS_SQL)}
        self._hashes = {path: rows[path][0] for path in unread if path in rows}
        named = staying_of(list_path, order) if stays is None else {path: kept for path, (kept, _) in stays.items()}
        self._stays = _best_that_stays(order, rows) | named
        self._coming = [(at, one) for at, path in enumerate(order) for one in self._both(path) if one in self._hashes]

    @property
    def staying(self) -> set[str]:
        """The files that stay and have to be read."""
        return {kept for kept in self._stays.values() if kept in self._hashes}

    def is_read(self, path: str) -> bool:
        """Whether a file is read before ``path`` goes, which can take minutes."""
        return any(one in self._hashes for one in self._both(path))

    def reason_to_stay(self, path: str, can_look_at: Callable[[str], bool] = lambda path: True) -> str | None:
        """None: ``path``, and the file that stays, are what the list says."""
        if not self.is_read(path):
            return None
        self._read_ahead(path, can_look_at)
        for one, reason in zip(self._both(path), (FILE_CHANGED, STAYING_FILE_GONE), strict=False):
            if one not in self._hashes:
                continue
            if not can_look_at(one):
                return AWAY
            try:
                is_same = self._read(one).result().sha256 == self._hashes[one]
            except (OSError, ValueError, ReadCancelled) as error:
                logger.warning("Cannot be read before the delete: {}", error)
                return reason if os.path.isdir(os.path.dirname(one)) else AWAY
            if not is_same:
                logger.warning("Not what the scan knew of it: {}", one)
                forget(one)  # or the next scan says the same again
                return reason
        # The other one was read meanwhile, and the one that stays perhaps long ago.
        for one, reason in zip(self._both(path), (FILE_CHANGED, STAYING_FILE_GONE), strict=False):
            if not can_look_at(one):
                return AWAY
            try:
                seen = _seen(one)
            except OSError as error:
                logger.warning("Not there any more before the delete: {}", error)
                return reason if os.path.isdir(os.path.dirname(one)) else AWAY
            if one in self._hashes and seen != self._reads[one].result().seen:
                logger.warning("Changed while it was read: {}", one)
                return reason
        return None

    def close(self) -> None:
        self._stop.set()  # nobody waits for what is still being read
        if self._pool is not None:
            self._pool.shutdown(cancel_futures=True)
            self._pool = None

    def __enter__(self) -> ReadAgain:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _both(self, path: str) -> tuple[str, ...]:
        kept = self._stays.get(path)
        return (path,) if kept is None else (path, kept)

    def _read_ahead(self, path: str, can_look_at: Callable[[str], bool]) -> None:
        start = bisect_left(self._coming, (self._turn[path], ""))
        for _, one in self._coming[start:start + _AHEAD]:
            if one not in self._reads and can_look_at(one):
                self._read(one)

    def _read(self, path: str) -> Future[_Found]:
        """A file that stays in place of many is read once."""
        if path not in self._reads:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(_READERS, initializer=init_hash_worker, initargs=(self._stop,))
            self._reads[path] = self._pool.submit(_read, path)
        return self._reads[path]


def _read(path: str) -> _Found:
    return _Found(_seen(path), compute_sha256(Path(path)))


def _seen(path: str) -> tuple[int, int, int]:
    found = os.stat(path)
    return found.st_size, found.st_mtime_ns, found.st_ino


def _best_that_stays(order: Iterable[str], rows: Mapping[str, Sequence]) -> dict[str, str]:
    going = set(order)
    groups: dict[str, list[str]] = {}
    for path, (_, group, _, _, outcome, decision) in rows.items():
        if group is not None and path not in going and not outcome and decision != "delete":
            groups.setdefault(group, []).append(path)

    def fit(path: str, kept: str) -> tuple:
        has_same_bytes = bool(rows[path][0]) and rows[kept][0] == rows[path][0]
        return has_same_bytes, rows[kept][2] == rows[path][2], rows[kept][3], kept

    return {
        path: max(groups[rows[path][1]], key=lambda kept, path=path: fit(path, kept))
        for path in going if path in rows and rows[path][1] in groups
    }
