"""Clearing the sure copies of a list in one go: the simple way through the app.

Only files that the scan has proven to be a copy take part (infrastructure/copies_facts.py),
each with the file that stays in its place. A mark the user set in the full view is not
one of them, and a copy goes only while the other file is still there.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import os
from pathlib import Path
from random import Random
import sqlite3
import threading
from typing import Any, Literal, NamedTuple

from core.app_service.bin_room import NO_ROOM, REASONS, ROOM_UNKNOWN, AgreedBins
from core.app_service.execute_places import reason_of_another_place, size_on_disk
from core.app_service.gc_pause import no_garbage_collection
from core.app_service.path_safety import without_foreign_shares
from core.app_service.read_again import FILE_CHANGED, STAYING_FILE_GONE, ReadAgain
from core.app_service.review_service import set_decisions
from infrastructure.app_data import app_data_root
from infrastructure.copies_facts import (
    PROOF,
    Copy,
    cleared_in,
    copies_in,
    end_of_copies,
    has_copies,
    kept_in,
    open_to_read,
    read_scanned,
    scanned_in,
    write_cleared,
    write_kept,
)
from infrastructure.deleted_places import (
    AWAY,
    BIN,
    GONE,
    MISSED,
    DriveBin,
    KnownDrives,
    RealDrives,
    bin_has_missed,
    bins_used,
    drive_of,
    last_said,
    late_disks,
    one_name,
)
from infrastructure.list_file import after
from infrastructure.manifest_repository import (
    DecisionWrite,
    Details,
    ListedFile,
    ManifestRepository,
    details_of,
    listed_files,
    may_hold_skip_directory,
)
from infrastructure.unreadable_files import count_unreadable, read_unreadable
from scanner.hasher import compute_sha256
from scanner.media import is_video

# Why a file that was to go is still there, with those of bin_room.py. The window has the words
# for them.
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


class Pair(NamedTuple):
    """A copy and the file that stays in its place."""

    copy: ListedFile
    stays: ListedFile
    why: str
    is_kept: bool = False
    # The videos of a Live Photo, when its photo is ``copy``: they go and stay with it.
    clips: tuple[Pair, ...] = ()

    @property
    def with_clips(self) -> tuple[Pair, ...]:
        return (self, *self.clips)


# ------------------------------------------------------------------ which files


class _Listed(NamedTuple):
    """What a list says, all of it at one moment, and what follows from it."""

    pairs: list[Pair]
    files: list[ListedFile]  # those that are in a group
    copies: dict[str, Copy]
    scanned: dict[str, Any]
    last: dict[str, Any] | None  # see last_cleared
    looked_at: int
    unreadable: int | None
    deleted: int


def find(list_path: str) -> tuple[list[Pair], list[ListedFile]] | None:
    """The pairs, and all files of the list that are in a group. None for a list whose scan
    did not look for copies, or asked for less proof than the scan does now.

    A copy that the scan only suggests is no step between two files either: what is proven
    to be equal to it is not proven to be equal to the file it seems to be a copy of.

    Always in the wide way of grouping: a stricter one can leave a copy alone, away from
    the file that stays."""
    listed = _look_into(list_path)
    return None if listed is None else (listed.pairs, listed.files)


@no_garbage_collection()
def _look_into(list_path: str) -> _Listed | None:
    """Reads the list anew each time, which is fast enough: what is kept in memory could
    miss what another window, a scan or a clearing has changed."""
    with closing(open_to_read(list_path)) as conn:
        if not has_copies(conn) or scanned_in(conn).get("proof") != PROOF:
            return None
    repository = ManifestRepository()
    repository.ensure_schema(list_path)
    listed = _read_list(list_path)
    if listed is not None and may_hold_skip_directory(file.file_path for file in listed.files):
        if repository.reconcile_skip_directory_rows(list_path):
            listed = _read_list(list_path)
    return listed


def _read_list(list_path: str) -> _Listed | None:
    with closing(open_to_read(list_path)) as conn:
        conn.execute("BEGIN")  # until the end nobody else's change is seen
        copies, scanned, last = copies_in(conn), scanned_in(conn), cleared_in(conn)
        if copies is None or scanned.get("proof") != PROOF:
            return None
        files, others = listed_files(conn)
        kept = kept_in(conn)
        looked_at = conn.execute("SELECT COUNT(*) FROM migration_manifest").fetchone()[0]
        unreadable = count_unreadable(conn)
    gone = {file.file_path for file in others if file.outcome == "deleted"}
    deleted = sum(file.outcome == "deleted" for file in others)
    here = {file.file_path: file for file in files}
    done = set((last or {}).get("refused", ()))
    marked = {path: copy for path, copy in copies.items() if copy.is_marked and path not in done}
    going = {path for path in marked if path in here and here[path].is_leaving}
    pairs = _pairs(here, marked, kept, going)
    leaving = {pair.copy.file_path for pair in pairs if not pair.is_kept}
    live = [file for some in (files, others) for file in some if file.content_identifier]
    if clips := _clips_of_staying_photos(live, leaving):
        pairs = _pairs(here, marked, kept, going - clips)
    return _Listed(_clips_with_photos(pairs), files, copies, scanned, _said(last, gone), looked_at, unreadable, deleted)


def _pairs(
    here: dict[str, ListedFile], copies: dict[str, Copy], kept: Collection[str], going: set[str]
) -> list[Pair]:
    found = []
    for path in copies:
        is_kept = path in kept and path in here
        if path not in going and not is_kept:
            continue
        end = end_of_copies(path, copies, going)
        stays = here.get(end[0]) if end else None
        if stays is not None and not stays.is_leaving:
            found.append(Pair(here[path], stays, end[1], is_kept))
    return found


def _clips_of_staying_photos(live: list[ListedFile], leaving: set[str]) -> set[str]:
    """Those of ``leaving`` that are clips of a photo beside them that stays (R-REVIEW-7).
    ``live``: all files with a content identifier, also those in no group."""
    clips, staying = [], set()
    for file in live:
        path = file.file_path
        if file.outcome != "deleted" and (path in leaving) == is_video(path):
            capture = (file.content_identifier, os.path.normcase(os.path.dirname(path)))
            if path in leaving:
                clips.append((path, capture))
            else:
                staying.add(capture)
    return {path for path, capture in clips if capture in staying}


def _clips_with_photos(pairs: list[Pair]) -> list[Pair]:
    clips: dict[tuple, list[Pair]] = defaultdict(list)
    photos: dict[tuple, Pair] = {}
    for pair in pairs:
        if not pair.copy.content_identifier:
            continue
        live = _live_photo(pair)
        if is_video(pair.copy.file_path):
            clips[live].append(pair)
        else:
            photos.setdefault(live, pair)
    together = {pair.copy.file_path for live in photos for pair in clips.get(live, ())}
    whole = {photo.copy.file_path: photo._replace(clips=tuple(clips.get(live, ()))) for live, photo in photos.items()}
    return [whole.get(pair.copy.file_path, pair) for pair in pairs if pair.copy.file_path not in together]


def _live_photo(pair: Pair) -> tuple:
    """The same for a photo and its clip in one folder, both kept or both not. Only for a file
    with a content identifier."""
    return pair.copy.content_identifier, pair.copy.folder_path, pair.is_kept


def _units(pairs: list[Pair]) -> list[list[Pair]]:
    """What goes or stays as one: two photos of one Live Photo (a HEIC and a JPG) share a clip,
    which must not go while one of them stays."""
    units: dict[tuple, list[Pair]] = defaultdict(list)
    for pair in pairs:
        if pair.copy.content_identifier:
            units[_live_photo(pair)].append(pair)
    return [[pair] for pair in pairs if not pair.copy.content_identifier] + list(units.values())


# ------------------------------------------------------------------ what is shown


# How much of the result one answer brings. "first": what the page shows at once, and the sums
# of the rest. "all": every pair. "question": the same, once each drive has said whether it
# has a bin, and each folder where it leads; one that sleeps takes seconds.
Part = Literal["first", "all", "question"]

PAGE = 6
_OF_EACH_KIND = 3
_FIRST_EXAMPLES = 2 * PAGE


def _for_the_bins(
    pairs: list[Pair], look: type[RealDrives | KnownDrives], others: Iterable[str] = ()
) -> tuple[list[Pair], RealDrives | KnownDrives, dict[str, str], dict[str, DriveBin]]:
    """Without those larger than the Recycle Bin of their drive, which Windows would delete
    for good; the drives as ``look`` finds them, also of the files ``others``; the drive of each
    file that would go; and what is known of the bins there. For a drive that does not answer,
    what it said last counts here."""
    paths = [one.copy.file_path for pair in pairs for one in pair.with_clips]
    places = look([*paths, *others])
    drives = {path: places.of(path) for path in paths}
    bins = {drive: places.bins[drive] for drive in sorted(set(drives.values())) if drive in places.bins}
    known = {drive: last_said(drive) if found.kind == AWAY else found for drive, found in bins.items()}
    holds = {drive: one.holds for drive, one in known.items() if one and one.kind == BIN and one.holds is not None}
    too_large = {
        pair.copy.file_path
        for unit in _units(pairs)
        if (drive := drives[unit[0].copy.file_path]) in holds and sum(map(_bytes, unit)) > holds[drive]
        for pair in unit
    }
    return [pair for pair in pairs if pair.copy.file_path not in too_large], places, drives, bins


def _details(list_path: str, pairs: list[Pair]) -> dict[str, Details] | None:
    """What the scan read of the files of these pairs; None when there is another list by now."""
    with closing(open_to_read(list_path)) as conn:
        return details_of(conn, [file for pair in pairs for one in pair.with_clips for file in (one.copy, one.stays)])


@no_garbage_collection()
def overview(list_path: str, part: Part = "question") -> dict[str, Any] | None:
    """All that the window needs. It adds up the numbers itself, so that they follow
    "keep this one too" at once. None as in :func:`find`."""
    listed = _look_into(list_path)
    if listed is None:
        return None
    records = listed.files
    pairs, _, drives, bins = _for_the_bins(listed.pairs, RealDrives if part == "question" else KnownDrives)
    late = late_disks(bins)
    live = Counter(_live_photo(pair) for pair in pairs if pair.copy.content_identifier)
    units = {one: at for at, one in enumerate(live) if live[one] > 1}
    copies = _files_of(pairs)
    too_large = _files_of(listed.pairs) - copies
    suggested = {path for path, copy in listed.copies.items() if not copy.is_marked}
    not_proven = {r.file_path for r in records if r.file_path in suggested and not r.is_leaving}
    counted = copies | too_large | not_proven
    groups: dict[str, list[ListedFile]] = defaultdict(list)
    for record in records:
        if record.file_path not in counted and not record.is_leaving:
            groups[record.group_id].append(record)
    photos = ([file for file in left if not is_video(file.file_path)] for left in groups.values() if len(left) > 1)
    alike = [photo for some in photos if len(some) > 1 for photo in some]
    unsure = sum(photo.is_unsure for photo in alike)
    in_order, rest = _examples(pairs, str(listed.scanned["at"])), None
    if part == "first":
        shown = _first_of(in_order, pairs)
        if len(shown) < len(pairs):
            rest = _sums([pair for at, pair in enumerate(pairs) if at not in shown])
        pairs, in_order = [pairs[at] for at in shown], range(len(shown))
    details = _details(list_path, pairs)
    if details is None:
        return overview(list_path, part)
    return {
        "list_path": list_path,
        # Of all files that a clearing of these pairs looks at: only there may it do so.
        "folders": sorted(
            {file.folder_path for pair in pairs for one in pair.with_clips for file in (one.copy, one.stays)}
        ),
        "scanned": listed.scanned,
        "looked_at": listed.looked_at,
        # Not among those looked at. None when the scan did not write them down.
        "unreadable": listed.unreadable,
        "deleted": listed.deleted,
        "alike": len(alike) - unsure,
        "unsure": unsure,
        "not_proven": len(not_proven),
        # None while a disk has never said how much its bin holds.
        "too_large": None if None in map(last_said, late) else len(too_large),
        # What such a disk said last may be old, so the numbers may still change.
        "is_disk_late": bool(late),
        "other_marks": sum(r.is_leaving and r.file_path not in counted for r in records),
        "pairs": [_shown(pair, drives[pair.copy.file_path], units.get(_live_photo(pair)), details) for pair in pairs],
        # The places in "pairs" in the order of the examples.
        "examples": list(in_order),
        # The sums of the pairs that are not in "pairs"; None when all are.
        "rest": rest,
        "drives": {drive: {"kind": found.kind, "size": found.holds} for drive, found in bins.items()},
        "last": listed.last,
    }


def _files_of(pairs: list[Pair]) -> set[str]:
    return {one.copy.file_path for pair in pairs for one in pair.with_clips}


def older_list(list_path: str) -> dict[str, Any] | None:
    """In place of :func:`overview`, for a list whose copies were proven by an older version: where
    that looked, and what became of its last clearing. Nothing in it can go. None when its scan
    did not look for copies, and for a list of a newer version."""
    with closing(open_to_read(list_path)) as conn:
        conn.execute("BEGIN")
        scanned, last = scanned_in(conn), cleared_in(conn)
        if not has_copies(conn) or (scanned.get("proof") or 0) >= PROOF:
            return None
        looked_at = conn.execute("SELECT COUNT(*) FROM migration_manifest").fetchone()[0]
        deleted = _deleted_in(conn)
    nothing = dict.fromkeys(("alike", "unsure", "not_proven", "too_large", "other_marks"), 0)
    return {
        "list_path": list_path,
        "is_older": True,
        "scanned": scanned,
        "looked_at": looked_at,
        "unreadable": None,
        "deleted": len(deleted),
        **nothing,
        "pairs": [],
        "examples": [],
        "rest": None,
        "drives": {},
        "last": _said(last, deleted),
    }


def _examples(pairs: list[Pair], seed: str) -> Iterator[int]:
    """The places of ``pairs`` in the order of the examples: pages of 6, three of each kind;
    when a kind runs out, the others fill up. The same search gives the same order, as
    "Previous" must show the same again."""
    kinds: dict[str, list[int]] = defaultdict(list)
    for at, pair in enumerate(pairs):
        kinds[pair.why].append(at)
    waiting = [kinds[why] for why in sorted(kinds)]
    random = Random(seed)
    while waiting:
        take = [min(_OF_EACH_KIND, len(places)) for places in waiting]
        free = min(PAGE, sum(map(len, waiting))) - sum(take)
        for places, count in zip(waiting, take, strict=True):
            more = max(0, min(free, len(places) - count))
            free -= more
            for _ in range(count + more):
                at = random.randrange(len(places))
                places[at], places[-1] = places[-1], places[at]
                yield places.pop()
        waiting = [places for places in waiting if places]


def _first_of(examples: Iterable[int], pairs: list[Pair]) -> list[int]:
    """The first pages, with one of each kind. A pair that the user keeps is no example."""
    missing = {pair.why for pair in pairs if not pair.is_kept}
    shown: list[int] = []
    for at in examples:
        if pairs[at].is_kept or (len(shown) >= _FIRST_EXAMPLES and pairs[at].why not in missing):
            continue
        shown.append(at)
        missing.discard(pairs[at].why)
        if len(shown) >= _FIRST_EXAMPLES and not missing:
            break
    return shown


def _sums(pairs: list[Pair]) -> dict[str, Any]:
    """As the window adds them up (frontend/src/lib/simple/numbers.ts)."""
    kinds: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "bytes": 0})
    videos = kept = 0
    for pair in pairs:
        files = 1 + len(pair.clips)
        if pair.is_kept:
            kept += files
            continue
        kinds[pair.why]["files"] += files
        kinds[pair.why]["bytes"] += _bytes(pair)
        videos += files - 1 + is_video(pair.copy.file_path)
    return {"videos": videos, "kept": kept, "kinds": dict(kinds)}


def unreadable_files(list_path: str) -> list[dict[str, str]]:
    """The files that the scan could not read, only to be shown: nothing here takes one of them."""
    with closing(open_to_read(list_path)) as conn:
        return [{"path": path, "why": why} for path, why in read_unreadable(conn)]


def last_cleared(list_path: str) -> dict[str, Any] | None:
    """What became of the last clearing."""
    with closing(open_to_read(list_path)) as conn:
        return _said(cleared_in(conn), _deleted_in(conn))


def _deleted_in(conn: sqlite3.Connection) -> set[str]:
    return {path for (path,) in conn.execute("SELECT source_path FROM migration_manifest WHERE outcome = 'deleted'")}


def _said(last: dict[str, Any] | None, deleted: Collection[str]) -> dict[str, Any] | None:
    """The same, also when the app was closed in the middle of it: then what it wrote down at
    its start is still there, and the list says which of the files went."""
    if last is None or "going" not in last:
        return last
    going: dict[str, int] = last.pop("going")
    drives: dict[str, str] = last.pop("drives", {})
    places = {one_name(drive): place for drive, place in last["places"].items()}
    gone = going.keys() & deleted
    for path in gone:
        places[one_name(drives.get(path) or drive_of(path))]["bytes"] += going[path]
    left = {reason: files for reason, files in last["left"].items() if reason != STOPPED}
    if len(going) > len(gone):
        left[INTERRUPTED] = len(going) - len(gone)
    return last | {
        "files": len(gone), "bytes": sum(going[path] for path in gone), "places": places, "left": left,
        "interrupted": True,
    }


def _shown(pair: Pair, drive: str, unit: int | None, details: dict[str, Details]) -> dict[str, Any]:
    return {
        "copy": _file(pair.copy, details[pair.copy.file_path]),
        "stays": _file(pair.stays, details[pair.stays.file_path]),
        "why": pair.why,
        "kept": pair.is_kept,
        "drive": drive,
        "clips": [_size(clip.copy) for clip in pair.clips],
        # The same number: they go or stay together.
        "unit": unit,
    }


def _file(record: ListedFile, details: Details) -> dict[str, Any]:
    return {
        "path": record.file_path,
        "bytes": _size(record),
        "width": details.pixel_width,
        "height": details.pixel_height,
        "date": details.shot_date[:10] if details.shot_date else None,
        "video": is_video(record.file_path),
    }


def _size(record: ListedFile) -> int:
    return record.file_size_bytes or 0


def _bytes(pair: Pair) -> int:
    return _size(pair.copy) + (sum(_size(clip.copy) for clip in pair.clips) if pair.clips else 0)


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
    deleted: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "list_path": self.list_path,
            "total": self.total,
            "done": self.done,
            "bytes": self.bytes,
            "error": self.error,
        }


def reason_to_leave(pair: Pair, details: Mapping[str, Details]) -> str | None:
    """Looks at both files right before one goes. None: the copy is really there."""

    def is_unchanged(file: ListedFile, now: os.stat_result) -> bool:
        return _is_unchanged(file, details[file.file_path], now)

    try:
        stays = os.stat(pair.stays.file_path)
        if not is_unchanged(pair.stays, stays):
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
        return None if is_unchanged(pair.copy, copy) else FILE_CHANGED
    except OSError:
        return FILE_CHANGED


def _not_there(path: str, reason: str) -> str:
    """``reason`` only when that is sure."""
    return reason if os.path.isdir(os.path.dirname(path)) else AWAY


def _is_unchanged(record: ListedFile, read: Details, now: os.stat_result) -> bool:
    """Since the scan read it. A file with another date is read again: a sync tool may only
    have touched it, and an edited one can have the size it had."""
    if now.st_size != _size(record):
        return False
    if read.modified_date is not None and abs(_time_of(read.modified_date) - now.st_mtime) < 1:
        return True
    return bool(read.source_hash) and compute_sha256(Path(record.file_path)) == read.source_hash


def _time_of(date: str) -> float:
    try:
        return datetime.fromisoformat(date).timestamp()
    except (ValueError, OverflowError, OSError):  # Windows knows no time before 1970
        return float("nan")  # as no other time


def clear(
    list_path: str,
    allowed_roots: list[str],
    progress: Progress,
    paths: Collection[str],
    for_good: Collection[str] = (),
    away: Collection[str] = (),
    look: Callable[[Pair], str | None] | None = None,
) -> None:
    """Send the copies ``paths`` to the Recycle Bin, each while its file that stays is there,
    and write down what became of them.

    ``paths``, ``progress.total`` (their number, with the clips) and ``for_good`` (the drives
    without a bin) are what the user agreed to. When the list or a drive is not like that
    any more, or they do not all fit in the bins, nothing goes. ``away`` are the drives that did
    not answer when the user was asked: only to say why their files stay. The work is done by
    ``execute_decisions``, so locks, the clips of Live Photos, the log and the list are treated
    as in the full view."""
    try:
        _Clearing(list_path, allowed_roots, progress, look, set(away)).run(set(paths), set(for_good))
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
        look: Callable[[Pair], str | None] | None,
        away: set[str],
    ) -> None:
        self._away = away
        self._list_path = list_path
        self._roots = allowed_roots
        self._progress = progress
        self._look = look or (lambda pair: reason_to_leave(pair, self._details))
        self._scanned = read_scanned(list_path)
        self._files: dict[str, Pair] = {}
        self._going: dict[str, Pair] = {}
        self._details: dict[str, Details] = {}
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
        self._read_again: ReadAgain
        self._cut_by: Exception | None = None  # the error, when not all had their turn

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
        except Exception as error:
            self._cut_by = error
            raise
        finally:
            with after(self._cut_by):
                if self._is_same_list():
                    happened = self._what_happened()
                    write_cleared(self._list_path, happened)
                    # Last: a bin that does not answer takes seconds.
                    is_corrected = [
                        _without_what_was_emptied(happened["places"]), self._is_a_silent_bin_named(happened["left"]),
                    ]
                    if any(is_corrected) and self._is_same_list():
                        write_cleared(self._list_path, happened)
        if not self._is_same_list():
            raise ValueError(LIST_CHANGED)

    def _plan(self, paths: set[str], for_good: set[str]) -> None:
        found = (find(self._list_path) or ([], []))[0]
        originals = without_foreign_shares({one.stays.file_path for pair in found for one in pair.with_clips}, self._roots)
        pairs, self._real, self._drives, self._bins = _for_the_bins(found, RealDrives, originals)
        self._all = {path: self._real.of(path) for path in originals} | self._drives
        offered = [pair for pair in pairs if not pair.is_kept]
        agreed = [pair for pair in offered if pair.copy.file_path in paths]
        is_parted = any(0 < sum(pair.copy.file_path in paths for pair in unit) < len(unit) for unit in _units(offered))
        self._files = {one.copy.file_path: one for pair in offered for one in pair.with_clips}
        self._going = {one.copy.file_path: one for pair in agreed for one in pair.with_clips}
        for path, pair in self._going.items():
            if is_video(path) and pair.copy.content_identifier:
                self._clips[_live_photo(pair)].append(path)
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
        details = _details(self._list_path, agreed)
        if details is None:
            raise ValueError(LIST_CHANGED)
        self._details = details
        if not self._agreed.room.holds(used):
            raise ValueError(ROOM_UNKNOWN if self._agreed.room.unknown else NO_ROOM)

    def _left_drives(self) -> Counter[str]:
        """How many files on each drive were not agreed to. What did not answer the question keeps the
        name that it had there: a folder may lead to a drive that answers by now."""
        away = [(os.path.normcase(one).rstrip(os.sep) + os.sep, one) for one in self._away]
        return Counter(
            next((one for start, one in away if os.path.normcase(path).startswith(start)), self._drives[path])
            for path in self._files if path not in self._going
        )

    def _is_a_silent_bin_named(self, left: dict[str, int]) -> bool:
        """Corrects why files stay on drives of which none was agreed to: nobody has asked Windows
        yet how full their bins are. False when nothing is to correct."""
        drives = {
            drive: files for drive, files in self._left_drives().items()
            if drive not in self._away and self._bins[drive].kind == BIN and not self._agreed.room.has_limit(drive)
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
        stays = {path: (self._going[path].stays.file_path, self._going[path].why) for path in batch}
        with ReadAgain(self._list_path, batch, stays) as self._read_again:
            result = service.execute_decisions(
                self._list_path,
                scope_paths=batch,
                allowed_roots=self._roots,
                reason_to_leave=self._reason_to_leave,
                places=self,
                after_each=self._after,
                should_stop=self._progress.stop.is_set,
                stays=stays,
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
        pair = self._going[path]
        if is_video(path) or not pair.copy.content_identifier:
            return [path]
        return [path, *self._clips.get(_live_photo(pair), ())]

    def _reason_to_leave(self, path: str) -> str | None:
        pair = self._going[path]
        ids = [self._ids[one.file_path] for one in (pair.copy, pair.stays)]
        reason = self._look_now(pair, ids) or self._read_again.reason_to_stay(path, self.can_look_at)
        if reason is None and self._read_again.is_read(path):
            reason = self._look_now(pair, ids)  # that can have taken minutes
        if reason == AWAY and self.can_look_at(pair.stays.file_path):
            self._agreed.reason_not_there(self._all[pair.stays.file_path])  # is it over with that drive?
        self._note(path, reason)
        if reason in _FINAL:
            self._take_marks_away(self._with_clips(path))
        return reason

    def _look_now(self, pair: Pair, ids: Collection[int]) -> str | None:
        if not self._is_same_list():
            self._progress.stop.set()
            return LIST_CHANGED
        if reason := self._said_since(pair, self._states(ids)):
            return reason
        return self._look(pair) if self.can_look_at(pair.stays.file_path) else AWAY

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
            self._progress.deleted.append(path)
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
        left[INTERRUPTED if self._cut_by else STOPPED] = len(self._going) - len(self._gone) - len(self._reasons)
        # The user leaves out only drives without a bin. The rest waits for its drive, which may
        # have answered since the question, or for room in a bin.
        left_drives = self._left_drives()
        for drive in list(left_drives):
            kind = AWAY if drive in self._away else self._bins[drive].kind
            if kind == MISSED:
                missed[drive] += left_drives.pop(drive)
            elif reason := {BIN: self._agreed.room.why_not(drive), AWAY: AWAY}.get(kind):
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
        } | ({"interrupted": True} if self._cut_by else {}) | ({"past_bin": self._past_bin} if self._past_bin else {})
