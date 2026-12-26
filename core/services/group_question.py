"""What is still to be decided in a group: is anything open, or does it hold only photos
taken at different moments (R-REVIEW-10)?

Two similar photos of different moments are two photos. The app suggests to keep both, so
the review does not ask about them. It asks when a file may be a copy and that is not
sure, and when two similar files may be one and the same moment.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from itertools import combinations
from typing import Any, NamedTuple

from core.services.auto_select import row_confidence_level
from scanner.other_shot import differ_below_a_second

_ASKED = ("low", "medium")

# Time zones are whole quarters of an hour apart, and at most 26 hours.
_ZONE_STEP_S = 15 * 60
_ZONE_MAX_S = 26 * 60 * 60


class _Moment(NamedTuple):
    """When a photo was taken. A burst of 200 compares each photo with each other one:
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


def _is_open(record: Any, deletes: Collection[str], beside: Mapping[str, _Moment | None]) -> bool:
    """True when the user has something to decide about this unsure file.

    ``beside``: the files that stay and look the same or nearly the same, with the
    moment of each."""
    path = record.file_path
    if record.action == "EXACT" or path in deletes:
        return True  # it may be a copy, whatever its date says
    own = _moment(record)
    others = [taken for other, taken in beside.items() if other != path]
    return not others or not all(_is_other_moment(own, taken) for taken in others)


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
    if not asked:
        return {}
    # Pictures that only a burst or a moved camera brought together look different.
    beside: dict[str | None, dict[str, _Moment | None]] = defaultdict(dict)
    for record in records:
        if record.file_path not in deletes and record.file_path not in live_clips:
            beside[record.content_group_id][record.file_path] = _moment(record)
    return {
        record.file_path: level
        for level, record in asked
        if _is_open(record, deletes, beside[record.content_group_id])
    }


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
    moments = {
        _moment(record)
        for record in records
        if record.shot_date is not None
        and record.file_path not in deletes
        and record.file_path not in live_clips
    }
    return any(_is_other_moment(one, two) for one, two in combinations(moments, 2))
