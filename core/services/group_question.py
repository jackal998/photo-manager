"""What is still to be decided in a group: is anything open, or does it hold only photos
taken at different moments (R-REVIEW-10)?

Two similar photos of different moments are two photos. The app suggests to keep both, so
the review does not ask about them. It asks when a file may be a copy and that is not
sure, and when two similar files may be one and the same moment. A date tells two moments
apart, and so does something that moved between the two pictures (R-REVIEW-14).

Two videos of one recording are the other way round (R-SCAN-27): their files differ, and
one of them is enough, whatever their dates say. A converter often writes the day it ran.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from itertools import combinations
from typing import Any, NamedTuple

from core.services.auto_select import row_confidence_level
from scanner.media import is_video
from scanner.other_shot import differ_below_a_second

_ASKED = ("low", "medium")

# Time zones are whole quarters of an hour apart, and at most 26 hours.
_ZONE_STEP_S = 15 * 60
_ZONE_MAX_S = 26 * 60 * 60


class _Moment(NamedTuple):
    """When a dated photo was taken. A burst of 200 compares each photo with each other one:
    a number for the second keeps that quick."""

    second: int
    below: str | None  # the digits below a second


def _moment(record: Any) -> _Moment | None:
    """None when the file does not say when it was taken."""
    taken = record.shot_date
    if taken is None:
        return None
    second = taken.toordinal() * 86400 + taken.hour * 3600 + taken.minute * 60 + taken.second
    return _Moment(second, record.shot_subsec)


def _is_other_moment(first: _Moment | None, second: _Moment | None) -> bool:
    """True when both files say when they were taken and it is not the same moment.

    A tool that moves a date to another time zone makes one photo look like two, so a
    difference that a time zone can explain says nothing. It leaves the part below a
    second as it is, so that part still tells two shots apart."""
    if first is None or second is None:
        return False
    gap = abs(first.second - second.second)
    if gap > _ZONE_MAX_S or gap % _ZONE_STEP_S != 0:
        return True
    return differ_below_a_second(first.below, second.below)


def is_recording(record: Any) -> bool:
    """True for a video that is no clip of a Live Photo. Those of one group are equal files,
    or show one recording: nothing else brings such a video into a group."""
    return is_video(record.file_path) and not record.content_identifier


class _Staying(NamedTuple):
    """A file that stays, and its moment."""

    record: Any
    taken: _Moment | None


def _same_moment(record: Any, beside: Collection[_Staying]) -> Iterator[Any]:
    """Those of the files beside it that may show the same moment as this one."""
    own, other_shots = _moment(record), record.other_shots
    for other, taken in beside:
        if other is record or _is_other_moment(own, taken):
            continue
        if not other_shots or other.source_hash not in other_shots:
            yield other


def _is_open(record: Any, deletes: Collection[str], beside: Collection[_Staying]) -> bool:
    """True when the user has something to decide about this unsure file.

    ``beside``: the files that stay and look the same or nearly the same."""
    path = record.file_path
    if record.action == "EXACT" or path in deletes:
        return True  # it may be a copy, whatever its date says
    is_alone = all(other is record for other, _ in beside)
    return is_alone or any(True for _ in _same_moment(record, beside))


def _staying(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str]
) -> dict[str | None, list[_Staying]]:
    """The files that stay, by picture: those that only a burst or a moved camera brought
    together look different."""
    beside: dict[str | None, list[_Staying]] = defaultdict(list)
    for record in records:
        if record.file_path not in deletes and record.file_path not in live_clips:
            beside[record.content_group_id].append(_Staying(record, _moment(record)))
    return beside


def open_files(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str] = ()
) -> dict[str, str]:
    """The files that the user has something to decide about, with how unsure the app is
    about each: ``"low"`` or ``"medium"``. Empty when nothing is open.

    Marks are not read: one mark must not move the group to another list.

    Args:
        records: The files of one group.
        deletes: What "Keep best" would mark in it.
        live_clips: Clips whose photo is in the group. They go with it.

    A part of the group that was answered by itself, in a stricter way of grouping, is
    not asked about again. A group that is handled altogether gives the question it had:
    that is the one an Undo opens.
    """
    is_part = any(not record.group_handled for record in records)
    asked = [
        (row_confidence_level(record), record)
        for record in records
        if not (is_part and record.group_handled)
    ]
    asked = [(level, record) for level, record in asked if level in _ASKED]
    found = {
        record.file_path: "medium"
        for record in _in_other_files(records, deletes)
        if not (is_part and record.group_handled)
    }
    if not asked:
        return found
    beside = _staying(records, deletes, live_clips)
    return found | {
        record.file_path: level
        for level, record in asked
        if _is_open(record, deletes, beside[record.content_group_id])
    }


def _in_other_files(records: Collection[Any], deletes: Collection[str]) -> list[Any]:
    """The videos that stay, when they show one recording in files that differ."""
    films = [r for r in records if r.file_path not in deletes and is_recording(r)]
    return films if len({film.content_group_id for film in films}) > 1 else []


def pairs_in_question(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str] = ()
) -> list[tuple[Any, Any]]:
    """The pairs of files that must all be two shots for this group to ask nothing.

    Empty when nothing is open, and when no comparison ends the question: a copy that "Keep
    best" would mark, or that the scan calls one, or a file that is alone with it."""
    open_levels = open_files(records, deletes, live_clips)
    if any(path in deletes for path in open_levels):
        return []
    beside = _staying(records, deletes, live_clips)
    pairs: list[tuple[Any, Any]] = []
    for record in records:
        if record.file_path not in open_levels:
            continue
        others = list(_same_moment(record, beside[record.content_group_id]))
        if record.action == "EXACT" or not others:
            return []
        pairs += [(record, other) for other in others]
    return pairs


def least_sure(open_levels: Mapping[str, str]) -> str | None:
    """The level of the least sure one of these ``open_files``, None when there is none."""
    return next((level for level in _ASKED if level in open_levels.values()), None)


def is_settled_by(deletes: Collection[str], open_levels: Mapping[str, str]) -> bool:
    """True when something is open, and nothing is once the user takes the suggestion:
    every one of these ``open_files`` is a copy that "Keep best" marks (R-REVIEW-12).

    Another open file would stay on the disk with its question, and a group that is
    decided does not ask any more. So that one is not to be taken unseen."""
    return bool(open_levels) and all(path in deletes for path in open_levels)


def has_other_moments(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str] = ()
) -> bool:
    """True when at least two files that stay were taken at different moments."""
    staying = [
        r for r in records
        if r.file_path not in deletes and r.file_path not in live_clips and not is_recording(r)
    ]
    contents = {record.source_hash for record in staying}
    if any(not contents.isdisjoint(record.other_shots) for record in staying):
        return True
    moments = {
        _moment(record)
        for record in staying
        if record.shot_date is not None
    }
    return any(_is_other_moment(one, two) for one, two in combinations(moments, 2))
