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
import sqlite3
import threading
from typing import Any

from core.app_service.gc_pause import no_garbage_collection
from core.app_service.review_service import set_decisions
from core.models import PhotoRecord
from infrastructure.app_data import app_data_root
from infrastructure.copies_facts import (
    SMALLER,
    Copy,
    read_cleared,
    read_copies,
    read_kept,
    read_scanned,
    write_cleared,
    write_kept,
)
from infrastructure.deleted_places import GONE, drive_bins, drive_of
from infrastructure.list_settings import DEFAULT_GROUPING
from infrastructure.manifest_repository import ManifestRepository
from scanner.media import is_video

# Why a file that was to go is still there. The window has the words for them.
STAYING_FILE_GONE = "staying_file_gone"
FILE_CHANGED = "file_changed"
ALREADY_GONE = "already_gone"
NOT_ALLOWED = "not_allowed"
STOPPED = "stopped"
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
    did not look for copies.

    Always in the wide way of grouping: a stricter one can leave a copy alone, away from
    the file that stays."""
    copies = read_copies(list_path)
    if copies is None:
        return None
    records = list(ManifestRepository().load(list_path, DEFAULT_GROUPING))
    done = set((read_cleared(list_path) or {}).get("refused", ()))
    copies = {path: copy for path, copy in copies.items() if path not in done}
    return _pairs(records, copies, read_kept(list_path)), records


def _pairs(records: list[PhotoRecord], copies: dict[str, Copy], kept: Collection[str]) -> list[Pair]:
    here = {record.file_path: record for record in records}
    going = {path for path, copy in copies.items() if path in here and _is_offered(here[path], copy)}
    found = []
    for path in copies:
        is_kept = path in kept and path in here
        if path not in going and not is_kept:
            continue
        end = _file_that_stays(path, copies, going)
        stays = here.get(end[0]) if end else None
        if stays is not None and not _is_leaving(stays):
            found.append(Pair(here[path], stays, end[1], is_kept))
    return _clips_with_photos(found)


def _is_offered(record: PhotoRecord, copy: Copy) -> bool:
    """A mark that the user took away, or an answer to keep the file, stands."""
    if record.is_locked:
        return False
    if record.user_decision == "delete":
        return True
    return not copy.is_marked and not record.user_decision and not record.group_handled


def _is_leaving(record: PhotoRecord) -> bool:
    return record.user_decision == "delete" and not record.is_locked


def _file_that_stays(path: str, copies: dict[str, Copy], going: set[str]) -> tuple[str, str] | None:
    """The end of the chain, and why: a file may be a copy of one that is itself a smaller copy."""
    why, seen = copies[path].why, {path}
    path = copies[path].of
    while path in going:
        if path in seen:
            return None
        seen.add(path)
        why = SMALLER if SMALLER in (why, copies[path].why) else why
        path = copies[path].of
    return path, why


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


# ------------------------------------------------------------------ what is shown


def overview(list_path: str) -> dict[str, Any] | None:
    """All that the window needs. It adds up the numbers itself, so that they follow
    "keep this one too" at once. None as in :func:`find`."""
    found = find(list_path)
    if found is None:
        return None
    pairs, records = found
    copies = {one.copy.file_path for pair in pairs for one in pair.with_clips}
    groups: dict[int, list[PhotoRecord]] = defaultdict(list)
    for record in records:
        if record.file_path not in copies and not is_video(record.file_path):
            groups[record.group_number].append(record)
    alike = [photo for photos in groups.values() if len(photos) > 1 for photo in photos]
    unsure = sum(photo.action == "EXACT" and photo.match_confidence == "low" for photo in alike)
    return {
        "list_path": list_path,
        "scanned": read_scanned(list_path),
        **_counts(list_path),
        "alike": len(alike) - unsure,
        "unsure": unsure,
        "other_marks": sum(_is_leaving(r) and r.file_path not in copies for r in records),
        "pairs": [_shown(pair) for pair in pairs],
        "drives": {
            drive: {"kind": found.kind, "size": found.size}
            for drive, found in drive_bins(sorted({drive_of(path) for path in copies})).items()
        },
        "last": read_cleared(list_path),
    }


def _counts(list_path: str) -> dict[str, int]:
    sql = "SELECT COUNT(*), COALESCE(SUM(outcome = 'deleted'), 0) FROM migration_manifest"
    with closing(sqlite3.connect(f"{Path(list_path).absolute().as_uri()}?mode=ro", uri=True)) as conn:
        looked_at, deleted = conn.execute(sql).fetchone()
    return {"looked_at": looked_at, "deleted": deleted}


def _shown(pair: Pair) -> dict[str, Any]:
    return {
        "copy": _file(pair.copy),
        "stays": _file(pair.stays),
        "why": pair.why,
        "kept": pair.is_kept,
        "drive": drive_of(pair.copy.file_path),
        "clips": [_size(clip.copy) for clip in pair.clips],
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
    copies = read_copies(list_path) or {}
    paths = [one.copy.file_path for one in pair.with_clips]
    marks = {one: "" if keep or not copies[one].is_marked else "delete" for one in paths}
    write_kept(list_path, paths, keep)
    set_decisions(list_path, marks, confirmed_locked=paths, lock_after=dict.fromkeys(paths, keep))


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
            "total": self.total,
            "done": self.done,
            "bytes": self.bytes,
            "error": self.error,
        }


def reason_to_leave(pair: Pair) -> str | None:
    """Looks at both files right before one goes. None: the copy is really there."""
    try:
        stays = os.stat(pair.stays.file_path)
    except OSError:
        return STAYING_FILE_GONE
    if stays.st_size != _size(pair.stays):
        return STAYING_FILE_GONE
    try:
        copy = os.stat(pair.copy.file_path)
    except OSError:
        return ALREADY_GONE
    if copy.st_size != _size(pair.copy):
        return FILE_CHANGED
    # Two names of one file, as with a network drive that has a letter too: no copy at all.
    return STAYING_FILE_GONE if os.path.samestat(copy, stays) else None


def clear(
    list_path: str,
    allowed_roots: list[str],
    progress: Progress,
    leave_drives: Collection[str] = (),
    look: Callable[[Pair], str | None] = reason_to_leave,
) -> None:
    """Send every copy to the Recycle Bin that still has a file that stays, except those on
    ``leave_drives``, and write down what became of them.

    ``progress.total`` is what the user agreed to. With another number nothing goes: the
    list changed since. The work is done by ``execute_decisions``, so locks, the clips of
    Live Photos, the log and the list are treated as in the full view."""
    try:
        pairs, _ = find(list_path) or ([], [])
        files = {
            one.copy.file_path: one for pair in pairs if not pair.is_kept for one in pair.with_clips
        }
        going = {path: one for path, one in files.items() if drive_of(path) not in leave_drives}
        if len(going) != progress.total:
            raise ValueError("list_changed")
        kinds = {drive: found.kind for drive, found in drive_bins(list({drive_of(path) for path in files})).items()}
        # What cannot come back goes last: who stops early keeps it.
        batches = [
            [path for path in going if (kinds[drive_of(path)] == GONE) == is_gone] for is_gone in (False, True)
        ]
        results = [
            _clear_batch(list_path, batch, going, allowed_roots, progress, look)
            for batch in batches
            if batch and not progress.stop.is_set()
        ]
        write_cleared(list_path, _what_happened(list_path, files, going, kinds, results))
    except Exception as error:
        progress.error = str(error) or type(error).__name__
        raise
    finally:
        progress.is_running = False


def _clear_batch(
    list_path: str,
    batch: list[str],
    going: dict[str, Pair],
    allowed_roots: list[str],
    progress: Progress,
    look: Callable[[Pair], str | None],
) -> dict[str, Any]:
    from core.app_service.execute_service import execute_decisions

    only_suggested = [path for path in batch if going[path].copy.user_decision != "delete"]
    if only_suggested:
        set_decisions(list_path, dict.fromkeys(only_suggested, "delete"))

    def after(path: str, is_deleted: bool) -> None:
        progress.done += 1
        if is_deleted:
            progress.bytes += _size(going[path].copy)

    return execute_decisions(
        list_path,
        scope_paths=batch,
        allowed_roots=allowed_roots,
        reason_to_leave=lambda path: look(going[path]),
        after_each=after,
        should_stop=progress.stop.is_set,
    )


def _what_happened(
    list_path: str,
    files: dict[str, Pair],
    going: dict[str, Pair],
    kinds: dict[str, str],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    """``places`` holds all that went since the scan, the rest is about this time only."""
    before = read_cleared(list_path) or {}
    gone = [path for result in results for path in result["success_paths"]]
    reasons = {path: ALREADY_GONE for result in results for path in result["missing"]}
    for result in results:
        for path, reason in result["failed"]:
            reasons[path] = reason if reason in _FINAL else NOT_ALLOWED
    left = Counter(reasons.values())
    left[STOPPED] = len(going) - len(gone) - len(reasons)
    places = {drive: dict(place) for drive, place in before.get("places", {}).items()}
    for path in gone:
        drive = drive_of(path)
        place = places.setdefault(drive, {"kind": kinds[drive], "bytes": 0})
        place["bytes"] += _size(files[path].copy)
    return {
        "files": len(gone),
        "bytes": sum(_size(files[path].copy) for path in gone),
        "places": places,
        "left": {reason: count for reason, count in left.items() if count},
        "left_drives": dict(Counter(drive_of(path) for path in files if path not in going)),
        "refused": [*before.get("refused", ()), *(path for path, why in reasons.items() if why in _FINAL)],
    }
