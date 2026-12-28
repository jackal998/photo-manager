"""Finds photos by sentences, examples, a colour and a time. No list of categories anywhere.

A clue is often a wide topic of which only one corner is wanted. So everything the user adds
narrows it: another sentence, a year, a direction picked from the results, a right or a wrong photo.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
import re
import sqlite3

import numpy as np

from scripts.library_trial.traces import COLOURS

# How much the best part of a picture counts beside the whole of it.
PART_WEIGHT = 0.5
# Against one sentence. Measured on wide topics of which one corner was wanted: docs/library/trial.md.
_LIKE_WEIGHT, _UNLIKE_WEIGHT, _DIRECTION_WEIGHT, _NAME_WEIGHT = 2.0, 0.7, 1.5, 2.0
# A word that is in the path of most files, such as the name of the drive, says nothing.
_NAME_SHARE = 0.5
# Two pictures at least this near are shown as one.
_SAME_MOMENT = 0.93
_DIRECTIONS, _DIRECTION_LEAST = 6, 3
# The directions are the kinds among this many of the best photos. Every answer takes a smaller part of
# them, so that the kinds get finer; with a fixed number the third pick undid the second.
_DIRECTION_POOL, _FINER, _FINEST = 200, 0.4, 24
_LOAD_ROWS = 20_000
# How little the common traits of the library are toned down; smaller learns narrower things.
_SHRINK = 10

_YEAR = r"(?:(?:19|20)\d\d|民國\s?\d{1,3})"
_DATE = re.compile(rf"({_YEAR})(?:年|[-/.])?(?:(\d{{1,2}})(?:月|[-/.])?(?:(\d{{1,2}})日?)?)?")
_YEARS = re.compile(rf"({_YEAR})年?\s?[-~–到至]\s?({_YEAR})年?")


@dataclass
class Clue:
    """``sentences`` are vectors, ``names`` the same sentences as words, for folder and file names."""

    sentences: Sequence[np.ndarray] = ()
    names: Sequence[str] = ()
    times: Sequence[tuple[int, int]] = ()
    like: Sequence[int] = ()
    unlike: Sequence[int] = ()
    directions: Sequence[Sequence[int]] = ()
    colour: str = ""


def split_time(text: str) -> tuple[str, list[tuple[int, int]]]:
    """The words of a clue without its dates, and the dates as first and last day (20120503)."""
    words, times = [], []
    text = re.sub(r"民國\s*(\d+)(?:\s+年)?", r"民國\1", text)
    text = re.sub(r"\s*([-~–到至])\s*(?=(?:19|20)\d\d|民國)", r"\1", text)
    for word in text.split():
        if both := _YEARS.fullmatch(word):
            first, last = sorted(_year(year) for year in both.groups())
            times.append((first * 10000, last * 10000 + 9999))
        elif (one := _DATE.fullmatch(word)) and int(one[2] or 1) in range(1, 13) and int(one[3] or 1) in range(1, 32):
            start = _year(one[1]) * 10000 + int(one[2] or 0) * 100 + int(one[3] or 0)
            times.append((start, start + (0 if one[3] else 99 if one[2] else 9999)))
        else:
            words.append(word)
    return " ".join(words), times


def _year(text: str) -> int:
    return int(text) if text.isdigit() else 1911 + int(re.sub(r"\D", "", text))


class Library:
    """All traces in memory, so that a clue is compared with every one of them."""

    def __init__(self, db: sqlite3.Connection, width: int) -> None:
        rows = db.execute(
            "SELECT id, colours, path, taken FROM photo WHERE state IN ('whole', 'all') ORDER BY id"
        ).fetchall()
        self.ids = np.array([row[0] for row in rows], np.int64)
        self._row_of = {photo: row for row, photo in enumerate(self.ids.tolist())}
        self._colours = np.array([np.frombuffer(row[1], np.float32) for row in rows]).reshape(-1, len(COLOURS))
        self._paths = [row[2].casefold() for row in rows]
        self._days = np.array([_day(row[3]) for row in rows], np.int64)
        self._whole, self._whole_of = _load(db, "part = 0", width, self._row_of)
        self._part, self._part_of = _load(db, "part > 0", width, self._row_of)
        self.traces = len(self._whole) + len(self._part)
        # One vector for each photo; the moments of a video are averaged.
        self._mean = _unit(_by_photo(np.add, self._whole, self._whole_of, len(rows), 0.0))
        self._centre = self._mean.mean(axis=0) if len(rows) else np.zeros(width, np.float32)
        spread = self._mean - self._centre
        covariance = spread.T @ spread / max(1, len(rows))
        shrink = _SHRINK * np.trace(covariance) / width + 1e-6
        self._sharpen = np.linalg.inv(covariance + shrink * np.eye(width, dtype=np.float32)).astype(np.float32)

    def rank(self, clue: Clue, part_weight: float = PART_WEIGHT) -> list[int]:
        """All photos of the wanted time, best first."""
        score = np.zeros(len(self.ids), np.float32)
        fits = [_even(self._fit(sentence, part_weight)) for sentence in clue.sentences]
        fits += [_even(np.sqrt(self._colours[:, COLOURS.index(clue.colour)]))] if clue.colour in COLOURS else []
        if fits:
            # A photo has to fit every sentence: the worst one counts.
            score += _even(np.min(fits, axis=0))
        for name in clue.names:
            score += _NAME_WEIGHT * self.named(name)
        for photos, weight in ((clue.like, _LIKE_WEIGHT), (clue.unlike, -_UNLIKE_WEIGHT),
                               *((direction, _DIRECTION_WEIGHT) for direction in clue.directions)):
            examples = self._vectors(photos)
            if len(examples):
                shared = self._sharpen @ (examples.mean(axis=0) - self._centre)
                score += weight * _even(self._mean @ shared)
        order = np.argsort(-score, kind="stable")
        for first, last in clue.times:
            order = order[(self._days[order] >= first) & (self._days[order] <= last)]
        return self.ids[order].tolist()

    def named(self, name: str) -> np.ndarray:
        """Which photos have the word in the name of a folder or of the file."""
        name = name.casefold().strip()
        found = np.array([len(name) > 1 and name in path for path in self._paths], bool)
        return found if found.sum() <= _NAME_SHARE * len(found) else np.zeros(len(found), bool)

    def kind(self, photo: int) -> str:
        """The ending of the file, such as DNG."""
        return os.path.splitext(self._paths[self._row_of[photo]])[1].lstrip(".").upper()

    def folded(self) -> dict[str, tuple[int, int]]:
        """For each kind of file, how many there are and how many look the same as one of another kind.

        On the page such a photo may be behind the other one, under "more that look the same".
        """
        kinds = np.array([self.kind(photo) for photo in self.ids.tolist()])
        found = {}
        for kind in sorted(set(kinds.tolist())):
            own, other = self._mean[kinds == kind], self._mean[kinds != kind].T
            twins = sum(int(((own[at:at + 512] @ other).max(axis=1) >= _SAME_MOMENT).sum())
                        for at in range(0, len(own), 512)) if other.size else 0
            found[kind] = (len(own), twins)
        return found

    def undated(self) -> int:
        return int((self._days == 0).sum())

    def moments(self, ranked: list[int], most: int, marked: Sequence[int] = ()) -> list[list[int]]:
        """Up to ``most`` groups: the best photo, then those that look nearly the same.

        Photos in ``marked``, and those that look nearly the same as one of them, are left out: the
        user has answered for them, and should see what is new.
        """
        leads = np.empty((most, self._mean.shape[1]), np.float32)
        answered = self._vectors(marked)
        groups: list[list[int]] = []
        for photo in ranked[: most * 5 + 5 * len(marked)]:
            vector = self._mean[self._row_of[photo]]
            if photo in marked or len(answered) and (answered @ vector).max() >= _SAME_MOMENT:
                continue
            near = leads[: len(groups)] @ vector
            if len(near) and near.max() >= _SAME_MOMENT:
                groups[int(near.argmax())].append(photo)
            elif len(groups) < most:
                leads[len(groups)] = vector
                groups.append([photo])
        return groups

    def directions(self, ranked: list[int], picked: int = 0) -> list[list[int]]:
        """The kinds of photos among the best ones, each with its most typical photo first.

        ``picked`` is how often the user has narrowed the search by example already. A series counts
        as one photo, else one afternoon would fill all the kinds.
        """
        most = max(_FINEST, round(_DIRECTION_POOL * _FINER ** picked))
        pool = [group[0] for group in self.moments(ranked, most)]
        if len(pool) < _DIRECTIONS * _DIRECTION_LEAST:
            return []
        vectors = _unit(self._vectors(pool) - self._centre)
        # Begin with the best photo, then always the one that is least like those before.
        middles = vectors[:1]
        while len(middles) < _DIRECTIONS:
            middles = np.vstack([middles, vectors[(vectors @ middles.T).max(axis=1).argmin()]])
        for _ in range(10):
            kind = (vectors @ middles.T).argmax(axis=1)
            middles = _unit(np.stack([vectors[kind == k].sum(axis=0) if (kind == k).any() else middles[k]
                                      for k in range(_DIRECTIONS)]))
        fit = vectors @ middles.T
        kind = fit.argmax(axis=1)
        members = [np.flatnonzero(kind == k) for k in range(_DIRECTIONS)]
        return [[pool[row] for row in rows[np.argsort(-fit[rows, k], kind="stable")]]
                for k, rows in enumerate(members) if len(rows) >= _DIRECTION_LEAST]

    def _fit(self, sentence: np.ndarray, part_weight: float) -> np.ndarray:
        whole = _by_photo(np.maximum, self._whole @ sentence, self._whole_of, len(self.ids), -1.0)
        if not part_weight or not len(self._part):
            return whole
        part = _by_photo(np.maximum, self._part @ sentence, self._part_of, len(self.ids), -1.0)
        return (1 - part_weight) * whole + part_weight * np.maximum(whole, part)

    def _vectors(self, photos: Sequence[int]) -> np.ndarray:
        return self._mean[[self._row_of[photo] for photo in photos if photo in self._row_of]]


def _day(taken: str | None) -> int:
    """20120503 from a date in any of the forms a list has; 0 without one."""
    found = re.match(r"(\d{4})\D?(\d\d)\D?(\d\d)", taken or "")
    return int("".join(found.groups())) if found else 0


def _load(db, where: str, width: int, row_of: dict[int, int]) -> tuple[np.ndarray, np.ndarray]:
    total = db.execute(f"SELECT COUNT(*) FROM trace WHERE {where}").fetchone()[0]
    vectors, owners, at = np.empty((total, width), np.float32), np.empty(total, np.int64), 0
    rows = db.execute(f"SELECT photo, vector FROM trace WHERE {where}")
    while (some := rows.fetchmany(_LOAD_ROWS)) and at < total:
        some = [row for row in some if row[0] in row_of][: total - at]
        vectors[at:at + len(some)] = np.frombuffer(b"".join(r[1] for r in some), np.float16).reshape(-1, width)
        owners[at:at + len(some)] = [row_of[row[0]] for row in some]
        at += len(some)
    return vectors[:at], owners[:at]


def _by_photo(join: np.ufunc, values: np.ndarray, owners: np.ndarray, photos: int, start: float) -> np.ndarray:
    out = np.full((photos, *values.shape[1:]), start, np.float32)
    join.at(out, owners, values)
    return out


def _even(score: np.ndarray) -> np.ndarray:
    """The same scale for every kind of clue, so that they can be added."""
    return (score - score.mean()) / (score.std() + 1e-6) if len(score) else score


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-6)
