"""Was a JPEG made by saving another picture again, at the same size?

A JPEG keeps every 8x8 block as 64 frequencies, each rounded to a multiple of a step
that the file states. So if ``copy`` was saved from ``kept``, every frequency of
``kept`` lies within half a step of the one in ``copy``. A changed digit, a retouched
spot or another shot does not. How strongly the copy was compressed needs no tolerance:
the file itself says how far off it may be.

It also tells which of the two came first. The coarse one lies within half a (large)
step of the fine one, but not the other way round.

When a side is no multiple of a block (8 pixels, 16 for halved colours), the last few
rows or columns do not fill one and are not compared.

The answer is a hint for the review and marks nothing. Both files are decoded in full,
so the scan asks only about a few files (:mod:`core.app_service.saved_again_pass`).
"""
from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import numpy as np
from loguru import logger
from PIL import Image, ImageCms, ImageOps
from scipy.fft import dctn

import scanner.hasher  # noqa: F401  (makes Pillow able to open HEIC)

# How far a block may lie beyond half a step, in levels of 255. Rounding while a picture
# is shown and saved costs up to 0.8. A changed digit in pale text starts at 1.15, in
# readable text at 3, and another shot of a scene at 27 (progress/2026-12-27-saved-again.md).
BRIGHTNESS_MAX = 1.0
COLOUR_MAX = 2.0
_BLOCK = 8
# Rows of blocks compared at once: a different picture is refused after the first few.
_STRIP = 32
_ROWS = _STRIP * _BLOCK
# The colour conversion of a JPEG (JFIF), one column per plane.
_TO_YCBCR = np.array(
    [[0.299, -0.168736, 0.5], [0.587, -0.331264, -0.418688], [0.114, 0.5, -0.081312]], np.float32
)
_GREY = np.array([0, 128, 128], np.float32)
_ORIENTATION = 0x0112
_SRGB = ImageCms.createProfile("sRGB")
# How a video inside a picture file starts.
_CLIP_MARKS = (b"ftyp", b"mpvd")


class _Plane(NamedTuple):
    """How a JPEG stores one plane: its steps, and how many pixels share a value."""

    steps: np.ndarray
    across: int
    down: int


class _Saved(NamedTuple):
    """The stored planes of the copy: brightness first, then the two colours."""

    pixels: np.ndarray
    planes: tuple[_Plane, ...]
    orientation: int


def _orientation(image: Image.Image) -> int:
    return image.getexif().get(_ORIENTATION, 1)


def _stored_pixels(image: Image.Image) -> np.ndarray:
    """Brightness and colours as the JPEG holds them, without a detour over RGB."""
    image.draft("YCbCr", image.size)
    image.load()
    return np.asarray(image if image.mode == "YCbCr" else image.convert("YCbCr"))


def _as_saved(picture: Image.Image) -> np.ndarray:
    """The brightness and colours a JPEG encoder makes of an RGB picture. Pillow's own
    conversion cuts the fraction off, and that alone is more than half a fine step."""
    rgb = np.asarray(picture)
    saved = np.empty_like(rgb)
    for top in range(0, len(rgb), _ROWS):
        part = rgb[top : top + _ROWS].astype(np.float32) @ _TO_YCBCR + _GREY
        saved[top : top + _ROWS] = np.clip(np.round(part), 0, 255)
    return saved


def _read_copy(path: Path) -> _Saved:
    with Image.open(path) as image:
        if image.format != "JPEG" or image.mode not in ("RGB", "L"):
            raise ValueError("not a plain JPEG")
        orientation = _orientation(image)
        layers = image.layer
        most_across, most_down = (max(layer[i] for layer in layers) for i in (1, 2))
        planes = tuple(
            _Plane(
                np.asarray(image.quantization[table], np.float32).reshape(_BLOCK, _BLOCK),
                most_across // across,
                most_down // down,
            )
            for _, across, down, table in layers
        )
        pixels = _stored_pixels(image)
    content = path.read_bytes()
    if any(content.find(mark) >= 0 for mark in _CLIP_MARKS):
        raise ValueError("carries a motion clip")
    if len(planes) == 1:  # a grey copy: the colours of the kept picture must be grey too
        none = _Plane(np.ones((_BLOCK, _BLOCK), np.float32), 1, 1)
        planes = (*planes, none, none)
    return _Saved(pixels, planes, orientation)


