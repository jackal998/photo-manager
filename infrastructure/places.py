"""Names of places and where they are, without a network.

The list (``places.npz``) is made from GeoNames (www.geonames.org, CC BY 4.0) by ``scripts/build_places.py``. It says which
country, region and district a coordinate lies in, and finds the names of places in what somebody typed. It holds no name, only
a number made from each: so it is read in a moment and needs little memory.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
import hashlib
from pathlib import Path
import re

import numpy as np
from scipy.spatial import cKDTree

DATA = Path(__file__).with_name("places.npz")
KINDS_OF_AREA = "縣県市省州府都區鄉鎮町村郡"
_KM = 6371.0
_LONGEST = 40
# A smaller place is more often a word that happens to be a name too (高山, 萬博).
_LARGE = 100_000
# Around the name of a place, these say that it is meant as the place and not as a kind of thing. So do a journey and a view:
# they are there and nowhere else, while 日本料理 is also eaten in Taiwan.
_BEFORE = re.compile(r"(?:在|去|到|從|从|住|\b(?:in|to|at|from|near)\s)\s*$", re.IGNORECASE)
_AFTER = re.compile(r"\s*(?:$|(?:附近|旁邊|旁边|拍的|拍|玩的|裡的|裡|里的|的)|[,，、。;；/]|\s|(?=旅[行遊游]|之[旅行]|自由行|[風风街夜雪海]景|景色|海[邊边灘滩]))")
_AND = re.compile(r"\s*(?:以及|還有|还有|或者|或是|[和跟與与及或&]|\b(?:and|or)\b)\s*", re.IGNORECASE)
# So many bits that two of the 380,000 names, or a typed word and one of them, have the same number about never.
_BITS = 44


@dataclass(frozen=True)
class Place:
    name: str
    # "in Japan" is the place itself; "Japan" in 日本料理 can also be a kind of food anywhere.
    is_strict: bool
    areas: frozenset[int]
    towns: tuple[int, ...]


class Places:
    def __init__(self, path: Path = DATA) -> None:
        with np.load(path) as raw:
            self._same = {sign: group[0] for group in str(raw["same"]).split("\n") for sign in group}
            self._keys, self._owners = np.cumsum(raw["keys"], dtype=np.uint64), raw["owners"]
            self._at = on_ball(raw["lat"] / 1000, raw["lon"] / 1000)
            self._codes, self._land, self._town_people = raw["codes"], raw["land"], raw["people"]
        self._people = np.zeros(len(self._land))
        for column in self._codes.T:
            np.add.at(self._people, column[column >= 0], self._town_people[column >= 0])
        # How far from its middle a town reaches, from the number of people.
        self._reach = np.maximum(3.0, 0.012 * np.sqrt(self._town_people))

    def plain(self, text: str) -> str:
        """Small letters, and one way of writing for signs that have several (臺 台)."""
        return plain(text, self._same)

    def where(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        """The country, the region and the district of the town nearest to each coordinate."""
        if not len(lat):
            return np.empty((0, 3), np.int64)
        return self._codes[cKDTree(self._at).query(on_ball(lat, lon))[1]]

    def inside(self, place: Place, codes: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Which photos lie in the place, and which are known to lie elsewhere.

        ``codes`` are the areas of the photos, -1 where not known; ``points`` their coordinates
        (:func:`on_ball`), zero where only the areas are known.
        """
        inside = np.isin(codes, list(place.areas)).any(axis=1)
        for town in place.towns:
            inside |= points @ self._at[town] >= np.cos(self._reach[town] / _KM)
        lands = {int(self._land[area]) for area in place.areas} | {int(self._codes[town, 0]) for town in place.towns}
        abroad = (codes[:, 0] >= 0) & ~np.isin(codes[:, 0], list(lands))
        return inside, ~inside & (abroad | points.any(axis=1) | (codes >= 0).all(axis=1))

    def named(
        self, clue: str, been_there: Callable[[Place], bool], decided: Mapping[str, bool] | None = None,
    ) -> tuple[str, list[Place]]:
        """The places in a clue, and the clue without the ones that are meant as places.

        Many words are the name of some place too: 萬博 is a region of Angola. So a name counts only
        when there are photos from there, and binds only when the place is large and spoken of as a place, or
        when the user ``decided`` so. A country that is spoken of as a place counts always: who never took a photo in Japan
        and looks for Japan does not want Taiwan.
        """
        # A few signs become two when they are made small ("Straße"). Both texts have to stay equally long.
        clue = "".join(sign if len(sign.casefold()) == 1 else sign.casefold() for sign in clue)
        typed, kept, found, at = self.plain(clue), "", [], 0
        while at < len(clue):
            end = self._place_at(clue, typed, at)
            place = self._place(clue, typed, at, end, kept) if end else None
            if place is None or not (been_there(place) or self._is_sure_country(place, clue, at, kept)):
                kept, at = kept + clue[at], at + 1
                continue
            place = replace(place, is_strict=(decided or {}).get(place.name, place.is_strict))
            found.append(place)
            at = self._other_behind(clue, typed, end) or end
            if not place.is_strict:
                kept += place.name + clue[end:at]
                continue
            before, after = _BEFORE.search(kept), _AFTER.match(clue, end)
            # "住" says something of the picture, "在" does not.
            if before and before[0].strip() != "住":
                kept = kept[: before.start()]
            kept += " "
            at = max(at, after.end()) if after else at
        return " ".join(kept.split()), found

    def _is_sure_country(self, place: Place, clue: str, at: int, kept: str) -> bool:
        """In Latin letters only after "in" or the like: Turkey dinner, China cup."""
        return place.is_strict and any(self._land[area] == area for area in place.areas) and (
            not clue[at].isascii() or bool(_BEFORE.search(kept)))

    def _place(self, clue: str, typed: str, at: int, end: int, kept: str) -> Place:
        owners = self._owners_of(typed[at:end])
        areas, towns = owners[owners >= 0].tolist(), (-1 - owners[owners < 0]).tolist()
        large = max([*self._people[areas], *self._town_people[towns]]) >= _LARGE
        other = self._other_behind(clue, typed, end)
        if other:  # 日本和台灣的夜景: what is said of the last is meant of both
            spoken_of = _BEFORE.search(kept) or self._place(clue, typed, other, self._place_at(clue, typed, other) or other, "").is_strict
        else:
            spoken_of = _BEFORE.search(kept) or _AFTER.match(clue, end) or self._place_at(clue, typed, end)
        return Place(clue[at:end], bool(large and spoken_of), frozenset(areas), tuple(sorted(towns)))

    def _other_behind(self, clue: str, typed: str, at: int) -> int | None:
        """Where another place begins that is joined to the one that ended here. 日本和歌山 has none: 和 is the first sign of the other."""
        joined = _AND.match(clue, at)
        end = self._place_at(clue, typed, joined.end()) if joined else None
        return joined.end() if joined and end and end > (self._place_at(clue, typed, at) or 0) else None

    def _place_at(self, clue: str, typed: str, at: int) -> int | None:
        """Where the longest name that begins here ends."""
        for end in range(min(len(clue), at + _LONGEST), at + 1, -1):
            if typed[at].isascii() or typed[end - 1].isascii():
                # Latin letters: a whole word, and written as a name, "Nice" and not "nice".
                alone = not (at and clue[at - 1].isalnum()) and not clue[end:end + 1].isalnum()
                if not (alone and clue[at].isupper() and end - at > 2):
                    continue
            if len(self._owners_of(typed[at:end])):
                return end
        return None

    def _owners_of(self, name: str) -> np.ndarray:
        key = np.uint64(key_of(name))
        return self._owners[np.searchsorted(self._keys, key):np.searchsorted(self._keys, key, "right")]


