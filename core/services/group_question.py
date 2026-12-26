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
from typing import Any

from core.services.auto_select import row_confidence_level

_ASKED = ("low", "medium")

# Time zones are whole quarters of an hour apart, and at most 26 hours.
_ZONE_STEP_S = 15 * 60
_ZONE_MAX_S = 26 * 60 * 60


def _second(record: Any) -> int | None:
    """The second in which the photo was taken, as a number, or None when unknown.

    A burst of 200 compares each photo with each other one: numbers keep that quick."""
    taken = record.shot_date
    if taken is None:
        return None
    return taken.toordinal() * 86400 + taken.hour * 3600 + taken.minute * 60 + taken.second


def _is_other_moment(first: int | None, second: int | None) -> bool:
    """True when both files say when they were taken and it is not the same second.

    A tool that moves a date to another time zone makes one photo look like two, so a
    difference that a time zone can explain says nothing."""
    if first is None or second is None:
        return False
    gap = abs(first - second)
    return gap > _ZONE_MAX_S or gap % _ZONE_STEP_S != 0


def _is_open(record: Any, deletes: Collection[str], beside: Mapping[str, int | None]) -> bool:
    """True when the user has something to decide about this unsure file.

    ``beside``: the files that stay and look the same or nearly the same, with the
    second of each."""
    path = record.file_path
    if record.action == "EXACT" or path in deletes:
        return True  # it may be a copy, whatever its date says
    own = _second(record)
    others = [taken for other, taken in beside.items() if other != path]
    return not others or not all(_is_other_moment(own, taken) for taken in others)


def open_question(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str] = ()
) -> str | None:
    """How unsure the app is about the least sure file it asks about: ``"low"``,
    ``"medium"``, or None when nothing is open.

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
        return None
    # Pictures that only a burst or a moved camera brought together look different.
    beside: dict[str | None, dict[str, int | None]] = defaultdict(dict)
    for record in records:
        if record.file_path not in deletes and record.file_path not in live_clips:
            beside[record.content_group_id][record.file_path] = _second(record)
    open_levels = {
        level for level, record in asked if _is_open(record, deletes, beside[record.content_group_id])
    }
    return next((level for level in _ASKED if level in open_levels), None)


def has_other_moments(
    records: Collection[Any], deletes: Collection[str], live_clips: Collection[str] = ()
) -> bool:
    """True when at least two files that stay were taken at different moments."""
    seconds = {
        _second(record)
        for record in records
        if record.shot_date is not None
        and record.file_path not in deletes
        and record.file_path not in live_clips
    }
    return any(_is_other_moment(one, two) for one, two in combinations(seconds, 2))
