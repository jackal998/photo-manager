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

from scanner.media import is_video

# Starts the name of a part that is one Live Photo and nothing else: one photo is no group.
ALONE = "alone:"


def look_alike_groups(
    rows: Iterable[tuple[str, str | None, str | None, str | None]],
) -> dict[str, str]:
    """``path -> group`` for each of the ``(path, group, content group, content
    identifier)`` rows whose stricter group is not simply its content group."""
    whole: dict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for path, group, content, identifier in rows:
        if group and content:
            whole[group].append((path, content, identifier or None))
    found: dict[str, str] = {}
    for members in whole.values():
        if any(identifier for _, _, identifier in members):
            found.update(_keep_captures_whole(members))
    return found


def _keep_captures_whole(members: list[tuple[str, str, str | None]]) -> dict[str, str]:
    joined = {content: content for _, content, _ in members}

    def root(content: str) -> str:
        while joined[content] != content:
            content = joined[content]
        return content

    first: dict[str, str] = {}
    for _, content, identifier in members:
        if identifier is not None:
            a, b = root(first.setdefault(identifier, content)), root(content)
            joined[max(a, b)] = min(a, b)

    parts: dict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for member in members:
        parts[root(member[1])].append(member)
    return {
        path: name
        for part, files in parts.items()
        for name in [ALONE + part if _is_one_live_photo(files) else part]
        for path, content, _ in files
        if name != content
    }


def _is_one_live_photo(files: list[tuple[str, str, str | None]]) -> bool:
    """A photo and its own clip, with no copy of either."""
    if len(files) != 2 or not files[0][2] or files[0][2] != files[1][2]:
        return False
    return is_video(files[0][0]) != is_video(files[1][0])
