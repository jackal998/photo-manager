"""Clearing the sure copies of a list in one go: the simple way through the app.

Only files that the scan has proven to be a copy take part (infrastructure/copies_facts.py),
each with the file that stays in its place. A mark the user set in the full view is not
one of them, and a copy goes only while the other file is still there.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import threading
from typing import Any

from core.app_service.bin_room import NO_ROOM, REASONS, ROOM_UNKNOWN, AgreedBins
from core.app_service.execute_places import reason_of_another_place, size_on_disk
from core.app_service.gc_pause import no_garbage_collection
from core.app_service.path_safety import without_foreign_shares
from core.app_service.review_service import set_decisions
from core.models import PhotoRecord
from infrastructure.app_data import app_data_root
from infrastructure.copies_facts import (
    PROOF,
    Copy,
    end_of_copies,
    open_to_read,
    read_cleared,
    read_copies,
    read_kept,
    read_scanned,
    write_cleared,
    write_kept,
)
from infrastructure.deleted_places import (
    AWAY,
    BIN,
    GONE,
    MISSED,
    DriveBin,
    RealDrives,
    bin_has_missed,
    bins_used,
    drive_of,
    one_name,
)
from infrastructure.list_settings import DEFAULT_GROUPING
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository
from scanner.hasher import compute_sha256
from scanner.media import is_video

# Why a file that was to go is still there, with those of bin_room.py. The window has the words
# for them.
STAYING_FILE_GONE = "staying_file_gone"
FILE_CHANGED = "file_changed"
ALREADY_GONE = "already_gone"
NOT_ALLOWED = "not_allowed"
STOPPED = "stopped"
INTERRUPTED = "interrupted"  # the app was closed in the middle
DECIDED = "decided"  # by the user, while it was clearing
NO_RECORD = "no_record"  # in core/app_service/deleted_files.py
LIST_CHANGED = "list_changed"
# These need a new scan. Until then the file is not offered again.
_FINAL = frozenset({STAYING_FILE_GONE, FILE_CHANGED, ALREADY_GONE})


def own_list() -> str:
    """The one place for the list of the simple way: the user is not asked for one."""
    return str(app_data_root() / "cleaning.sqlite")


@dataclass(frozen=True)
class Pair:
    """A copy and the file that stays in its place."""

    copy: PhotoRecord
    stays: PhotoRecord
    why: str
    is_kept: bool = False
    # The videos of a Live Photo, when its photo is ``copy``: they go and stay with it.
    clips: tuple[Pair, ...] = ()

    @property
    def with_clips(self) -> tuple[Pair, ...]:
        return (self, *self.clips)


# ------------------------------------------------------------------ which files


@no_garbage_collection()
def find(list_path: str) -> tuple[list[Pair], list[PhotoRecord]] | None:
    """The pairs, and all files of the list that are in a group. None for a list whose scan
    did not look for copies, or asked for less proof than the scan does now.

    A copy that the scan only suggests is no step between two files either: what is proven
    to be equal to it is not proven to be equal to the file it seems to be a copy of.

    Always in the wide way of grouping: a stricter one can leave a copy alone, away from
    the file that stays."""
    copies = read_copies(list_path)
    if copies is None or read_scanned(list_path).get("proof") != PROOF:
        return None
    records = list(ManifestRepository().load(list_path, DEFAULT_GROUPING))
    done = set((read_cleared(list_path) or {}).get("refused", ()))
    copies = {path: copy for path, copy in copies.items() if copy.is_marked and path not in done}
    here = {record.file_path: record for record in records}
    going = {path for path in copies if path in here and _is_leaving(here[path])}
    kept = read_kept(list_path)
    pairs = _pairs(here, copies, kept, going)
    leaving = {pair.copy.file_path for pair in pairs if not pair.is_kept}
    if clips := _clips_of_staying_photos(list_path, leaving):
        pairs = _pairs(here, copies, kept, going - clips)
    return _clips_with_photos(pairs), records


def _pairs(
    here: dict[str, PhotoRecord], copies: dict[str, Copy], kept: Collection[str], going: set[str]
) -> list[Pair]:
    found = []
    for path in copies:
        is_kept = path in kept and path in here
        if path not in going and not is_kept:
            continue
        end = end_of_copies(path, copies, going)
        stays = here.get(end[0]) if end else None
        if stays is not None and not _is_leaving(stays):
            found.append(Pair(here[path], stays, end[1], is_kept))
    return found


def _is_leaving(record: PhotoRecord) -> bool:
    """The mark of the scan: one that the user took away, or a lock, stands."""
    return record.user_decision == "delete" and not record.is_locked


def _clips_of_staying_photos(list_path: str, leaving: set[str]) -> set[str]:
    """Those of ``leaving`` that are clips of a photo beside them that stays (R-REVIEW-7)."""
    if not any(is_video(path) for path in leaving):
        return set()
    sql = "SELECT source_path, content_identifier FROM migration_manifest " \
          "WHERE content_identifier != '' AND outcome != 'deleted'"
    with closing(open_to_read(list_path)) as conn:
        live = [(path, (one, os.path.normcase(os.path.dirname(path)))) for path, one in conn.execute(sql)]
    staying = {capture for path, capture in live if path not in leaving and not is_video(path)}
    return {path for path, capture in live if path in leaving and is_video(path) and capture in staying}


def _clips_with_photos(pairs: list[Pair]) -> list[Pair]:
    clips: dict[tuple, list[Pair]] = defaultdict(list)
    photos: dict[tuple, Pair] = {}
    for pair in pairs:
        live = _live_photo(pair)
        if live is None:
            continue
        if is_video(pair.copy.file_path):
            clips[live].append(pair)
        else:
            photos.setdefault(live, pair)
    together = {pair.copy.file_path for live in photos for pair in clips[live]}
    return [
        replace(pair, clips=tuple(clips[live])) if (live := _live_photo(pair)) and photos.get(live) is pair else pair
        for pair in pairs
        if pair.copy.file_path not in together
    ]


def _live_photo(pair: Pair) -> tuple | None:
    """The same for a photo and its clip in one folder, both kept or both not."""
    copy = pair.copy
    return (copy.content_identifier, copy.folder_path, pair.is_kept) if copy.content_identifier else None


def _units(pairs: list[Pair]) -> list[list[Pair]]:
    """What goes or stays as one: two photos of one Live Photo (a HEIC and a JPG) share a clip,
    which must not go while one of them stays."""
    units: dict[Any, list[Pair]] = defaultdict(list)
    for pair in pairs:
        units[_live_photo(pair) or pair.copy.file_path].append(pair)
    return list(units.values())


# ------------------------------------------------------------------ what is shown


def _paths_of(pairs: list[Pair]) -> list[str]:
    return [one.copy.file_path for pair in pairs for one in pair.with_clips]


def _for_the_bins(pairs: list[Pair], real: RealDrives) -> tuple[list[Pair], dict[str, str], dict[str, DriveBin]]:
    """Without those larger than the Recycle Bin of their drive, which Windows would delete
    for good; the drive of each file; and the bin of each drive."""
    drives = {path: real.of(path) for path in _paths_of(pairs)}
    bins = {drive: real.bins[drive] for drive in sorted(set(drives.values()))}

    def fits(unit: list[Pair]) -> bool:
        found = bins[drives[unit[0].copy.file_path]]
        needs = sum(_size(one.copy) for pair in unit for one in pair.with_clips)
        return found.kind != BIN or found.holds is None or needs <= found.holds

    fitting = {pair.copy.file_path for unit in _units(pairs) if fits(unit) for pair in unit}
    return [pair for pair in pairs if pair.copy.file_path in fitting], drives, bins


def overview(list_path: str) -> dict[str, Any] | None:
    """All that the window needs. It adds up the numbers itself, so that they follow
    "keep this one too" at once. None as in :func:`find`."""
    found = find(list_path)
    if found is None:
        return None
    pairs, records = found
    pairs, drive_of_file, bins = _for_the_bins(pairs, RealDrives(_paths_of(pairs)))
    unit_of = {pair.copy.file_path: at for at, unit in enumerate(_units(pairs)) if len(unit) > 1 for pair in unit}
    copies = {one.copy.file_path for pair in pairs for one in pair.with_clips}
    suggested = {path for path, copy in (read_copies(list_path) or {}).items() if not copy.is_marked}
    not_proven = {r.file_path for r in records if r.file_path in suggested and not _is_leaving(r)}
    counted = copies | not_proven
    groups: dict[int, list[PhotoRecord]] = defaultdict(list)
    for record in records:
        if record.file_path not in counted and not _is_leaving(record) and not is_video(record.file_path):
            groups[record.group_number].append(record)
    alike = [photo for photos in groups.values() if len(photos) > 1 for photo in photos]
    unsure = sum(photo.action == "EXACT" and photo.match_confidence == "low" for photo in alike)
    return {
        "list_path": list_path,
        # Of all files that a clearing looks at: only there may it do so.
        "folders": sorted(
            {
                os.path.dirname(file.file_path)
                for pair in pairs for one in pair.with_clips for file in (one.copy, one.stays)
            }
        ),
        "scanned": read_scanned(list_path),
        **_counts(list_path),
        "alike": len(alike) - unsure,
        "unsure": unsure,
        "not_proven": len(not_proven),
        "other_marks": sum(_is_leaving(r) and r.file_path not in copies for r in records),
        "pairs": [
            _shown(pair, drive_of_file[pair.copy.file_path], unit_of.get(pair.copy.file_path)) for pair in pairs
        ],
        "drives": {drive: {"kind": found.kind, "size": found.holds} for drive, found in bins.items()},
        "last": last_cleared(list_path),
    }


def last_cleared(list_path: str) -> dict[str, Any] | None:
    """What became of the last clearing, also when the app was closed in the middle of it: then
    what it wrote down at its start is still there, and the list says which of the files went."""
    last = read_cleared(list_path)
    if last is None or "going" not in last:
        return last
    going: dict[str, int] = last.pop("going")
    drives: dict[str, str] = last.pop("drives", {})
    places = {one_name(drive): place for drive, place in last["places"].items()}
    with closing(open_to_read(list_path)) as conn:
        rows = conn.execute("SELECT source_path FROM migration_manifest WHERE outcome = 'deleted'")
        gone = going.keys() & {path for (path,) in rows}
    for path in gone:
        places[one_name(drives.get(path) or drive_of(path))]["bytes"] += going[path]
    left = {reason: files for reason, files in last["left"].items() if reason != STOPPED}
    if len(going) > len(gone):
        left[INTERRUPTED] = len(going) - len(gone)
    return last | {
        "files": len(gone), "bytes": sum(going[path] for path in gone), "places": places, "left": left,
        "interrupted": True,
    }


def _counts(list_path: str) -> dict[str, int]:
    sql = "SELECT COUNT(*), COALESCE(SUM(outcome = 'deleted'), 0) FROM migration_manifest"
    with closing(open_to_read(list_path)) as conn:
        looked_at, deleted = conn.execute(sql).fetchone()
    return {"looked_at": looked_at, "deleted": deleted}


def _shown(pair: Pair, drive: str, unit: int | None) -> dict[str, Any]:
    return {
        "copy": _file(pair.copy),
        "stays": _file(pair.stays),
        "why": pair.why,
        "kept": pair.is_kept,
        "drive": drive,
        "clips": [_size(clip.copy) for clip in pair.clips],
        # The same number: they go or stay together.
        "unit": unit,
    }


def _file(record: PhotoRecord) -> dict[str, Any]:
    return {
        "path": record.file_path,
        "bytes": _size(record),
        "width": record.pixel_width,
        "height": record.pixel_height,
        "date": record.shot_date.date().isoformat() if record.shot_date else None,
        "video": is_video(record.file_path),
    }


def _size(record: PhotoRecord) -> int:
    return record.file_size_bytes or 0


# --------------------------------------------------------------- keep this one too


def keep_too(list_path: str, path: str, keep: bool) -> None:
    """Keep the copy ``path`` as well, or take that back; the clip of a Live Photo with it.

    A lock says the same in the full view."""
    pairs, _ = find(list_path) or ([], [])
    pair = next((one for one in pairs if one.copy.file_path == path), None)
    if pair is None:
        raise KeyError(path)
    paths = [one.copy.file_path for one in pair.with_clips]
    write_kept(list_path, paths, keep)
    set_decisions(list_path, dict.fromkeys(paths, "" if keep else "delete"), confirmed_locked=paths, lock_after=dict.fromkeys(paths, keep))


# ------------------------------------------------------------------------ clearing


@dataclass
class Progress:
    """How far a clearing is. Written by its thread, read by the others."""

    list_path: str
    total: int
    done: int = 0
    bytes: int = 0
    is_running: bool = True
    error: str | None = None
    stop: threading.Event = field(default_factory=threading.Event)

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "list_path": self.list_path,
            "total": self.total,
            "done": self.done,
            "bytes": self.bytes,
            "error": self.error,
        }


def reason_to_leave(pair: Pair) -> str | None:
    """Looks at both files right before one goes. None: the copy is really there."""
    try:
        stays = os.stat(pair.stays.file_path)
        if not _is_unchanged(pair.stays, stays):
            return STAYING_FILE_GONE
    except OSError:
        return _not_there(pair.stays.file_path, STAYING_FILE_GONE)
    try:
        copy = os.stat(pair.copy.file_path)
    except OSError:
        return _not_there(pair.copy.file_path, ALREADY_GONE)
    # Two names of one file, as with a network drive that has a letter too: no copy at all.
    if os.path.samestat(copy, stays):
        return STAYING_FILE_GONE
    try:
        return None if _is_unchanged(pair.copy, copy) else FILE_CHANGED
    except OSError:
        return FILE_CHANGED


def _not_there(path: str, reason: str) -> str:
    """``reason`` only when that is sure."""
    return reason if os.path.isdir(os.path.dirname(path)) else AWAY


def _is_unchanged(record: PhotoRecord, now: os.stat_result) -> bool:
    """Since the scan read it. A file with another date is read again: a sync tool may only
    have touched it, and an edited one can have the size it had."""
    if now.st_size != _size(record):
        return False
    if record.modified_date is not None and abs(record.modified_date.timestamp() - now.st_mtime) < 1:
        return True
    return bool(record.source_hash) and compute_sha256(Path(record.file_path)) == record.source_hash


def clear(
    list_path: str,
    allowed_roots: list[str],
    progress: Progress,
    paths: Collection[str],
    for_good: Collection[str] = (),
    look: Callable[[Pair], str | None] = reason_to_leave,
) -> None:
    """Send the copies ``paths`` to the Recycle Bin, each while its file that stays is there,
    and write down what became of them.

    ``paths``, ``progress.total`` (their number, with the clips) and ``for_good`` (the drives
    without a bin) are what the user agreed to. When the list or a drive is not like that
    any more, or they do not all fit in the bins, nothing goes. The work is done by ``execute_decisions``, so locks, the clips
    of Live Photos, the log and the list are treated as in the full view."""
    try:
        _Clearing(list_path, allowed_roots, progress, look).run(set(paths), set(for_good))
    except Exception as error:
        progress.error = str(error) or type(error).__name__
        raise
    finally:
        progress.is_running = False


def _without_what_was_emptied(places: dict[str, dict[str, Any]]) -> bool:
    """Corrects what is said to be in the bins: the user may have emptied one between two times.
    False when nothing is to correct."""
    before = {drive: place["bytes"] for drive, place in places.items() if place["kind"] == BIN and place["size"] is not None}
    for drive, used in bins_used(list(before)).items():
        if used is not None:
            places[drive]["bytes"] = min(before[drive], used)
    return any(places[drive]["bytes"] != size for drive, size in before.items())


class _Clearing:
    """One run of :func:`clear`."""

    def __init__(
        self,
        list_path: str,
        allowed_roots: list[str],
        progress: Progress,
        look: Callable[[Pair], str | None],
    ) -> None:
        self._list_path = list_path
        self._roots = allowed_roots
        self._progress = progress
        self._look = look
        self._scanned = read_scanned(list_path)
        self._files: dict[str, Pair] = {}
        self._going: dict[str, Pair] = {}
        self._bins: dict[str, DriveBin] = {}
        self._drives: dict[str, str] = {}
        self._gone: set[str] = set()
        self._past_bin: str | None = None
        self._reasons: dict[str, str] = {}
        self._ids: dict[str, int] = {}
        self._clips: dict[tuple, list[str]] = defaultdict(list)
        self._all: dict[str, str] = {}  # with those of the files that stay
        self._real: RealDrives
        self._agreed: AgreedBins
        self._is_cut = False  # by an error, before all had their turn

    def run(self, paths: set[str], for_good: set[str]) -> None:
        self._plan(paths, for_good)
        if not self._is_same_list():  # a new scan, while Windows was asked about the bins
            raise ValueError(LIST_CHANGED)
        self._before = last_cleared(self._list_path) or {}
        going = {path: _size(pair.copy) for path, pair in self._going.items()}
        drives = {path: self._drives[path] for path in going}
        write_cleared(self._list_path, self._what_happened() | {"going": going, "drives": drives})
        # What cannot come back goes last: who stops early keeps it.
        batches = [
            [path for path in self._going if (self._bins[self._drives[path]].kind == GONE) == is_gone]
            for is_gone in (False, True)
        ]
        try:
            for batch in batches:
                if batch and not self._progress.stop.is_set():
                    self._clear(batch)
        except Exception:
            self._is_cut = True
            raise
        finally:
            if self._is_same_list():
                happened = self._what_happened()
                write_cleared(self._list_path, happened)
                # Last: a bin that does not answer takes seconds.
                is_corrected = [_without_what_was_emptied(happened["places"]), self._is_a_silent_bin_named(happened["left"])]
                if any(is_corrected) and self._is_same_list():
                    write_cleared(self._list_path, happened)
        if not self._is_same_list():
            raise ValueError(LIST_CHANGED)

    def _plan(self, paths: set[str], for_good: set[str]) -> None:
        found = (find(self._list_path) or ([], []))[0]
        originals = without_foreign_shares({one.stays.file_path for pair in found for one in pair.with_clips}, self._roots)
        self._real = RealDrives([*_paths_of(found), *originals])
        pairs, self._drives, self._bins = _for_the_bins(found, self._real)
        self._all = {path: self._real.of(path) for path in originals} | self._drives
        offered = [pair for pair in pairs if not pair.is_kept]
        agreed = [pair for pair in offered if pair.copy.file_path in paths]
        is_parted = any(0 < sum(pair.copy.file_path in paths for pair in unit) < len(unit) for unit in _units(offered))
        self._files = {one.copy.file_path: one for pair in offered for one in pair.with_clips}
        self._going = {one.copy.file_path: one for pair in agreed for one in pair.with_clips}
        for path, pair in self._going.items():
            if is_video(path) and (live := _live_photo(pair)):
                self._clips[live].append(path)
        used: Counter[str] = Counter()
        for path, pair in self._going.items():
            used[self._drives[path]] += _size(pair.copy)
        # A bin can be too small for all of them at once. Elsewhere a drive goes as a whole.
        limited = {drive for drive, found in self._bins.items() if found.kind == BIN and found.size is not None}
        left = self._left_drives().keys() - limited
        self._agreed = AgreedBins({drive: self._bins[drive] for drive in used}, for_good, self._real.bins)
        if (
            len(agreed) != len(paths)
            or len(self._going) != self._progress.total
            or used.keys() & left
            or any(self._bins[drive].kind == GONE for drive in used.keys() - for_good)
            or any(self._bins[drive].kind in (AWAY, MISSED) for drive in used)
            or is_parted
        ):
            raise ValueError(LIST_CHANGED)
        if not self._agreed.room.holds(used):
            raise ValueError(ROOM_UNKNOWN if self._agreed.room.unknown else NO_ROOM)

    def _left_drives(self) -> Counter[str]:
        """How many files on each drive were not agreed to."""
        return Counter(self._drives[path] for path in self._files if path not in self._going)

    def _is_a_silent_bin_named(self, left: dict[str, int]) -> bool:
        """Corrects why files stay on drives of which none was agreed to: nobody has asked Windows
        yet how full their bins are. False when nothing is to correct."""
        drives = {
            drive: files for drive, files in self._left_drives().items()
            if self._bins[drive].kind == BIN and not self._agreed.room.has_limit(drive)
        }
        silent = sum(drives[drive] for drive, used in bins_used(list(drives)).items() if used is None)
        if silent:
            left[ROOM_UNKNOWN] = left.get(ROOM_UNKNOWN, 0) + silent
            left[NO_ROOM] -= silent
            if not left[NO_ROOM]:
                del left[NO_ROOM]
        return silent > 0

    def _clear(self, batch: list[str]) -> None:
        from core.app_service import execute_service as service

        is_same, states = self._is_same_list(), self._states()
        for path in batch:
            reason = self._said_since(self._going[path], states) if is_same else LIST_CHANGED
            if reason is not None:
                self._note(path, reason)  # with its clips: alone they would go
        batch = [path for path in batch if path not in self._reasons]
        if not batch:
            return
        result = service.execute_decisions(
            self._list_path,
            scope_paths=batch,
            allowed_roots=self._roots,
            reason_to_leave=self._reason_to_leave,
            places=self,
            after_each=self._after,
            should_stop=self._progress.stop.is_set,
            stays={path: (self._going[path].stays.file_path, self._going[path].why) for path in batch},
        )
        for path in set(result["missing"]) - self._gone:  # a damaged list can name one twice
            self._note(path, _not_there(path, ALREADY_GONE))
        known = {code: code for code in REASONS} | {
            service.ROW_LOCKED_AFTER_GATE: DECIDED,
            service.ROW_OUTCOME_CHANGED: DECIDED,
            service.ROW_DECISION_CHANGED: DECIDED,
            service.ROW_NOT_RECORDED: NO_RECORD,
        }
        for path, reason in result["failed"]:
            if reason != service.ROW_STOPPED_HERE:
                self._note(path, known.get(reason, NOT_ALLOWED))
        if result["error"] is not None:  # nor may the next batch go
            raise result["error"]
        self._take_marks_away([path for path in result["missing"] if self._reasons.get(path) == ALREADY_GONE])

    def _with_clips(self, path: str) -> list[str]:
        """By what the files say: a clip of two photos is in the pair of only one of them."""
        live = None if is_video(path) else _live_photo(self._going[path])
        return [path, *(self._clips.get(live, ()) if live else ())]

    def _reason_to_leave(self, path: str) -> str | None:
        pair = self._going[path]
        ids = [self._ids[one.file_path] for one in (pair.copy, pair.stays)]
        if self._is_same_list():
            reason = self._said_since(pair, self._states(ids)) or self._look_at(pair)
        else:
            self._progress.stop.set()
            reason = LIST_CHANGED
        self._note(path, reason)
        if reason in _FINAL:
            self._take_marks_away(self._with_clips(path))
        return reason

    def _look_at(self, pair: Pair) -> str | None:
        original = pair.stays.file_path
        if not self.can_look_at(original):
            return AWAY
        reason = self._look(pair)
        if reason == AWAY:
            self._agreed.reason_not_there(self._all[original])  # is it over with that drive?
        return reason

    def can_look_at(self, path: str) -> bool:
        """As the next four in core/app_service/execute_places.py::Places."""
        return path in self._all and not self._agreed.is_away(self._all[path])

    def reason_known(self, path: str) -> str | None:
        # A clip stays with its photo.
        self._note(path, self._agreed.is_over(self._drives[path], path))
        return self._reasons.get(path)

    def reason_not_there(self, path: str) -> str | None:
        reason = self._agreed.reason_not_there(self._all[path])
        if path in self._going:
            self._note(path, reason)
        return reason

    def kind_of(self, path: str) -> str:
        return self._agreed.kind_of(self._drives[path])

    def has_missed_the_bin(self, path: str) -> None:
        self._past_bin = path
        bin_has_missed(self._drives[path])

    def last_look(self, path: str) -> str | None:
        """A photo takes the room of its clips."""
        together = {one: size_on_disk(one) for one in self._with_clips(path)}
        reason = self._agreed.reason_to_stay(self._drives[path], path, together) or reason_of_another_place(
            self._real, path, self._agreed
        )
        self._note(path, reason)
        return reason

    def _note(self, path: str, reason: str | None) -> None:
        """Why ``path`` stays, and its clips with it. A clip can be gone when its photo is
        found missing: then it does not stay."""
        if reason is not None:
            for one in self._with_clips(path):
                if one not in self._gone:
                    self._reasons.setdefault(one, reason)

    def _after(self, path: str, is_deleted: bool) -> None:
        self._progress.done += 1
        if is_deleted:
            self._gone.add(path)
            self._progress.bytes += _size(self._going[path].copy)

    def _states(self, ids: Collection[int] = ()) -> dict[str, tuple]:
        """What the list says now, of these rows or of all. By number: there is no index of the
        paths, and a list can have 100,000."""
        sql = "SELECT source_path, id, outcome, COALESCE(user_decision, ''), is_locked FROM migration_manifest"
        if ids:
            sql += f" WHERE id IN ({', '.join('?' * len(ids))})"
        with closing(open_to_read(self._list_path)) as conn:
            rows = {path: (row_id, *row) for path, row_id, *row in conn.execute(sql, tuple(ids))}
        if not ids:
            self._ids = {path: row[0] for path, row in rows.items()}
        return rows

    def _said_since(self, pair: Pair, states: dict[str, tuple]) -> str | None:
        """What the user said in the full view about one of the two files since the question."""
        copy, stays = pair.copy.file_path, pair.stays.file_path
        if copy not in states or stays not in states:
            return LIST_CHANGED
        _, outcome, decision, is_locked = states[stays]
        if outcome == "deleted" or (decision == "delete" and not is_locked):
            return DECIDED
        _, outcome, decision, is_locked = states[copy]
        return DECIDED if outcome or is_locked or decision != "delete" else None

    def _is_same_list(self) -> bool:
        return read_scanned(self._list_path) == self._scanned

    def _take_marks_away(self, paths: list[str]) -> None:
        """The mark of the scan on a file that is no copy any more."""
        with ManifestRepository().write_txn(self._list_path, verb="not_a_copy_any_more", source="system") as txn:
            locked = txn.locked_paths(outcome="")
            marked = [path for path in txn.in_review(paths, "delete") if path not in locked]
            txn.write_decisions([DecisionWrite(path, "") for path in marked], confirmed=())

    def _what_happened(self) -> dict[str, Any]:
        """``places`` holds all that went since the scan, and of a Recycle Bin what is still in
        it. The rest is about this time only."""
        known = _FINAL | {DECIDED, NO_RECORD, *REASONS}
        left = Counter(reason if reason in known else NOT_ALLOWED for reason in self._reasons.values())
        left.pop(MISSED, None)  # said by drive: the user has to look at its bin
        missed = Counter(self._drives[path] for path, reason in self._reasons.items() if reason == MISSED)
        left[INTERRUPTED if self._is_cut else STOPPED] = len(self._going) - len(self._gone) - len(self._reasons)
        # The user leaves out only drives without a bin. The rest waits for room in one, or for
        # its drive.
        left_drives = self._left_drives()
        for drive in list(left_drives):
            if self._bins[drive].kind == MISSED:
                missed[drive] += left_drives.pop(drive)
            elif reason := {BIN: self._agreed.room.why_not(drive), AWAY: AWAY}.get(self._bins[drive].kind):
                left[reason] += left_drives.pop(drive)
        places = {one_name(drive): dict(place) for drive, place in self._before.get("places", {}).items()}
        for drive in {self._drives[path] for path in self._going}:
            found = self._bins[drive]
            place = places.setdefault(drive, {"kind": found.kind, "bytes": 0})
            if place["kind"] != found.kind:  # its bin was turned off or on since
                place = places[drive] = {"kind": found.kind, "bytes": 0}
            place["size"] = found.holds  # the user may have made the bin larger
        for path in self._gone - {self._past_bin}:
            places[self._drives[path]]["bytes"] += _size(self._going[path].copy)
        return {
            "files": len(self._gone),
            "bytes": sum(_size(self._going[path].copy) for path in self._gone),
            "places": places,
            "left": {reason: count for reason, count in left.items() if count},
            "left_drives": dict(left_drives),
            "missed_drives": dict(missed),
            "refused": [
                *self._before.get("refused", ()),
                *(path for path, reason in self._reasons.items() if reason in _FINAL),
            ],
        } | ({"interrupted": True} if self._is_cut else {}) | ({"past_bin": self._past_bin} if self._past_bin else {})
