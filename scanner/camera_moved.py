"""Tells whether two pictures show one scene with the camera moved a little.

Two shots in a row are rarely on the same spot: a hand moves by a few percent of the
picture. pHash often stays near, but dHash compares pixel with neighbour pixel and calls
such shots different. Here one picture is laid over the other at every small shift, and
the shift that fits best counts. Two things must fit there: the light, and the edges.
Light alone also fits for two dogs on the same floor.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cached_property, lru_cache
from hashlib import blake2b
from weakref import ReferenceType, ref

import numpy as np

from scanner.grey_store import GREY_SIDE

# A scan takes the numbers of an earlier one (:class:`Answers`). Count up when any pair can get
# another number (``tests/test_read_recipe.py``).
SCENE_RECIPE = 1
# 50 MB on the disk and 3 seconds to load.
_REMEMBERED = 1_000_000

_SIDE = 64
_BLUR = 3
# The largest shift, as a share of the picture.
_REACH = 3 / 16

# Correlation of the parts that lie over each other. Measured on two libraries of 17,000
# and 26,000 pictures, for pairs with a near pHash and a far dHash: these limits take two
# thirds of the shots within a minute of each other, and one in nine of those shot later
# (most of these are slides in one lecture room).
_LIGHT_MIN = 0.70
_EDGES_MIN = 0.40

# Where the hashes say less the pictures must fit better: when the pHash is further off, and
# when a picture is dark (too little contrast for its hashes). Chosen on 2,600 pictures and
# checked on 12,300 others: 98 bright joins looked at, none of them wrong. Dark ones are rare
# (3 joins of groups). At the limits above, wrong ones come in.
_FAR_LIGHT_MIN = 0.80
_FAR_EDGES_MIN = 0.65
_DARK_EDGES_MIN = 0.75

# Detail a picture must hold to be compared there: edges of _DETAIL_LEVELS grey levels on
# average, on at least _DETAIL_CELLS of the 64 x 64 cells. A plain wall has hardly any edges
# (0.2 levels), and the moon, a lamp or an eclipse on black is one spot (up to 50 cells) that
# fits every other spot. Pictures that joined rightly hold 3 levels and 73 cells or more.
_DETAIL_LEVELS = 2
_DETAIL_CELLS = 64

# ``shared_detail`` compares cells of this many pixels, one by one.
_CELL = 8
_CELL_FIT = 0.5


class Answers:
    """What earlier scans found out about pictures, and in ``asked`` what this one wanted to
    know. The pictures do not change, only the groups they are in: half of the time for
    grouping a library went into the same comparisons as the day before.

    After ``_REMEMBERED`` numbers it keeps no more: chance alone makes a hundred times the pairs
    in a library ten times larger. The rest is compared in every scan, as all of it once was."""

    def __init__(self, earlier: Mapping[bytes, float] | None = None) -> None:
        self._earlier = earlier or {}
        self.asked: dict[bytes, float] = {}

    def find(self, what: str, a: Scene, b: Scene, compare: Callable[[Scene, Scene], float]) -> float:
        key = blake2b(f"{what} {a.name} {b.name}".encode(), digest_size=16).digest()
        number = self.asked.get(key, self._earlier.get(key))
        if number is None:
            number = float(compare(a, b))
            if a.is_gone or b.is_gone:
                return number
        if len(self.asked) < _REMEMBERED:
            self.asked[key] = number
        return number


class Scene:
    """One picture, from its grey signature (:mod:`scanner.grey_store`). What a comparison
    needs of it is worked out once, so a picture can be compared with many others.

    ``grey`` can be a function, called when a number is not in ``answers``. There the picture
    goes by its ``name``, a hash of the grey picture itself: one file can give another one when
    a RAW is read in another way. A picture that cannot be read fits nothing."""

    def __init__(self, grey: bytes | Callable[[], bytes], name: str = "", answers: Answers | None = None) -> None:
        self._grey = grey
        self.name = name
        self.answers = answers
        self.is_gone = False
        self._last: tuple[ReferenceType[Scene], tuple[float, int, int]] | None = None

    def best_edges(self, other: Scene) -> tuple[float, int, int]:
        # ``shared_detail`` is asked right after ``fit``, of the same two. The other one is not
        # held: it would keep all pictures and numbers of a scan after its end.
        if self._last is None or self._last[0]() is not other:
            self._last = ref(other), _best(self.edges, other.edges)
        return self._last[1]

    @cached_property
    def _picture(self) -> np.ndarray:
        step = GREY_SIDE // _SIDE
        try:
            data = self._grey() if callable(self._grey) else self._grey
        except OSError:
            self.is_gone, data = True, bytes(GREY_SIDE * GREY_SIDE)
        grey = np.frombuffer(data, np.uint8).reshape(GREY_SIDE, GREY_SIDE).astype(np.uint16)
        return sum(grey[y::step, x::step] for y in range(step) for x in range(step)) / step ** 2

    @cached_property
    def light(self) -> _Prepared:
        return _Prepared(self._picture)

    @cached_property
    def edges(self) -> _Prepared:
        return _Prepared(_edges(self._picture))

    @cached_property
    def fine(self) -> np.ndarray:
        return _edges(self._picture).astype(np.float32)

    @cached_property
    def has_detail(self) -> bool:
        power = _edges(self._picture) ** 2
        # Second half: the number of cells, if all that hold edges held the same.
        return power.mean() >= _DETAIL_LEVELS ** 2 and power.sum() ** 2 >= _DETAIL_CELLS * (power ** 2).sum()


def _number(what: str, a: Scene, b: Scene, compare: Callable[[Scene, Scene], float]) -> float:
    return compare(a, b) if a.answers is None else a.answers.find(what, a, b, compare)


def _light_fit(a: Scene, b: Scene) -> float:
    return _number("light", a, b, lambda a, b: _best(a.light, b.light)[0])


def _edges_fit(a: Scene, b: Scene) -> float:
    return _number("edges", a, b, lambda a, b: a.best_edges(b)[0])


def _has_detail(a: Scene) -> bool:
    return bool(_number("has detail", a, a, lambda a, _: a.has_detail))


def same_scene(a: Scene, b: Scene) -> bool:
    return _light_fit(a, b) >= _LIGHT_MIN and _edges_fit(a, b) >= _EDGES_MIN


def fit(a: Scene, b: Scene) -> float:
    """How well two pictures fit; from 1 on they are the :func:`same_scene`."""
    light = _light_fit(a, b) / _LIGHT_MIN
    return min(light, _edges_fit(a, b) / _EDGES_MIN) if light > 0 else 0.0


def surely_same_scene(a: Scene, b: Scene, *, dark: bool) -> bool:
    """The same question where the hashes say less; ``dark`` when they say least."""
    return (
        _light_fit(a, b) >= _FAR_LIGHT_MIN
        and _has_detail(a) and _has_detail(b)
        and _edges_fit(a, b) >= (_DARK_EDGES_MIN if dark else _FAR_EDGES_MIN)
    )


def shared_detail(a: Scene, b: Scene) -> float:
    """How much of what there is to see is in both pictures: the share of the cells with detail
    that look alike in both, laid over each other where the edges fit best.

    :func:`fit` weighs strong edges more. The dark frame of a screen, or the bench below it,
    then says "one scene" whatever the screen shows. Here every cell counts the same.
    A picture that cannot be read does not speak against it."""
    return _number("shared detail", a, b, _compare_cells)


def _compare_cells(a: Scene, b: Scene) -> float:
    _, down, right = a.best_edges(b)
    (top, rows), (left, columns) = _cells_shared(down), _cells_shared(right)

    def cells(picture: np.ndarray, y: int, x: int, around: int) -> tuple[np.ndarray, np.ndarray]:
        """For each step of up to ``around`` pixels up, down and aside: the cells, and how much is in each."""
        steps = np.arange(-around, around + 1)[:, None]
        part = picture[
            (y + steps + np.arange(rows * _CELL))[:, None, :, None], (x + steps + np.arange(columns * _CELL))[None, :, None, :]
        ]
        part = part.reshape(len(steps) ** 2, rows, _CELL, columns, _CELL).swapaxes(2, 3)
        part = part.reshape(len(steps) ** 2, rows * columns, _CELL * _CELL)
        part = part - part.mean(2, keepdims=True)
        return part, (part * part).mean(2)

    here, power = cells(a.fine, top, left, 0)
    there, others = cells(b.fine, top - down, left - right, 1)  # perspective, or a thing that moved a little
    best = ((here * there).mean(2) / np.sqrt(np.maximum(power * others, 1e-3))).max(0)
    power, unmoved = power[0], others[len(others) // 2]
    if a.is_gone or b.is_gone:
        return 1.0
    detail = np.maximum(power, unmoved) >= _DETAIL_LEVELS ** 2
    return float((best[detail] >= _CELL_FIT).mean()) if detail.any() else 1.0


def _cells_shared(shift: int) -> tuple[int, int]:
    """``(first pixel, number of cells)`` of the shared part along one side, with a pixel to
    spare all around."""
    first, last = max(shift, 0) + 1, _SIDE + min(shift, 0) - 1
    count = (last - first) // _CELL
    return first + (last - first - count * _CELL) // 2, count


# The picture and a rim of _BLUR + 1 pixels around it, each like the nearest one inside.
_WITH_RIM = np.clip(np.arange(-_BLUR - 1, _SIDE + _BLUR + 1), 0, _SIDE - 1)


def _edges(picture: np.ndarray) -> np.ndarray:
    """The picture without its slow changes of light."""
    width = 2 * _BLUR + 1
    total = picture[_WITH_RIM][:, _WITH_RIM].cumsum(0).cumsum(1)
    window = total[width:, width:] - total[:-width, width:] - total[width:, :-width] + total[:-width, :-width]
    return picture - window[:_SIDE, :_SIDE] / (width * width)


def best_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, int, int]:
    """``(fit, down, right)`` of the shift at which ``b`` fits best on ``a``, both grey
    pictures of one size. The fit is the correlation over the shared part only; pixel
    ``(y, x)`` of ``b`` lies on ``(y + down, x + right)`` of ``a``."""
    return _best(_Prepared(a), _Prepared(b))


class _Shifts:
    """All that depends only on the size of the pictures."""

    def __init__(self, shape: tuple[int, int]) -> None:
        # Room for the largest shift: nothing wraps around.
        self.size = tuple(side + (side + 3) // 4 for side in shape)
        self.down, self.right = (_shifts(side) for side in shape)
        self.shared = np.outer(*(side - abs(s) for side, s in zip(shape, (self.down, self.right), strict=True)))
        # The shared part is always a rectangle: its first and last row and column.
        (self.top, self.bottom), (self.left, self.end) = (
            (np.maximum(shift, 0), side + np.minimum(shift, 0)) for side, shift in zip(shape, (self.down, self.right), strict=True)
        )


_shifts_of = lru_cache(maxsize=8)(_Shifts)


class _Prepared:
    """The half of a comparison that does not depend on the other picture. ``total`` and
    ``spread`` hold one value for each shift, over the part shared at that shift."""

    def __init__(self, picture: np.ndarray) -> None:
        self.at = _shifts_of(picture.shape)
        picture = picture - picture.mean()
        self.total = self.over_shared(picture)
        # The floor of 1 keeps a flat part from dividing by zero; it then fits nothing.
        self.spread = np.maximum(self.over_shared(picture * picture) - self.total ** 2 / self.at.shared, 1)
        self.spectrum = np.fft.rfft2(picture, self.at.size).astype(np.complex64)

    @cached_property
    def as_other(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``total``, ``spread`` and ``spectrum`` for the second one of a pair: it moves the other way."""
        rows, columns = (-np.arange(len(shifts)) for shifts in (self.at.down, self.at.right))
        return self.total[rows][:, columns], self.spread[rows][:, columns], self.spectrum.conj()

    def over_shared(self, values: np.ndarray) -> np.ndarray:
        """The sum over the shared part, for each shift."""
        sums = np.zeros((values.shape[0] + 1, values.shape[1] + 1))
        sums[1:, 1:] = values.cumsum(0).cumsum(1)
        rows = sums[self.at.bottom] - sums[self.at.top]
        return rows[:, self.at.end] - rows[:, self.at.left]

    def at_shifts(self, product: np.ndarray) -> np.ndarray:
        """The inverse of ``rfft2``, of which only the rows that are looked at are worked out."""
        rows, columns = self.at.size
        return np.fft.irfft(np.fft.ifft(product, rows, 0)[self.at.down], columns, 1)[:, self.at.right]


def _best(a: _Prepared, b: _Prepared) -> tuple[float, int, int]:
    total_b, spread_b, spectrum_b = b.as_other
    products = a.at_shifts(a.spectrum * spectrum_b)
    fit = (products - a.total * total_b / a.at.shared) / np.sqrt(a.spread * spread_b)
    row, column = np.unravel_index(np.argmax(fit), fit.shape)
    return float(fit[row, column]), int(a.at.down[row]), int(a.at.right[column])


def _shifts(side: int) -> np.ndarray:
    """Every shift looked at; a negative one also counts from the end, as an index does."""
    reach = round(side * _REACH)
    return np.r_[0:reach + 1, -reach:0]
