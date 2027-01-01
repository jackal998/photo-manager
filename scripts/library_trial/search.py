"""Finds photos by words, answers, a colour and a time. No list of categories anywhere.

Two things are added up: how well a photo fits the words, and how much it has in common with the photos the
user picked. The second never weighs more than :data:`_PICKED`, so a word that is added later is still heard after
many picks.
"""
from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import zip_longest
import os
import re
import sqlite3

import numpy as np

from scripts.library_trial.meanings import Meaning
from scripts.library_trial.places import Place, Places, between, on_ball
from scripts.library_trial.traces import COLOURS
from scripts.library_trial.when import Span

# How much the best part of a picture counts beside the whole of it.
PART_WEIGHT = 0.5
# How sharply each kind of evidence tells photos apart. Not set by taste: fitted on random sets of
# photos that people described alike, checked on others. See simulate.py and docs/library/trial.md.
_WORDS = 0.02
# How much many picked photos count together, against one sentence, and how many make half of that. One photo alone says
# little about what is meant: if it counts for much, the next photos get worse at first.
_PICKED, _HALF = 2.0, 4
_UNLIKE = 0.5  # one "not this" against one pick
_NAME = 5.0
# How often a word that names the wanted photo is also written in it. The result hardly depends on it.
_WRITTEN = 0.3
# In a clue of several words, what a word somewhere in a page of text counts at least, against a sign with nothing else on it.
# The sentence weighs more there, so the page does not crowd out the photos, and a document is remembered by such words.
_MENTIONED = 0.5
_LATIN, _NO_SIGN = re.compile(r"[a-z0-9]+"), re.compile(r"[^\w\n]|_")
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
_LOAD_ROWS = 20_000
# What several words weigh together. They are one sentence and never compared one by one: of 1,000 vague clues with four words
# 75% bring the photo into the first 24 that way, and 50% when each word is added up as well.
_SEVERAL = 3.0
# What the typed word itself still counts once the user said what it means. See docs/library/trial.md.
_WORD_WITH_MEANING = 0.5
# And what all that the dictionary knows of the typed words counts beside them, when the user chose no meaning.
_CAN_MEAN = 0.5
# What a photo loses for each year (or month, for a clue about a month) outside a time that is said loosely, the most it can lose, and
# how far away one without a date is taken to be. People are often wrong by a year or two.
_OFF, _MOST_OFF, _UNDATED_OFF = 1.0, 4.0, 1.5


def one_sentence(words: Sequence[str], explained: bool = False) -> tuple[list[str], list[float]]:
    """What is looked for when all of this was said, and what it weighs. ``explained``: the user said what a word means."""
    if not words:
        return [], []
    return [" ".join(words)], [_SEVERAL if len(words) > 1 else _WORD_WITH_MEANING if explained else 1.0]


@dataclass
class Answer:
    """What the user said of a photo: "right" or "not"."""

    photo: int
    kind: str


@dataclass
class Clue:
    """``sentences`` are vectors, ``names`` the same sentences as words, for folder and file names."""

    sentences: Sequence[np.ndarray] = ()
    names: Sequence[str] = ()
    times: Sequence[Sequence[Span]] = ()
    newest: bool = False
    answers: Sequence[Answer] = ()
    colour: str = ""
    # Each with the vector of its name, for photos of an unknown place.
    places: Sequence[tuple[Place, np.ndarray]] = ()
    # What each sentence counts, 1 where nothing is said.
    weights: Sequence[float] = ()
    # For each word of which the user said what it means: those meanings, each with the vector of its English.
    meant: Sequence[Sequence[tuple[Meaning, np.ndarray]]] = ()
    # For each other word of the dictionary what it can mean, as vectors of the English.
    can_mean: Sequence[Sequence[np.ndarray]] = ()
    # Times that were said loosely.
    about: Sequence[Sequence[Span]] = ()


