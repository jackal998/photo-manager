"""``scanner.facts``: may this file go without losing a date or a place?

Every "is lost" case is a photo or clip that would have been marked for delete while
the kept file did not hold its date or its place.
"""
from __future__ import annotations

import struct

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from scanner.facts import date_facts, exif_facts, held_by, iptc_facts, video_facts, xmp_facts

DATE = 36867
EXIF, PHOTOSHOP = "{http://ns.adobe.com/exif/1.0/}", "{http://ns.adobe.com/photoshop/1.0/}"


def _exif(date: str = "", place: tuple = (), south: bool = False, west: bool = False, tag: int = DATE, gps: dict | None = None) -> set:
    exif = Image.Exif()
    if date:
        exif.get_ifd(0x8769)[tag] = date
    if place:
        exif.get_ifd(0x8825).update({1: "S" if south else "N", 2: place[0], 3: "W" if west else "E", 4: place[1]})
    if gps:
        exif.get_ifd(0x8825).update(gps)
    again = Image.Exif()
    again.load(exif.tobytes())
    return set(exif_facts(again))


def _degrees(whole: int, minutes: int, hundredths: int) -> tuple:
    return IFDRational(whole), IFDRational(minutes), IFDRational(hundredths, 100)


HOME = (_degrees(25, 2, 6), _degrees(121, 34, 395))


@pytest.mark.parametrize(("going", "kept"), [
    (_exif(), _exif("2020:05:01 10:00:00", HOME)),
    (_exif("2020:05:01 10:00:00"), set(xmp_facts((EXIF + "DateTimeOriginal",), "2020-05-01T02:00:00+00:00"))),
    (_exif("2020:05:01 10:00:00"), set(date_facts("2020-05-01T10:00"))),
    (_exif(place=HOME), _exif(place=(_degrees(25, 2, 8), _degrees(121, 34, 408)))),
    (_exif(place=HOME), set(xmp_facts((EXIF + "GPSLatitude",), "25,2.001N")) | set(xmp_facts((EXIF + "GPSLongitude",), "121,34.066E"))),
    (_exif(place=(_degrees(0, 0, 0), _degrees(0, 0, 0))), _exif()),
    (_exif("0000:00:00 00:00:00"), _exif()),
    (_exif("    :  :     :  :  "), _exif()),
], ids=["a copy without anything", "one in local time, one in UTC", "seconds left out", "coordinates rounded",
        "the place in another part of the file", "an emptied place", "an emptied date", "a blank date"])
def test_nothing_is_lost(going, kept):
    assert held_by(kept, going)


@pytest.mark.parametrize(("going", "kept"), [
    (_exif("2020:05:01 10:00:00"), _exif()),
    (_exif(place=HOME), _exif(place=(_degrees(0, 0, 0), _degrees(0, 0, 0)))),
    (_exif(place=HOME), _exif(place=HOME, south=True)),
    (_exif(place=HOME), _exif(place=HOME, west=True)),
    (_exif(place=HOME), _exif(place=(HOME[0], _degrees(121, 40, 395)))),
    (_exif("2020:05:01 10:00:00"), _exif("2020:05:01 10:07:00")),
    (_exif("2020:05:01 10:00:00"), _exif("2020:05:03 10:00:00")),
    (set(xmp_facts((EXIF + "DateTimeOriginal",), "2020-05")), _exif("2020:05:01 10:00:00")),
    (set(xmp_facts((PHOTOSHOP + "City",), "Taipei")), _exif("2020:05:01 10:00:00", HOME)),
    (set(iptc_facts(b"\x1c\x02\x37\x00\x0820200501")), set()),
    (set(date_facts("last summer")), set()),
    (_exif("2020:05:01 10:00:00", tag=DATE + 1), set()),
    (_exif(place=(HOME[0], (IFDRational(121, 0),) * 3)), set()),
    (set(xmp_facts((EXIF + "GPSLatitude",), "25,2.0S")), set(xmp_facts((EXIF + "GPSLatitude",), "25,2.0N"))),
    (set(iptc_facts(b"\x1c\x02\x5a\x00\x06Taipei")), set()),
    (set(iptc_facts(b"\x1c\x02\x3e\x00\x0820200501")), set()),
    (set(xmp_facts((EXIF + "DateTimeDigitized",), "2020-05-01T10:00:00")), set()),
    (set(xmp_facts(("{http://purl.org/dc/elements/1.1/}date", "li 0"), "2020-05-01")), set()),
    (set(xmp_facts((PHOTOSHOP + "LocationShown", "{a}ProvinceState"), "Hualien")), set()),
    (_exif(gps={29: "2020:05:01", 7: (2, 0, 0)}), set()),
    (_exif(gps={29: "2020:05:01"}), set()),
    (set(xmp_facts((EXIF + "GPSTimeStamp",), "2020-05-01T10:00:00Z")), set()),
    (set(xmp_facts((EXIF + "GPSDestLatitude",), "25,2.0N")), set()),
    (set(xmp_facts((PHOTOSHOP + "Country",), "Taiwan")), set()),
    (set(xmp_facts(("{another}Province",), "Hualien")), set()),
    (set(iptc_facts(b"\x1c\x02\x1a\x00\x03TWN")), set()),
    (set(iptc_facts(b"\x1c\x02\x1b\x00\x06Taipei")), set()),
    (set(iptc_facts(b"\x1c\x02\x64\x00\x03TWN")), set()),
], ids=["the date", "the real place, the kept one has 0, 0", "north or south", "east or west", "ten kilometres away", "another minute",
        "another day", "a date without a day", "a city", "a date for a news agency", "a date in words",
        "only the date it was scanned", "a place that is no number", "north or south as text", "a city for a news agency",
        "the digital date for a news agency", "the digital date as text", "a date in a list", "a province in a list",
        "only the date of the satellites", "only their day",
        "the date of the satellites as text", "the place in the picture", "a country", "a province",
        "a code of a place", "a name of a place", "a code of a country"])
