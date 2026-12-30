"""Joins groups only while the whole of the new group shows one scene.

A burst and a moved camera link one picture with the next. Followed from picture to
picture, such links lead anywhere: somebody walks through a park and presses the button
every second, or one view of the sea resembles another one of years later. So a link only
proposes to join two groups. They are joined when every part of the one (pictures that
content alone had put together) fits every part of the other, the best fit first.

How well two parts must fit depends on what else is known. Two shots right after each other
may belong together whatever they show, because the phone may have been turned, and so may
all shots of a short burst. The other shots of a burst must fit half as well as a moved
camera, and pictures that no burst connects as well as that.

What is around a picture is not the picture. Slides shot from one seat, or the pages of one
screen, share a frame that never changes, and that frame can be most of what a camera sees.
So when parts are known to reach over more than a minute, their detail must agree nearly
everywhere too, and not only on the whole.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from functools import lru_cache
from heapq import heappop, heappush
from itertools import combinations, product

from scanner.camera_moved import Scene, fit, shared_detail

# The least fit of two parts, as a share of what a moved camera needs. Looked at on one library
# of 40,000 files, for pictures of one burst that are not neighbours: below 0.5 most pairs show
# different things (about 40 of 60), above it nearly all show one scene (about 50 of 58).
IN_ONE_BURST = 0.5
APART = 1.0

# Shots further apart than this are of one scene only when this share of their detail is in both.
# Looked at on the same library, for joined parts in 151 groups. Later than a minute: 21 of 25
# groups of slides, screens and seas had less, and all 23 that showed one scene had more. Within
# a minute people turn and move, and it says little.
SOON = timedelta(minutes=1)
SHARED_DETAIL_MIN = 0.70
_ZONE, _ZONES = timedelta(minutes=30), timedelta(hours=14)

# A burst with no more parts than this is one group whatever it shows: it is seen at a glance.
SHORT_BURST = 4

# Of a large part, this many pictures are compared, spread over it, and of a large group this
# many parts. Without this a burst of a thousand shots takes minutes.
_LOOKS = 8

# Of the look-alikes of one picture, this many are compared, the nearest first.
_LOOKS_AT_LINKS = 16

Link = tuple[str, str]


def links_that_hold(
    links: Iterable[Link],
    group_of: Mapping[str, str],
    part_of: Mapping[str, str],
    burst: Iterable[Link],
    scene: Callable[[str], Scene | None],
    when: Mapping[str, datetime],
    cancelled: Callable[[], bool] = lambda: False,
) -> list[Link]:
    """The links to join the groups by: those of ``links`` inside a new group, and what
    else holds it together. Every path of ``links`` and ``burst`` is in both mappings, and in
    ``when`` if its date is known.
    Stops early when ``cancelled``; the caller then throws the result away."""
    links, burst = list(links), list(burst)
    proposed = {
        _pair(group_of[a], group_of[b])
        for a, b in links + _over_one(burst, part_of) if group_of[a] != group_of[b]
    }
    if not proposed:
        return links
    wanted = {group for pair in proposed for group in pair}
    parts: dict[str, set[str]] = defaultdict(set)
    pictures: dict[str, list[str]] = defaultdict(list)
    for path, group in group_of.items():
        if group in wanted:
            parts[group].add(part_of[path])
            pictures[part_of[path]].append(path)
    fits = _Fits(pictures, part_of, burst, scene, when)
    joined = _join(proposed, {group: sorted(found) for group, found in parts.items()}, fits, cancelled)
    held = [(a, b) for a, b in links if joined.get(group_of[a], group_of[a]) == joined.get(group_of[b], group_of[b])]
    return held + [(into, group) for group, into in joined.items() if group != into]


def only_a_frame(
    links: Sequence[Link],
    given: Iterable[Link],
    scene: Callable[[str], Scene | None],
    when: Mapping[str, datetime],
    cancelled: Callable[[], bool] = lambda: False,
) -> set[Link]:
    """Those of ``links``, look-alikes with the nearest first, that would bring pictures of more
    than a minute together although too little of their detail is in both.

    What the other links and ``given`` hold together stays together, so nothing changes in a
    group that is shot within a minute, or has no dates."""
    whole = _Shoots(when)
    for a, b in [*given, *links]:
        whole.join(a, b)
    held = _Shoots(when)
    for a, b in given:
        held.join(a, b)
    asked: list[Link] = []
    for a, b in links:
        if a in when and b in when and whole.is_long(a, b):
            asked.append((a, b))
        else:
            held.join(a, b)
    weak, looks = [], defaultdict(int)
    for a, b in asked:
        if cancelled():
            break
        if held.find(a) == held.find(b):
            continue
        looks[a] += 1
        looks[b] += 1
        if min(looks[a], looks[b]) > _LOOKS_AT_LINKS or not _shares_detail(*map(scene, _pair(a, b))):
            weak.append((a, b))
        else:
            held.join(a, b)
    for a, b in weak:
        if not held.is_long(a, b):
            held.join(a, b)
    return {(a, b) for a, b in weak if held.find(a) != held.find(b)}


def _shares_detail(a: Scene | None, b: Scene | None) -> bool:
    return a is None or b is None or shared_detail(a, b) >= SHARED_DETAIL_MIN


class _Shoots:
    """Sets of pictures, and whether one was shot more than a minute after another. A picture
    without a date never says so."""

    def __init__(self, when: Mapping[str, datetime]) -> None:
        self._when = when
        self._parent: dict[str, str] = {}
        # The first and the last moment of each set.
        self._ends: dict[str, tuple[datetime, ...]] = {}
        self._long: set[str] = set()

    def find(self, path: str) -> str:
        if path not in self._parent:
            self._parent[path] = path
            self._ends[path] = (self._when[path],) if path in self._when else ()
        while self._parent[path] != path:
            self._parent[path] = path = self._parent[self._parent[path]]
        return path

    def join(self, a: str, b: str) -> None:
        a, b = self.find(a), self.find(b)
        if a == b:
            return
        if self.is_long(a, b):
            self._long.add(a)
        ends = self._ends[a] + self._ends.pop(b)
        self._ends[a] = (min(ends), max(ends)) if ends else ()
        self._parent[b] = a

    def is_long(self, a: str, b: str) -> bool:
        """Of the two sets taken together."""
        a, b = self.find(a), self.find(b)
        return a in self._long or b in self._long or any(
            _are_apart(one, other) for one in self._ends[a] for other in self._ends[b]
        )


def _are_apart(one: datetime, other: datetime) -> bool:
    """More than a minute, not counting whole time zones: of two shots in a row, one file may
    tell the local time and the other one that of Greenwich."""
    gap = abs(one - other)
    if gap <= _ZONES + SOON:
        gap = min(gap % _ZONE, -gap % _ZONE)
    return gap > SOON


class _Fits:
    """How well two parts fit: 1 or more is enough."""

    def __init__(
        self,
        pictures: Mapping[str, list[str]],
        part_of: Mapping[str, str],
        burst: list[Link],
        scene: Callable[[str], Scene | None],
        when: Mapping[str, datetime],
    ) -> None:
        self._shoots = _Shoots(when)
        for part, paths in pictures.items():
            for path in paths:
                self._shoots.join(part, path)
        self._pictures = {part: _spread(sorted(paths)) for part, paths in pictures.items()}
        self._scene = scene
        self._next = {_pair(part_of[a], part_of[b]) for a, b in burst}
        self._bursts: dict[str, set[str]] = defaultdict(set)
        shown: dict[str, set[str]] = defaultdict(set)
        for path, run in _runs(burst).items():
            self._bursts[part_of[path]].add(run)
            shown[run].add(part_of[path])
        for parts in shown.values():
            if len(parts) <= SHORT_BURST:
                self._next.update(combinations(sorted(parts), 2))
        shot_in_a_burst = {path: when[path] for link in burst for path in link if path in when}
        self._beside = {part for part, paths in pictures.items() if _is_also_of_another_time(paths, shot_in_a_burst, when)}
        self.of = lru_cache(maxsize=None)(self._of)

    def _of(self, a: str, b: str) -> float:
        pairs = list(self._pairs(a, b))
        if pairs and self._shoots.is_long(a, b) and not self._are_one_burst(a, b):
            return _fit_at_other_times(pairs)
        in_one_burst = not self._bursts[a].isdisjoint(self._bursts[b])
        best = max((fit(one, other) for one, other in pairs), default=0.0)
        found = best / (IN_ONE_BURST if in_one_burst else APART)
        # Just enough: what looks alike is joined first, and time adds the rest.
        return max(found, 1.0) if _pair(a, b) in self._next else found

    def _pairs(self, a: str, b: str) -> Iterable[tuple[Scene, Scene]]:
        some, others = ([s for s in map(self._scene, self._pictures[part]) if s is not None] for part in (a, b))
        return product(some, others)

    def _are_one_burst(self, a: str, b: str) -> bool:
        """Also when one of the two was shot again later. When both were, they are two things
        that somebody came back to, such as two pages of one screen."""
        runs = self._bursts[a] | self._bursts[b]
        again = {a, b} & self._beside
        return len(runs) == 1 and (not again or len(again) == 1 and self._bursts[a] == self._bursts[b])

    def least(self, some: Sequence[str], others: Sequence[str]) -> float:
        """Of all pairs. It stops at one that does not fit."""
        some, others = _spread(some), _spread(others)
        least = float("inf")
        for a in some:
            for b in others:
                least = min(least, self.of(*_pair(a, b)))
                if least < 1:
                    return least
        return least


def _is_also_of_another_time(
    paths: Iterable[str], shot_in_a_burst: Mapping[str, datetime], when: Mapping[str, datetime]
) -> bool:
    """Whether something else is in a part than shots of a burst and their copies."""
    dates = [shot_in_a_burst[path] for path in paths if path in shot_in_a_burst]
    others = [when[path] for path in paths if path in when and path not in shot_in_a_burst]
    if not dates or not others:
        return bool(others)
    first, last = min(dates), max(dates)
    return any(
        not first <= other <= last and _are_apart(other, first) and _are_apart(other, last) for other in others
    )


def _fit_at_other_times(pairs: Iterable[tuple[Scene, Scene]]) -> float:
    """A shot right after another one says nothing here: the rest was shot at other times."""
    best = 0.0
    for one, other in pairs:
        found = fit(one, other) / APART
        if found > best and (found < 1 or shared_detail(one, other) >= SHARED_DETAIL_MIN):
            best = found
    return best


def _join(
    proposed: set[Link], parts: dict[str, list[str]], fits: _Fits, cancelled: Callable[[], bool]
) -> dict[str, str]:
    """``group -> the group it is joined into``, the best fit first.

    A group that grows fits others less well, never better. So what was found before is asked
    again only when its turn comes."""
    parts = {group: list(found) for group, found in parts.items()}
    into = {group: group for group in parts}
    members = {group: [group] for group in parts}
    asked: dict[Link, int] = {}
    waiting: list[tuple[float, str, str, int]] = [(float("-inf"), a, b, 0) for a, b in sorted(proposed)]
    while waiting and not cancelled():
        _, a, b, size = heappop(waiting)
        a, b = _pair(into[a], into[b])
        if a == b:
            continue
        now = len(members[a]) + len(members[b])
        if size != now:
            if asked.get((a, b)) != now:
                asked[a, b] = now
                least = fits.least(parts[a], parts[b])
                if least >= 1:
                    heappush(waiting, (-least, a, b, now))
            continue
        parts[a] = sorted(parts[a] + parts.pop(b))
        for group in members[b]:
            into[group] = a
        members[a] += members.pop(b)
    return into


def _over_one(burst: list[Link], part_of: Mapping[str, str]) -> list[Link]:
    """From each shot to the next but one: somebody walks past, and the burst goes on.
    Files of one part right after each other are one shot: a photo and its copies."""
    after = dict(burst)
    links: list[Link] = []
    for path in after.keys() - after.values():
        shots = [path]
        while path in after:
            path = after[path]
            if part_of[path] != part_of[shots[-1]]:
                shots.append(path)
        links += zip(shots, shots[2:], strict=False)
    return links


def _runs(links: Iterable[Link]) -> dict[str, str]:
    """``path -> its burst``, named by one of its paths."""
    runs: dict[str, str] = {}
    held: dict[str, list[str]] = {}
    for link in links:
        a, b = (runs.setdefault(path, path) for path in link)
        for name in {a, b}:
            held.setdefault(name, [name])
        if a == b:
            continue
        if len(held[a]) < len(held[b]):
            a, b = b, a
        for path in held[b]:
            runs[path] = a
        held[a] += held.pop(b)
    return runs


def _spread(some: Sequence[str]) -> list[str]:
    count = min(len(some), _LOOKS)
    return [some[i * (len(some) - 1) // max(count - 1, 1)] for i in range(count)]


def _pair(a: str, b: str) -> Link:
    return (a, b) if a <= b else (b, a)