class Library:
    """All traces in memory, so that a clue is compared with every one of them."""

    def __init__(self, db: sqlite3.Connection, width: int, places: Places | None = None) -> None:
        rows = db.execute(
            "SELECT id, colours, path, taken, spot FROM photo WHERE state IN ('whole', 'all') ORDER BY id"
        ).fetchall()
        self.ids = np.array([row[0] for row in rows], np.int64)
        self._row_of = {photo: row for row, photo in enumerate(self.ids.tolist())}
        self._colours = np.array([np.frombuffer(row[1], np.float32) for row in rows]).reshape(-1, len(COLOURS))
        self._paths = [row[2].casefold() for row in rows]
        self._days = np.array([_day(row[3]) for row in rows], np.int64)
        self.places = places
        self._points = np.zeros((len(rows), 3), np.float32)
        self._areas = np.full((len(rows), 3), -1)
        self._time = np.array([_time(row[3]) for row in rows])
        spots = [(row, *map(float, facts[4].split(","))) for row, facts in enumerate(rows) if facts[4]]
        if places is not None and spots:
            at = np.array([spot[0] for spot in spots])
            lat, lon = (np.array([spot[part] for spot in spots]) for part in (1, 2))
            self._points[at] = on_ball(lat, lon)
            self._areas[at] = places.where(lat, lon)[0]
            self._areas = between(self._time, self._areas, self._points.any(axis=1), _NEAR, _FAR)
        self._plain = places.plain if places is not None else str.casefold
        texts = [(self._row_of[photo], self._plain(text))
                 for photo, text in db.execute("SELECT photo, text FROM written WHERE text <> ''") if photo in self._row_of]
        self._with_letters = np.array([row for row, _ in texts], np.int64)
        self._signs_in = [_NO_SIGN.sub("", text) for _, text in texts]
        self._words_in = [f" {' '.join(_LATIN.findall(text))} " for _, text in texts]
        whole, whole_of = _load(db, "part = 0", width, self._row_of)
        self._part, self._part_of = _load(db, "part > 0", width, self._row_of)
        self.traces = len(whole) + len(self._part)
        # One vector for each photo; the moments of a video are averaged, and only they are kept one by one as well.
        self._mean = _unit(_by_photo(np.add, whole, whole_of, len(rows), 0.0))
        of_several = np.bincount(whole_of, minlength=len(rows))[whole_of] > 1
        self._moments, self._moments_of = whole[of_several], whole_of[of_several]
        del whole
        # What the picks are compared by: the whole and its parts, half and half.
        look = self._mean
        if len(self._part):
            look = _unit(look + _unit(_by_photo(np.add, self._part, self._part_of, len(rows), 0.0)))
        self._look = _telling_apart(look)

    def rank(self, clue: Clue, part_weight: float = PART_WEIGHT) -> list[int]:
        """All photos of the wanted time, best first."""
        score = np.zeros(len(self.ids), np.float32)
        for sentence, weight in zip_longest(clue.sentences, clue.weights, fillvalue=1.0):
            score += weight * self._fit(sentence, part_weight) / _WORDS
        mentioned = _MENTIONED if len(clue.names) > 1 else 0.0
        for vectors in clue.can_mean:
            # Any of the meanings will do, so that none is taken for the right one.
            fits = [self._fit(vector, part_weight) for vector in vectors]
            score += (_CAN_MEAN * max(clue.weights, default=1.0) / len(clue.can_mean) / _WORDS) * np.max([fit - fit.mean() for fit in fits], axis=0)
        for chosen in clue.meant:
            # Of several meanings any will do.
            fits = [self._fit(vector, part_weight) for _, vector in chosen]
            score += np.max([fit - fit.mean() for fit in fits], axis=0) / _WORDS
            for meaning, _ in chosen:
                # A path is searched for parts of words, and a short English word is part of many.
                score += _NAME * self.named(meaning.chinese) + self._lettered(meaning.chinese, mentioned)
                score += self._lettered(meaning.english, mentioned)
        if clue.colour in COLOURS:
            score += np.log(self._colours[:, COLOURS.index(clue.colour)] + 0.02)
        for name in clue.names:
            score += _NAME * self.named(name) + self._lettered(name, mentioned)
        score += self._alike(clue.answers)
        for spans in clue.about:
            score -= _OFF * np.minimum(self._years_off(spans), _MOST_OFF)
        left = np.ones(len(self.ids), bool)
        for place, _ in clue.places:
            if not place.strict:
                score += _MAYBE_PLACE * self.taken_in(place)[0]
        if bound := [(place, vector) for place, vector in clue.places if place.strict]:
            inside, elsewhere = self.bound_to([place for place, _ in bound])
            left = ~elsewhere
            looks = np.max([self._fit(vector, 0) for _, vector in bound], axis=0) / _WORDS
            score += np.where(inside, 0, _UNKNOWN_PLACE + np.minimum(0, looks - np.quantile(looks, 0.99)))
        if clue.newest:
            score = self._newest(score)
        # What fits equally well comes with the newest first.
        order = np.lexsort((-self._days, -score))
        order = order[left[order]]
        for spans in clue.times:
            days = self._days[order]
            order = order[np.any([(days >= first) & (days <= last) for first, last in spans], axis=0)]
        return self.ids[order].tolist()

    def named(self, name: str) -> np.ndarray:
        """Which photos have the word in the name of a folder or of the file."""
        name = name.casefold().strip()
        found = np.array([len(name) > 1 and name in path for path in self._paths], bool)
        return found if found.sum() <= _NAME_SHARE * len(found) else np.zeros(len(found), bool)

    def written(self, words: str) -> np.ndarray:
        """How much of the words is written in each picture, from 0 to 1. A rare word counts for more."""
        found, whole = np.zeros(len(self.ids)), 0.0
        for piece in _pieces(self._plain(words)):
            # A short word in Latin letters is part of too many others.
            texts = self._words_in if piece.isascii() and len(piece) < 5 else self._signs_in
            piece = f" {piece} " if texts is self._words_in else piece
            has = np.fromiter((piece in text for text in texts), bool, len(texts))
            weight = np.log((len(texts) + 1) / (has.sum() + 1))
            found[self._with_letters[has]] += weight
            whole += weight
        return found / whole if whole else found

    def showing(self, words: str) -> set[int]:
        """The photos in which most of the words are written."""
        return set(self.ids[self.written(words) > 0.5].tolist())

    def _lettered(self, words: str, mentioned: float = 0.0) -> np.ndarray:
        """What it says for a photo that so much of the clue is written in it: more, the fewer have as much.

        And more, the larger the part of all its letters: a name on a sign tells what the photo is about, one word in a page of
        text does not. ``mentioned`` is what such a word counts at least.
        """
        share, told = self.written(words), np.zeros(len(self.ids), np.float32)
        pieces, length = _pieces(self._plain(words)), len(_NO_SIGN.sub("", words))
        of_text = np.zeros(len(share))
        for row, text in zip(self._with_letters.tolist(), self._signs_in):
            if share[row]:
                times = max(1, min(text.count(piece) for piece in pieces))
                of_text[row] = max(mentioned, min(1, times * length / len(text)))
        for part in np.unique(share[share > 0]):
            at = share == part
            likely = _WRITTEN * part * of_text[at]
            told[at] = np.log(1 - likely + likely / (share >= part).mean())
        return told

    def taken_in(self, place: Place) -> tuple[np.ndarray, np.ndarray]:
        """Which photos were taken there, and which are known to be of elsewhere. A folder name counts too."""
        inside, elsewhere = self.places.inside(place, self._areas, self._points)
        inside |= self.named(place.name) & ~elsewhere
        return inside, elsewhere

    def bound_to(self, places: Sequence[Place]) -> tuple[np.ndarray, np.ndarray]:
        """The same for several places: 韓國首爾 is the one in the other, 日本 韓國 is either."""
        inside, elsewhere = (np.array(part) for part in zip(*map(self.taken_in, places)))
        if inside.all(axis=0).any():
            return inside.all(axis=0), elsewhere.any(axis=0)
        return inside.any(axis=0), elsewhere.all(axis=0)

    def unknown_place(self, places: Sequence[Place]) -> set[int]:
        """The photos of which nobody can say whether they were taken there."""
        inside, elsewhere = self.bound_to(places)
        return set(self.ids[~inside & ~elsewhere].tolist())

    def spots(self) -> dict[str, float]:
        """How many places are known, and how often a hidden one is told rightly by the photos around it."""
        exact = np.flatnonzero(self._points.any(axis=1) & ~np.isnan(self._time))
        facts = {"with a coordinate": len(exact), "told by photos around": int((self._areas[:, 0] >= 0).sum()) - len(exact),
                 "all": len(self.ids)}
        right, told = np.zeros(2), np.zeros(2)
        # Three hours on end are hidden at a time, or the next photo of a series would always tell.
        known = np.zeros(len(self.ids), bool)
        block = np.unique(np.floor(self._time[exact] * 8), return_inverse=True)[1]
        for part in range(4):
            known[exact] = block % 4 != part
            guess = between(self._time, self._areas, known, _NEAR, _FAR)
            hidden = exact[~known[exact]]
            for level in range(2):
                said = guess[hidden, level] >= 0
                told[level] += said.sum()
                right[level] += (guess[hidden, level] == self._areas[hidden, level])[said].sum()
        facts["hidden ones that get a country"] = float(told[0] / len(exact)) if len(exact) else 0.0
        for level, name in enumerate(("country", "region")):
            facts[f"told {name} right"] = float(right[level] / told[level]) if told[level] else 0.0
        return facts

    def kind(self, photo: int) -> str:
        """The ending of the file, such as DNG."""
        return os.path.splitext(self._paths[self._row_of[photo]])[1].lstrip(".").upper()

    def has(self, photo: int) -> bool:
        return photo in self._row_of

    def day(self, photo: int) -> int:
        """The day it was taken as 20120503, 0 when nobody knows."""
        return int(self._days[self._row_of[photo]]) if photo in self._row_of else 0

    def taken_on(self, days: Collection[int]) -> int:
        """How many photos were taken on these days."""
        return int(np.isin(self._days, list(days)).sum())

    def stems(self) -> dict[int, str]:
        """The names of the files without folder and ending."""
        return {photo: os.path.splitext(re.split(r"[\\/]", path)[-1])[0]
                for photo, path in zip(self.ids.tolist(), self._paths)}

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

    def pretend(self, days: np.ndarray | None = None, countries: np.ndarray | None = None) -> None:
        """Other days and countries than the files have, for a simulation."""
        if days is not None:
            self._days = days
        if countries is not None:
            self._areas = np.repeat(countries[:, None], 3, axis=1)

    def undated(self) -> int:
        return int((self._days == 0).sum())

    def moments(self, ranked: list[int], most: int, done: Collection[int] = (), unwanted: Sequence[int] = (),
                start: int = 0, let_go: Collection[int] = ()) -> tuple[list[list[int]], int]:
        """Up to ``most`` groups from the place ``start`` on, and the place where the next ones begin.

        A group is the best photo, then those that look nearly the same. Photos in ``done`` are left out, for the page
        shows them elsewhere, and so are the ``unwanted`` ones with all that look nearly the same. Those the user picked
        once and ``let_go`` again are always there.
        """
        leads = np.empty((most, self._mean.shape[1]), np.float32)
        unwanted = self._vectors(unwanted)
        groups: list[list[int]] = []
        for at in range(start, len(ranked)):
            photo = ranked[at]
            vector = self._mean[self._row_of[photo]]
            if photo in done or len(unwanted) and photo not in let_go and (unwanted @ vector).max() >= _SAME_MOMENT:
                continue
            near = leads[: len(groups)] @ vector
            if len(near) and near.max() >= _SAME_MOMENT:
                groups[int(near.argmax())].append(photo)
            elif len(groups) == most:
                return groups, at
            else:
                leads[len(groups)] = vector
                groups.append([photo])
        return groups, len(ranked)

    def around(self, wanted: Sequence[int], done: Collection[int] = ()) -> dict[int, int]:
        """The photos from shortly before and after the ``wanted`` ones, and how many minutes lie between.

        First the nearest to each wanted photo, then the second nearest to each, so that one long series does not take
        all the places.
        """
        # Midnight sharp stands for a day of which nobody knows the time.
        time = np.where(self._time % 1 == 0, np.nan, self._time)
        of = time[[self._row_of[photo] for photo in wanted if photo in self._row_of]]
        of = np.unique(of[~np.isnan(of)])
        rows = np.flatnonzero(~np.isnan(time) & ~np.isin(self.ids, list(done)))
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
        return {int(self.ids[rows[at]]): round(apart[at] * 1440) for at in order}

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

    def _alike(self, answers: Sequence[Answer]) -> np.ndarray:
        """How much each photo has in common with the picked ones, and not with those the user does not want."""
        rows = {kind: [self._row_of[said.photo] for said in answers if said.kind == kind and said.photo in self._row_of]
                for kind in ("right", "not")}
        wanted = np.zeros(self._look.shape[1], np.float32)
        if rows["right"]:
            wanted += self._look[rows["right"]].mean(axis=0)
        if rows["not"]:
            wanted -= _UNLIKE * self._look[rows["not"]].mean(axis=0)
        alike = self._look @ wanted
        said = len(rows["right"]) + _UNLIKE * len(rows["not"])
        return _PICKED * said / (said + _HALF) * (alike - alike.mean()) / (alike.std() + 1e-6)

    def _fit(self, sentence: np.ndarray, part_weight: float) -> np.ndarray:
        whole = self._mean @ sentence
        if len(self._moments):
            best = _by_photo(np.maximum, self._moments @ sentence, self._moments_of, len(self.ids), -np.inf)
            whole = np.where(np.isfinite(best), best, whole)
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


