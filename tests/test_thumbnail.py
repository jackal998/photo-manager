"""Tests for scanner/thumbnail.py: the one recipe for the review thumbnail.

Each test names what a user would lose if it failed: the review screen's
picture size, its orientation, or the scan itself dying on a picture it could
otherwise show.
"""

from __future__ import annotations

import io
from pathlib import Path
import struct
import zlib

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageOps

from scanner.thumbnail import (
    DRAFT_UNDERSHOOT,
    THUMBNAIL_SIDE,
    thumbnail_from_image,
    thumbnail_from_jpeg,
    turn_upright,
)


def _scene(seed: int, size: tuple[int, int] = (640, 480)) -> Image.Image:
    """A textured colour picture with hard-edged blocks."""
    rng = np.random.default_rng(seed)
    base = Image.fromarray(rng.integers(0, 256, (6, 8, 3), dtype=np.uint8)).resize(size, Image.BICUBIC)
    texture = Image.fromarray(rng.integers(0, 256, (60, 80), dtype=np.uint8)).resize(size, Image.BILINEAR)
    im = Image.blend(base, Image.merge("RGB", [texture] * 3), 0.35)
    draw = ImageDraw.Draw(im)
    for _ in range(12 if min(size) > 130 else 0):
        x, y = int(rng.integers(0, size[0] - 60)), int(rng.integers(0, size[1] - 60))
        w, h = int(rng.integers(20, 120)), int(rng.integers(20, 120))
        draw.rectangle([x, y, x + w, y + h], fill=tuple(int(v) for v in rng.integers(0, 256, 3)))
    return im


def _jpeg_bytes(picture: Image.Image, **save_kwargs) -> bytes:
    buf = io.BytesIO()
    picture.save(buf, "JPEG", **save_kwargs)
    return buf.getvalue()


def _decoded(data: bytes) -> Image.Image:
    """Decode ``data`` as Pillow reads it back; ``format`` stays set."""
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def _write_malformed_exif_jpeg(path: Path) -> None:
    """Write a real, decodable JPEG whose EXIF block cannot be parsed.

    Copied from ``tests/test_scan_runner.py::_write_malformed_exif_jpeg`` (the
    docstring there explains why the TIFF byte-order mark is destroyed and why
    ``dpi=(72, 72)`` is needed to keep Pillow's open-time pre-warm from
    swallowing the parse error).
    """
    img = Image.new("RGB", (32, 32), (200, 30, 30))
    exif = img.getexif()
    exif.get_ifd(0x8769)[36867] = "2024:08:01 12:00:00"
    payload = bytearray(exif.tobytes())
    assert payload[:6] == b"Exif\x00\x00", payload[:6]
    payload[6:8] = b"\x00\x00"
    img.save(str(path), "JPEG", quality=90, exif=bytes(payload), dpi=(72, 72))


class TestThumbnailFromJpeg:
    def test_large_camera_size_jpeg_lands_at_the_review_size(self):
        """A 4032x3024 camera frame must come out at the review screen's 512 px
        long edge, not a full-size or tiny picture: the draft decode must pick
        a reduction that still reaches the cap."""
        big = _scene(1, (4032, 3024))
        data = thumbnail_from_jpeg(_jpeg_bytes(big, quality=90))

        out = _decoded(data)
        assert out.format == "JPEG"
        assert max(out.size) <= THUMBNAIL_SIDE
        assert max(out.size) >= THUMBNAIL_SIDE * (1 - DRAFT_UNDERSHOOT)

    def test_exif_orientation_six_is_applied(self):
        """A landscape 800x600 sensor frame tagged Orientation 6 is a portrait
        picture to the user. The thumbnail must be upright, or every rotated
        phone photo shows sideways in the review grid."""
        exif = Image.Exif()
        exif[0x0112] = 6
        landscape = _scene(2, (800, 600))
        data = thumbnail_from_jpeg(_jpeg_bytes(landscape, quality=90, exif=exif.tobytes()))

        out = _decoded(data)
        assert out.height > out.width

    def test_small_picture_is_not_upscaled(self):
        """A 200x100 picture stays 200x100: a thumbnail that inflates small
        pictures would show them blurred and waste the spill file."""
        small = _scene(3, (200, 100))
        out = _decoded(thumbnail_from_jpeg(_jpeg_bytes(small, quality=90)))
        assert out.size == (200, 100)

    def test_malformed_exif_still_gets_a_thumbnail(self, tmp_path):
        """A decodable JPEG whose EXIF block is damaged must still be shown:
        losing the rotation is acceptable, losing the picture is not."""
        path = tmp_path / "damaged.jpg"
        _write_malformed_exif_jpeg(path)

        out = _decoded(thumbnail_from_jpeg(path.read_bytes()))

        assert out.format == "JPEG"
        assert out.size == (32, 32)  # the 32 px picture, not upscaled and not dropped


# EXIF blocks a viewer ignores and Pillow's parser rejects, one per way it
# reports the damage. Orientation 6 is readable in the third one: Pillow turns
# the picture first and trips on the odd tag while writing the block back.
_DAMAGED_EXIF = {
    "cut short (struct.error)": (b"Exif\x00\x00II*\x00\x08", (32, 16)),
    "no byte order (SyntaxError)": (b"Exif\x00\x00\x00\x00*\x00" + b"\x00" * 10, (32, 16)),
    "odd tag type (AttributeError)": (
        b"Exif\x00\x00MM\x00*\x00\x00\x00\x08\x00\x02"
        b"\x01\x12\x00\x03\x00\x00\x00\x01\x00\x06\x00\x00"
        b"\x01\x0f\x00\x0b\x00\x00\x00\x01\x00\x01\x00\x02\x00\x00\x00\x00",
        (16, 32),
    ),
}


