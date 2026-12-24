"""Tells whether two pictures show one scene with the camera moved a little.

Two shots in a row are rarely on the same spot: a hand moves by a few percent of the
picture. pHash often stays near, but dHash compares pixel with neighbour pixel and calls
such shots different. Here one picture is laid over the other at every small shift, and
the shift that fits best counts. Two things must fit there: the light, and the edges.
Light alone also fits for two dogs on the same floor.
"""
from __future__ import annotations

import numpy as np

from scanner.grey_store import GREY_SIDE

_SIDE = 64
_BLUR = 3
# The largest shift, as a share of the picture.
_REACH = 3 / 16

# Correlation of the parts that lie over each other. Measured on two libraries of 17,000
# and 26,000 pictures, for pairs with a near pHash and a far dHash: these limits take two
# thirds of the shots within a minute of each other, and one in twenty of those shot
# later (most of these are slides in one lecture room).
_LIGHT_MIN = 0.70
_EDGES_MIN = 0.40


def same_scene(grey_a: bytes, grey_b: bytes) -> bool:
    """``grey_a`` and ``grey_b`` are grey signatures (:mod:`scanner.grey_store`)."""
    a, b = _picture(grey_a), _picture(grey_b)
    return best_shift(a, b)[0] >= _LIGHT_MIN and best_shift(_edges(a), _edges(b))[0] >= _EDGES_MIN


def _picture(grey: bytes) -> np.ndarray:
    step = GREY_SIDE // _SIDE
    full = np.frombuffer(grey, np.uint8).reshape(_SIDE, step, _SIDE, step)
    return full.mean((1, 3))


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
    size = tuple(2 * side for side in a.shape)  # room for the shift: nothing wraps around
    down, right = (_shifts(side) for side in a.shape)

    def spectrum(picture: np.ndarray) -> np.ndarray:
        return np.fft.rfft2(picture, size)

    a, b = a - a.mean(), b - b.mean()
    ones = spectrum(np.ones_like(a))
    fa, fb = spectrum(a), spectrum(b)
    sums = np.stack([
        ones * ones.conj(),
        fa * fb.conj(),
        fa * ones.conj(), ones * fb.conj(),
        spectrum(a * a) * ones.conj(), ones * spectrum(b * b).conj(),
    ])
    n, ab, sum_a, sum_b, sum_a2, sum_b2 = np.fft.irfft2(sums, size)[:, down][:, :, right]
    # The floor of 1 keeps a flat part from dividing by zero; it then fits nothing.
    spread_a = np.maximum(sum_a2 - sum_a * sum_a / n, 1)
    spread_b = np.maximum(sum_b2 - sum_b * sum_b / n, 1)
    fit = (ab - sum_a * sum_b / n) / np.sqrt(spread_a * spread_b)
    row, column = np.unravel_index(np.argmax(fit), fit.shape)
    return float(fit[row, column]), int(down[row]), int(right[column])


def _shifts(side: int) -> np.ndarray:
    """Every shift looked at; a negative one also counts from the end, as an index does."""
    reach = round(side * _REACH)
    return np.r_[0:reach + 1, -reach:0]
