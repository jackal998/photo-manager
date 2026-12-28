"""The room left in the Recycle Bins while files go in.

Windows makes room in a full bin by itself: it deletes for good what lies in it longest,
which can be what the user threw away last week, or the first files of this very clearing.
So no more goes in than fits, and what others put in meanwhile is looked at again.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import time

from infrastructure.deleted_places import bin_rooms

# Asking Windows takes longer the more a bin holds, so it gets at most this part of the time.
_LOOK_EVERY_S = 5.0
_PAUSE_PER_LOOK = 20


class BinRoom:
    """The room in the bins of ``drives``. A bin whose size nobody knows takes everything."""

    def __init__(self, drives: Iterable[str]) -> None:
        self._left: dict[str, int] = {}
        self._full: set[str] = set()
        self._next_look = 0.0
        self._look(sorted(drives))

    def holds(self, bytes_by_drive: Mapping[str, int]) -> bool:
        return all(size <= self._left.get(drive, size) for drive, size in bytes_by_drive.items())

    def take(self, drive: str, size: int) -> bool:
        """Whether ``size`` more bytes fit now. After the first no, the bin takes nothing more."""
        if drive not in self._left:
            return True
        if drive not in self._full and time.monotonic() >= self._next_look:
            self._look(sorted(self._left))
        if drive in self._full or size > self._left[drive]:
            self._full.add(drive)
            return False
        self._left[drive] -= size
        return True

    def _look(self, drives: list[str]) -> None:
        started = time.monotonic()
        for drive, room in bin_rooms(drives).items():
            # Never more than was left by our own count: what went in last may not be in the
            # answer of Windows yet.
            self._left[drive] = min(room, self._left.get(drive, room))
        now = time.monotonic()
        self._next_look = now + max(_LOOK_EVERY_S, _PAUSE_PER_LOOK * (now - started))
