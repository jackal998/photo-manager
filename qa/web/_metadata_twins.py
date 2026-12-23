"""Two files of one photo that differ only in their metadata.

The first ("a_original.jpg") has a capture date, the second ("b_tagged.jpg") the
same date plus a place and more details, and the same compressed picture byte for
byte. The scan names the first its original, and the score keeps the second. Used by
``tests/test_scan_runner.py`` and web scenario s57.
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw

_DATE = "2024:05:06 07:08:09"


def _photo() -> Image.Image:
    image = Image.new("RGB", (640, 480), (60, 100, 150))
    draw = ImageDraw.Draw(image)
    draw.ellipse((90, 80, 330, 320), fill=(240, 190, 70))
    draw.rectangle((360, 200, 610, 450), fill=(25, 50, 35))
    draw.line((0, 470, 640, 330), fill=(250, 250, 250), width=9)
    return image


def _exif(tagged: bool) -> bytes:
    exif = Image.Exif()
    details = exif.get_ifd(0x8769)
    details[0x9003] = _DATE
    if tagged:
        exif[0x010F], exif[0x0110], exif[0x0131] = "Maker", "Model", "Tagger"
        details[0x829A], details[0x829D], details[0x8827] = 0.01, 1.8, 100
        exif.get_ifd(0x8825).update({1: "N", 2: (25.0, 2.0, 0.0), 3: "E", 4: (121.0, 30.0, 0.0)})
    return exif.tobytes()


def _with_exif(jpeg: bytes, exif: bytes) -> bytes:
    """Put an EXIF segment in front. Pillow would compress the picture again."""
    return jpeg[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + jpeg[2:]


def write_metadata_twins(folder: Path, *, edited: bool = False) -> tuple[Path, Path]:
    """Write the pair and return ``(original, tagged)``. With ``edited`` the
    second picture has one small spot retouched."""
    pictures = [_photo(), _photo()]
    if edited:
        ImageDraw.Draw(pictures[1]).rectangle((200, 200, 203, 203), fill=(236, 188, 74))
    paths = (folder / "a_original.jpg", folder / "b_tagged.jpg")
    for path, picture, tagged in zip(paths, pictures, (False, True)):
        buffer = io.BytesIO()
        picture.save(buffer, "JPEG", quality=92)
        path.write_bytes(_with_exif(buffer.getvalue(), _exif(tagged)))
    return paths