def plain(text: str, same: Mapping[str, str]) -> str:
    return "".join(same.get(sign, sign) for sign in text.casefold())


def key_of(name: str) -> int:
    return int.from_bytes(hashlib.blake2b(name.encode(), digest_size=8).digest(), "big") >> (64 - _BITS)


def on_ball(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    lat, lon = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1).astype(np.float32)


def between(time: np.ndarray, codes: np.ndarray, known: np.ndarray, near: float, far: float) -> np.ndarray:
    """The areas of photos without a coordinate, as far as the photos before and after agree on them.

    ``time`` is in days, NaN without one. A photo close in time (``near``) is enough by itself. With one on both sides they
    may be further away (``far``), and only what both share is taken: the same country, perhaps not the same town.
    """
    out = np.where(known[:, None], codes, -1)
    order = np.flatnonzero(known & ~np.isnan(time))
    asked = np.flatnonzero(~known & ~np.isnan(time))
    if not len(order) or not len(asked):
        return out
    order = order[np.argsort(time[order], kind="stable")]
    after = np.searchsorted(time[order], time[asked])
    sides = order[np.stack([np.maximum(after - 1, 0), np.minimum(after, len(order) - 1)])]
    apart = np.abs(time[sides] - time[asked])
    apart[0, after == 0] = apart[1, after == len(order)] = np.inf
    first, second = codes[sides[0]], codes[sides[1]]
    shared = np.where(first == second, first, -1)
    nearest = np.where((apart[0] <= apart[1])[:, None], first, second)
    out[asked] = np.select(
        [(apart.max(axis=0) <= near)[:, None], (apart.min(axis=0) <= near)[:, None], (apart.max(axis=0) <= far)[:, None]],
        [shared, nearest, shared], -1)
    return out
