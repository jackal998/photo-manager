"""Do two JPEG files show the very same picture, pixel for pixel?

An online album or a tool often writes a photo into a new file without touching the
picture: another header, another way to pack the same values. Two such files have
different fingerprints (:mod:`scanner.picture_digest`), so only a full decode shows that
they are equal.

A photo that was really compressed again is not equal, and is left to the user. The
rounding of a JPEG does show that one file fits the other, but not which of the two is the
camera's: after a few saves the later file fits as well (progress/2026-12-27-same-pixels.md).
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image

from scanner.picture_digest import beside_the_jpeg
from scanner.small_copy import NotCompared

# Count this up when any two files can get another answer than before: answers are kept.
SAME_PIXELS_RECIPE = 1


def show_the_same(kept: Path, copy: Path) -> bool:
    """True when ``copy`` shows exactly what ``kept`` shows, and ``kept`` also has all
    that ``copy`` holds beside the picture. Dates, places, the maker note and what hangs
    behind the picture are facts of the scan, and the caller compares those.

    ``False`` as well for a file that is no JPEG. Raises ``NotCompared`` when a file is
    damaged or cannot be read at the moment."""
    try:
        here, there = kept.read_bytes(), copy.read_bytes()
        with Image.open(io.BytesIO(here)) as one, Image.open(io.BytesIO(there)) as other:
            if one.format not in ("JPEG", "MPO") or other.format != "JPEG":
                return False
            stored = [(image.size, image.mode, image.layer, image.quantization) for image in (one, other)]
            if stored[0] != stored[1] or one.info.get("icc_profile") != other.info.get("icc_profile"):
                return False
            if not beside_the_jpeg(there, other) <= beside_the_jpeg(here, one):
                return False
            return np.array_equal(np.asarray(one), np.asarray(other))
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        raise NotCompared(f"{type(error).__name__}: {copy}") from error
