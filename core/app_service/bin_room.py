"""The room left in the Recycle Bins while files go in.

Windows may make room in a bin that is too full: then it deletes for good what lies in it
longest, which can be what the user threw away last week, or the first files of this very
clearing. When it does that is not known: a bin of 20 MB still held 600 MB minutes later.
So no more goes in than fits, and what others put in meanwhile is looked at again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
import time

from infrastructure.deleted_places import bin_rooms

# Asking Windows takes longer the more a bin holds, so it gets at most this part of the time.
_LOOK_EVERY_S = 5.0
_PAUSE_PER_LOOK = 20
# So many looks in a row without an answer end it. Until then our own count goes on.
_UNANSWERED = 3


class BinRoom:
    """The room in the bins of ``drives``. Other drives take everything: they have no bin, or one
    of a size that nobody knows."""

    def __init__(self, drives: Iterable[str]) -> None:
        self._full: set[str] = set()
        self._unanswered: Counter[str] = Counter()
        self._next_look = 0.0
        names = sorted(drives)
        found = self._look(names)
        if late := [drive for drive in names if found.get(drive, 0) is None]:  # a busy computer
            found |= self._look(late)
        self._left = {drive: found.get(drive) or 0 for drive in names}

    def holds(self, bytes_by_drive: Mapping[str, int]) -> bool:
        return all(size <= self._left.get(drive, size) for drive, size in bytes_by_drive.items())

    def take(self, drive: str, size: int) -> bool:
        """Whether ``size`` more bytes fit now. After the first no, the bin takes nothing more."""
        if drive not in self._left:
            return True
        if drive not in self._full and time.monotonic() >= self._next_look:
            found = self._look(sorted(self._left))
            self._left = {drive: self._left_after(drive, left, found) for drive, left in self._left.items()}
        if drive in self._full or size > self._left[drive]:
            self._full.add(drive)
            return False
        self._left[drive] -= size
        return True

    def _left_after(self, drive: str, left: int, found: Mapping[str, int | None]) -> int:
        """Never more than was left by our own count: what went in last may not be in the answer
        of Windows yet."""
        room = found.get(drive, 0)  # not in the answer: the bin was turned off since
        self._unanswered[drive] = self._unanswered[drive] + 1 if room is None else 0
        if room is None:
            return left if self._unanswered[drive] < _UNANSWERED else 0
        return min(left, room)

    def _look(self, drives: list[str]) -> dict[str, int | None]:
        started = time.monotonic()
        found = bin_rooms(drives)
        now = time.monotonic()
        # Soon again without an answer: what others put in meanwhile is not seen.
        pause = 0 if None in found.values() else _PAUSE_PER_LOOK * (now - started)
        self._next_look = now + max(_LOOK_EVERY_S, pause)
        return found
