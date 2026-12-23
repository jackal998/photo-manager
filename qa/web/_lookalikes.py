"""Pairs of files that the scan takes for one picture although they are not equal.

``colour``: two colourings of one old photo, a grey and a brown jacket of the same
brightness. ``quality``: one picture saved again with stronger compression; the
worse file carries the richer metadata, so the score keeps it. Used by
``tests/test_scan_runner.py`` and web scenario s57.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from qa.web._metadata_twins import _exif

_GREY, _BROWN = (112, 112, 112), (134, 106, 84)


def _portrait(jacket: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (1200, 900), (176, 170, 158))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 640, 1200, 900), fill=(92, 88, 80))
    for left in (90, 470, 850):
        draw.ellipse((left + 60, 150, left + 200, 330), fill=(206, 172, 150))
        draw.rectangle((left, 340, left + 260, 760), fill=(58, 62, 74))
    draw.rectangle((590, 360, 690, 460), fill=jacket)
    return image.filter(ImageFilter.GaussianBlur(2))


def write_lookalikes(folder: Path, kind: str, *, kept_name: str = "a_kept.jpg") -> tuple[Path, Path]:
    """Write the pair and return ``(kept, other)``: ``kept`` has more metadata. The
    scan calls the file whose name comes second the copy."""
    kept, other = folder / kept_name, folder / "b_other.jpg"
    first, second = (_BROWN, _GREY) if kind == "colour" else (_GREY, _GREY)
    _portrait(first).save(kept, "JPEG", quality=95 if kind == "colour" else 60, exif=_exif(True))
    _portrait(second).save(other, "JPEG", quality=95, exif=_exif(False))
    return kept, other
