"""Do two JPEG files show the very same picture, pixel for pixel?

An online album or a tool often writes a photo into a new file without touching the
picture: another header, another way to pack the same values. No two such files have the
same fingerprint, so only a full decode shows that they are equal.

A photo that was really compressed again is not equal, and is left to the user. The
rounding of a JPEG does show that one file fits the other, but not which of the two is the
camera's: after a few saves the later file fits as well (progress/2026-12-27-same-pixels.md).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from loguru import logger
from PIL import Image

_ORIENTATION, _DETAILS, _INTEROP, _COLOUR_SPACE = 0x0112, 0x8769, 0xA005, 0x0001
# How a video inside a picture file starts.
_CLIP_MARKS = (b"ftyp", b"mpvd")


def _how_stored_and_shown(image: Image.Image) -> tuple:
    """All that decides how the stored values become the picture on the screen."""
    exif = image.getexif()
    # Pillow raises when it is asked for a part that the file does not have.
    interop = exif.get_ifd(_INTEROP) if _INTEROP in exif.get_ifd(_DETAILS) else {}
    return (
        image.size,
        image.mode,
        image.layer,
        image.quantization,
        exif.get(_ORIENTATION, 1),
        image.info.get("icc_profile") or b"",
        interop.get(_COLOUR_SPACE),  # what a camera writes for Adobe RGB, without a profile
    )


def show_the_same(kept: Path, copy: Path) -> bool:
    """True when ``copy`` shows exactly what ``kept`` shows, and holds nothing else.

    ``False`` as well when that cannot be told: a file is damaged or no JPEG, or the copy
    also holds a video or a second picture."""
    try:
        with Image.open(kept) as one, Image.open(copy) as other:
            if one.format not in ("JPEG", "MPO") or other.format != "JPEG":
                return False
            if _how_stored_and_shown(one) != _how_stored_and_shown(other):
                return False
            if not np.array_equal(np.asarray(one), np.asarray(other)):
                return False
        content = copy.read_bytes()
        return not any(mark in content for mark in _CLIP_MARKS)
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        logger.info("Not compared: {}: {}", type(error).__name__, copy)
        return False
