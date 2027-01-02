"""The picture fingerprint (``scanner.picture_digest``) that lets auto-select mark a
file for delete. A false match here deletes something no other file has, so most
cases below are pairs that must NOT match."""
from __future__ import annotations

import io
import struct
import time
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pillow_heif
import pytest
from PIL import Image, ImageDraw, PngImagePlugin

from scanner.hasher import compute_hashes
from scanner.facts import Fingerprint, held_by
from scanner.picture_digest import picture_digest


def _photo(shift: int = 0) -> Image.Image:
    image = Image.new("RGB", (400, 300), (70, 110, 160))
    draw = ImageDraw.Draw(image)
    draw.ellipse((60 + shift, 60, 220 + shift, 220), fill=(230, 180, 60))
    draw.rectangle((240, 120, 380, 280), fill=(30, 60, 40))
    return image


def _exif(
    software: str = "camera", orientation: int = 1, colour_space: int = 1, *, adobe_rgb: bool = False, note: bytes = b"",
    date: str = "", place: tuple[int, int] | None = None, beside: str = "",
) -> bytes:
    exif = Image.Exif()
    exif[0x0131], exif[0x0112] = software, orientation
    details = exif.get_ifd(0x8769)
    details[0xA001] = colour_space
    if adobe_rgb:
        details[0xA005] = {1: "R03"}
    if note:
        details[0x927C] = note
    if date:
        details[0x9003] = date
    if beside:
        exif[0x9003] = beside
    if place:
        exif.get_ifd(0x8825).update({1: "N", 2: (place[0], 0, 0), 3: "E", 4: (place[1], 0, 0)})
    return exif.tobytes()


@pytest.fixture
def scanned(tmp_path: Path):
    """The fingerprint the scan takes of a file with these bytes."""
    def scan(data: bytes, suffix: str) -> Fingerprint | None:
        path = tmp_path / f"a.{suffix}"
        path.write_bytes(data)
        return compute_hashes(path, suffix)[-1]
    return scan


def _saved(image: Image.Image, kind: str, **save: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, kind, **save)
    return buffer.getvalue()


def _xmp(*properties: str) -> bytes:
    """An XMP packet with these attributes on its one description."""
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
        'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" ' + " ".join(properties)
        + '/></rdf:RDF></x:xmpmeta>   <?xpacket end="w"?>'
    ).encode()


RATED = _xmp('xmp:Rating="4"')
EDITED = _xmp('xmp:Rating="4"', "crs:HasCrop='True'", 'crs:Exposure2012="+1.50"')
XMP_HEAD = b"http://ns.adobe.com/xap/1.0/\0"
PHOTOSHOP = b"Photoshop 3.0\0"


def _resource(number: int, body: bytes) -> bytes:
    return b"8BIM" + number.to_bytes(2, "big") + b"\0\0" + len(body).to_bytes(4, "big") + body + b"\0" * (len(body) % 2)


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + (len(body) + 2).to_bytes(2, "big") + body