def test_something_is_lost(going, kept):
    assert going
    assert not held_by(kept, going)


@pytest.mark.parametrize("name", [
    "MicrosoftPhoto/1.0/}DateAcquired", "xap/1.0/}ModifyDate", "xap/1.0/}MetadataDate", "exif/1.0/}GPSAltitude", "exif/1.0/}ExposureTime",
])
def test_what_says_nothing_about_when_and_where_is_no_loss(name):
    """Every tool that touches a file writes the first two anew."""
    assert not set(xmp_facts(("{http://ns.adobe.com/" + name,), "2020-05-01T10:00:00"))


@pytest.mark.parametrize("broken", [IFDRational(0, 0), float("nan")], ids=["divided by zero", "no number"])
def test_the_same_damaged_place_is_no_loss(broken):
    def damaged() -> set:
        exif = Image.Exif()
        exif.get_ifd(0x8825).update({2: HOME[0], 4: (broken,) * 3})
        return set(exif_facts(exif))

    one, two = damaged(), damaged()
    assert one
    assert held_by(one, two)


@pytest.mark.parametrize("mark", [b"S", "S\0\0", "s"])
def test_a_south_written_in_another_way_is_still_the_south(mark):
    """Catches: a photo from the south counts as one from the north, and goes for it."""
    assert _exif(gps={1: mark, 2: HOME[0], 3: "E", 4: HOME[1]}) == _exif(place=HOME, south=True)


@pytest.mark.parametrize(("one", "other"), [
    ({1: "S", 3: "?", 4: HOME[1]}, {1: "N", 3: "?", 4: HOME[1]}),
    ({1: "?", 3: "E", 4: HOME[1]}, {1: "?", 3: "W", 4: HOME[1]}),
    ({1: "South", 3: "E", 4: HOME[1]}, {1: "North", 3: "E", 4: HOME[1]}),
    ({1: "S"}, {1: "N"}),
], ids=["the other side is unknown", "the first side is unknown", "in words", "no longitude"])
def test_two_sides_are_two_places_also_when_the_rest_cannot_be_read(one, other):
    one, other = (_exif(gps={2: HOME[0], **fields}) for fields in (one, other))
    assert not held_by(one, other) and not held_by(other, one)
    assert held_by(one, one)


def test_a_place_on_an_unknown_side_is_not_taken_for_the_north():
    assert not held_by(_exif(place=HOME), _exif(gps={1: "?", 2: HOME[0], 3: "E", 4: HOME[1]}))


def test_the_satellites_and_the_camera_name_one_moment():
    assert held_by(_exif("2020:05:01 10:00:00"), _exif(gps={29: "2020:05:01", 7: (2, 0, 0)}))


@pytest.mark.parametrize("block", [
    b"\0\x1c\x02\x37\x00\x0820200501", b"\x1d\x02\x37\x00\x0820200501",
    b"\x1c\x02\x37\x00\x0820200501xx", b"\x1c\x02\x37\x00\x09" + b"20200501",
    b"\x1c\x02\x37\x80\x04" + bytes(0x8004),
], ids=["a byte in front", "another start", "bytes at the end", "cut off", "a long field"])
def test_a_news_agency_block_it_cannot_read_is_an_error(block):
    with pytest.raises(ValueError, match="IPTC"):
        set(iptc_facts(block))


