"""Where the files of one Execute go, drive by drive: what the window says before it, and what
is looked at again right before each file goes (core/app_service/bin_room.py)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
import os
from typing import Any, Protocol

from core.app_service.bin_room import NO_BIN, NO_ROOM, PLACE_CHANGED, ROOM_UNKNOWN, TOO_LARGE, AgreedBins, stays_online
from core.app_service.live_clips import ClipsOfExecute
from infrastructure.deleted_places import AWAY, GONE, MISSED, RealDrives, bin_has_missed


class Places(Protocol):
    """Whether a file goes where the user agreed to. Each answer is a reason to stay, or None.
    Asked of each file in this order. The first three can also be asked of a file that stays in
    place of a copy."""

    def can_look_at(self, path: str) -> bool:
        """Its drive was asked, and is not away as far as that is known."""

    def reason_not_there(self, path: str) -> str | None:
        """``path`` cannot be found: None when that is not because its drive is away."""

    def reason_known(self, path: str) -> str | None:
        """When no look at a drive is needed for it."""

    def last_look(self, path: str) -> str | None:
        """Nothing slow may be done between this and the delete of ``path``."""

    def kind_of(self, path: str) -> str:
        """Of a file that may go, where: as :meth:`AgreedBins.kind_of`."""

    def has_missed_the_bin(self, path: str) -> None:
        """``path`` was to go to the bin, and is gone for good."""


class PlacesOfExecute:
    """The places of the files ``order``, asked for in that order.

    ``size_of`` is asked only about files whose bin has a known size. ``originals``: the files
    that stay in place of copies among them, as far as their drives may be asked."""

    def __init__(
        self,
        order: Collection[str],
        real: RealDrives,
        clips: ClipsOfExecute,
        size_of: Callable[[str], int],
        for_good: Collection[str] = (),
        originals: Collection[str] = (),
    ) -> None:
        self._clips = clips
        self._real = real
        self._drives = {path: real.of(path) for path in order}
        self._bins = {drive: real.bins[drive] for drive in set(self._drives.values())}
        self._all = {path: real.of(path) for path in originals} | self._drives
        self._agreed = AgreedBins(self._bins, for_good, {drive: real.bins[drive] for drive in set(self._all.values())})
        # What stays from the start. The rest goes, unless something changes meanwhile.
        self.staying = self._without_room(size_of)
        for path, drive in self._drives.items():
            if self._bins[drive].kind in (AWAY, MISSED):
                self.staying[path] = self._bins[drive].kind
            elif self._bins[drive].kind == GONE and drive not in for_good:
                self.staying[path] = NO_BIN

    def _without_room(self, size_of: Callable[[str], int]) -> dict[str, str]:
        room = self._agreed.room
        units: dict[tuple[str, ...], str] = {}
        for path, drive in self._drives.items():
            if room.has_limit(drive):
                units[tuple(self._clips.together(path))] = drive
        needs = [(drive, sum(map(size_of, unit))) for unit, drive in units.items()]
        return {
            path: TOO_LARGE if self._agreed.is_too_large(*need) else room.why_not(need[0])
            for unit, need, is_in in zip(units, needs, room.which_fit(needs), strict=True)
            if not is_in
            for path in unit
        }

    def reason_known(self, path: str) -> str | None:
        return self.staying.get(path) or self._agreed.is_over(self._drives[path], path)

    def can_look_at(self, path: str) -> bool:
        return path in self._all and not self._agreed.is_away(self._all[path])

    def reason_not_there(self, path: str) -> str | None:
        return self._agreed.reason_not_there(self._all[path])

    def kind_of(self, path: str) -> str:
        return self._agreed.kind_of(self._drives[path])

    def has_missed_the_bin(self, path: str) -> None:
        bin_has_missed(self._drives[path])

    def last_look(self, path: str) -> str | None:
        together = {one: size_on_disk(one) for one in self._clips.together(path)}
        drive = self._drives[path]
        return self._agreed.reason_to_stay(drive, path, together) or reason_of_another_place(self._real, path, self._agreed)

    def as_question(self, listed: Mapping[str, int]) -> dict[str, dict[str, Any]]:
        """What the window says of each drive. ``listed``: the sizes in the list."""
        rows = {
            drive: {"kind": found.kind, "files": 0, "bytes": 0, "waiting_files": 0, "waiting_bytes": 0,
                    "large_files": 0, "large_bytes": 0,
                    "is_known": drive not in self._agreed.room.unknown}
            for drive, found in self._bins.items()
        }
        for path, drive in self._drives.items():
            part = {NO_ROOM: "waiting_", ROOM_UNKNOWN: "waiting_", TOO_LARGE: "large_"}.get(self.staying.get(path), "")
            rows[drive][f"{part}files"] += 1
            rows[drive][f"{part}bytes"] += listed.get(path, 0)
        return rows


def reason_of_another_place(real: RealDrives, path: str, agreed: AgreedBins) -> str | None:
    """Why ``path`` stays when its folder does not lead any more to the drive that the user agreed to."""
    drive, now = real.of(path), real.now(path)
    if now is None:
        return agreed.reason_of_no_answer(drive)
    return None if now == drive else agreed.reason_not_there(drive) or PLACE_CHANGED


def size_on_disk(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:  # it is not there: it takes no room
        return 0


def size_for_bin(path: str) -> int:
    """What ``path`` will take of the room in the bin."""
    return 0 if stays_online(path) else size_on_disk(path)
