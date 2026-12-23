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


def _exif(date: str = "", place: tuple = (), south: bool = False, tag: int = DATE) -> set:
    exif = Image.Exif()
    if date:
        exif.get_ifd(0x8769)[tag] = date
    if place:
        exif.get_ifd(0x8825).update({1: "S" if south else "N", 2: place[0], 3: "E", 4: place[1]})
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
], ids=["the date", "the real place, the kept one has 0, 0", "north or south", "ten kilometres away", "another minute",
        "another day", "a date without a day", "a city", "a date for a news agency", "a date in words",
        "only the date it was scanned", "a place that is no number", "north or south as text", "a city for a news agency"])
def test_something_is_lost(going, kept):
    assert going
    assert not held_by(kept, going)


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
        ((b'exif:GPSLatitude="25,2.0N" exif:GPSLongitude="121,33.92E"', 0), (PLACE, 0)),
        ((b"+00.0000+000.0000/", 0), (b"", 0)),
    ], ids=["nothing known", "two ways to write a place", "the header says when it was exported",
            "only the header, in UTC", "the place as text", "an emptied place"])
    def test_nothing_is_lost(self, going, kept):
        assert held_by(set(video_facts(*kept)), video_facts(*going))

    @pytest.mark.parametrize(("going", "kept"), [
        ((PLACE, HEADER), (b"", HEADER)),
        ((_loci(25.0333, 121.5654), HEADER), (b"", HEADER)),
        ((b"2020-05-01T18:00:00+0800", 0), (b"", 0)),
        ((b"", HEADER), (b"", HEADER + 90_061)),
        ((PLACE, 0), (PLACE.replace(b"+25", b"-25"), 0)),
    ], ids=["the place", "the place in numbers", "the date", "another day", "north or south"])
    def test_something_is_lost(self, going, kept):
        assert not held_by(set(video_facts(*kept)), video_facts(*going))

    def test_a_place_it_cannot_read_is_an_error(self):
        """Then the clip has no fingerprint, and stays."""
        with pytest.raises(ValueError, match="place"):
            set(video_facts(b"\0\0\0\x10loci\0\0\0\0", 0))
