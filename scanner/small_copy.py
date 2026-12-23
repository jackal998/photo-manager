"""Is a smaller picture nothing but a reduced copy of a larger one?

The similarity number cannot answer that: two screenshots of one app that differ
in an amount look 99 % alike. Here the larger picture is reduced to the size of
the smaller one and the two are compared block by block; the WORST block decides,
so one changed digit counts as much as a changed background.

Both files are decoded, so the scan asks this only for the few files that a delete
rule could mark (:mod:`core.app_service.small_copy_pass`).
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from loguru import logger
from PIL import Image, ImageCms, ImageFilter

import scanner.hasher  # noqa: F401  (makes Pillow able to open HEIC)
from scanner.thumbnail import turn_upright

# Compared at the copy's own size, up to this long side.
COMPARE_SIDE_MAX = 2048
# A copy smaller than the picture the review shows holds too little to be sure.
COPY_SIDE_MIN = 512
# Largest difference of a block, in levels of 255. Measured: real copies reach 6.3, a
# picture made 5 % brighter starts at 9.2, one changed digit in small text at 17.1.
BLOCK_DIFFERENCE_MAX = 7.0
_BLOCK = 4
# Colour is stored coarser than brightness in a JPEG, so its blocks are larger.
_COLOUR_BLOCK = 16
_SHAPE_TOLERANCE = 0.02
# How a video starts. A motion photo carries one behind the picture.
_CLIP_MARK = b"ftyp"
_SRGB = ImageCms.createProfile("sRGB")


def _decoded(path: Path, long_side: int | None) -> list[Image.Image]:
    """The upright picture, a JPEG reduced to about ``long_side``.

    A picture with a colour profile comes twice: with its colours converted to sRGB
    and with its stored values. A messenger may do either to a copy."""
    with Image.open(path) as image:
        if getattr(image, "n_frames", 1) > 1 and image.format != "MPO":
            raise ValueError("more than one picture")
        if long_side is not None:
            scale = long_side / max(image.size)
            image.draft("RGB", tuple(max(1, round(side * scale)) for side in image.size))
        profile = image.info.get("icc_profile")
        turn_upright(image)
        if image.has_transparency_data and image.convert("RGBA").getextrema()[3][0] < 255:
            raise ValueError("transparent picture")
        picture = image.convert("RGB")
    versions = [picture]
    if profile:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.profile.xcolor_space.strip() == "RGB":
            versions.insert(0, ImageCms.profileToProfile(picture, source, _SRGB, outputMode="RGB"))
    return versions


def _planes(picture: Image.Image, size: tuple[int, int]) -> list[np.ndarray]:
    if picture.size != size:
        picture = picture.resize(size, Image.Resampling.LANCZOS)
    softened = picture.filter(ImageFilter.GaussianBlur(1)).convert("YCbCr")
    return [np.asarray(plane, dtype=np.int16) for plane in softened.split()]


def _worst_block(kept: np.ndarray, copy: np.ndarray, side: int) -> float:
    """The largest mean difference of a block, after allowing a shift of one pixel.

    A pixel counts only by how far it lies outside the values around the same spot
    of the other picture. Reducing a picture twice moves edges by part of a pixel."""
    low, high = copy, copy
    for down in (-1, 0, 1):
        for right in (-1, 0, 1):
            moved = np.roll(copy, (down, right), (0, 1))
            low, high = np.minimum(low, moved), np.maximum(high, moved)
    outside = np.maximum(np.maximum(low - kept, kept - high), 0)[1:-1, 1:-1]
    rows, columns = outside.shape[0] // side, outside.shape[1] // side
    blocks = outside[: rows * side, : columns * side].reshape(rows, side, columns, side)
    return float(blocks.mean((1, 3)).max())


def _holds_only_a_picture(path: Path) -> bool:
    """False when the file also carries a second picture or a motion clip, which
    comparing the pictures cannot see."""
    with Image.open(path) as image:
        if image.format == "MPO":
            return False
        is_heic = image.format in ("HEIF", "AVIF")
    return is_heic or _CLIP_MARK not in path.read_bytes()


def copy_difference(kept: Path, copy: Path) -> float | None:
    """How far the worst block of ``copy`` is from ``kept`` reduced to its size.

    ``None`` when that cannot be told: a file does not decode completely, is
    transparent or animated, has another shape, or the copy is very small, is the
    larger one or holds more than a picture."""
    try:
        if not _holds_only_a_picture(copy):
            return None
        smalls = _decoded(copy, None)
        width, height = smalls[0].size
        if max(width, height) < COPY_SIDE_MIN:
            return None
        larges = _decoded(kept, max(width, height))
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        logger.info("Not compared: {}: {}", type(error).__name__, copy)
        return None
    if larges[0].width < width or larges[0].height < height:
        return None
    if abs(larges[0].width / larges[0].height / (width / height) - 1) > _SHAPE_TOLERANCE:
        return None
    scale = min(1.0, COMPARE_SIDE_MAX / max(width, height))
    size = (max(_COLOUR_BLOCK + 2, round(width * scale)), max(_COLOUR_BLOCK + 2, round(height * scale)))
    shown = _planes(smalls[0], size)
    return min(
        max(
            _worst_block(ours, theirs, side)
            for ours, theirs, side in zip(
                _planes(large, size), shown, (_BLOCK, _COLOUR_BLOCK, _COLOUR_BLOCK), strict=True
            )
        )
        for large in larges
    )


def is_reduced_copy(kept: Path, copy: Path) -> bool:
    """True when ``copy`` shows nothing that ``kept`` does not show as well."""
    difference = copy_difference(kept, copy)
    return difference is not None and difference <= BLOCK_DIFFERENCE_MAX
