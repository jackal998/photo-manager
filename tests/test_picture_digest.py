"""The picture fingerprint (``scanner.picture_digest``) that lets auto-select mark a
file for delete. A false match here deletes a photo nobody else has, so most cases
below are pairs that must NOT match."""
from __future__ import annotations

import io
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from scanner.hasher import compute_hashes


def _photo(shift: int = 0) -> Image.Image:
    image = Image.new("RGB", (400, 300), (70, 110, 160))
    draw = ImageDraw.Draw(image)
    draw.ellipse((60 + shift, 60, 220 + shift, 220), fill=(230, 180, 60))
    draw.rectangle((240, 120, 380, 280), fill=(30, 60, 40))
    return image


def _digest(path: Path, file_type: str) -> bytes | None:
    return compute_hashes(path, file_type)[-1]


def _exif(**tags: object) -> Image.Exif:
    exif = Image.Exif()
    exif[0x0131] = tags.get("software", "camera")
    exif[0x0112] = tags.get("orientation", 1)
    return exif


@pytest.fixture
def jpeg(tmp_path: Path) -> Path:
    path = tmp_path / "a.jpg"
    _photo().save(path, "JPEG", quality=90)
    return path


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + (len(body) + 2).to_bytes(2, "big") + body


class TestJpeg:
    def _with(self, jpeg: Path, name: str, segment: bytes) -> bytes | None:
        """The same compressed picture with one more segment in front. Pillow
        cannot write this: it compresses the picture again on every save."""
        data = jpeg.read_bytes()
        path = jpeg.with_name(name)
        path.write_bytes(data[:2] + segment + data[2:])
        return _digest(path, "jpeg")

    def test_rewritten_metadata_keeps_the_fingerprint(self, jpeg):
        """A Takeout or tagging tool rewrites EXIF and leaves the picture alone."""
        plain = _digest(jpeg, "jpeg")
        assert plain is not None
        other_exif = _segment(0xE1, _exif(software="another tool").tobytes())
        assert self._with(jpeg, "b.jpg", other_exif) == plain
        assert self._with(jpeg, "c.jpg", _segment(0xFE, b"a caption")) == plain

    def test_a_re_encoded_copy_is_another_picture(self, jpeg):
        """It looks the same, but the camera's own pixels are gone from it."""
        again = jpeg.with_name("b.jpg")
        with Image.open(jpeg) as image:
            image.save(again, "JPEG", quality=89, exif=_exif())
        assert _digest(again, "jpeg") not in (None, _digest(jpeg, "jpeg"))

    def test_orientation_and_colour_profile_count(self, jpeg):
        """Same stored pixels, but the viewer turns or recolours one of them."""
        plain = _digest(jpeg, "jpeg")
        turned = _segment(0xE1, _exif(orientation=3).tobytes())
        profile = _segment(0xE2, b"ICC_PROFILE\0\x01\x01" + b"other colours" * 20)
        assert self._with(jpeg, "b.jpg", turned) not in (None, plain)
        assert self._with(jpeg, "c.jpg", profile) not in (None, plain)

    def test_bytes_after_the_picture_are_not_in_it(self, jpeg):
        """The caller's size test guards those, so the fingerprint must not
        change with them: a padded copy is still the same picture."""
        padded = jpeg.with_name("b.jpg")
        padded.write_bytes(jpeg.read_bytes() + b"\0" * 100)
        assert _digest(padded, "jpeg") == _digest(jpeg, "jpeg")

    def test_a_picture_without_its_end_marker_has_none(self, jpeg):
        """A download cut short can still decode; it may never match."""
        from scanner.picture_digest import jpeg_digest

        assert jpeg_digest(jpeg.read_bytes()[:-2], 1) is None