class TestJpeg:
    PLAIN = _saved(_photo(), "JPEG", quality=90)
    CAMERA = _segment(0xE1, _exif())
    SRGB_FILE = _segment(0xE1, _exif(adobe_rgb=True).replace(b"R03", b"R98"))

    def _with(self, *segments: bytes) -> bytes:
        """The same compressed picture with more segments in front. Pillow cannot
        write this: it compresses the picture again on every save."""
        return self.PLAIN[:2] + b"".join(segments) + self.PLAIN[2:]

    @pytest.mark.parametrize("segments", [
        [_segment(0xE1, _exif("another tool"))],
        [CAMERA, _segment(0xE1, XMP_HEAD + RATED)],
        [CAMERA, _segment(0xE1, XMP_HEAD + _xmp('exif:DateTimeOriginal="2020-05-01T02:00:00+00:00"'))],
        [CAMERA, _segment(0xED, PHOTOSHOP + _resource(0x0404, b"\x1c\x02\x19\x00\x06people") + _resource(0x0425, b"check"))],
        [CAMERA, _segment(0xFE, b"a caption")],
    ], ids=["exif", "xmp", "a date the scan reads", "iptc", "comment"])
    def test_rewritten_metadata_keeps_the_fingerprint(self, scanned, segments):
        """A Takeout or tagging tool rewrites these and leaves the picture alone."""
        plain = scanned(self._with(self.CAMERA), "jpeg")
        assert plain is not None
        assert scanned(self._with(*segments), "jpeg").content == plain.content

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
        [CAMERA, _segment(0xE1, XMP_HEAD + EDITED)],
        [CAMERA, _segment(0xE1, XMP_HEAD + _xmp('GCamera:MotionPhoto="1"'))],
        [CAMERA, _segment(0xED, PHOTOSHOP + _resource(0x07D0, b"a clipping path"))],
        [_segment(0xE1, _exif(adobe_rgb=True))],
        [_segment(0xE1, _exif(note=b"how the HDR layer is applied"))],
        [CAMERA, _segment(0xE1, _exif(place=(25, 121)))],
    ], ids=["orientation", "colour space", "profile", "extended xmp", "unknown", "lightroom edit", "motion photo",
            "clipping path", "adobe rgb", "maker note", "a second exif block"])
    def test_what_is_not_plain_metadata_counts(self, scanned, segments, request):
        """It counts both ways, not only as something the kept file must hold; the maker
        note is the exception."""
        plain, other = scanned(self._with(self.CAMERA), "jpeg"), scanned(self._with(*segments), "jpeg")
        assert other not in (None, plain)
        assert (other.content == plain.content) == ("maker note" in request.node.name)

    @pytest.mark.parametrize("segment", [
        _segment(0xE1, _exif(date="2020:05:01 10:00:00")),
        _segment(0xE1, _exif(place=(25, 121))),
        _segment(0xE1, _exif(beside="2020:05:01 10:00:00")),
        _segment(0xE1, XMP_HEAD + _xmp('exif:GPSLatitude="25,2.1N"')),
        _segment(0xE1, XMP_HEAD + _xmp('photoshop:DateCreated="2020-05-01"')),
        _segment(0xE1, XMP_HEAD + _xmp('exif:DateTimeOriginal="2020-05-01T10:00"') + b"\0\0"),
        _segment(0xE1, XMP_HEAD + _xmp('photoshop:City="Taipei"')),
        _segment(0xED, PHOTOSHOP + _resource(0x0404, b"\x1c\x02\x37\x00\x0820200501")),
    ], ids=["date", "place", "date beside the camera name", "place in xmp", "day in xmp", "date in a padded packet", "city", "day for a news agency"])
    def test_a_date_or_place_is_told_apart_from_the_picture(self, scanned, segment):
        """A stripped copy may go for the full file. The full file may never go for the
        stripped one, nor for one whose place an app has set to 0, 0."""
        emptied = _segment(0xE1, _exif(place=(0, 0)))
        first = [] if segment[4:8] == b"Exif" else [_segment(0xE1, _exif())]
        full, bare = (scanned(self._with(*parts), "jpeg") for parts in ([*first, segment], [emptied]))
        assert full.content == bare.content
        assert held_by(full.facts, bare.facts)
        assert not held_by(bare.facts, full.facts)

    @pytest.mark.parametrize("broken", [
        b"Exif\0\0" + b"XX*\0" + bytes(40),
        _exif(date="2020:05:01 10:00:00").replace(b"\x87\x69\x00\x04\x00\x00\x00\x01\x00\x00\x00", b"\x87\x69\x00\x04\x00\x00\x00\x01\x7f\x00\x00"),
        b"Exif\0\0" + struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8769, 4, 1, 26) + bytes(4)
        + struct.pack(">HHHII", 1, 0x9003, 2, 20, 9_999) + bytes(4),
        b"Exif\0\0" + struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8825, 4, 1, 26) + bytes(4)
        + struct.pack(">HHHII", 1, 29, 2, 11, 9_999) + bytes(4),
    ], ids=["its header", "where the dates are", "where the date is", "where the day of the satellites is"])
    def test_an_exif_block_that_cannot_be_read_leaves_no_fingerprint(self, scanned, broken):
        """Pillow says nothing, or lists it as empty: it looked as if there was no date to lose."""
        assert broken != _exif(date="2020:05:01 10:00:00")
        assert scanned(self._with(_segment(0xE1, broken)), "jpeg") is None

    def test_a_date_two_fields_share_is_never_lost_without_a_word(self, scanned):
        """Two fields may point to the same text. Pillow 13.0 reads it twice, 13.1 gives an
        empty text for both. Catches: the file then counts as one that has no date."""
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8769, 4, 1, 26) + bytes(4)
        block += struct.pack(">HHHIIHHII", 2, 0x9003, 2, 20, 56, 0x9004, 2, 20, 56) + bytes(4) + b"2020:05:01 10:00:00\0"
        found = scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg")
        assert found is None or any(kind == "date" for kind, _ in found.facts)

    @pytest.mark.parametrize("damaged", [
        struct.pack(">HHII", 1, 2, 9, 9_999), struct.pack(">HHII", 3, 14, 1, 0), struct.pack(">HHII", 7, 17, 1, 0),
    ], ids=["the side of the latitude", "the side of the longitude, of an unknown kind", "the time of the satellites"])
    def test_a_part_of_the_place_that_cannot_be_read_leaves_no_fingerprint(self, scanned, damaged):
        """Catches: a photo from the south goes for one from the north, or the time is lost."""
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8825, 4, 1, 26) + bytes(4)
        block += struct.pack(">H", 4) + b"".join(struct.pack(">HHII", tag, 5, 3, 80) for tag in (2, 4))
        block += struct.pack(">HHII", 29, 2, 11, 104) + damaged + bytes(4)
        block += struct.pack(">6I", 33, 1, 10, 1, 1, 1).ljust(104 - len(block), b"\0") + b"2020:05:01\0"
        assert len(block) == 115
        assert scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg") is None

    def test_a_colour_space_of_an_unknown_kind_leaves_no_fingerprint(self, scanned):
        """Pillow leaves it out, and the file looked like one in sRGB."""
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8769, 4, 1, 26) + bytes(4)
        block += struct.pack(">HHHII", 1, 0xA001, 14, 1, 65535 << 16) + bytes(4)
        assert scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg") is None

    def test_an_empty_text_is_no_damage(self, scanned):
        """A camera writes an emptied field as a single zero. Catches: its copies all stay."""
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8769, 4, 1, 26) + bytes(4)
        block += struct.pack(">HHHII", 1, 0x9003, 2, 1, 0) + bytes(4)
        found = scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg")
        assert found is not None and found.facts == frozenset()

    def test_a_phone_with_its_location_off_writes_an_empty_directory(self, scanned):
        """Catches: every photo of such a phone counts as damaged and its copies all stay."""
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8825, 4, 1, 26) + bytes(4) + bytes(6)
        found = scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg")
        assert found is not None
        assert found.facts == frozenset()

    def test_a_damaged_field_that_says_nothing_does_no_harm(self, scanned):
        block = struct.pack(">2sHIH", b"MM", 42, 8, 1) + struct.pack(">HHII", 0x8769, 4, 1, 26) + bytes(4)
        block += struct.pack(">HHHII", 1, 0x9291, 2, 20, 9_999) + bytes(4)
        assert scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg") is not None

    def test_a_file_with_thousands_of_places_has_none(self, scanned):
        many = "".join(f"<rdf:li>place {n}</rdf:li>" for n in range(1001))
        packet = _xmp().replace(b"/></rdf:RDF>", (
            '><e:LocationShown xmlns:e="http://iptc.org/std/Iptc4xmpExt/2008-02-29/"><rdf:Bag>'
            + many + "</rdf:Bag></e:LocationShown></rdf:Description></rdf:RDF>"
        ).encode())
        assert scanned(self._with(_segment(0xE1, XMP_HEAD + packet)), "jpeg") is None

    def test_a_rewritten_packet_with_the_same_edit_still_matches(self, scanned):
        """exiftool writes attributes as elements and sorts them anew."""
        rewritten = EDITED.replace(
            b""" crs:HasCrop='True' crs:Exposure2012="+1.50"/>""",
            b"><crs:Exposure2012>+1.50</crs:Exposure2012><crs:HasCrop>True</crs:HasCrop></rdf:Description>",
        )
        assert rewritten != EDITED
        one, two, other = (
            scanned(self._with(_segment(0xE1, XMP_HEAD + packet)), "jpeg")
            for packet in (EDITED, rewritten.replace(b'"4"', b'"5"'), EDITED.replace(b"1.50", b"0.50"))
        )
        assert one is not None
        assert one.content == two.content
        assert one.content != other.content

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

    def test_what_follows_the_picture_must_be_in_the_kept_file(self, scanned):
        """A service sends a motion photo back without its clip. That copy may go for the
        full file; the full file may never go for the copy, nor for another clip."""
        plain, full, other = (
            scanned(self.PLAIN + clip, "jpeg") for clip in (b"", b"\0\0\0\x18ftypmp42 a clip", b"\0\0\0\x18ftypmp42 b clip")
        )
        assert plain.content == full.content == other.content
        assert held_by(full.facts, plain.facts)
        assert not held_by(plain.facts, full.facts) and not held_by(other.facts, full.facts)

    @pytest.mark.parametrize("pieces", [
        [_segment(0xE1, _exif(note=value)) for value in (b"", b"a camera's note", b"another note")],
        [b"", _segment(0xE2, b"MPF\0 a list"), _segment(0xE2, b"MPF\0 another list")],
        [b"", _segment(0xE2, b"urn:iso:std:iso:ts:21496:-1\0 a"), _segment(0xE2, b"urn:iso:std:iso:ts:21496:-1\0 b")],
    ], ids=["maker note", "list of further pictures", "values for the HDR layer"])
    def test_what_hangs_on_the_picture_must_be_in_the_kept_file(self, scanned, pieces):
        """An app hands out a photo without these. Catches: that copy never goes for the
        full file; or, worse, the full file goes for the copy."""
        bare, full, other = (scanned(self._with(piece), "jpeg") for piece in pieces)
        assert bare.content == full.content == other.content
        assert held_by(full.facts, bare.facts)
        assert not held_by(bare.facts, full.facts) and not held_by(other.facts, full.facts)

    def test_a_file_that_names_no_colour_space_is_srgb(self, scanned):
        """An app that drops the EXIF block drops the field too. Any other colour space
        is another picture (``test_what_is_not_plain_metadata_counts``)."""
        plain = scanned(self.PLAIN, "jpeg")
        assert scanned(self._with(self.CAMERA), "jpeg") == plain
        assert scanned(self._with(self.SRGB_FILE), "jpeg") == plain

    @pytest.mark.parametrize("damaged, fields", [
        (0x010E, {}),
        (0x0112, None),
        (0x0131, {}),
        (0x9003, {}),
        (0x8825, {}),
        (0x9286, {0xA001: 65535}),
        (0x927C, {}),
        (0xA001, {0xA001: 65535}),
        (0xA002, {0xA002: 400, 0xA005: {1: "R03"}}),
        (0x0001, {0xA005: {1: "R03"}}),
        (0xA005, {0xA005: {1: "R03"}}),
    ], ids=["the first field", "the orientation", "before the other directories", "the date beside them", "where the place is", "before the colour space", "the maker note", "the colour space",
            "before the mark of Adobe RGB", "the mark of Adobe RGB", "where that mark is"])
    def test_a_look_that_cannot_be_read_leaves_no_fingerprint(self, scanned, damaged, fields):
        """Pillow leaves it out, up to 13.0 with all behind it, so an Adobe RGB file looked like
        one that names no colour space, and could go for an sRGB one."""
        exif = Image.Exif()
        exif[0x010E], exif[0x0112], exif[0x0131] = "a title", 6, "camera"
        if damaged == 0x9003:
            exif[damaged] = "2020:05:01 10:00:00"
        if damaged == 0x8825:
            exif.get_ifd(damaged).update({1: "N", 2: (25, 0, 0)})
        if fields is not None:
            exif.get_ifd(0x8769).update({0x9286: b"a comment of a user", 0x927C: b"a camera's note", **fields})
        block = exif.tobytes()
        order = "<" if block[6:8] == b"II" else ">"
        kinds = [kind for kind in (2, 3, 4, 7, 1) if struct.pack(order + "HH", damaged, kind) in block]
        at = block.rindex(struct.pack(order + "HH", damaged, kinds[0]))
        assert scanned(self._with(_segment(0xE1, block)), "jpeg") is not None
        beyond_the_end = struct.pack(order + "HHII", damaged, 7, 100, 50_000)
        broken = block[:at] + beyond_the_end + block[at + 12:]
        assert scanned(self._with(_segment(0xE1, broken)), "jpeg") is None
        doubled = b"Exif\0\0" + broken + bytes(30_000)
        assert scanned(self._with(_segment(0xE1, doubled)), "jpeg") is None

    @pytest.mark.parametrize("first, second", [
        ([(0x0131, 7, 1, 0)], [(0x8769, 4, 1, 62)]),
        ([(0x8769, 4, 1, 62), (0x8769, 4, 1, 62)], []),
    ], ids=["it stands in the directory of the thumbnail", "it is listed twice"])
    def test_a_date_that_pillow_does_not_reach_leaves_no_fingerprint(self, scanned, first, second):
        def directory(fields: list[tuple[int, ...]], after: int = 0) -> bytes:
            return struct.pack(">H", len(fields)) + b"".join(struct.pack(">HHII", *field) for field in fields) + struct.pack(">I", after)

        block = b"MM\0*" + struct.pack(">I", 8) + directory(first, 8 + 6 + 12 * len(first) if second else 0)
        block = (block + directory(second)).ljust(62, b"\0") + directory([(0x9286, 7, 1, 0)])
        assert scanned(self._with(_segment(0xE1, b"Exif\0\0" + block)), "jpeg") is None

    def test_an_apple_note_in_another_order_is_the_same(self, scanned):
        def noted(first: bytes, second: bytes, *, swapped: bool = False) -> Fingerprint | None:
            at = len(NOTE_HEAD) + 2 + 24 + 4
            places = (at + len(second), at) if swapped else (at, at + len(first))
            body = struct.pack(">HHHIIHHIII", 2, 1, 7, len(first), places[0], 2, 7, len(second), places[1], 0)
            values = second + first if swapped else first + second
            return scanned(self._with(_segment(0xE1, _exif(note=NOTE_HEAD + body + values))), "jpeg")

        plain = noted(b"the first field", b"the second")
        assert plain is not None
        assert noted(b"the first field", b"the second", swapped=True) == plain
        assert noted(b"the first field", b"the third!") != plain

    def test_an_apple_note_that_names_the_same_bytes_again_and_again_is_refused(self, scanned):
        """Catches: a small damaged file takes gigabytes, because each field is copied."""
        many, size = 400, 8_000
        fields = b"".join(struct.pack(">HHII", tag, 7, size, 14 + 2 + 12 * many + 4) for tag in range(1, many + 1))
        note = b"Apple iOS\0\0\x01MM" + struct.pack(">H", many) + fields + bytes(4) + b"x" * size
        assert scanned(self._with(_segment(0xE1, _exif(note=note))), "jpeg") is None

    def test_a_picture_in_several_scans_ends_after_the_last(self):
        """Catches: the picture ends at a table between two scans, so the rest of it counts
        as something added."""
        plain = _saved(_photo(), "JPEG", quality=90, progressive=True)
        assert plain.count(b"\xff\xda") > 1
        assert picture_digest(plain).facts == frozenset()
        assert picture_digest(plain + b"clip").content == picture_digest(plain).content

    def test_a_damaged_picture_counts_to_the_end_of_the_file(self):
        """A marker nobody writes stands in the pixels, so its end is not certain. The copy
        still matches the same bytes and nothing else."""
        at = self.PLAIN.index(b"\xff\xda") + 60
        broken = self.PLAIN[:at] + b"\xff\x05\x00\x00" + self.PLAIN[at:]
        assert picture_digest(broken) is not None
        assert picture_digest(broken + b"clip").content != picture_digest(broken).content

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
        note.add_itxt("XML:com.adobe.xmp", RATED.decode())
        assert scanned(_saved(_photo(), "PNG", pnginfo=note), "png").content == plain.content
        note.add_text("mxfile", "a whole drawing")
        assert scanned(_saved(_photo(), "PNG", pnginfo=note), "png").content != plain.content

    def test_a_date_pillow_does_not_report_counts_as_picture(self):
        """Two EXIF blocks in a PNG: the last one is read. A WebP block its header does
        not announce is not read at all."""
        dated, bare = _exif(date="2020:05:01 10:00:00"), _exif()
        one = _saved(_photo(), "PNG", exif=bare)
        at = one.index(b"eXIf") - 4
        two = one[:at] + _chunk(b"eXIf", dated.removeprefix(b"Exif\0\0")) + one[at:]
        assert picture_digest(two).content != picture_digest(one).content
        webps = []
        for exif in (dated, bare):
            data = bytearray(_saved(_photo(), "WEBP", lossless=True, exif=exif))
            data[20] &= ~0x08
            webps.append(picture_digest(bytes(data)))
        assert webps[0].content != webps[1].content

    @pytest.mark.parametrize("compressed", [False, True])
    def test_the_date_beside_a_png_comes_with_it(self, scanned, compressed):
        note = PngImagePlugin.PngInfo()
        note.add_text("Creation Time", "2020:05:01 10:00:00", zip=compressed)
        dated, bare = (scanned(_saved(_photo(), "PNG", pnginfo=info), "png") for info in (note, None))
        assert dated.content == bare.content
        assert dated.facts
        assert not bare.facts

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
        rated, edited = (_saved(_photo(), "WEBP", lossless=True, exif=_exif("a"), xmp=x) for x in (RATED, EDITED))
        assert scanned(one, "webp").content == scanned(rated, "webp").content
        assert scanned(one, "webp").content != scanned(edited, "webp").content
        assert scanned(one + b"clip" * 9, "webp") not in (None, scanned(one, "webp"))
        block = _exif("b", date="2020:05:01 10:00:00").ljust(300, b"\0")
        second_block = bytearray(one + b"EXIF" + struct.pack("<I", 300) + block)
        second_block[4:8] = struct.pack("<I", len(second_block) - 8)
        assert picture_digest(bytes(second_block)) not in (None, picture_digest(one))
        looped = bytearray(one)
        looped[20] |= 0x02  # the header's animation flag
        assert picture_digest(bytes(looped)) != picture_digest(one)
        first, second = (
            _saved(_photo(), "WEBP", lossless=True, save_all=True, append_images=[_photo(shift)]) for shift in (30, 60)
        )
        assert scanned(first, "webp") != scanned(second, "webp")