class TestTurnUpright:
    @pytest.mark.parametrize("name", _DAMAGED_EXIF)
    def test_damaged_exif_keeps_the_picture(self, name):
        """#1076: a photo every viewer opens was dropped from the scan because
        the guard listed exception types and Pillow raised another one."""
        block, size = _DAMAGED_EXIF[name]
        buf = io.BytesIO()
        Image.new("RGB", (32, 16), (9, 99, 200)).save(
            buf, "JPEG", exif=block, dpi=(72, 72)
        )
        with Image.open(io.BytesIO(buf.getvalue())) as fresh, pytest.raises(Exception):  # noqa: B017
            ImageOps.exif_transpose(fresh)  # the block really is damaged for this Pillow

        with Image.open(io.BytesIO(buf.getvalue())) as image:
            turn_upright(image)
            assert image.size == size
            assert image.convert("RGB").getpixel((5, 5))[2] > 150

    def test_a_damaged_spot_in_the_pixels_keeps_the_photo(self):
        """Pillow raises once for a bad spot in JPEG data and then holds the
        part it decoded. Such a photo is in the scan today; forgiving only
        metadata must not push it out."""
        whole = _jpeg_bytes(_scene(3, (400, 300)), quality=90, progressive=True)
        start = whole.index(b"\xff\xda") + 20
        tried = 0
        for seed in range(400):
            rng = np.random.default_rng(seed)
            data = bytearray(whole)
            for at in rng.integers(start, len(whole) - 2, 20):
                data[at] = rng.integers(0, 256)
            with Image.open(io.BytesIO(bytes(data))) as probe:
                try:
                    probe.load()
                    continue  # this damage did not raise
                except OSError as exc:
                    if "broken data stream" not in str(exc):
                        continue
            tried += 1
            with Image.open(io.BytesIO(bytes(data))) as image:
                turn_upright(image)
                assert image.convert("RGB").size == (400, 300)
        assert tried, "no seed produced a broken data stream: the test proves nothing"

    def test_damaged_png_pixels_keep_the_photo_and_a_cut_off_one_is_none(self):
        """Pillow names the fault of a PNG otherwise than that of a JPEG. Catches: with
        another version of Pillow such a photo falls out of the scan."""
        buf = io.BytesIO()
        Image.fromarray(np.random.default_rng(1).integers(0, 256, (60, 80, 3), np.uint8)).save(buf, "PNG")
        whole = buf.getvalue()
        start, size = whole.index(b"IDAT") + 4, int.from_bytes(whole[whole.index(b"IDAT") - 4:whole.index(b"IDAT")], "big")
        data = whole[:start] + b"\xff" * 20 + whole[start + 20:]
        with Image.open(io.BytesIO(data)) as image:
            turn_upright(image)
            assert image.convert("RGB").size == (80, 60)
        with Image.open(io.BytesIO(whole[:start + size // 2])) as image, pytest.raises(OSError, match="truncated"):
            turn_upright(image)

    def test_a_damaged_png_chunk_behind_the_pixels_keeps_the_photo(self):
        """PNG metadata may follow the pixel data; Pillow parses it inside
        ``load()``. Damage there is metadata damage too."""
        buf = io.BytesIO()
        _scene(3, (64, 48)).save(buf, "PNG")
        body = buf.getvalue()[:-12]  # drop IEND
        text = b"zTXt" + b"k\x00\x00" + zlib.compress(b"x" * 70_000_000)
        bomb = struct.pack(">I", len(text) - 4) + text + struct.pack(">I", zlib.crc32(text))
        with Image.open(io.BytesIO(body + bomb)) as probe, pytest.raises(ValueError):
            probe.load()  # the damage really surfaces while decoding

        with Image.open(io.BytesIO(body + bomb)) as image:
            turn_upright(image)
            assert image.size == (64, 48)

    def test_a_picture_that_does_not_decode_still_raises(self):
        """Only metadata damage is forgiven: a half-copied file must stay a
        decode failure and not enter the groups as a half-grey picture."""
        whole = _jpeg_bytes(_scene(3, (400, 300)), quality=90)
        with Image.open(io.BytesIO(whole[: len(whole) // 2])) as image:
            with pytest.raises(OSError):
                turn_upright(image)


class TestThumbnailFromImage:
    def test_shrinks_the_given_picture_in_place(self):
        """The hash pass hands over its working image and relies on it being
        shrunk in place (no full-size copy is kept). The caller reads the new
        size back, so this must hold."""
        picture = _scene(4, (1600, 1200))

        thumbnail_from_image(picture)

        assert max(picture.size) == THUMBNAIL_SIDE

    @pytest.mark.parametrize("mode", ["RGB", "RGBA", "P"])
    def test_any_decoded_mode_gives_an_rgb_jpeg(self, mode):
        """PNG and GIF pictures arrive as RGBA or palette ('P') images. Each
        must still yield a JPEG Pillow reads back as RGB, or those files lose
        their thumbnail and their similarity number."""
        base = _scene(5, (640, 480))
        if mode == "RGBA":
            picture = base.convert("RGBA")
        elif mode == "P":
            picture = base.quantize(colors=64)
        else:
            picture = base

        out = _decoded(thumbnail_from_image(picture))

        assert out.format == "JPEG"
        assert out.mode == "RGB"
        assert max(out.size) == THUMBNAIL_SIDE
