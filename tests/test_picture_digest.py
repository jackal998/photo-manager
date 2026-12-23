"""The picture fingerprint (``scanner.picture_digest``) that lets auto-select mark a
file for delete. A false match here deletes something no other file has, so most
cases below are pairs that must NOT match."""
from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np
import pillow_heif
import pytest
from PIL import Image, ImageDraw, PngImagePlugin

from scanner.hasher import compute_hashes
from scanner.picture_digest import picture_digest


def _photo(shift: int = 0) -> Image.Image:
    image = Image.new("RGB", (400, 300), (70, 110, 160))
    draw = ImageDraw.Draw(image)
    draw.ellipse((60 + shift, 60, 220 + shift, 220), fill=(230, 180, 60))
    draw.rectangle((240, 120, 380, 280), fill=(30, 60, 40))
    return image


def _exif(software: str = "camera", orientation: int = 1, colour_space: int = 1) -> bytes:
    exif = Image.Exif()
    exif[0x0131], exif[0x0112] = software, orientation
    exif.get_ifd(0x8769)[0xA001] = colour_space
    return exif.tobytes()


@pytest.fixture
def scanned(tmp_path: Path):
    """The fingerprint the scan takes of a file with these bytes."""
    def scan(data: bytes, suffix: str) -> bytes | None:
        path = tmp_path / f"a.{suffix}"
        path.write_bytes(data)
        return compute_hashes(path, suffix)[-1]
    return scan


def _saved(image: Image.Image, kind: str, **save: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, kind, **save)
    return buffer.getvalue()


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + (len(body) + 2).to_bytes(2, "big") + body


