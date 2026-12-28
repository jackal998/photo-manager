"""Tells whether two pictures show one scene with the camera moved a little.

Two shots in a row are rarely on the same spot: a hand moves by a few percent of the
picture. pHash often stays near, but dHash compares pixel with neighbour pixel and calls
such shots different. Here one picture is laid over the other at every small shift, and
the shift that fits best counts. Two things must fit there: the light, and the edges.
Light alone also fits for two dogs on the same floor.
"""
from __future__ import annotations

from functools import cached_property

import numpy as np

from scanner.grey_store import GREY_SIDE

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


class Scene:
    """One picture, from its grey signature (:mod:`scanner.grey_store`). What a comparison
    needs of it is worked out once, so a picture can be compared with many others."""

    def __init__(self, grey: bytes) -> None:
        self._grey = grey

    @cached_property
    def _picture(self) -> np.ndarray:
        step = GREY_SIDE // _SIDE
        return np.frombuffer(self._grey, np.uint8).reshape(_SIDE, step, _SIDE, step).mean((1, 3))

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


def same_scene(a: Scene, b: Scene) -> bool:
    return _best(a.light, b.light)[0] >= _LIGHT_MIN and _best(a.edges, b.edges)[0] >= _EDGES_MIN


def fit(a: Scene, b: Scene) -> float:
    """How well two pictures fit; from 1 on they are the :func:`same_scene`."""
    light = _best(a.light, b.light)[0] / _LIGHT_MIN
    return min(light, _best(a.edges, b.edges)[0] / _EDGES_MIN) if light > 0 else 0.0


def surely_same_scene(a: Scene, b: Scene, *, dark: bool) -> bool:
    """The same question where the hashes say less; ``dark`` when they say least."""
    return (
        _best(a.light, b.light)[0] >= _FAR_LIGHT_MIN
        and a.has_detail and b.has_detail
        and _best(a.edges, b.edges)[0] >= (_DARK_EDGES_MIN if dark else _FAR_EDGES_MIN)
    )


def shared_detail(a: Scene, b: Scene) -> float:
    """How much of what there is to see is in both pictures: the share of the cells with detail
    that look alike in both, laid over each other where the edges fit best.

    :func:`fit` weighs strong edges more. The dark frame of a screen, or the bench below it,
    then says "one scene" whatever the screen shows. Here every cell counts the same."""
    _, down, right = _best(a.edges, b.edges)
    (top, rows), (left, columns) = _cells_shared(down), _cells_shared(right)

    def cells(picture: np.ndarray, y: int, x: int) -> tuple[np.ndarray, np.ndarray]:
        part = picture[y:y + rows * _CELL, x:x + columns * _CELL]
        part = part.reshape(rows, _CELL, columns, _CELL).swapaxes(1, 2).reshape(rows * columns, -1)
        part = part - part.mean(1, keepdims=True)
        return part, (part * part).mean(1)

    here, power = cells(a.fine, top, left)
    richest, best = power, np.zeros(len(power))
    for dy in (-1, 0, 1):  # perspective, or a thing that moved a little
        for dx in (-1, 0, 1):
            there, other = cells(b.fine, top - down + dy, left - right + dx)
            best = np.maximum(best, (here * there).mean(1) / np.sqrt(np.maximum(power * other, 1e-3)))
            if dy == dx == 0:
                richest = np.maximum(power, other)
    detail = richest >= _DETAIL_LEVELS ** 2
    return float((best[detail] >= _CELL_FIT).mean()) if detail.any() else 1.0


def _cells_shared(shift: int) -> tuple[int, int]:
    """``(first pixel, number of cells)`` of the shared part along one side, with a pixel to
    spare all around."""
    first, last = max(shift, 0) + 1, _SIDE + min(shift, 0) - 1
    count = (last - first) // _CELL
    return first + (last - first - count * _CELL) // 2, count


def _edges(picture: np.ndarray) -> np.ndarray:
    """The picture without its slow changes of light."""
    width = 2 * _BLUR + 1
    total = np.pad(picture, _BLUR + 1, mode="edge").cumsum(0).cumsum(1)
    window = total[width:, width:] - total[:-width, width:] - total[width:, :-width] + total[:-width, :-width]
    return picture - window[:_SIDE, :_SIDE] / (width * width)


def best_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, int, int]:
    """``(fit, down, right)`` of the shift at which ``b`` fits best on ``a``, both grey
    pictures of one size. The fit is the correlation over the shared part only; pixel
    ``(y, x)`` of ``b`` lies on ``(y + down, x + right)`` of ``a``."""
    return _best(_Prepared(a), _Prepared(b))


class _Prepared:
    """The half of a comparison that does not depend on the other picture. ``total`` and
    ``spread`` hold one value for each shift, over the part shared at that shift."""

    def __init__(self, picture: np.ndarray) -> None:
        self.shape = picture.shape
        # Room for the largest shift: nothing wraps around.
        self.size = tuple(side + (side + 3) // 4 for side in self.shape)
        self.down, self.right = (_shifts(side) for side in self.shape)
        self.shared = np.outer(*(side - abs(s) for side, s in zip(self.shape, (self.down, self.right))))
        picture = picture - picture.mean()
        self.total = self.over_shared(picture)
        # The floor of 1 keeps a flat part from dividing by zero; it then fits nothing.
        self.spread = np.maximum(self.over_shared(picture * picture) - self.total ** 2 / self.shared, 1)
        self.spectrum = np.fft.rfft2(picture, self.size).astype(np.complex64)

    def over_shared(self, values: np.ndarray) -> np.ndarray:
        """The sum over the shared part, for each shift: the part is always a rectangle."""
        sums = np.pad(values, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        (top, bottom), (left, right) = (
            (np.maximum(shift, 0), side + np.minimum(shift, 0))
            for side, shift in zip(self.shape, (self.down, self.right))
        )
        rows = sums[bottom] - sums[top]
        return rows[:, right] - rows[:, left]

    def at_shifts(self, product: np.ndarray) -> np.ndarray:
        return np.fft.irfft2(product, self.size)[self.down][:, self.right]


def _best(a: _Prepared, b: _Prepared) -> tuple[float, int, int]:
    total_b, spread_b = (np.roll(t[::-1, ::-1], 1, (0, 1)) for t in (b.total, b.spread))  # b moves the other way
    products = a.at_shifts(a.spectrum * b.spectrum.conj())
    fit = (products - a.total * total_b / a.shared) / np.sqrt(a.spread * spread_b)
    row, column = np.unravel_index(np.argmax(fit), fit.shape)
    return float(fit[row, column]), int(a.down[row]), int(a.right[column])


def _shifts(side: int) -> np.ndarray:
    """Every shift looked at; a negative one also counts from the end, as an index does."""
    reach = round(side * _REACH)
    return np.r_[0:reach + 1, -reach:0]