def _ways_to_read(path: Path, orientation: int) -> Iterator[np.ndarray]:
    """The kept picture as an app may have read it before it saved the copy: the stored
    values, by way of RGB, and with its colour profile converted to sRGB."""
    with Image.open(path) as image:
        turned = _orientation(image) != orientation
        if turned and orientation != 1:
            raise ValueError("turned another way")
        if image.format in ("JPEG", "MPO") and image.mode == "RGB" and not turned:
            yield _stored_pixels(image)
    with Image.open(path) as image:
        if image.mode not in ("RGB", "L"):
            raise ValueError("not a plain picture")
        profile = image.info.get("icc_profile")
        image.load()
        picture = (ImageOps.exif_transpose(image) if turned else image).convert("RGB")
    yield _as_saved(picture)
    if profile:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.profile.xcolor_space.strip() == "RGB":
            shown = ImageCms.profileToProfile(picture, source, _SRGB, outputMode="RGB")
            yield _as_saved(shown)


def _shared(values: np.ndarray, plane: _Plane) -> np.ndarray:
    """The mean of the pixels that share one stored value."""
    height, width = values.shape[0] // plane.down, values.shape[1] // plane.across
    cut = values[: height * plane.down, : width * plane.across].astype(np.float32)
    return cut.reshape(height, plane.down, width, plane.across).mean((1, 3))


def _as_shown(values: np.ndarray, plane: _Plane) -> np.ndarray:
    """What :func:`_shared` returns for stored colours after a decoder spread them
    smoothly over their pixels: a little of each neighbour gets mixed in."""
    for axis, count in ((0, plane.down), (1, plane.across)):
        if count > 1:
            p = np.pad(values, [(1, 1) if a == axis else (0, 0) for a in (0, 1)], mode="edge")
            before, after = (p[:-2], p[2:]) if axis == 0 else (p[:, :-2], p[:, 2:])
            values = 0.75 * values + 0.125 * (before + after)
    return values


def _frequencies(values: np.ndarray) -> np.ndarray:
    height, width = (side // _BLOCK for side in values.shape)
    blocks = values[: height * _BLOCK, : width * _BLOCK].reshape(height, _BLOCK, width, _BLOCK)
    return dctn(blocks.swapaxes(1, 2) - 128, axes=(2, 3), norm="ortho")


def _beyond(kept: np.ndarray, copy: np.ndarray, index: int, plane: _Plane) -> float:
    """How far the worst block lies outside of half a step."""
    one, two = _shared(kept, plane), _shared(copy, plane)
    found = _frequencies(two)
    if index == 0:
        found = np.round(found / plane.steps) * plane.steps
    else:
        one = _as_shown(one, plane)
    over = np.maximum(np.abs(_frequencies(one) - found) - plane.steps / 2, 0)
    return float(np.sqrt((over**2).mean((2, 3))).max()) if over.size else 0.0


def _farthest(kept: np.ndarray, copy: _Saved, stop: bool) -> tuple[float, float]:
    """The worst block of the brightness and of the colours. With ``stop``, only until
    one is too far."""
    worst = [0.0, 0.0]
    rows = _ROWS * max(plane.down for plane in copy.planes)
    for index, plane in enumerate(copy.planes):
        for top in range(0, copy.pixels.shape[0], rows):
            part = (slice(top, top + rows), slice(None), index)
            colour = min(index, 1)
            worst[colour] = max(worst[colour], _beyond(kept[part], copy.pixels[part], index, plane))
            if stop and not _within(*worst):
                return worst[0], worst[1]
    return worst[0], worst[1]


def _within(brightness: float, colour: float) -> bool:
    return brightness <= BRIGHTNESS_MAX and colour <= COLOUR_MAX


def distance(kept: Path, copy: Path, *, stop: bool = False) -> tuple[float, float] | None:
    """How far ``kept`` is from anything ``copy`` can have been saved from: brightness
    and colour, for the way of reading ``kept`` that comes closest.

    ``None`` when that cannot be told: a file does not decode completely, the copy is no
    plain JPEG or holds more than a picture, or the two have another size."""
    try:
        saved = _read_copy(copy)
        best = None
        for pixels in _ways_to_read(kept, saved.orientation):
            if pixels.shape != saved.pixels.shape:
                continue
            found = _farthest(pixels, saved, stop)
            if _within(*found):
                return found
            best = found if best is None else min(best, found)
        return best
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        logger.info("Not compared: {}: {}", type(error).__name__, copy)
        return None


def is_saved_from(kept: Path, copy: Path) -> bool:
    """True when ``copy`` is ``kept`` saved again, so it shows nothing of its own."""
    found = distance(kept, copy, stop=True)
    return found is not None and _within(*found)