class TestJpeg:
    PLAIN = _saved(_photo(), "JPEG", quality=90)
    CAMERA = _segment(0xE1, _exif())

    def _with(self, *segments: bytes) -> bytes:
        """The same compressed picture with more segments in front. Pillow cannot
        write this: it compresses the picture again on every save."""
        return self.PLAIN[:2] + b"".join(segments) + self.PLAIN[2:]

    @pytest.mark.parametrize("segments", [
        [_segment(0xE1, _exif("another tool"))],
        [CAMERA, _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x:xmpmeta/>")],
        [CAMERA, _segment(0xED, b"Photoshop 3.0\0keywords")],
        [CAMERA, _segment(0xFE, b"a caption")],
    ], ids=["exif", "xmp", "iptc", "comment"])
    def test_rewritten_metadata_keeps_the_fingerprint(self, scanned, segments):
        """A Takeout or tagging tool rewrites these and leaves the picture alone."""
        plain = scanned(self._with(self.CAMERA), "jpeg")
        assert plain is not None
        assert scanned(self._with(*segments), "jpeg") == plain

    def test_a_re_encoded_copy_is_another_picture(self, scanned):
        """It looks the same, but the camera's own pixels are gone from it."""
        again = _saved(Image.open(io.BytesIO(self.PLAIN)), "JPEG", quality=89)
        assert scanned(again, "jpeg") not in (None, scanned(self.PLAIN, "jpeg"))

    @pytest.mark.parametrize("segments", [
        [_segment(0xE1, _exif(orientation=3))],
        [_segment(0xE1, _exif(colour_space=65535))],
        [CAMERA, _segment(0xE2, b"ICC_PROFILE\0\x01\x01" + b"other colours" * 20)],
        [CAMERA, _segment(0xE1, b"http://ns.adobe.com/xmp/extension/\0" + b"a depth map" * 20)],
        [CAMERA, _segment(0xE7, b"a maker's own data")],
    ], ids=["orientation", "colour space", "profile", "extended xmp", "unknown"])
    def test_what_is_not_plain_metadata_counts(self, scanned, segments):
        plain = scanned(self._with(self.CAMERA), "jpeg")
        assert scanned(self._with(*segments), "jpeg") not in (None, plain)

    def test_what_follows_the_picture_counts(self, scanned):
        """A motion clip, or the second picture of an MPO. The size test of the
        caller cannot see it when the kept file has as many bytes of metadata."""
        plain = scanned(self.PLAIN, "jpeg")
        clip = scanned(self.PLAIN + b"\0\0\0\x18ftypmp42" + b"clip" * 500, "jpeg")
        assert clip not in (None, plain)
        first, second = (
            _saved(_photo(), "MPO", save_all=True, append_images=[_photo(shift)]) for shift in (30, 60)
        )
        assert scanned(first, "jpeg") not in (None, scanned(second, "jpeg"))
        assert scanned(self.PLAIN + b"\0" * 100, "jpeg") == plain  # padding

    def test_a_picture_without_its_end_marker_has_none(self):
        """A download cut short can still decode; it may never match."""
        assert picture_digest(self.PLAIN[:-2]) is None

    def test_a_damaged_exif_block_keeps_the_file_in_the_scan(self, scanned, tmp_path):
        """The fingerprint is an extra; and the copy that lost its orientation is
        not the twin of the one that has it."""
        good = self._with(_segment(0xE1, _exif(orientation=6)))
        at = good.index(b"Exif\0\0") + 6
        bad = good[:at] + b"\xff" * 12 + good[at + 12:]
        assert scanned(bad, "jpeg") != scanned(good, "jpeg")
        (tmp_path / "b.jpg").write_bytes(bad)
        assert compute_hashes(tmp_path / "b.jpg", "jpeg")[1] is not None


def _chunk(kind: bytes, body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")


def _png16(low_byte: int) -> bytes:
    """A 16-bit colour PNG, which Pillow opens as an 8-bit RGB picture."""
    rows = np.full((40, 60, 3), 0x5000 + low_byte, ">u2")
    rows[10:20, 10:20] = 0xC000 + low_byte
    raw = b"".join(b"\0" + row.tobytes() for row in rows)
    head = struct.pack(">IIBBBBB", 60, 40, 16, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", head) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


class TestPngAndWebp:
    def test_text_may_differ(self, scanned):
        note = PngImagePlugin.PngInfo()
        note.add_text("Comment", "edited by hand")
        plain = scanned(_saved(_photo(), "PNG"), "png")
        assert plain is not None
        assert scanned(_saved(_photo(), "PNG", pnginfo=note), "png") == plain

    def test_one_changed_pixel_is_another_picture(self, scanned):
        """What the similarity number cannot see: it still reads 99 %."""
        changed = _photo()
        changed.putpixel((399, 299), (31, 60, 41))
        assert scanned(_saved(_photo(), "PNG"), "png") != scanned(_saved(changed, "PNG"), "png")

    def test_what_an_eight_bit_decode_hides_counts(self, scanned):
        """Pillow shows both of the first pair as the same picture."""
        deep = scanned(_png16(1), "png")
        assert deep is not None
        assert deep != scanned(_png16(2), "png")
        clear = _photo().convert("RGBA")
        clear.putalpha(120)
        assert scanned(_saved(_photo().convert("RGBA"), "PNG"), "png") != scanned(_saved(clear, "PNG"), "png")

    def test_a_colour_chunk_and_trailing_data_count(self, scanned):
        data = _saved(_photo(), "PNG")
        plain = scanned(data, "png")
        wide = data[:33] + _chunk(b"cICP", bytes((12, 16, 0, 1))) + data[33:]
        assert scanned(wide, "png") not in (None, plain)
        assert scanned(data + b"hidden", "png") not in (None, plain)

    def test_webp_metadata_may_differ_and_a_second_frame_may_not(self, scanned):
        one, two = (_saved(_photo(), "WEBP", lossless=True, exif=_exif(name)) for name in ("a", "another tool"))
        assert scanned(one, "webp") is not None
        assert scanned(one, "webp") == scanned(two, "webp")
        xmp = _saved(_photo(), "WEBP", lossless=True, exif=_exif("a"), xmp=b"<x:xmpmeta/>")
        assert scanned(one, "webp") == scanned(xmp, "webp")
        first, second = (
            _saved(_photo(), "WEBP", lossless=True, save_all=True, append_images=[_photo(shift)]) for shift in (30, 60)
        )
        assert scanned(first, "webp") != scanned(second, "webp")


def _heic(*pictures: Image.Image, **save: Any) -> bytes:
    file = pillow_heif.HeifFile()
    for picture in pictures:
        file.add_from_pillow(picture)
    buffer = io.BytesIO()
    file.save(buffer, quality=90, **save)
    return buffer.getvalue()


def _heic10(low_bits: int) -> bytes:
    rows = np.full((64, 64, 3), 0x5000 + (low_bits << 6), np.uint16)
    file = pillow_heif.from_bytes("RGB;16", (64, 64), rows.tobytes())
    buffer = io.BytesIO()
    file.save(buffer, quality=-1)
    return buffer.getvalue()


class TestHeic:
    def test_only_exif_and_xmp_may_differ(self, scanned):
        plain = scanned(_heic(_photo(), exif=_exif("a")), "heic")
        assert plain is not None
        assert scanned(_heic(_photo(), exif=_exif("a much longer tool name")), "heic") == plain
        assert scanned(_heic(_photo(4), exif=_exif("a")), "heic") != plain

    def test_a_second_picture_and_the_depth_of_ten_bits_count(self, scanned):
        first, second = (scanned(_heic(_photo(), _photo(shift)), "heic") for shift in (30, 60))
        assert first not in (None, second)
        assert picture_digest(_heic10(1)) not in (None, picture_digest(_heic10(2)))

    def test_a_clip_after_the_picture_and_a_cut_file(self):
        data = _heic(_photo())
        clip = data + (1008).to_bytes(4, "big") + b"mpvd" + b"c" * 1000
        assert picture_digest(clip) not in (None, picture_digest(data))
        assert picture_digest(data[:-50]) is None


Entry = tuple[int, int, bytes]


def _directory(entries: list[Entry], at: int, order: str = "<") -> bytes:
    """A TIFF directory placed at ``at`` with its longer values after it."""
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 7: 1}
    extra_at = at + 2 + 12 * len(entries) + 4
    body, extra = struct.pack(order + "H", len(entries)), b""
    for tag, kind, value in entries:
        body += struct.pack(order + "HHI", tag, kind, len(value) // sizes[kind])
        if len(value) <= 4:
            body += value.ljust(4, b"\0")
        else:
            body += struct.pack(order + "I", extra_at + len(extra))
            extra += value
    return body + struct.pack(order + "I", 0) + extra


def _long(*numbers: int) -> bytes:
    return struct.pack(f"<{len(numbers)}I", *numbers)


SENSOR = bytes(range(256)) * 8


def _raw(
    *more: Entry, sensor: bytes = SENSOR, preview: bytes = b"p" * 40, signature: bytes = b"",
    date: bytes = b"2024:01:01 10:00:00\0",
) -> bytes:
    """A small DNG: the preview, a date and ``more`` in the first directory, the
    sensor data in a sub-directory."""
    start = 8 + len(signature)

    def main(preview_at: int, sub_at: int) -> bytes:
        return _directory([
            (273, 4, _long(preview_at)), (279, 4, _long(len(preview))), (306, 2, date), (330, 4, _long(sub_at)), *more,
        ], start)

    def sub(sensor_at: int, at: int) -> bytes:
        return _directory([(324, 4, _long(sensor_at)), (325, 4, _long(len(sensor)))], at)

    sub_at = start + len(main(0, 0))
    preview_at = sub_at + len(sub(0, 0))
    return (
        b"II*\0" + _long(start) + signature + main(preview_at, sub_at)
        + sub(preview_at + len(preview), sub_at) + preview + sensor
    )


NOTE_HEAD = b"Apple iOS\0\0\x01MM"


class TestRaw:
    PLAIN = picture_digest(_raw())

    @pytest.mark.parametrize("data", [
        _raw(date=b"2025:09:09 12:12:12 longer\0"),
        _raw((305, 2, b"another tool\0")),
        _raw((700, 1, b"<x:xmpmeta/>")),
        _raw(signature=b"APPLEDNG\0\0"),
    ], ids=["date", "software", "xmp", "signature"])
    def test_only_the_metadata_may_differ(self, data):
        assert self.PLAIN is not None
        assert picture_digest(data) == self.PLAIN

    @pytest.mark.parametrize("data", [
        _raw(sensor=SENSOR[:-1] + b"\0"),
        _raw(preview=b"q" * 40),
        _raw((274, 3, b"\x06\0")),
        _raw((50716, 3, b"\1\0\2\0\3\0")),
        _raw((50829, 4, _long(0, 0, 30, 30))),
        _raw((60000, 7, b"a tag nobody knows")),
        _raw() + SENSOR,
        _raw(signature=b"other text"),
    ], ids=["sensor", "preview", "orientation", "black level", "active area", "unknown tag", "unknown data", "gap"])
    def test_everything_else_counts(self, data):
        assert picture_digest(data) not in (None, self.PLAIN)

    def test_the_maker_note_is_compared_by_field(self):
        """A tool that rewrites the file stores Apple's fields in another order."""
        def noted(first: bytes, second: bytes, *, swapped: bool = False, tail: bytes = b"") -> bytes | None:
            at = len(NOTE_HEAD) + 2 + 24 + 4
            places = (at + len(second), at) if swapped else (at, at + len(first))
            body = struct.pack(">HHHIIHHIII", 2, 1, 7, len(first), places[0], 2, 7, len(second), places[1], 0)
            values = second + first if swapped else first + second
            return picture_digest(_raw((37500, 7, NOTE_HEAD + body + values + tail)))

        plain = noted(b"the first field", b"the second")
        assert plain is not None
        assert noted(b"the first field", b"the second", swapped=True) == plain
        assert noted(b"the first field", b"the third!") != plain
        assert noted(b"the first field", b"the second", tail=b"more") != plain

    def test_a_cut_file_and_a_foreign_format_give_none(self):
        assert picture_digest(_raw()[:-10]) is None
        assert picture_digest(b"\0\0\0\x14ftypcrx \0\0\0\0crx " + SENSOR) is None
