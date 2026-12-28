"""Finds photos by a sentence, by examples and by a colour. No list of categories anywhere."""
from __future__ import annotations

from dataclasses import dataclass, field
import sqlite3

import numpy as np

from scripts.library_trial.traces import COLOURS

# How much the best part of a picture counts beside the whole of it.
PART_WEIGHT = 0.5
_EXAMPLE_WEIGHT = 1.5
_REFUSED_WEIGHT = 0.3
# Two pictures at least this near are shown as one.
_SAME_MOMENT = 0.93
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
        shrink = 0.1 * np.trace(covariance) / width + 1e-6
        self._sharpen = np.linalg.inv(covariance + shrink * np.eye(width, dtype=np.float32)).astype(np.float32)

    def rank(self, clue: Clue, sentence: np.ndarray | None, part_weight: float = PART_WEIGHT) -> list[int]:
        """All photos, best first. ``sentence`` is the vector of the text of the clue."""
        score = np.zeros(len(self.ids), np.float32)
        if sentence is not None:
            score += _even(self._fit(sentence, part_weight))
        direction = self._learned(clue)
        if direction is not None:
            score += _EXAMPLE_WEIGHT * _even(self._mean @ direction)
        if clue.colour in COLOURS:
            score += _even(np.sqrt(self._colours[:, COLOURS.index(clue.colour)]))
        for photo in clue.unlike:
            if photo in self._row_of:
                score[self._row_of[photo]] = -np.inf
        return self.ids[np.argsort(-score, kind="stable")].tolist()

    def moments(self, ranked: list[int], most: int) -> list[list[int]]:
        """Up to ``most`` groups: the best photo, then those that look nearly the same."""
        leads = np.empty((most, self._mean.shape[1]), np.float32)
        groups: list[list[int]] = []
        for photo in ranked[: most * 5]:
            vector = self._mean[self._row_of[photo]]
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

    def _learned(self, clue: Clue) -> np.ndarray | None:
        """What the examples have in common and the rest of the library does not."""
        like, unlike = (self._mean[[self._row_of[p] for p in photos if p in self._row_of]]
                        for photos in (clue.like, clue.unlike))
        if not len(like) and not len(unlike):
            return None
        wanted = like.mean(axis=0) - self._centre if len(like) else 0
        unwanted = unlike.mean(axis=0) - self._centre if len(unlike) else 0
        return self._sharpen @ (wanted - _REFUSED_WEIGHT * unwanted)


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
