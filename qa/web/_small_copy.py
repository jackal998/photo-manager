"""A photo of a page and the smaller, undated copy a messenger makes of it.

With ``changed`` the copy shows another amount in the pale small print: one digit
differs, and every
perceptual check still calls the two alike. :func:`write_same_pixels` writes a
file with the same picture instead. Used by ``tests/test_small_copy.py``,
``tests/test_scan_runner.py`` and web scenario s57.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_DATE = "2024:05:06 07:08:09"


def receipt(balance: str = "1,300") -> Image.Image:
    image = Image.new("RGB", (1500, 2000), (238, 240, 244))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1500, 330), fill=(20, 110, 90))
    draw.ellipse((90, 420, 520, 850), fill=(235, 170, 60))
    draw.polygon([(900, 900), (1420, 480), (1420, 900)], fill=(60, 80, 160))
    font = ImageFont.load_default(size=48)
    for row, text in enumerate(("Transfer done", "Amount 500", "Fee 12", "Date 6 May", "Thank you")):
        draw.text((120, 1050 + row * 130), text, font=font, fill=(40, 40, 40))
    # The pale small print of an app, close to a dark line.
    small = ImageFont.load_default(size=30)
    draw.text((120, 1740), f"Balance after: {balance}   10:41", font=small, fill=(150, 150, 155))
    draw.line((110, 1786, 900, 1786), fill=(30, 30, 30), width=5)
    return image


def camera_exif() -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Maker", "Model"
    exif.get_ifd(0x8769).update({0x9003: _DATE, 0x829A: 0.01})
    return exif


def write_small_copy(folder: Path, *, changed: bool = False) -> tuple[Path, Path]:
    """Write the pair and return ``(photo, copy)``."""
    photo, copy = folder / "a_photo.jpg", folder / "b_sent.jpg"
    receipt().save(photo, "JPEG", quality=94, exif=camera_exif().tobytes())
    sent = receipt("1,800" if changed else "1,300").resize((960, 1280), Image.Resampling.LANCZOS)
    sent.save(copy, "JPEG", quality=78)
    return photo, copy


def write_same_pixels(folder: Path, *, changed: bool = False) -> tuple[Path, Path]:
    """Write a photo and what an online album makes of it: the same picture, packed in
    another way, with the date but without the camera. Return ``(photo, saved)``."""
    photo, saved = folder / "a_photo.jpg", folder / "b_saved.jpg"
    receipt().save(photo, "JPEG", quality=95, exif=camera_exif().tobytes())
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = _DATE
    # Pillow cannot repack a JPEG without compressing it again, so both come from one picture.
    receipt("1,800" if changed else "1,300").save(saved, "JPEG", quality=95, exif=exif.tobytes(), optimize=True)
    return photo, saved
