"""Puts all photos in the order in which they fit a clue: words, picked photos, a colour, a time, a place.

No list of categories anywhere. Two things are added up: how well a photo fits the words, and how much it has in common with
the photos the user picked. The second never weighs more than :data:`_PICKED`, so a word that is added later is still heard
after many picks.

The numbers here were not set by taste: they were fitted in the search trial, on random sets of photos that people described
alike, and checked on others. docs/library/search.md says how.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
import re
import threading
from types import MappingProxyType

import numpy as np

from core.app_service.library_traces import COLOURS
from core.app_service.search_letters import Lettered
from core.app_service.search_when import Span
from infrastructure.library import PhotoFacts
from infrastructure.places import Place, Places, between, on_ball
from infrastructure.search_model import WIDTH
from infrastructure.traces import Trace

PHOTO, VIDEO = KINDS = ("photo", "video")

# How sharply the words tell photos apart.
_WORDS = 0.02
# How much the best part of a picture counts beside the whole of it.
_PART = 0.5
# About so many parts are compared at a time.
_ROWS = 4096
# How much many picked photos count together, against one sentence, and how many make half of that. One photo alone says
# little about what is meant: if it counts for much, the next photos get worse at first.
_PICKED, _HALF = 2.0, 4
_UNLIKE = 0.5  # one "not this" against one pick
_NAME = 5.0
# A photo of an unknown place comes after those that are known to be there, unless it looks the part.
_UNKNOWN_PLACE, _MAYBE_PLACE = -4.0, 2.0
# In days: one photo this near in time tells the place; one before and one after may be further away.
_NEAR, _FAR = 1 / 12, 1.0
# How likely a photo fits a clue, from how far it stands out. Only for "recent", where it is weighed
# against how many newer days fit as well.
_FIT_SLOPE, _FIT_START = 1.14, -4.9
# A word that is in the path of most files, such as the name of the drive, says nothing.
_NAME_SHARE = 0.5
# Two pictures at least this near are shown as one.
_SAME_MOMENT = 0.93
# What several words weigh together. They are one sentence and never compared one by one: of 1,000 vague clues with four words
# 75% bring the photo into the first 24 that way, and 50% when each word is added up as well.
_SEVERAL = 3.0
# What a photo loses for each year (or month, for a clue about a month) outside a time that is said loosely, the most it can lose, and
# how far away one without a date is taken to be. People are often wrong by a year or two.
_OFF, _MOST_OFF, _UNDATED_OFF = 1.0, 4.0, 1.5


@dataclass(frozen=True)
class Clue:
    """``sentence`` is all that was typed, as the model understands it. ``names`` are the same words, for the names of folders and files
    and for the letters in the photos."""

    sentence: np.ndarray | None = None
    names: Sequence[str] = ()
    # A photo has to fit every one of the times, and fits one by being in any of its spans. ``about``: times that were said loosely.
    times: Sequence[Sequence[Span]] = ()
    about: Sequence[Sequence[Span]] = ()
    is_newest: bool = False
    right: Sequence[int] = ()  # the photos that were picked
    wrong: Sequence[int] = ()
    colour: str = ""
    kind: str = ""  # only photos or only videos: one of KINDS
    # Each with the vector of its name, for photos of an unknown place.
    places: Sequence[tuple[Place, np.ndarray]] = ()


class Ranking:
    """All photos that were looked at, in memory, so that a clue is compared with every one of them."""

    def __init__(
        self, photos: Iterable[PhotoFacts], traces: Iterable[Trace], places: Places, texts: Mapping[str, str] = MappingProxyType({}),
    ) -> None:
        """``texts``: what is written in them, by the SHA-256 of the file."""
        of = defaultdict(list)
        for photo in photos:
            of[photo.sha256].append(photo)
        size = sum(map(len, of.values()))
        self._colours = np.zeros((size, len(COLOURS)), np.float32)
        # One vector for each photo. The moments of a video are averaged, and they are kept one by one as well.
        self._mean = np.zeros((size, WIDTH), np.float32)
        self._look = np.zeros_like(self._mean)
        parts, moments, known = _Rows(), _Rows(), []
        for trace in traces:
            for photo in of.pop(trace.sha256, ()):
                row, vectors = len(known), trace.vectors.astype(np.float32)
                known.append(photo)
                self._colours[row] = trace.colours
                self._mean[row] = vectors.mean(axis=0) if photo.is_video else vectors[0]
                if not photo.is_video and len(vectors) > 1:
                    self._look[row] = vectors[1:].mean(axis=0)
                (moments if photo.is_video else parts).add(row, vectors if photo.is_video else vectors[1:])
        self._colours, self._mean = self._colours[:len(known)], self._mean[:len(known)]
        _make_unit(self._mean)
        self._parts, self._moments = parts.done(), moments.done()
        # What the picks are compared by: the whole and its parts, half and half.
        self._look = self._look[:len(known)]
        _make_unit(self._look)
        self._look += self._mean
        _make_unit(self._look)
        self._is_told_apart, self._telling = False, threading.Lock()

        self.numbers = np.array([photo.number for photo in known], np.int64)
        self._row_of = {photo.number: row for row, photo in enumerate(known)}
        written = {row: texts[photo.sha256] for row, photo in enumerate(known) if photo.sha256 in texts}
        self._letters = Lettered(written, len(known), places.plain)
        self._is_video = np.array([photo.is_video for photo in known], bool)
        self._paths = ["\n".join(photo.paths).casefold() for photo in known]
        self._days = np.array([_day(photo.taken) for photo in known], np.int64)
        self._time = np.array([_time(photo.taken) for photo in known], np.float64)
        self._places = places
        self._points = np.zeros((len(known), 3), np.float32)
        at = np.array([row for row, photo in enumerate(known) if photo.lat is not None and photo.lon is not None], np.int64)
        lat, lon = np.array([(known[row].lat, known[row].lon) for row in at], np.float64).reshape(-1, 2).T
        self._points[at] = on_ball(lat, lon)
        areas = np.full((len(known), 3), -1)
        areas[at] = places.where(lat, lon)
        self._areas = between(self._time, areas, self._points.any(axis=1), _NEAR, _FAR)

    def __len__(self) -> int:
        return len(self.numbers)

    def be_ready_for_picks(self) -> np.ndarray:
        """Not needed before something was picked, and the first answer does not wait for it."""
        with self._telling:
            if not self._is_told_apart:
                self._look, self._is_told_apart = _telling_apart(self._look), True
            return self._look

    def rank(self, clue: Clue) -> list[int]:
        """All photos of the wanted time and place, best first."""
        score = np.zeros(len(self), np.float32)
        if clue.sentence is not None:
            score += (_SEVERAL if len(clue.names) > 1 else 1.0) * self._fit(clue.sentence) / _WORDS
        if clue.colour:
            score += np.log(self._colours[:, COLOURS.index(clue.colour)] + 0.02)
        for name in clue.names:
            score += _NAME * self._named(name)
        score += self._letters.told(clue.names)
        score += self._alike(clue.right, clue.wrong)
        for spans in clue.about:
            score -= _OFF * np.minimum(self._years_off(spans), _MOST_OFF)
        left = self._is_video == (clue.kind == VIDEO) if clue.kind else np.ones(len(self), bool)
        for place, _ in clue.places:
            if not place.is_strict:
                score += _MAYBE_PLACE * self.taken_in(place)[0]
        if bound := [(place, vector) for place, vector in clue.places if place.is_strict]:
            inside, elsewhere = self._bound_to([place for place, _ in bound])
            left &= ~elsewhere
            looks = np.max([self._fit(vector, is_close=False) for _, vector in bound], axis=0) / _WORDS
            if len(looks):
                score += np.where(inside, 0, _UNKNOWN_PLACE + np.minimum(0, looks - np.quantile(looks, 0.99)))
        if clue.is_newest and len(score):
            score = self._newest(score)
        # What fits equally well comes with the newest first, and always in the same order.
        order = np.lexsort((self.numbers, np.nan_to_num(-self._time, nan=np.inf), -score))
        order = order[left[order]]
        for spans in clue.times:
            days = self._days[order]
            order = order[np.any([(days >= first) & (days <= last) for first, last in spans], axis=0)]
        return self.numbers[order].tolist()

    def taken_in(self, place: Place) -> tuple[np.ndarray, np.ndarray]:
        """Which photos were taken there, and which are known to be of elsewhere. A folder name counts too."""
        inside, elsewhere = self._places.inside(place, self._areas, self._points)
        inside |= self._named(place.name) & ~elsewhere
        return inside, elsewhere

    def unknown_place(self, places: Sequence[Place]) -> set[int]:
        """The photos of which nobody can say whether they were taken there."""
        inside, elsewhere = self._bound_to(places)
        return set(self.numbers[~inside & ~elsewhere].tolist())

    def undated(self, among: Sequence[int] | None = None) -> int:
        """How many have no date, of all photos or of these."""
        days = self._days if among is None else self._days[self._rows(among)]
        return int((days == 0).sum())

    def days_of(self, photos: Iterable[int]) -> list[int]:
        """The days they were taken, such as 20120503."""
        return sorted({int(self._days[row]) for row in self._rows(photos)} - {0})

    def taken_on(self, days: Collection[int]) -> int:
        """How many photos were taken on these days."""
        return int(np.isin(self._days, list(days)).sum())

    def moments(
        self, ranked: Sequence[int], most: int, done: Collection[int] = (), unwanted: Sequence[int] = (), start: int = 0,
        let_go: Collection[int] = (),
    ) -> tuple[list[list[int]], int]:
        """Up to ``most`` groups from the place ``start`` on, and the place where the next ones begin.

        A group is the best photo, then those that look nearly the same. Photos in ``done`` are left out, for the page
        shows them elsewhere, and so are the ``unwanted`` ones with all that look nearly the same. Those the user picked
        once and ``let_go`` again are always there.
        """
        leads = np.empty((most, WIDTH), np.float32)
        refused = self._mean[self._rows(unwanted)]
        groups: list[list[int]] = []
        for at in range(start, len(ranked)):
            photo = ranked[at]
            if photo in done or photo not in self._row_of:
                continue
            vector = self._mean[self._row_of[photo]]
            if len(refused) and photo not in let_go and (refused @ vector).max() >= _SAME_MOMENT:
                continue
            near = leads[:len(groups)] @ vector
            if len(near) and near.max() >= _SAME_MOMENT:
                groups[int(near.argmax())].append(photo)
            elif len(groups) == most:
                return groups, at
            else:
                leads[len(groups)] = vector
                groups.append([photo])
        return groups, len(ranked)

    def around(self, wanted: Iterable[int], among: Collection[int], done: Collection[int] = ()) -> dict[int, int]:
        """The photos ``among`` these from shortly before and after the ``wanted`` ones, and how many minutes lie between.

        First the nearest to each wanted photo, then the second nearest to each, so that one long series does not take
        all the places.
        """
        # Midnight sharp stands for a day of which nobody knows the time.
        time = np.where(self._time % 1 == 0, np.nan, self._time)
        of = time[self._rows(wanted)]
        of = np.unique(of[~np.isnan(of)])
        rows = np.flatnonzero(~np.isnan(time) & np.isin(self.numbers, list(among)) & ~np.isin(self.numbers, list(done)))
        if not len(of) or not len(rows):
            return {}
        after = np.searchsorted(of, time[rows])
        sides = np.stack([np.clip(after - 1, 0, None), np.clip(after, None, len(of) - 1)])
        apart = np.abs(of[sides] - time[rows])
        nearest, apart = sides[apart.argmin(axis=0), np.arange(len(rows))], apart.min(axis=0)
        close = apart <= _NEAR
        rows, nearest, apart = rows[close], nearest[close], apart[close]
        order = np.lexsort((apart, nearest))
        turn = np.empty(len(rows), int)
        turn[order] = np.arange(len(rows)) - np.searchsorted(nearest[order], nearest[order])
        order = np.lexsort((apart, turn))
        return {int(self.numbers[rows[at]]): round(apart[at] * 1440) for at in order}

    # --- What a photo gets for each part of a clue ------------------------------------------

    def _fit(self, sentence: np.ndarray, is_close: bool = True) -> np.ndarray:
        """A video fits by its best moment, and a picture also by its best part when it ``is_close``."""
        whole = self._mean @ sentence
        whole = self._moments.best(sentence, whole, -np.inf)
        return (1 - _PART) * whole + _PART * self._parts.best(sentence, whole, whole) if is_close else whole

    def _named(self, name: str) -> np.ndarray:
        """Which photos have the word in the name of a folder or of a file."""
        name = name.casefold().strip()
        found = np.array([len(name) > 1 and name in paths for paths in self._paths], bool)
        return found if found.sum() <= _NAME_SHARE * len(found) else np.zeros(len(found), bool)

    def _bound_to(self, places: Sequence[Place]) -> tuple[np.ndarray, np.ndarray]:
        """The same as :meth:`taken_in` for several places: 韓國首爾 is the one in the other, 日本 韓國 is either."""
        inside, elsewhere = (np.array(part) for part in zip(*map(self.taken_in, places)))
        if inside.all(axis=0).any():
            return inside.all(axis=0), elsewhere.any(axis=0)
        return inside.any(axis=0), elsewhere.all(axis=0)

    def _years_off(self, spans: Sequence[Span]) -> np.ndarray:
        """How far each photo is outside the nearest of the spans: in years, or in the length of a span that is shorter, a month at least."""
        taken, off = _in_years(self._days), np.full(len(self._days), np.inf)
        for first, last in spans:
            start, end = _in_years(np.array([first, last]))
            unit = np.clip(end - start, 1 / 12, 1)
            off = np.minimum(off, np.maximum(0, np.maximum(start - taken, taken - end)) / unit)
        return np.where(self._days == 0, _UNDATED_OFF, off)

    def _newest(self, score: np.ndarray) -> np.ndarray:
        """"Recent" is no number of days: it means the last times this happened.

        So a photo loses by the number of newer days that have a fitting photo. Photos without a date
        count as older than all others.
        """
        fit = 1 / (1 + np.exp(-(_FIT_SLOPE * (score - score.mean()) / (score.std() + 1e-6) + _FIT_START)))
        days, of = np.unique(self._days, return_inverse=True)
        best = np.zeros(len(days))
        np.maximum.at(best, of, fit)
        newer = np.cumsum(best[::-1])[::-1] - best
        # The day itself decides only between photos that are equal in everything else.
        return np.log(fit) - np.log1p(newer[of]) + 1e-9 * of

    def _alike(self, right: Sequence[int], wrong: Sequence[int]) -> np.ndarray | float:
        """How much each photo has in common with the picked ones, and not with those the user does not want."""
        liked, unliked = self._rows(right), self._rows(wrong)
        if not liked and not unliked:
            return 0.0
        wanted, look = np.zeros(WIDTH, np.float32), self.be_ready_for_picks()
        if liked:
            wanted += look[liked].mean(axis=0)
        if unliked:
            wanted -= _UNLIKE * look[unliked].mean(axis=0)
        alike = look @ wanted
        said = len(liked) + _UNLIKE * len(unliked)
        return _PICKED * said / (said + _HALF) * (alike - alike.mean()) / (alike.std() + 1e-6)

    def _rows(self, photos: Iterable[int]) -> list[int]:
        return [self._row_of[photo] for photo in photos if photo in self._row_of]


class _Rows:
    """Vectors of which a photo has several, as whole numbers up to 127: a quarter of the memory, and the order stays the same."""

    def __init__(self) -> None:
        self._waiting: list[np.ndarray] = []
        self._n_waiting = 0
        self._blocks: list[tuple[np.ndarray, np.ndarray]] = []  # the numbers, and what each row was divided by
        self._photos: list[int] = []
        self._photo_of = np.empty(0, np.int64)

    def add(self, photo: int, vectors: np.ndarray) -> None:
        n = len(vectors)
        if not n:  # as long as only the whole of each photo was looked at, none has any
            return
        self._waiting.append(vectors)
        self._photos += [photo] * n
        self._n_waiting += n
        if self._n_waiting >= _ROWS:
            self._pack()

    def _pack(self) -> None:
        """Into large pieces of memory: many small ones would not all be given back."""
        rows = np.concatenate(self._waiting)
        scale = np.maximum(np.abs(rows).max(axis=1), 1e-6) / 127
        self._blocks.append((np.rint(rows / scale[:, None]).astype(np.int8), scale))
        self._waiting, self._n_waiting = [], 0

    def done(self) -> _Rows:
        if self._waiting:
            self._pack()
        self._photo_of = np.array(self._photos, np.int64)
        self._photos = []
        return self

    def best(self, sentence: np.ndarray, otherwise: np.ndarray, least: np.ndarray | float) -> np.ndarray:
        """The best fit of each photo, not below ``least``, and ``otherwise`` for one that has no vectors here."""
        if not self._blocks:
            return otherwise
        fits = np.concatenate([(rows.astype(np.float32) @ sentence) * scale for rows, scale in self._blocks])
        best = np.full(len(otherwise), -np.inf, np.float32)
        np.maximum.at(best, self._photo_of, fits)
        return np.where(np.isfinite(best), np.maximum(best, least), otherwise)


def _day(taken: str | None) -> int:
    """20120503; 0 without a date."""
    found = re.match(r"(\d{4})-(\d\d)-(\d\d)", taken or "")
    return int("".join(found.groups())) if found else 0


def _in_years(days: np.ndarray) -> np.ndarray:
    """20120503 as 2012.34. The open ends of a span, 20120000 and 20129999, are the ends of that year."""
    return days // 10000 + (np.clip(days // 100 % 100, 1, 12) - 1) / 12 + (np.clip(days % 100, 1, 31) - 1) / 372


def _time(taken: str | None) -> float:
    """A date with its time of day, in days; NaN without one."""
    found = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:T(\d\d):(\d\d))?", taken or "")
    try:
        year, month, day, hour, minute = (int(part or 0) for part in found.groups())
        return date(year, month, day).toordinal() + hour / 24 + minute / 1440
    except (AttributeError, ValueError):
        return float("nan")


def _make_unit(vectors: np.ndarray) -> None:
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-6)


def _telling_apart(vectors: np.ndarray) -> np.ndarray:
    """The same vectors, in which what many photos have in common counts little and what is rare counts much.

    Without it two photos are alike mostly by what all photos share, and picking right ones changes next to nothing.
    """
    if not len(vectors):
        return vectors
    own = vectors - vectors.mean(axis=0)
    spread, along = np.linalg.eigh((own.T @ own / len(own)).astype(np.float64))
    own = own @ (along / np.sqrt(np.maximum(spread, 0) + spread.mean() + 1e-9)).astype(np.float32)
    _make_unit(own)
    return own
