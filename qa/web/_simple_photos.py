"""A folder as a user may have it: photos, copies of both kinds, smaller versions, and two look-alikes.
Used by web scenario s91."""
from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

from qa.web._metadata_twins import write_metadata_twins
from qa.web._two_shots import scene

# With the one below more than a page of examples holds.
SAME_FILES = 6
SMALLER = 3
# Each pair of write_metadata_twins is one photo with other details.
SAME_PHOTOS = 1
COPIES = SAME_FILES + SAME_PHOTOS


def _dated(minute: int) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Maker", "Model"
    exif[0x8769] = {0x9003: f"2026:04:01 10:{minute:02}:00", 0x829A: 0.01}
    return exif


def write_photos(folder: Path) -> None:
    """Write 7 copies and 3 smaller versions, the photos they were made from, and 2 photos of one place."""
    album, sent, twins = (folder / name for name in ("album", "sent", "twins"))
    for made in (album, sent, twins):
        made.mkdir(parents=True)
    for number in range(SAME_FILES + SMALLER):
        photo = album / f"IMG_{number:04}.jpg"
        picture = scene(seed=10 + number)
        picture.save(photo, quality=92, exif=_dated(number * 5))
        if number < SAME_FILES:
            shutil.copy(photo, sent / f"IMG_{number:04} (1).jpg")
        else:
            small = picture.resize((960, 720), Image.Resampling.LANCZOS)
            small.save(sent / f"sent_{number:04}.jpg", quality=85)
    write_metadata_twins(twins)
    scene(seed=1).save(album / "walk_1.jpg", quality=92, exif=_dated(50))
    scene(seed=1, hand=4).save(album / "walk_2.jpg", quality=90, exif=_dated(51))
