"""Are two similar photos two presses of the shutter, or one photo and an edit of it?

A date answers that, but many files have none. The pictures can answer it too: between
two presses something moves against the rest, a person or, with a hand-held camera, what
is near against what is far. An edit, a crop or a smaller copy moves the whole picture by
one rule. So one picture is laid over the other, the one rule for the whole picture is
worked out, and what still lies elsewhere counts.

An edit must not look like a second shot, and these do:

* A blurred background, as a camera makes it for a portrait, moves its edges. Only a part
  that is found elsewhere **as sharp** as it was counts.
* A brighter picture loses its lightest parts, so parts with a colour at its end are left
  out.
* To be safe the pictures are laid over each other a second time, as they are. When half
  of the detailed parts are the same in place, it is one photo, whatever moved.

The answer is only ever "two shots" or "cannot tell". Far scenery and a camera on a tripod
show no difference and stay "cannot tell". It says that both files are to stay, so a wrong
answer costs a copy that stays on the disk, and it never marks a file
(:mod:`core.app_service.two_shots_pass`).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from loguru import logger
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageChops
from scipy.ndimage import affine_transform, gaussian_filter, maximum_filter, uniform_filter

import scanner.hasher  # noqa: F401  (makes Pillow able to open HEIC)
from scanner.thumbnail import turn_upright

# Changes whenever an answer could: answers are kept between scans.
TWO_SHOTS_RECIPE = 1

# Fixed before they were measured on real photos (two-shots.md in docs/audits/
# dedup-core-research-2026-11-05/progress). Both shares must be reached.
_FIELDS_MIN = 0.08  # share of the 6 x 6 fields of the picture that lie elsewhere
_POINTS_MIN = 0.05  # share of the points that lie elsewhere
_FIELD_OFF, _POINT_OFF = 0.4, 0.5  # pixels, in a picture with a long side of _LONG at most
_FIT_MIN = 0.97  # correlation of a part with the place where it is found
_SHARPNESS_MAX = 1.2  # how many times sharper one of the two may be
_STILL_MAX = 0.5  # share of the detailed blocks that are the same in place

_LONG, _COARSE, _STILL_LONG = 1024, 128, 512
_HALF, _REACH = 12, 8  # half a part, and how far around it is looked for
_SIDE = 2 * _HALF + 1
_AT_ITS_END = [255 if value >= 250 or value <= 5 else 0 for value in range(256)]


class _CannotTell(Exception):
    """The pictures do not answer the question."""


class _Picture:
    """A grey picture, and where a colour is at its end."""

    def __init__(self, grey: Image.Image, full: Image.Image) -> None:
        self.grey, self.full = grey, full
        self.width, self.height = grey.size

    def scaled(self, scale: float) -> _Picture:
        size = max(8, round(self.width * scale)), max(8, round(self.height * scale))
        return _Picture(self.grey.resize(size, Image.Resampling.LANCZOS), self.full.resize(size, Image.Resampling.BOX))


class Photo:
    """A decoded photo, ready to be compared with others."""

    def __init__(self, path: Path) -> None:
        """Raises what Pillow raises when the file cannot be read or decoded."""
        with Image.open(path) as image:
            turn_upright(image)
            # A photo of a new phone has 50 to 200 million pixels: no copy that is not needed.
            picture = image if image.mode == "RGB" else image.convert("RGB")
            self.grey = picture.convert("L")
            full = picture.getchannel("R").point(_AT_ITS_END)
            for colour in "GB":
                full = ImageChops.lighter(full, picture.getchannel(colour).point(_AT_ITS_END))
        whole = _Picture(self.grey, full)
        scale = _LONG / max(self.grey.size)
        self.reduced = whole if scale >= 1 else whole.scaled(scale)


def are_two_shots(larger: Photo, smaller: Photo) -> bool:
    """True when something moved between the two. False says nothing."""
    try:
        if _still_share(larger.grey, smaller.grey) >= _STILL_MAX:
            return False
        fields, points = _moved_shares(larger.reduced, smaller.reduced)
    except (_CannotTell, np.linalg.LinAlgError) as reason:
        logger.debug("Two shots: cannot tell: {}", reason)
        return False
    return fields >= _FIELDS_MIN and points >= _POINTS_MIN


def _still_share(one: Image.Image, other: Image.Image) -> float:
    """Share of the detailed 16 x 16 blocks that are the same in both, as they lie."""
    scale = _STILL_LONG / max(one.size)
    size = max(16, round(one.width * scale)), max(16, round(one.height * scale))

    def blocks(image: Image.Image) -> np.ndarray:
        values = np.asarray(image.resize(size, Image.Resampling.LANCZOS), "f4")
        rows, columns = size[1] // 16, size[0] // 16
        values = values[: rows * 16, : columns * 16].reshape(rows, 16, columns, 16)
        return values.swapaxes(1, 2).reshape(rows * columns, -1)

    a, b = blocks(one), blocks(other)
    detail = a.std(1) > 6
    return float(((a - b).std(1)[detail] < 0.25 * a.std(1)[detail]).mean()) if detail.any() else 1.0


def _moved_shares(a: _Picture, b: _Picture) -> tuple[float, float]:
    """The share of the fields, and of the points, that one rule for the whole picture
    does not take to where they are found."""
    fit, matrix = _laid_over(a, b)
    if fit < 0.93:
        other_fit, other = _laid_over(b, a)
        if other_fit > fit:
            a, b, fit, matrix = b, a, other_fit, other
    if fit < 0.35:
        raise _CannotTell("they do not lie over each other")
    scale = float(np.sqrt(abs(np.linalg.det(matrix[:, :2]))))
    if scale < 1:  # both at the size of the smaller one: nothing is enlarged
        a = a.scaled(scale)
        matrix[:, :2] /= scale
    for level in (4, 2, 1):
        near = matrix.copy()
        near[:, 2] /= level
        points, moves, sharp = _moves(a.scaled(1 / level), b.scaled(1 / level), near)
        if len(points) < 12:
            raise _CannotTell("they do not lie over each other in detail")
        if level > 1:
            rule = _left_over(np.c_[points, np.ones(len(points))], moves)[1]
            matrix[:, 2] += near[:, :2] @ rule[2] * level
            matrix[:, :2] += matrix[:, :2] @ rule[:2].T
    points, moves = points[sharp], moves[sharp]
    if len(points) < 40:
        raise _CannotTell("too few parts that are as sharp in both")
    x, y = points[:, 0] / a.width * 2 - 1, points[:, 1] / a.height * 2 - 1
    # Up to the third power: also what a lens or a straightened wall does to a picture.
    bend = np.stack([x**i * y**j for i in range(4) for j in range(4 - i)], 1)
    far = _left_over(bend, moves)[0]
    field = points[:, 1] * 6 // a.height * 6 + points[:, 0] * 6 // a.width
    middles = [np.median(far[field == f]) for f in np.unique(field) if (field == f).sum() >= 3]
    fields = float(np.mean(np.array(middles) > _FIELD_OFF)) if middles else 0.0
    return fields, float((far > _POINT_OFF).mean())


def _edges(values: np.ndarray) -> np.ndarray:
    return values - uniform_filter(values, 9, mode="nearest")


def _laid_over(a: _Picture, b: _Picture) -> tuple[float, np.ndarray]:
    """The centre of ``b`` tried on ``a`` at many sizes and angles: how well the best one
    fits, and the 2 x 3 matrix that takes a point (x, y) of ``a`` to ``b``."""
    scale_a, n = _COARSE / max(a.width, a.height), 192
    ground = _edges(np.asarray(a.scaled(scale_a).grey, "f4"))
    spectra = np.fft.rfft2(np.stack([ground, ground**2]), (n, n))
    best = (-1.0, 1.0, 0.0, 0.0, 0.0)
    for share in np.geomspace(0.5, 1.2, 23):
        scale_b = scale_a * share * a.width / b.width
        reduced = b.scaled(scale_b).grey
        for angle in np.arange(-6, 6.1, 1.5):
            part = _edges(np.asarray(reduced.rotate(angle, Image.Resampling.BILINEAR), "f4"))
            high, wide = part.shape
            part = part[int(high * 0.1) : high - int(high * 0.1), int(wide * 0.1) : wide - int(wide * 0.1)]
            high, wide = part.shape
            if high > ground.shape[0] or wide > ground.shape[1]:
                continue
            part = part - part.mean()
            shape, one = (np.fft.rfft2(p, (n, n)).conj() for p in (part, np.ones_like(part)))
            found = np.fft.irfft2(np.stack([spectra[0] * shape, spectra[0] * one, spectra[1] * one]), (n, n))
            found = found[:, : ground.shape[0] - high + 1, : ground.shape[1] - wide + 1]
            spread = np.maximum(found[2] - found[1] ** 2 / part.size, 1) * max((part**2).sum(), 1)
            fits = found[0] / np.sqrt(spread)
            top, left = np.unravel_index(fits.argmax(), fits.shape)
            if fits[top, left] > best[0]:
                best = (float(fits[top, left]), scale_b, float(angle), left + wide / 2, top + high / 2)
    fit, scale_b, angle, x, y = best
    turn = np.radians(angle)
    matrix = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]]) * scale_a / scale_b
    return fit, np.c_[matrix, np.array([b.width / 2, b.height / 2]) - matrix @ (np.array([x, y]) / scale_a)]


def _moves(a: _Picture, b: _Picture, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(points of a, how far each lies elsewhere in b, which are found there as sharp)``."""
    ground = gaussian_filter(np.asarray(a.grey, "f4"), 0.8)
    over, inside, full = _taken_to(a, b, matrix)
    at = _corners(ground, inside, uniform_filter(full, _SIDE) < 0.03)
    if len(at) < 12:
        raise _CannotTell("too little detail")
    fits = _fits_around(ground, over, at)
    places = 2 * _REACH + 1
    index = np.arange(len(at))
    row, column = np.divmod(fits.reshape(len(at), -1).argmax(1), places)
    top = fits[index, row, column]
    good = (top > 0.75) & (row > 0) & (row < places - 1) & (column > 0) & (column < places - 1)
    index, row, column, top = index[good], row[good], column[good], top[good]

    def between(before: np.ndarray, after: np.ndarray) -> np.ndarray:
        return (before - after) / (2 * (before - 2 * top + after) - 1e-9)

    move_x = column - _REACH + between(fits[index, row, column - 1], fits[index, row, column + 1])
    move_y = row - _REACH + between(fits[index, row - 1, column], fits[index, row + 1, column])
    at, whole_moves = at[good], np.stack([column - _REACH, row - _REACH], 1)
    return at, np.stack([move_x, move_y], 1), _found_as_sharp(ground, over, at, at + whole_moves)