def _in_years(days: np.ndarray) -> np.ndarray:
    """20120503 as 2012.34. The open ends of a span, 20120000 and 20129999, are the ends of that year."""
    return days // 10000 + (np.clip(days // 100 % 100, 1, 12) - 1) / 12 + (np.clip(days % 100, 1, 31) - 1) / 372


def _pieces(words: str) -> list[str]:
    """Whole words in Latin letters, and every two signs that stand together in other writings."""
    found = []
    for run in re.findall(r"[a-z0-9][a-z0-9&'.\-]*|[^\W\d_a-z]+", words):
        run = _NO_SIGN.sub("", run)
        if run.isascii():
            found += [run] if len(run) > 1 else []
        else:
            found += [run[at:at + 2] for at in range(len(run) - 1)]
    return list(dict.fromkeys(found))


def _time(taken: str | None) -> float:
    """A date with its time of day, in days; NaN without one."""
    found = re.match(r"(\d{4})\D?(\d\d)\D?(\d\d)(?:\D?(\d\d)\D?(\d\d))?", taken or "")
    try:
        year, month, day, hour, minute = (int(part or 0) for part in found.groups())
        return date(year, month, day).toordinal() + hour / 24 + minute / 1440
    except (AttributeError, ValueError):
        return float("nan")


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


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-6)


def _telling_apart(vectors: np.ndarray) -> np.ndarray:
    """The same vectors, in which what many photos have in common counts little and what is rare counts much.

    Without it two photos are alike mostly by what all photos share, and picking right ones changes next to nothing.
    """
    if not len(vectors):
        return vectors
    own = vectors - vectors.mean(axis=0)
    spread, along = np.linalg.eigh((own.T @ own / len(own)).astype(np.float64))
    return _unit(own @ (along / np.sqrt(np.maximum(spread, 0) + spread.mean() + 1e-9)).astype(np.float32))
