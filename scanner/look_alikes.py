"""The groups of the stricter way of grouping (infrastructure/list_settings.py).

A burst or a moved camera joins groups that content alone had formed, and every row of
such a group remembers its own in ``content_group_id``. Those are the stricter groups,
with one change: the files of one Live Photo stay together. The rules that keep a clip
with its photo work inside one group, so a clip in another group than its photo could be
deleted although the photo stays.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import TYPE_CHECKING, NamedTuple

from scanner.media import is_video

if TYPE_CHECKING:
    from scanner.dedup import ManifestRow

# Starts the name of a part that is one Live Photo and nothing else: one photo is no group.
ALONE = "alone:"


class Member(NamedTuple):
    """A row of the list. Not known by its path: some lists hold a file in two groups."""

    row: int
    path: str
    group: str | None
    content: str | None
    capture: str | None  # the content identifier of a Live Photo


def look_alike_groups(rows: Iterable[Member]) -> dict[int, str]:
    """``row -> group`` for the rows whose stricter group is not simply their content group."""
    whole: dict[str, list[Member]] = defaultdict(list)
    for one in rows:
        if one.group and one.content:
            whole[one.group].append(one)
    found: dict[int, str] = {}
    for members in whole.values():
        if any(one.capture for one in members):
            found.update(_keep_captures_whole(members))
    return found


def look_alike_groups_of_scan(rows: Iterable[ManifestRow]) -> dict[int, str]:
    """The same for the rows of a scan, by their place in ``rows``."""
    return look_alike_groups(
        Member(i, r.source_path, r.group_id, r.content_group_id, r.content_identifier)
        for i, r in enumerate(rows)
    )


def _keep_captures_whole(members: list[Member]) -> dict[int, str]:
    joined = {one.content: one.content for one in members}

    def root(content: str) -> str:
        while joined[content] != content:
            content = joined[content]
        return content

    first: dict[str, str] = {}
    for one in members:
        if one.capture:
            a, b = root(first.setdefault(one.capture, one.content)), root(one.content)
            joined[max(a, b)] = min(a, b)

    parts: dict[str, list[Member]] = defaultdict(list)
    for one in members:
        parts[root(one.content)].append(one)
    return {
        one.row: name
        for part, files in parts.items()
        for name in [ALONE + part if _is_one_live_photo(files) else part]
        for one in files
        if name != one.content
    }


def _is_one_live_photo(files: list[Member]) -> bool:
    """A photo and its own clip, with no copy of either."""
    if len(files) != 2 or not files[0].capture or files[0].capture != files[1].capture:
        return False
    return is_video(files[0].path) != is_video(files[1].path)