def _taken_to(a: _Picture, b: _Picture, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``b`` laid over ``a``, where it covers it, and where either has a colour at its end."""
    size = a.height, a.width
    flipped = matrix[:, [1, 0, 2]][::-1]
    linear, offset = flipped[:, :2], flipped[:, 2]
    over = affine_transform(np.asarray(b.grey, "f4"), linear, offset, size, order=3, cval=-999)
    inside = maximum_filter((over <= -200).astype("u1"), 7) == 0
    over = gaussian_filter(np.where(inside, over, 0), 0.8)
    full = np.asarray(a.full, "f4") / 255
    full = full + affine_transform(np.asarray(b.full, "f4") / 255, linear, offset, size, order=1)
    return over, inside, full


def _corners(ground: np.ndarray, inside: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """The spot of every cell that is easiest to find again, as (x, y)."""
    high, wide = ground.shape
    down, right = np.gradient(ground)
    dd, rr, dr = (uniform_filter(v, 7) for v in (down * down, right * right, down * right))
    corner = np.where(usable, (dd + rr) / 2 - np.sqrt(((dd - rr) / 2) ** 2 + dr**2), 0)
    reach, step = _HALF + _REACH, max(12, min(high, wide) // 28)
    points = []
    for top in range(reach, high - reach - step + 1, step):
        for left in range(reach, wide - reach - step + 1, step):
            cell = corner[top : top + step, left : left + step]
            row, column = np.unravel_index(cell.argmax(), cell.shape)
            y, x = top + row, left + column
            around = inside[y - reach : y + reach + 1 : 5, x - reach : x + reach + 1 : 5]
            if cell.max() >= 1.5 and y + reach < high and x + reach < wide and around.all():
                points.append((x, y))
    return np.array(points)


def _parts(values: np.ndarray, at: np.ndarray, side: int = _SIDE) -> np.ndarray:
    return sliding_window_view(values, (side, side))[at[:, 1] - side // 2, at[:, 0] - side // 2]


def _box_sum(values: np.ndarray) -> np.ndarray:
    total = np.pad(values.astype("f8"), ((0, 0), (1, 0), (1, 0))).cumsum(1).cumsum(2)
    return total[:, _SIDE:, _SIDE:] - total[:, :-_SIDE, _SIDE:] - total[:, _SIDE:, :-_SIDE] + total[:, :-_SIDE, :-_SIDE]


def _fits_around(ground: np.ndarray, over: np.ndarray, at: np.ndarray) -> np.ndarray:
    """How well the part at each point fits every place up to ``_REACH`` around it."""
    parts = _parts(ground, at)
    parts = parts - parts.mean((1, 2), keepdims=True)
    fields = _parts(over, at, _SIDE + 2 * _REACH)
    places = 2 * _REACH + 1
    product = np.fft.rfft2(fields, (64, 64)) * np.fft.rfft2(parts, (64, 64)).conj()
    fits = np.fft.irfft2(product, (64, 64))[:, :places, :places]
    spread = np.maximum(_box_sum(fields.astype("f8") ** 2) - _box_sum(fields) ** 2 / _SIDE**2, 1)
    return fits / np.sqrt(spread * np.maximum((parts**2).sum((1, 2)), 1)[:, None, None])


def _found_as_sharp(ground: np.ndarray, over: np.ndarray, at: np.ndarray, there: np.ndarray) -> np.ndarray:
    def centred(values: np.ndarray, where: np.ndarray) -> np.ndarray:
        found = _parts(values, where)
        return found - found.mean((1, 2), keepdims=True)

    def sharpness(values: np.ndarray, where: np.ndarray, whole: np.ndarray) -> np.ndarray:
        # The fine part against all of it, so that more contrast is not taken for sharper.
        fine = centred(values - gaussian_filter(values, 1.5), where).std((1, 2))
        return np.maximum(fine / np.maximum(whole.std((1, 2)), 1e-3), 1e-6)

    one, other = centred(ground, at), centred(over, there)
    fit = (one * other).sum((1, 2)) / np.sqrt(np.maximum((one**2).sum((1, 2)) * (other**2).sum((1, 2)), 1e-6))
    ratio = sharpness(ground, at, one) / sharpness(over, there, other)
    return (fit >= _FIT_MIN) & (np.maximum(ratio, 1 / ratio) <= _SHARPNESS_MAX)


def _left_over(known: np.ndarray, moves: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What of the moves one rule for the whole picture leaves, in pixels, and that rule.
    Points that do not follow it count less and less, so a person who moved does not
    bend the rule."""
    weight = np.ones(len(known))
    for _ in range(12):
        rule = np.linalg.lstsq(known * weight[:, None], moves * weight[:, None], rcond=None)[0]
        far = np.hypot(*(moves - known @ rule).T)
        weight = 1 / np.maximum(far / max(float(np.median(far)) * 1.5, 0.05), 1) ** 1.5
    return far, rule
