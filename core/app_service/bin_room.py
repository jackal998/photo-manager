"""Whether files still go where the user agreed to: into a Recycle Bin that is there, with room.

Both the simple way (cleaning.py) and Execute (execute_places.py) ask here right before each
file goes.

Windows may make room in a bin that is too full: then it deletes for good what lies in it
longest, which can be what the user threw away last week, or the first files of this very
clearing. When it does that is not known: a bin of 20 MB still held 600 MB minutes later.
So no more goes in than fits, and what others put in meanwhile is looked at again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
import time

from infrastructure.delete_service import NO_BIN_HERE
from infrastructure.deleted_places import AWAY, BIN, GONE, MISSED, DriveBin, bin_rooms, drive_bins
from infrastructure.to_bin import is_only_online

# Why a file that was to go is still there. The windows have the words for them. Only with NO_ROOM
# it helps to empty the Recycle Bin.
NO_ROOM = "no_room"  # in the Recycle Bin
ROOM_UNKNOWN = "room_unknown"  # Windows does not say how much there is
TOO_LARGE = "too_large"  # larger than the whole bin: Windows deletes it for good at once
NO_BIN = "no_bin"  # is there, or not any more, and nobody agreed to delete it for good
PLACE_CHANGED = "place_changed"  # its folder leads to another drive since the user was asked
# NO_BIN_HERE: Windows itself said so of this file, although its drive has a bin.
REASONS = (NO_ROOM, ROOM_UNKNOWN, TOO_LARGE, NO_BIN, NO_BIN_HERE, AWAY, MISSED, PLACE_CHANGED)

# Asking Windows takes longer the more a bin holds, so it gets at most this part of the time.
_LOOK_EVERY_S = 5.0
_PAUSE_PER_LOOK = 20
# So many looks in a row without an answer end it. Until then our own count goes on.
_UNANSWERED = 3
# A NAS can be busy for a moment, or has to wake up. Then it is asked once more.
_AGAIN_AFTER_S = 2.0
# So many misses in one run end the drive, also when it answered the second time: five seconds
# for each of 12,000 files are most of a day.
_MISSES = 3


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
        # Nobody can say how full they are: nothing goes in.
        self.unknown = {drive for drive in names if found.get(drive, 0) is None}

    def holds(self, bytes_by_drive: Mapping[str, int]) -> bool:
        return all(size <= self._left.get(drive, size) for drive, size in bytes_by_drive.items())

    def has_limit(self, drive: str) -> bool:
        return drive in self._left

    def is_full(self, drive: str) -> bool:
        return drive in self._full

    def why_not(self, drive: str) -> str:
        """Why it takes no more."""
        return ROOM_UNKNOWN if drive in self.unknown else NO_ROOM

    def which_fit(self, needs: Iterable[tuple[str, int]]) -> list[bool]:
        """Of these (drive, bytes), in this order, which ones fit. A large one that does not
        leaves the room to those after it."""
        left = dict(self._left)
        fits = []
        for drive, size in needs:
            fits.append(size <= left.get(drive, size))
            if fits[-1] and drive in left:
                left[drive] -= size
        return fits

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
            if self._unanswered[drive] < _UNANSWERED:
                return left
            self.unknown.add(drive)
            return 0
        return min(left, room)

    def _look(self, drives: list[str]) -> dict[str, int | None]:
        started = time.monotonic()
        found = bin_rooms(drives)
        now = time.monotonic()
        # Soon again without an answer: what others put in meanwhile is not seen.
        pause = 0 if None in found.values() else _PAUSE_PER_LOOK * (now - started)
        self._next_look = now + max(_LOOK_EVERY_S, pause)
        return found


class AgreedBins:
    """The bins of one run, as the user agreed to them. ``for_good``: the drives where he
    agreed that files are gone for good. That does not count for one that did not answer.
    ``others``: drives where nothing goes, but files lie that stay in place of a copy.

    Whether a bin is there takes about a thousandth of a second to see, so that is looked at
    for each file. How full it is can take seconds: see BinRoom."""

    def __init__(
        self, bins: Mapping[str, DriveBin], for_good: Collection[str], others: Mapping[str, DriveBin]
    ) -> None:
        self.room = BinRoom(drive for drive, found in bins.items() if found.kind == BIN and found.size is not None)
        self._kinds = {drive: found.kind for drive, found in bins.items()}
        self._holds = {drive: found.holds for drive, found in bins.items()}
        # Of a drive with a bin nobody was asked: not the answer of our page.
        self._for_good = frozenset(drive for drive in for_good if self._kinds.get(drive) == GONE)
        self._has_room: set[str] = set()
        self._over = {
            drive: found.kind for drive, found in (*others.items(), *bins.items()) if found.kind in (AWAY, MISSED)
        }
        self._misses: Counter[str] = Counter()

    def kind_of(self, drive: str) -> str:
        """BIN, NAS_BIN, or GONE where the user agreed that files are gone for good."""
        return GONE if drive in self._for_good else self._kinds[drive]

    def is_over(self, drive: str, path: str) -> str | None:
        """Why ``path`` stays, when that is known without a look. Once a bin is not there any
        more, or full, nothing goes there in this run."""
        if drive in self._over:
            return self._over[drive]
        return self.room.why_not(drive) if self.room.is_full(drive) and path not in self._has_room else None

    def is_away(self, drive: str) -> bool:
        """As far as that is known without a look."""
        return self._over.get(drive) == AWAY

    def is_too_large(self, drive: str, size: int) -> bool:
        """For the whole bin, as it was at the start."""
        holds = self._holds[drive]
        return holds is not None and size > holds

    def reason_not_there(self, drive: str) -> str | None:
        """AWAY when a file cannot be found because its drive is away; None when the drive answers."""
        return AWAY if self._bin_now(drive).kind == AWAY else None

    def reason_of_no_answer(self, drive: str) -> str:
        """For a file that nobody could look at in time. It is not tried again: the next one is."""
        self._misses[drive] += 1
        if self._misses[drive] >= _MISSES:
            self._over[drive] = AWAY
        return AWAY

    def _bin_now(self, drive: str) -> DriveBin:
        """A drive that does not answer now is not asked again in this run: each file would wait
        for it."""
        if self.is_away(drive):
            return DriveBin(AWAY)
        found = drive_bins([drive])[drive]
        if found.kind == AWAY:
            self._misses[drive] += 1
            if self._misses[drive] < _MISSES:
                time.sleep(_AGAIN_AFTER_S)
                found = drive_bins([drive])[drive]
        if found.kind == AWAY:
            self._over[drive] = AWAY
        return found

    def reason_to_stay(self, drive: str, path: str, together: Mapping[str, int]) -> str | None:
        """Asked right before ``path`` goes, after all that takes time: None when it goes where the user
        agreed to. ``together``: the bytes of the files that go with it or stay with it, and
        its own. The first of them takes the room for all."""
        if drive in self._over:
            return self._over[drive]
        needs = {one: size for one, size in together.items() if one not in self._has_room}
        # Not in `take`: after a file that has no room, that lets no other in.
        if needs and self.is_too_large(drive, sum(together.values())):
            return TOO_LARGE
        # Neither here. Or the photo goes, and its clip stays.
        if self.kind_of(drive) == BIN and any(map(stays_online, together)):
            return NO_BIN_HERE
        has_room = not needs or self.room.take(drive, sum(needs.values()))
        if has_room:
            self._has_room.update(needs)
        if drive not in self._for_good:
            found = self._bin_now(drive)  # last: the look above can take long
            if found.kind == GONE:
                self._over[drive] = NO_BIN
            elif found.kind == MISSED:  # in another list, meanwhile
                self._over[drive] = MISSED
            if drive in self._over:
                return self._over[drive]
            if found.holds is not None and together[path] > found.holds:
                return TOO_LARGE
        return None if has_room else self.room.why_not(drive)


def stays_online(path: str) -> bool:
    try:
        return is_only_online(path)
    except OSError:  # it went already, or its own delete will tell
        return False