def _heic(*pictures: Image.Image, thumbnails: Sequence[int] = (), **save: Any) -> bytes:
    file = pillow_heif.HeifFile()
    for picture in pictures:
        file.add_from_pillow(picture)
        file[len(file) - 1].info["thumbnails"] = list(thumbnails)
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
        with_xmp = [picture_digest(_heic(_photo(), exif=_exif("a"), xmp=x)) for x in (RATED, _xmp('xmp:Rating="1"'), EDITED)]
        assert None not in with_xmp
        assert with_xmp[0].content == with_xmp[1].content != with_xmp[2].content
        assert picture_digest(_heic(_photo(), xmp=RATED + b" " * (1 << 20))) is None

    def test_the_date_of_a_second_picture_counts(self):
        """Only the EXIF block of the first one is read."""
        def two(date: str) -> bytes:
            file, buffer = pillow_heif.HeifFile(), io.BytesIO()
            for shift, day in ((0, "2020:01:01 10:00:00"), (30, date)):
                file.add_from_pillow(_photo(shift)).info["exif"] = _exif(date=day)
            file.save(buffer, quality=90)
            return buffer.getvalue()

        first, second = (picture_digest(two(date)) for date in ("2020:05:01 10:00:00", "2021:05:01 10:00:00"))
        assert first is not None
        assert first.content != second.content

    @pytest.mark.parametrize(("items", "readable"), [(1, True), (2, False)])
    def test_one_text_named_by_many_items_gives_none(self, items, readable):
        """Forty of them in a file of one megabyte took four seconds."""
        def box(kind: bytes, body: bytes) -> bytes:
            return struct.pack(">I4s", len(body) + 8, kind) + body

        packet = RATED + b" " * 9000
        names = b"".join(
            box(b"infe", struct.pack(">IHH4s", 2 << 24, n, 0, b"mime") + b"\0application/rdf+xml\0") for n in range(items)
        )

        def file(at: int) -> bytes:
            places = b"".join(struct.pack(">HHHII", n, 0, 1, at, len(packet)) for n in range(items))
            index = box(b"iinf", struct.pack(">IH", 0, items) + names) + box(b"iloc", struct.pack(">IHH", 0, 0x4400, items) + places)
            return box(b"ftyp", b"heic") + box(b"meta", bytes(4) + index) + box(b"mdat", packet)

        data = file(len(file(0)) - len(packet))
        assert (picture_digest(data) is not None) is readable

    def test_how_an_item_is_shown_and_what_is_left_over_count(self):
        """Properties (size, colour, rotation), references between items, and bytes
        no item claims."""
        data = _heic(_photo(), exif=_exif("a"))
        plain = picture_digest(data)
        assert plain is not None
        at = data.index(b"ispe") + 8
        assert picture_digest(data[:at + 3] + bytes((data[at + 3] ^ 1,)) + data[at + 4:]) not in (None, plain)
        box = (28).to_bytes(4, "big") + b"free"
        assert picture_digest(data + box + b"\0" * 20) == plain
        assert picture_digest(data + box + b"something hidden....") not in (None, plain)
        small = _heic(_photo(), thumbnails=[64])
        assert small.count(b"thmb") == 1
        assert picture_digest(small.replace(b"thmb", b"auxl")) not in (None, picture_digest(small))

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