def test_the_two_fields_of_a_news_agency_are_one_date():
    block = b"\x1c\x02\x37\x00\x0820200501" + b"\x1c\x02\x3c\x00\x0b100000+0800" + b"\x1c\x02\x5a\x00\x06Taipei"
    assert held_by(_exif("2020:05:01 10:00:00") | {("text", "Taipei")}, iptc_facts(block))


PLACE = b"\xa9xyz\0\x12\x15\xc7+25.0333+121.5654/"


def _loci(lat: float, lon: float) -> bytes:
    body = b"\0\0\0\0\x15\xc7home\0\0" + struct.pack(">3i", int(lon * 65536), int(lat * 65536), 0) + b"earth\0\0"
    return struct.pack(">I", len(body) + 8) + b"loci" + body


class TestVideo:
    HEADER = 3_671_172_000  # 2020-05-01 10:00:00, counted from 1904

    @pytest.mark.parametrize(("going", "kept"), [
        ((b"", 0), (b"", 5)),
        ((PLACE, 0), (_loci(25.0333, 121.5654), 0)),
        ((b"2020-05-01T18:00:00+0800", 77), (b"2020-05-01T18:00:01+0800", 9_999)),
        ((b"", HEADER), (b"2020-05-01T18:00:00+0800", 0)),
        ((b"+00.0000+000.0000/", 0), (b"", 0)),
    ], ids=["nothing known", "two ways to write a place", "the header says when it was exported",
            "only the header, in UTC", "an emptied place"])
    def test_nothing_is_lost(self, going, kept):
        assert held_by(set(video_facts(*kept)), video_facts(*going))

    @pytest.mark.parametrize(("going", "kept"), [
        ((PLACE, HEADER), (b"", HEADER)),
        ((_loci(25.0333, 121.5654), HEADER), (b"", HEADER)),
        ((b"2020-05-01T18:00:00+0800", 0), (b"", 0)),
        ((b"", HEADER), (b"", HEADER + 90_061)),
        ((PLACE, 0), (PLACE.replace(b"+25", b"-25"), 0)),
        ((b"\xa9day\0\x0a\x15\xc72012-06-01", HEADER), (b"", HEADER)),
        ((b"\xa9day\0\0\0\x14data\0\0\0\1\0\0\0\0" + b"2012", HEADER), (b"\xa9day\0\0\0\x14data\0\0\0\1\0\0\0\0" + b"2013", HEADER)),
        ((b"\xa9xyz\0\x13\x15\xc7+2502.00+12133.92/", HEADER), (b"", HEADER)),
        ((b"\0\0\0\x12date1985:06:12", HEADER), (b"", HEADER)),
        ((b"\0\0\0\x12date1985:06:12", HEADER), (b"\0\0\0\x12date1985:06:12", HEADER + 90_061)),
    ], ids=["the place", "the place in numbers", "the date", "another day", "north or south",
            "a day without a time", "only the year", "a place in minutes", "a day alone", "the header beside a day"])
    def test_something_is_lost(self, going, kept):
        assert not held_by(set(video_facts(*kept)), video_facts(*going))

    def test_what_an_iphone_writes_can_be_read(self):
        """How exact the place is, is no place."""
        names = b"".join(
            b"\0\0\0\x30mdtacom.apple.quicktime." + name + b"\0\0\0"
            for name in (b"location.accuracy.horizontal", b"location.ISO6709", b"make", b"creationdate")
        )
        values = b"14.2\0+25.0333+121.5654+010.2/\0Apple\0002020-05-01T18:00:00+0800"
        assert {kind for kind, _ in video_facts(names + values, 5)} == {"date", "lat", "lon"}

    @pytest.mark.parametrize("notes", [
        b"\0\0\0\x10loci\0\0\0\0", b"\xa9day\0", b"com.apple.quicktime.creationdate" + bytes(20) + b"May 2020",
        b"com.apple.quicktime.location.ISO6709" + bytes(20) + b"Taipei",
        b"\0\0\0\x2cmdtacom.apple.quicktime.location.name\0\0\0\x0edataTaipei",
    ], ids=["numbers", "cut off", "a date in words", "a place in words", "the name of a place"])
    def test_a_date_or_place_it_cannot_read_is_an_error(self, notes):
        """Then the clip has no fingerprint, and stays."""
        with pytest.raises(ValueError, match="cannot be read"):
            set(video_facts(notes, 0))
