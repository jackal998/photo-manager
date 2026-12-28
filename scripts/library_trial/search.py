"""Finds photos by a sentence, by examples and by a colour. No list of categories anywhere."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
import sqlite3

import numpy as np

from scripts.library_trial.traces import COLOURS

# How much the best part of a picture counts beside the whole of it.
PART_WEIGHT = 0.5
# A few examples say more about their own background than about what was meant, so they only lean on
# the sentence, and more so the more there are. Learned harder, they made the next results worse.
_EXAMPLE_WEIGHT = 0.4
_FEW = 6
# A refused photo pushes away only what looks much like it, and more like it than like a wanted one.
_REFUSED_WEIGHT = 1.5
_ALIKE_FROM, _ALIKE_RANGE = 0.75, 0.15
# Two pictures at least this near are shown as one.
_SAME_MOMENT = 0.93
# How little the common traits of the library are toned down; smaller learns narrower things.
_SHRINK = 10
_LOAD_ROWS = 20_000


@dataclass
class Clue:
    text: str = ""
    like: list[int] = field(default_factory=list)
    unlike: list[int] = field(default_factory=list)
    colour: str = ""


class Library:
    """All traces in memory, so that a clue is compared with every one of them."""

    def __init__(self, db: sqlite3.Connection, width: int) -> None:
        rows = db.execute("SELECT id, colours FROM photo WHERE state IN ('whole', 'all') ORDER BY id").fetchall()
        self.ids = np.array([row[0] for row in rows], np.int64)
        self._row_of = {photo: row for row, photo in enumerate(self.ids.tolist())}
        self._colours = np.array([np.frombuffer(row[1], np.float32) for row in rows]).reshape(-1, len(COLOURS))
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

    def rank(self, clue: Clue, sentence: np.ndarray | None, part_weight: float = PART_WEIGHT) -> list[int]:
        """All photos, best first. ``sentence`` is the vector of the text of the clue."""
        score = np.zeros(len(self.ids), np.float32)
        if sentence is not None:
            score += _even(self._fit(sentence, part_weight))
        like, unlike = self._vectors(clue.like), self._vectors(clue.unlike)
        if len(like):
            shared = self._sharpen @ (like.mean(axis=0) - self._centre)
            score += _EXAMPLE_WEIGHT * len(like) / (len(like) + _FEW) * _even(self._mean @ shared)
        if len(unlike):
            wanted = np.maximum(_nearest(self._mean, like), _ALIKE_FROM)
            score -= _REFUSED_WEIGHT * np.clip((_nearest(self._mean, unlike) - wanted) / _ALIKE_RANGE, 0, 1)
        if clue.colour in COLOURS:
            score += _even(np.sqrt(self._colours[:, COLOURS.index(clue.colour)]))
        return self.ids[np.argsort(-score, kind="stable")].tolist()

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

    def _fit(self, sentence: np.ndarray, part_weight: float) -> np.ndarray:
        whole = _by_photo(np.maximum, self._whole @ sentence, self._whole_of, len(self.ids), -1.0)
        if not part_weight or not len(self._part):
            return whole
        part = _by_photo(np.maximum, self._part @ sentence, self._part_of, len(self.ids), -1.0)
        return (1 - part_weight) * whole + part_weight * np.maximum(whole, part)

    def _vectors(self, photos: Sequence[int]) -> np.ndarray:
        return self._mean[[self._row_of[photo] for photo in photos if photo in self._row_of]]


def _nearest(vectors: np.ndarray, others: np.ndarray) -> np.ndarray:
    """For each vector, how near the nearest of the others is."""
    return (vectors @ others.T).max(axis=1) if len(others) else np.zeros(len(vectors), np.float32)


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