def _two_directories_with_one_text(tag: int = 700) -> bytes:
    """Two directories name the same long text. With hundreds, a file of half a
    megabyte took most of a minute."""
    packet = RATED + b" " * 9000 if tag == 700 else b"\x1c\x02\x19\x20\x00" + bytes(0x2000) if tag == 33723 else b"last summer" * 900
    first = _directory([(330, 4, _long(26)), ], 8)
    body = b"II*\0" + _long(8) + first
    second_at = 26 + 18 * 2
    for number in range(2):
        entry = struct.pack("<HHII", tag, 1, len(packet), second_at)
        body += struct.pack("<H", 1) + entry + _long(26 + 18 if number == 0 else 0)
    return body + packet


NOTE_HEAD = b"Apple iOS\0\0\x01MM"


class TestRaw:
    PLAIN = picture_digest(_raw())

    @pytest.mark.parametrize("data", [
        _raw(date=b"2025:09:09 12:12:12 longer\0"),
        _raw((305, 2, b"another tool\0")),
        _raw((700, 1, RATED)),
        _raw(signature=b"APPLEDNG\0\0"),
    ], ids=["date", "software", "xmp", "signature"])
    def test_only_the_metadata_may_differ(self, data):
        assert self.PLAIN is not None
        assert picture_digest(data).content == self.PLAIN.content

    @pytest.mark.parametrize("data", [
        _raw(sensor=SENSOR[:-1] + b"\0"),
        _raw(preview=b"q" * 40),
        _raw((274, 3, b"\x06\0")),
        _raw((50716, 3, b"\1\0\2\0\3\0")),
        _raw((50829, 4, _long(0, 0, 30, 30))),
        _raw((60000, 7, b"a tag nobody knows")),
        _raw((700, 1, EDITED)),
        _raw() + SENSOR,
        _raw(signature=b"other text"),
    ], ids=["sensor", "preview", "orientation", "black level", "active area", "unknown tag", "lightroom edit", "unknown data", "gap"])
    def test_everything_else_counts(self, data):
        assert picture_digest(data) not in (None, self.PLAIN)

    def test_the_place_may_differ_but_not_an_unknown_field_beside_it(self):
        def placed(*fields: Entry) -> bytes | None:
            at = len(_raw((34853, 4, _long(0))))
            return picture_digest(_raw((34853, 4, _long(at))) + _directory(list(fields), at))

        assert placed((1, 2, b"N\0"), (29, 2, b"2024:01:01\0")).content == self.PLAIN.content
        assert placed((1, 2, b"N\0"), (60000, 7, b"hidden here")) not in (None, self.PLAIN)

    @pytest.mark.parametrize("pointer", [0, 330, 34665])
    def test_the_date_of_a_raw_comes_with_it(self, pointer):
        """A camera keeps it beside its name or in one of the directories."""
        taken: Entry = (36867, 2, b"2020:05:01 10:00:00\0")
        first = _directory([(pointer, 4, _long(26))] if pointer else [taken], 8)
        found = picture_digest(b"II*\0" + _long(8) + first + (_directory([taken], 26) if pointer else b""))
        assert [kind for kind, _ in found.facts] == ["date"]
        assert picture_digest(_raw(taken)).content == self.PLAIN.content

    def test_a_second_exif_directory_gives_none(self):
        """Only one is read, so the other could hide a date."""
        first = _directory([(330, 4, _long(38)), (34665, 4, _long(56))], 8)
        second = _directory([(34665, 4, _long(56 + 6))], 38)
        empty = _directory([], 56)
        assert picture_digest(b"II*\0" + _long(8) + first + second + empty + empty) is None

    def test_the_date_for_a_news_agency_comes_with_a_raw(self):
        found = picture_digest(_raw((33723, 7, b"\x1c\x02\x37\x00\x0820200501")))
        assert found.content == self.PLAIN.content
        assert found.facts == {("text", "20200501")}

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

    def test_an_empty_field_of_the_maker_note_is_no_difference(self):
        """iOS ends some notes with a field that is a number and zeros; a tool that writes
        the date anew drops it. Before, such a file had no fingerprint, so no copy of it
        could be proven."""
        def noted(*empty: bytes) -> Fingerprint | None:
            at = len(NOTE_HEAD) + 2 + 12 * (1 + len(empty)) + 4
            body = struct.pack(">HHHII", 1 + len(empty), 1, 7, 9, at) + b"".join(empty) + bytes(4)
            return picture_digest(_raw((37500, 7, NOTE_HEAD + body + b"the field")))

        plain = noted()
        assert plain is not None
        assert noted(struct.pack(">HHII", 82, 0, 0, 0)) == plain
        assert noted(struct.pack(">HHII", 82, 0, 0, 7)) is None  # it holds something unknown

    def test_pieces_that_overlap_or_repeat_give_none(self):
        """A damaged directory could hide data behind another field, or make a
        small file cost minutes."""
        assert picture_digest(_raw((60000, 7, b"x" * 9), (60000, 7, b"y" * 9))) is None
        many = _directory([(tag, 7, b"" * 5) for tag in range(1000, 1400)], 8)
        shared = bytearray(b"II*\0" + _long(8) + many + b"x" * 50_000)
        for entry in range(10, 10 + 400 * 12, 12):
            struct.pack_into("<II", shared, entry + 4, 50_000, 8 + len(many))
        assert picture_digest(bytes(shared)) is None
        assert picture_digest(_two_directories_with_one_text()) is None
        assert picture_digest(_two_directories_with_one_text(33723)) is None
        assert picture_digest(_two_directories_with_one_text(36867)) is None
        data = _raw((305, 2, b"another tool\0"))
        at = data.index(struct.pack("<HHI", 305, 2, 13)) + 8
        start = struct.unpack_from("<I", data, at)[0]
        assert picture_digest(data[:at] + _long(start + 4) + data[at + 4:]) is None

    @pytest.mark.parametrize("packet", [
        b"<?xpacket" * 50_000,
        b"<rdf:RDF " * 50_000,
        RATED + b" " * (1 << 20),
        RATED + b"hidden",
        _xmp().replace(b"/></rdf:RDF>", b"><crs:a>1</crs:a>hidden</rdf:Description></rdf:RDF>"),
        _xmp(*(f'crs:P{n}="1"' for n in range(4000))).replace(b"camera-raw-settings", b"n" * 100_000),
        RATED.replace(b"</x:xmpmeta>", b"<rdf:RDF><rdf:Description crs:Exposure2012='1' xmlns:crs='c'/></rdf:RDF></x:xmpmeta>")
        .replace(b"<x:xmpmeta ", b'<x:xmpmeta xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '),
        _xmp().replace(b"/></rdf:RDF>", b">" + b"<crs:a>" * 400 + b"<crs:b>1</crs:b>" * 40_000 + b"</crs:a>" * 400
                       + b"</rdf:Description></rdf:RDF>"),
        _xmp().replace(b"/></rdf:RDF>", b">" + b"<exif:a>" * 400 + b"<exif:b>1</exif:b>" * 40_000 + b"</exif:a>" * 400
                       + b"</rdf:Description></rdf:RDF>"),
    ], ids=["repeated wrapper", "repeated root", "huge", "text after it", "text between properties", "long names", "second body", "deep paths", "deep paths of plain metadata"])
    def test_a_packet_built_to_cost_or_to_hide_gives_none(self, packet):
        """The first four took up to half a minute or gigabytes of memory."""
        started = time.perf_counter()
        assert picture_digest(_raw((700, 1, packet))) is None
        assert time.perf_counter() - started < 2

    def test_a_long_list_of_directories_costs_no_more_than_its_size(self):
        """A quarter of a million empty ones took 43 seconds."""
        times = []
        for number in (50_000, 200_000):
            started = time.perf_counter()
            data = b"II*\0" + _long(8) + _directory([(330, 4, bytes(4 * number))], 8)
            assert picture_digest(data) is not None
            times.append(time.perf_counter() - started)
        assert times[1] < 10 * times[0] + 0.05  # 16 times and more when each step moves the rest

    def test_a_cut_file_and_a_foreign_format_give_none(self):
        assert picture_digest(_raw()[:-10]) is None
        assert picture_digest(b"\0\0\0\x14ftypcrx \0\0\0\0crx " + SENSOR) is None