class TestDecodedFormats:
    def _saved(self, path: Path, image: Image.Image, **save: Any) -> bytes | None:
        image.save(path, **save)
        return _digest(path, path.suffix[1:])

    def test_png_ignores_text_and_compression(self, tmp_path):
        from PIL import PngImagePlugin

        note = PngImagePlugin.PngInfo()
        note.add_text("Comment", "edited by hand")
        plain = self._saved(tmp_path / "a.png", _photo())
        assert plain is not None
        assert self._saved(tmp_path / "b.png", _photo(), pnginfo=note, compress_level=1) == plain

    def test_one_changed_pixel_is_another_picture(self, tmp_path):
        """What the similarity number cannot see: it still reads 99 %."""
        tall = _photo().resize((400, 1100))  # taller than one strip of the fingerprint
        for name, at in (("first", (0, 0)), ("middle", (200, 600)), ("last", (399, 1099))):
            changed = tall.copy()
            changed.putpixel(at, (31, 60, 41))
            assert self._saved(tmp_path / "a.png", tall) != self._saved(tmp_path / f"{name}.png", changed)

    def test_transparency_counts(self, tmp_path):
        solid, clear = _photo().convert("RGBA"), _photo().convert("RGBA")
        clear.putalpha(120)
        assert self._saved(tmp_path / "a.png", solid) != self._saved(tmp_path / "b.png", clear)

    def test_sixteen_bit_and_animated_files_have_none(self, tmp_path):
        """RGB holds 8 bits and the first frame only, so equality of what was
        decoded would say nothing about the rest of the file."""
        deep = Image.new("I;16", (400, 300), 1000)
        assert self._saved(tmp_path / "a.png", deep) is None
        assert self._saved(
            tmp_path / "b.webp", _photo(), save_all=True, append_images=[_photo(40)], lossless=True
        ) is None

    def test_a_conversion_is_not_its_originals_twin(self, tmp_path):
        """A PNG made from a WebP holds the same pixels; the WebP is still the
        original and must not go in its favour."""
        webp = self._saved(tmp_path / "a.webp", _photo(), lossless=True)
        assert webp is not None
        assert webp != self._saved(tmp_path / "b.png", _photo())


def _tiff_raw(sensor: bytes, *, date: bytes = b"2024:01:01 10:00:00\0", white: int = 7, preview: bytes = b"p" * 40) -> bytes:
    """A small DNG layout: IFD0 with the preview and a date, a sub-IFD with the
    sensor data and the white level."""
    def ifd(entries: list[tuple[int, int, int, int]]) -> bytes:
        body = b"".join(struct.pack("<HHII", *entry) for entry in entries)
        return struct.pack("<H", len(entries)) + body + struct.pack("<I", 0)

    main_at = 8
    sub_at = main_at + 2 + 12 * 4 + 4
    date_at = sub_at + 2 + 12 * 3 + 4
    preview_at = date_at + len(date)
    sensor_at = preview_at + len(preview)
    main = ifd([
        (273, 4, 1, preview_at), (279, 4, 1, len(preview)), (306, 2, len(date), date_at), (330, 4, 1, sub_at),
    ])
    sub = ifd([(324, 4, 1, sensor_at), (325, 4, 1, len(sensor)), (50717, 4, 1, white)])
    return b"II*\0" + struct.pack("<I", main_at) + main + sub + date + preview + sensor


class TestRaw:
    SENSOR = bytes(range(256)) * 8

    def _digest(self, data: bytes) -> bytes | None:
        from scanner.picture_digest import tiff_digest

        return tiff_digest(data)

    def test_only_the_metadata_may_differ(self):
        original = self._digest(_tiff_raw(self.SENSOR))
        assert original is not None
        assert self._digest(_tiff_raw(self.SENSOR, date=b"2025:09:09 12:12:12 longer\0")) == original
        assert self._digest(_tiff_raw(self.SENSOR[:-1] + b"\0")) != original
        assert self._digest(_tiff_raw(self.SENSOR, white=8)) != original
        assert self._digest(_tiff_raw(self.SENSOR, preview=b"q" * 40)) != original

    def test_sensor_data_it_cannot_find_gives_none(self):
        """A RAW that keeps its sensor data under a vendor tag shows only its
        preview here. Equal previews do not make two RAW files equal."""
        hidden = _tiff_raw(b"") + self.SENSOR
        assert self._digest(hidden) is None

    def test_a_cut_file_and_a_foreign_format_give_none(self):
        assert self._digest(_tiff_raw(self.SENSOR)[:-10]) is None
        assert self._digest(b"\0\0\0\x18ftypcrx " + self.SENSOR) is None


def test_a_damaged_exif_block_costs_the_fingerprint_not_the_hashes(jpeg):
    """The fingerprint is an extra. The file must stay in the scan."""
    _photo().save(jpeg, "JPEG", exif=_exif())
    data = jpeg.read_bytes()
    at = data.index(b"Exif\0\0") + 6
    damaged = jpeg.with_name("b.jpg")
    damaged.write_bytes(data[:at] + b"\xff" * 12 + data[at + 12:])
    result = compute_hashes(damaged, "jpeg")
    assert result[1] is not None
    with Image.open(io.BytesIO(data)) as image:
        assert result[5:7] == image.size
