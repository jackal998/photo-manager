"""The one recipe for a review thumbnail, and for turning a picture upright.

The review screen shows one picture size: :data:`THUMBNAIL_SIDE` px on the
long side, JPEG quality :data:`THUMBNAIL_QUALITY`. The scan makes that
thumbnail while it holds the file's bytes (``scanner.hasher``) and reads the
similarity signature from it, so no file is decoded a second time for
either. ``infrastructure.image_service`` makes its pictures with the same
functions, so a thumbnail from the scan and one made on demand are the same.
Pillow only, so every layer can import this module.
"""
from __future__ import annotations

import io
import math

from PIL import Image, ImageOps

THUMBNAIL_SIDE = 512
THUMBNAIL_QUALITY = 85

#: JPEG comment of a thumbnail that serves the similarity number only. The scan
#: develops a RAW without an embedded JPEG with its own settings, because the
#: hashes depend on them; the review develops it with gentler highlights, so
#: the scan's picture must not take the place of the review's.
SCAN_ONLY = b"scan-only"

# How far below the cap a draft-mode decode is allowed to land (#865).
# libjpeg's DCT scaler offers only 1/2, 1/4 and 1/8, so a JPEG whose reduced
# size falls just under the cap would decode one whole step larger for want of
# a few pixels: a 4032x3024 frame at 1/8 is 504 px, 1.6 % under a 512 cap.
# Accepting a long edge up to this fraction under the cap takes the smaller
# step. ``thumbnail()`` never upscales, so the output long edge may end up
# this much under the cap.
DRAFT_UNDERSHOOT = 0.02

# What Pillow says of a fault in the pixel data that leaves a picture; not of data that ends too early.
_FAULTY_SPOT = "when reading image file"


def draft_target(size: tuple[int, int], cap: int) -> tuple[int, int]:
    """The box to hand ``Image.draft`` for an image of ``size`` at ``cap``.

    Deliberately NOT a square ``(cap, cap)``. ``draft`` picks its reduction from
    ``min(w // req_w, h // req_h)`` — it constrains BOTH axes — while
    ``thumbnail`` fits only the long edge. A square request therefore makes the
    SHORT edge binding and declines reductions that are perfectly fine.
    Measured: a 4032×3024 frame against a square 2008 request stays 4032×3024
    (3024 // 2008 == 1), while the aspect-matched request takes it to 2016×1512.

    So the box is the cap scaled to this image's own aspect ratio, then shrunk
    by :data:`DRAFT_UNDERSHOOT` so a near-miss lands on the next DCT step.
    """
    width, height = size
    longest = max(width, height)
    if longest <= 0:
        return (1, 1)
    factor = cap * (1.0 - DRAFT_UNDERSHOOT) / longest
    return (max(1, math.ceil(width * factor)), max(1, math.ceil(height * factor)))


def turn_upright(image: Image.Image) -> None:
    """Apply the EXIF Orientation to ``image``, in place.

    Damaged metadata costs the rotation, never the picture (#1076). Pillow's
    EXIF parser reports damage with whatever it tripped on (``SyntaxError``,
    ``struct.error``, ``TypeError``, ...), and listing the types seen so far
    lost readable photos from the scan three times, so every exception of the
    metadata step is contained here.

    The ``load()`` after the guard keeps a truncated picture a decode failure:
    it raises again on every call. It must not come first. Pillow raises only
    once for a damaged spot in a PNG chunk behind the pixel data, and up to
    13.0 also for one in the pixel data, and then holds what it decoded; that
    photo is kept, as it always was. Since 13.1 it would decode the same
    damaged data again and again, so here it is told that this is done.
    """
    try:
        ImageOps.exif_transpose(image, in_place=True)
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        pass
    try:
        image.load()
    except OSError as error:
        if _FAULTY_SPOT not in str(error):
            raise
        image.tile = []
        image.load()


def with_transparency(image: Image.Image) -> Image.Image:
    """A detached copy for :func:`thumbnail_from_image`: RGBA when the picture
    has transparency, else RGB.

    A logo can be one flat colour whose shape is only in the alpha channel.
    Resized with its alpha, the transparent part turns black and the shape
    stays visible; with alpha dropped first, the thumbnail is a blank tile.
    """
    return image.convert("RGBA" if image.has_transparency_data else "RGB")


def thumbnail_from_image(
    image: Image.Image, side: int = THUMBNAIL_SIDE, comment: bytes = b""
) -> bytes:
    """JPEG thumbnail of an upright, decoded picture, ``side`` px at most.

    Shrinks ``image`` IN PLACE (no copy of a full-size decode); pass a copy
    if the picture is still needed at its own size. Never upscales.
    ``comment`` is stored in the JPEG; see :data:`SCAN_ONLY`.
    """
    image.thumbnail((side, side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=THUMBNAIL_QUALITY, comment=comment)
    return out.getvalue()


def thumbnail_from_jpeg(data: bytes, side: int = THUMBNAIL_SIDE) -> bytes:
    """JPEG thumbnail from JPEG bytes, decoded at the smallest libjpeg
    reduction that still meets the cap, with the EXIF Orientation applied."""
    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", draft_target(image.size, side))
        turn_upright(image)
        return thumbnail_from_image(image, side)
