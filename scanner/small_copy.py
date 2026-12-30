"""Is a smaller picture nothing but a reduced copy of a larger one?

The similarity number cannot answer that: two screenshots of one app that differ
in an amount look 99 % alike. Here the larger picture is reduced to the size of
the smaller one, and the spot that differs most decides.

Two things make a small change in pale text as visible as one in black text:

* What an app does to the whole picture (its way of reducing, a shift by part of a
  pixel, sharpening) is worked out for the whole picture and undone first. So no
  spot needs a tolerance of its own, which could hide a thin stroke.
* A difference is judged against the contrast around it, not as a level.

Only a photo taken with a camera is judged. Two screenshots, receipts or forms may
line up exactly and differ in one character, and beside a dark line or on a pattern
no measure tried here tells that from compression. Two hand-held shots do not line up
like that: they start more than ten times above the limit. Known limit: two versions
of one photo, or two shots from a tripod, that differ in a tiny detail can pass.

So the answer is a hint for the review and marks nothing. Both files are decoded,
and the scan asks only for a few files (:mod:`core.app_service.small_copy_pass`).
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import NamedTuple

import numpy as np
from loguru import logger
from PIL import Image, ImageCms
from scipy.ndimage import uniform_filter

import scanner.hasher  # noqa: F401  (makes Pillow able to open HEIC)
from scanner.thumbnail import turn_upright

# A copy smaller than the picture the review shows holds too little to be sure. A
# larger one is no messenger copy, and comparing it would take much memory.
COPY_SIDE_MIN = 512
COPY_SIDE_MAX = 2560
# Largest difference of a spot, as a share of the contrast around it. Measured in
# STATE.md (2026-12-24): one changed digit in readable text starts at 0.69, real
# copies have a median of 0.59, other shots of a scene start at 6.9.
DIFFERENCE_MAX = 0.65
# Count this up when any two files can get another answer than before: answers are kept.
SMALL_COPY_RECIPE = 1
# Levels of 255 that compression alone changes in a plain area.
_NOISE = 4.0
# Colour is stored coarser than brightness in a JPEG.
_COLOUR_NOISE = 10.0
_SPOT = 5
_COLOUR_SPOT = 9
# Compression spreads the marks of a strong edge over its surroundings, weakly.
_NEAR, _AROUND, _AROUND_SHARE = 11, 23, 0.35
_SHAPE_TOLERANCE = 0.02
_MARGIN = 8
_TILE, _TILES = 256, 4
_METHODS = (
    Image.Resampling.LANCZOS,
    Image.Resampling.BOX,
    Image.Resampling.BILINEAR,
    Image.Resampling.BICUBIC,
)
# Other modes hold more than 8 bits, which the conversion to RGB would cut off.
_MODES = frozenset({"1", "L", "LA", "P", "PA", "RGB", "RGBA", "RGBX", "CMYK", "YCbCr"})
# How a video inside a picture file starts. The first one of a HEIC is its own header.
_CLIP_MARKS = (b"ftyp", b"mpvd")
_FILE_HEADER = 12
_MAKE, _MODEL, _EXIF_IFD, _EXPOSURE_TIME = 0x010F, 0x0110, 0x8769, 0x829A
_SRGB = ImageCms.createProfile("sRGB")


class NotCompared(Exception):
    """A file is damaged, or could not be read at the moment. Decoders say the same for both,
    also when the memory was short, so it is no answer."""


class _NoCopy(Exception):
    """What a file is rules it out."""


class _Way(NamedTuple):
    """How an app reduced a picture; the shift is in pixels of the copy."""

    method: Image.Resampling
    right: float = 0.0
    down: float = 0.0


def _decoded(path: Path, long_side: int | None) -> list[Image.Image]:
    """The upright picture, a JPEG reduced to not less than ``long_side``.

    A picture with a colour profile comes twice: with its colours converted to sRGB
    and with its stored values. A messenger may do either to a copy."""
    with Image.open(path) as image:
        if getattr(image, "n_frames", 1) > 1 and image.format != "MPO":
            raise _NoCopy("more than one picture")
        if image.mode not in _MODES:
            raise _NoCopy("more than 8 bits per colour")
        if long_side is not None:
            scale = long_side / max(image.size)
            image.draft("RGB", tuple(max(1, round(side * scale)) for side in image.size))
        profile = image.info.get("icc_profile")
        turn_upright(image)
        if image.has_transparency_data and image.convert("RGBA").getextrema()[3][0] < 255:
            raise _NoCopy("transparent picture")
        picture = image.convert("RGB")
    versions = [picture]
    if profile:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.profile.xcolor_space.strip() == "RGB":
            versions.insert(0, ImageCms.profileToProfile(picture, source, _SRGB, outputMode="RGB"))
    return versions


def _check_kept(path: Path) -> None:
    """Refuse a kept file that no camera took. Some phones write their make and model
    into screenshots too; an exposure time only comes from a camera."""
    with Image.open(path) as image:
        exif = image.getexif()
        if not (exif.get(_MAKE) and exif.get(_MODEL) and exif.get_ifd(_EXIF_IFD).get(_EXPOSURE_TIME)):
            raise _NoCopy("not a camera photo")


def _check_copy(path: Path) -> None:
    """Refuse a copy that comparing the pictures could not judge."""
    with Image.open(path) as image:
        if not COPY_SIDE_MIN <= max(image.size) <= COPY_SIDE_MAX:
            raise _NoCopy("not the size of a messenger copy")
        if image.format == "MPO":
            raise _NoCopy("carries a second picture")
    content = path.read_bytes()
    if any(content.find(mark, _FILE_HEADER) >= 0 for mark in _CLIP_MARKS):
        raise _NoCopy("carries a motion clip")


def _mean_around(values: np.ndarray, side: int) -> np.ndarray:
    return uniform_filter(values, side, mode="nearest")


def _contrast(values: np.ndarray, side: int) -> np.ndarray:
    """How much the pixels around every pixel vary."""
    mean = _mean_around(values, side)
    return np.sqrt(np.maximum(_mean_around(values * values, side) - mean * mean, 0))


def _bend(plane: np.ndarray) -> np.ndarray:
    p = np.pad(plane, 1, mode="edge")
    return p[1:-1, 2:] + p[1:-1, :-2] + p[2:, 1:-1] + p[:-2, 1:-1] - 4 * plane


def _fitted(kept: np.ndarray, copy: np.ndarray) -> tuple[np.ndarray, float, float, float]:
    """``kept`` moved by part of a pixel and sharpened or softened as a whole, so that
    it comes closest to ``copy``; how far the two still are, and the move."""
    p = np.pad(kept, 1, mode="edge")
    bend = _bend(kept)
    changes = ((p[1:-1, 2:] - p[1:-1, :-2]) / 2, (p[2:, 1:-1] - p[:-2, 1:-1]) / 2, bend, _bend(bend))
    # Four numbers for the whole picture: every sixth pixel is plenty.
    some = (slice(2, -2, 2), slice(2, -2, 3))
    known = np.stack([change[some].ravel() for change in changes], axis=1)
    wanted = (copy - kept)[some].ravel()
    amounts = np.linalg.solve(known.T @ known + np.eye(4, dtype=np.float32), known.T @ wanted)
    fitted = kept + sum(np.float32(a) * change for a, change in zip(amounts, changes, strict=True))
    return np.clip(fitted, 0, 255), float(((fitted - copy) ** 2).mean()), float(amounts[0]), float(amounts[1])


class _Reduction:
    """Reduces the planes of one large picture to the size of the copy."""

    def __init__(self, planes: list[Image.Image], size: tuple[int, int]) -> None:
        self._planes = [Image.fromarray(np.pad(np.asarray(plane), _MARGIN, mode="edge")) for plane in planes]
        self._size = size
        self._step = (planes[0].width / size[0], planes[0].height / size[1])

    def part(self, index: int, way: _Way, tile: tuple[slice, slice] | None = None) -> np.ndarray:
        """The reduced plane, or only the tile (rows, columns) of it."""
        rows, columns = tile or (slice(0, self._size[1]), slice(0, self._size[0]))
        box = []
        for span, move, step in ((columns, way.right, self._step[0]), (rows, way.down, self._step[1])):
            moved = _MARGIN + min(max(move * step, 0.01 - _MARGIN), _MARGIN - 0.01)
            box.append((moved + span.start * step, moved + span.stop * step))
        (left, right), (top, bottom) = box
        size = (columns.stop - columns.start, rows.stop - rows.start)
        reduced = self._planes[index].resize(size, way.method, box=(left, top, right, bottom))
        return np.asarray(reduced, dtype=np.float32)


def _detailed_tiles(copy: np.ndarray) -> list[tuple[slice, slice]]:
    """The few tiles with the most detail. They tell how the picture was reduced."""
    height, width = copy.shape
    tiles = [
        (slice(top, min(top + _TILE, height)), slice(left, min(left + _TILE, width)))
        for top in range(0, max(1, height - _TILE // 2), _TILE)
        for left in range(0, max(1, width - _TILE // 2), _TILE)
    ]
    return sorted(tiles, key=lambda tile: float(np.abs(_bend(copy[tile])).mean()), reverse=True)[:_TILES]


def _as_the_app_did(reduction: _Reduction, copy: np.ndarray) -> _Way:
    """The way of reducing, and the shift, that bring the picture closest to ``copy``."""
    tiles = _detailed_tiles(copy)

    def far(way: _Way) -> tuple[float, float, float]:
        found = [_fitted(reduction.part(0, way, tile), copy[tile])[1:] for tile in tiles]
        return tuple(float(np.mean(column)) for column in zip(*found, strict=True))

    tried = {way: far(way) for way in (_Way(method) for method in _METHODS)}
    way = min(tried, key=lambda w: tried[w][0])
    distance, right, down = tried[way]
    for _ in range(2):
        if max(abs(right), abs(down)) < 0.03:
            break
        moved = _Way(way.method, way.right + right, way.down + down)
        found = far(moved)
        if found[0] >= distance:
            break
        way, (distance, right, down) = moved, found
    if way.right or way.down:
        way = min((_Way(method, way.right, way.down) for method in _METHODS), key=lambda w: far(w)[0])
    return way


def _worst_spot(kept: np.ndarray, copy: np.ndarray, spot: int, noise: float) -> float:
    difference = np.sqrt(np.maximum(_mean_around((copy - kept) ** 2, spot), 0))
    around = np.maximum(_contrast(kept, _NEAR), _AROUND_SHARE * _contrast(kept, _AROUND))
    return float((difference / (noise + around)).max())


def copy_difference(kept: Path, copy: Path) -> float | None:
    """How far the worst spot of ``copy`` is from ``kept`` reduced to its size.

    ``None`` when the two cannot be compared: no camera took ``kept``, a file is
    transparent or animated, has another shape, or the copy is not the size of a
    messenger copy, is the larger one or holds more than a picture. Raises
    ``NotCompared`` when a file does not decode completely."""
    try:
        _check_kept(kept)
        _check_copy(copy)
        small = _decoded(copy, None)[0]
        larges = _decoded(kept, 2 * max(small.size))
        if larges[0].width < small.width or larges[0].height < small.height:
            return None
        if abs(larges[0].width / larges[0].height / (small.width / small.height) - 1) > _SHAPE_TOLERANCE:
            return None
        shown = [np.asarray(plane, dtype=np.float32) for plane in small.convert("YCbCr").split()]
        worst = None
        for large in larges:
            found = _difference(large, shown, small.size)
            worst = found if worst is None else min(worst, found)
            if worst <= DIFFERENCE_MAX:
                break
        return worst
    except _NoCopy as reason:
        logger.info("Not compared: {}: {}", reason, copy)
        return None
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        raise NotCompared(f"{type(error).__name__}: {copy}") from error


def _difference(large: Image.Image, shown: list[np.ndarray], size: tuple[int, int]) -> float:
    """The worst spot of all planes; the colours are not looked at once it is too far."""
    reduction = _Reduction(list(large.convert("YCbCr").split()), size)
    way = _as_the_app_did(reduction, shown[0])
    worst = 0.0
    for index, plane in enumerate(shown):
        spot, noise = (_SPOT, _NOISE) if index == 0 else (_COLOUR_SPOT, _COLOUR_NOISE)
        kept = _fitted(reduction.part(index, way), plane)[0]
        worst = max(worst, _worst_spot(kept, plane, spot, noise))
        if worst > DIFFERENCE_MAX:
            break
    return worst


def is_reduced_copy(kept: Path, copy: Path) -> bool:
    """True when ``copy`` shows nothing that ``kept`` does not show as well. Raises
    ``NotCompared``."""
    difference = copy_difference(kept, copy)
    return difference is not None and difference <= DIFFERENCE_MAX
