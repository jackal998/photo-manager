"""Names of places and where they are, without a network.

The list is made from GeoNames (www.geonames.org, CC BY 4.0) by build_places.py. It says which country,
region and town a coordinate lies in, and finds the names of places in a clue.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
import json
import lzma
from pathlib import Path
import re

import numpy as np

DATA = Path(__file__).with_name("places.xz")
_KINDS_OF_AREA = "縣県市省州府都區鄉鎮町村郡"
_KM = 6371.0
_LONGEST = 40
# A smaller place is more often a word that happens to be a name too (高山, 萬博).
_LARGE = 100_000
# Around the name of a place, these say that it is meant as the place and not as a kind of thing.
_BEFORE = re.compile(r"(?:在|去|到|從|从|住|\b(?:in|to|at|from|near)\s)\s*$", re.IGNORECASE)
_AFTER = re.compile(r"\s*(?:$|(?:附近|旁邊|旁边|拍的|拍|玩的|裡的|裡|里的|的)|[,，、。;；/]|\s)")


@dataclass(frozen=True)
class Place:
    name: str
    # "in Japan" is the place itself; "Japan" in 日本料理 can also be a kind of food anywhere.
    strict: bool
    areas: frozenset[int]
    towns: tuple[int, ...]


class Places:
    def __init__(self, path: Path = DATA) -> None:
        raw = json.loads(lzma.decompress(path.read_bytes()))
        self.areas: list[str] = raw["areas"]
        self._same = {sign: group[0] for group in raw["same"] for sign in group}
        lat, lon, *codes, people = (np.array(column) for column in raw["towns"])
        self._at = _on_ball(np.cumsum(lat) / 1000, np.cumsum(lon) / 1000)
        self._codes = np.stack(codes, axis=1)
        at = {code: number for number, code in enumerate(self.areas)}
        self._land = [at.get(code.split(".")[0], -1) for code in self.areas]
        self._people = np.zeros(len(self.areas))
        for column in codes:
            np.add.at(self._people, column[column >= 0], people[column >= 0])
        self._town_people = people
        # How far from its middle a town reaches, from the number of people.
        self._reach = np.maximum(3.0, 0.012 * np.sqrt(people))
        self._areas_of: dict[str, tuple[int, ...]] = {}
        self._towns_of: dict[str, tuple[int, ...]] = {}
        for names, of in ((raw["area_names"], self._areas_of),
                          ((names.split("|") for names in raw["town_names"]), self._towns_of)):
            for number, written in enumerate(names):
                for name in written:
                    for key in self._keys(name):
                        if number not in (known := of.get(key, ())):
                            of[key] = (*known, number)

    def plain(self, text: str) -> str:
        """Small letters, and one way of writing for signs that have several (臺 台)."""
        return "".join(self._same.get(sign, sign) for sign in text.casefold())

    def _keys(self, name: str) -> set[str]:
        key = self.plain(name)
        kinds = self.plain(_KINDS_OF_AREA)
        # People say 花蓮 and mean 花蓮縣.
        return {key, key[:-1]} if len(key) > 2 and key[-1] in kinds else {key}

    def where(self, lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The nearest town of each coordinate: its country, region and district, and its number."""
        points, towns = _on_ball(np.asarray(lat, float), np.asarray(lon, float)), []
        for at in range(0, len(points), 256):
            towns.append((points[at:at + 256] @ self._at.T).argmax(axis=1))
        town = np.concatenate(towns) if towns else np.empty(0, np.int64)
        return self._codes[town], town

    def inside(self, place: Place, codes: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Which photos lie in the place, and which are known to lie elsewhere.

        ``codes`` are the areas of the photos, -1 where not known; ``points`` their coordinates
        (:func:`on_ball`), zero where only the areas are known.
        """
        inside = np.isin(codes, list(place.areas)).any(axis=1)
        for town in place.towns:
            inside |= points @ self._at[town] >= np.cos(self._reach[town] / _KM)
        lands = {self._land[area] for area in place.areas} | {int(self._codes[town, 0]) for town in place.towns}
        abroad = (codes[:, 0] >= 0) & ~np.isin(codes[:, 0], list(lands))
        return inside, ~inside & (abroad | points.any(axis=1) | (codes >= 0).all(axis=1))

    def named(self, clue: str, been_there: Callable[[Place], bool], decided: Mapping[str, bool] | None = None,
              ) -> tuple[str, list[Place]]:
        """The places in a clue, and the clue without the ones that are meant as places.

        Many words are the name of some place too: 萬博 is a region of Angola. So a name counts only
        when there are photos from there, and binds only when the place is large and spoken of as a place, or
        when the user ``decided`` so.
        """
        plain, kept, found, at = self.plain(clue), "", [], 0
        while at < len(clue):
            hit = self._place_at(clue, plain, at)
            place = self._place(clue, plain, at, hit, kept) if hit else None
            if place is None or not been_there(place):
                kept, at = kept + clue[at], at + 1
                continue
            place = replace(place, strict=(decided or {}).get(place.name, place.strict))
            found.append(place)
            at = hit
            if not place.strict:
                kept += place.name
                continue
            before, after = _BEFORE.search(kept), _AFTER.match(clue, hit)
            # "住" says something of the picture, "在" does not.
            if before and before[0].strip() != "住":
                kept = kept[: before.start()]
            kept += " "
            at = max(at, after.end()) if after else at
        return " ".join(kept.split()), found

    def _place(self, clue: str, plain: str, at: int, end: int, kept: str) -> Place:
        areas, towns = self._areas_of.get(plain[at:end], ()), sorted(self._towns_of.get(plain[at:end], ()))
        large = max([*self._people[list(areas)], *self._town_people[towns]]) >= _LARGE
        spoken_of = _BEFORE.search(kept) or _AFTER.match(clue, end) or self._place_at(clue, plain, end)
        return Place(clue[at:end], bool(large and spoken_of), frozenset(areas), tuple(towns))

    def _place_at(self, clue: str, plain: str, at: int) -> int | None:
        """Where the longest name that begins here ends."""
        for end in range(min(len(clue), at + _LONGEST), at + 1, -1):
            key = plain[at:end]
            if key not in self._areas_of and key not in self._towns_of:
                continue
            if not (key[0].isascii() or key[-1].isascii()):
                return end
            # Latin letters: a whole word, and written as a name, "Nice" and not "nice".
            alone = not (at and clue[at - 1].isalnum()) and not clue[end:end + 1].isalnum()
            if alone and clue[at].isupper() and len(key) > 2:
                return end
        return None


def _on_ball(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    lat, lon = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1).astype(np.float32)


on_ball = _on_ball


def between(day: Sequence[float], codes: np.ndarray, known: np.ndarray, near: float, far: float) -> np.ndarray:
    """The areas of photos without a coordinate, as far as the photos before and after agree on them.

    ``day`` is the time in days, NaN without one. A photo close in time (``near``) is enough by itself; with
    one on both sides it may be further away (``far``), and only what both share is taken: the same country,
    perhaps not the same town.
    """
    out = np.where(known[:, None], codes, -1)
    time = np.asarray(day, float)
    order = np.flatnonzero(known & ~np.isnan(time))
    if not len(order):
        return out
    order = order[np.argsort(time[order], kind="stable")]
    asked = np.flatnonzero(~known & ~np.isnan(time))
    after = np.searchsorted(time[order], time[asked])
    for photo, right in zip(asked, after):
        sides = [(abs(time[order[at]] - time[photo]), order[at]) for at in (right - 1, right) if 0 <= at < len(order)]
        close = min(sides)
        if len(sides) == 2 and max(sides)[0] <= far:
            first, second = codes[sides[0][1]], codes[sides[1][1]]
            out[photo] = np.where(first == second, first, -1)
        elif close[0] <= near:
            out[photo] = codes[close[1]]
    return out
