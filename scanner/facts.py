"""The dates and places a file holds, for the question "is anything lost with it?".

A fingerprint says that two files show the same picture whatever their metadata
says. Before one of them goes, every date and every place in it must also be in the
one that stays. "Has a date, has a place" is not enough: a phone may hand out a copy
whose coordinates are zero, and a tool may write a date into one file only.

A value this module cannot read is kept as text and must then be equal.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import NamedTuple

from PIL import Image

# ("date", seconds) | ("lat", degrees) | ("lon", degrees) | ("text", as written)
Fact = tuple[str, "float | str"]


# A file names a few dates and places. Comparing thousands would take minutes.
FACTS_MAX = 100


class Fingerprint(NamedTuple):
    """What a file shows, and which dates and places its metadata holds."""

    content: bytes
    facts: frozenset[Fact]


EXIF_DATES = frozenset({36867, 36868})
EXIF_PLACE = frozenset({2, 4})
# Tools round the coordinates; this is about 50 metres.
_PLACE_TOLERANCE = 0.0005
# One tool writes local time, the next one UTC: zones are quarters of an hour apart.
_ZONE, _ZONE_MAX, _ROUNDING = 900, 14 * 3600, 2
_DATE = re.compile(r"(\d{4})[-:/.](\d\d)[-:/.](\d\d)[T ](\d\d):(\d\d)(?::(\d\d))?")
_NOTHING = re.compile(r"[\s\0:0/.TZ+-]*")
_XMP_DATE = re.compile(r"\{http://ns\.adobe\.com/(exif/1\.0/\}DateTimeOriginal|xap/1\.0/\}CreateDate|photoshop/1\.0/\}DateCreated)$")
_XMP_DEGREES = re.compile(r"\{http://ns\.adobe\.com/exif/1\.0/\}GPS(Lat|Lon)")
_XMP_PLACE = re.compile(r"\{http://(ns\.adobe\.com/photoshop/1\.0/\}(City|State|Country)$|iptc\.org/std/Iptc4xmp(Core|Ext)/.*\}Location)")
_DEGREES = re.compile(r"(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?([NSEW])")
_IPTC_DATE, _IPTC_TIME, _IPTC_PLACE = 55, 60, (90, 92, 95, 101)
# In the notes of a video: ISO 6709 places, dates with a time, XMP places.
_VIDEO_PLACE = re.compile(rb"([+-]\d{2}(?:\.\d+)?)([+-]\d{3}(?:\.\d+)?)")
_VIDEO_DATE = re.compile(rb"\d{4}[-:]\d\d[-:]\d\d[T ]\d\d:\d\d(?::\d\d)?")
_VIDEO_XMP = re.compile(rb"GPS(?:Lat|Long)itude[\s\"'=>]+(\d[\d.,]*[NSEW])")
# The box ``loci``: language, name, role, then the two coordinates in 1/65536 degrees.
_VIDEO_BINARY_PLACE = re.compile(rb"loci\0{4}..[^\0]{0,250}\0.(.{4})(.{4})", re.DOTALL)
_SINCE_1904 = datetime(1904, 1, 1)
_EPOCH = datetime(1970, 1, 1)


def held_by(kept: Iterable[Fact], going: Iterable[Fact]) -> bool:
    """True when every fact of the file that goes is in the one that is kept."""
    return all(any(_same(fact, other) for other in kept) for fact in going)


def _same(one: Fact, other: Fact) -> bool:
    if one == other:
        return True
    if one[0] != other[0] or one[0] == "text":
        return False
    gap = abs(float(one[1]) - float(other[1]))
    if one[0] == "date":
        return gap <= _ZONE_MAX + _ROUNDING and min(gap % _ZONE, -gap % _ZONE) <= _ROUNDING
    return gap <= _PLACE_TOLERANCE


def date_facts(text: object) -> Iterator[Fact]:
    """The date in ``text``, in the zone it is written in. Nothing for an empty one."""
    if isinstance(text, bytes):
        text = text.decode("latin-1")
    text = str(text or "").strip(" \0\r\n\t")
    if _NOTHING.fullmatch(text):
        return
    found = _DATE.match(text)
    try:
        moment = datetime(*(int(part or 0) for part in found.groups())) if found else None
    except ValueError:
        moment = None
    yield ("date", (moment - _EPOCH).total_seconds()) if moment else ("text", text)


def _place_facts(lat: float, lon: float) -> Iterator[Fact]:
    """Nothing for zero, zero: that is how an emptied place reads."""
    if lat or lon:
        yield "lat", lat
        yield "lon", lon


def exif_facts(exif: Image.Exif) -> Iterator[Fact]:
    """When the picture was taken and where, from its EXIF block."""
    details = exif.get_ifd(0x8769)
    for tag in sorted(EXIF_DATES):
        yield from date_facts(details.get(tag))
    gps = exif.get_ifd(0x8825)
    values = [gps.get(2), gps.get(4)]
    if all(value is None for value in values):
        return
    try:
        lat, lon = (sum(float(part) / 60**n for n, part in enumerate(value)) for value in values)
        if not math.isfinite(lat + lon):
            raise ValueError("no number")
    except (TypeError, ValueError, ZeroDivisionError):
        if not _NOTHING.fullmatch(re.sub(r"nan|[(),]", "", repr(values))):
            yield "text", repr(values)
        return
    yield from _place_facts(-lat if gps.get(1) == "S" else lat, -lon if gps.get(3) == "W" else lon)


def raw_exif(data: bytes) -> Image.Exif:
    """The EXIF fields of a RAW file, which is a TIFF directory itself."""
    exif = Image.Exif()
    exif.load(data)
    return exif


def xmp_facts(path: tuple[str, ...], value: str) -> Iterator[Fact]:
    """The date or place one XMP property holds."""
    if _XMP_DATE.match(path[0]):
        yield from date_facts(value)
    elif degrees := _XMP_DEGREES.match(path[0]):
        yield from _written_degrees(value, degrees[1].lower())
    elif _XMP_PLACE.match(path[0]) and value.strip():
        yield "text", value.strip()


def _written_degrees(value: str, axis: str) -> Iterator[Fact]:
    """``25,2.1N`` as degrees."""
    found = _DEGREES.fullmatch(value.strip())
    if not found:
        if not _NOTHING.fullmatch(value):
            yield "text", value.strip()
        return
    amount = sum(float(part or 0) / 60**n for n, part in enumerate(found.groups()[:3]))
    if amount:
        yield axis, -amount if found[4] in "SW" else amount


def iptc_facts(block: bytes) -> Iterator[Fact]:
    """The date and the place names of an IPTC block."""
    at, date, time = 0, "", ""
    while at + 5 <= len(block) and block[at] == 0x1C:
        size = int.from_bytes(block[at + 3:at + 5], "big")
        value = block[at + 5:at + 5 + size].decode("latin-1").strip(" \0")
        if block[at + 1] == 2 and block[at + 2] == _IPTC_DATE:
            date = value
        elif block[at + 1] == 2 and block[at + 2] == _IPTC_TIME:
            time = value
        elif block[at + 1] == 2 and block[at + 2] in _IPTC_PLACE and value:
            yield "text", value
        at += 5 + size
    if re.fullmatch(r"\d{8}", date) and re.match(r"\d{6}", time):
        date = f"{date[:4]}-{date[4:6]}-{date[6:]} {time[:2]}:{time[2:4]}:{time[4:6]}"
    yield from date_facts(date)


def video_facts(notes: bytes, created: int) -> Iterator[Fact]:
    """The dates and places in the notes of a video (``udta``, ``meta``).

    ``created`` is the date in its header, in seconds since 1904. It says when the
    file was written, so it only counts when the notes hold no date."""
    dates = {fact for text in _VIDEO_DATE.findall(notes) for fact in date_facts(text)}
    if not dates and created:
        dates = {("date", created - (_EPOCH - _SINCE_1904).total_seconds())}
    yield from dates
    for lat, lon in _VIDEO_PLACE.findall(notes):
        yield from _place_facts(float(lat), float(lon))
    for text in _VIDEO_XMP.findall(notes):
        yield from _written_degrees(text.decode(), "lat" if text[-1:] in b"NS" else "lon")
    places = _VIDEO_BINARY_PLACE.findall(notes)
    if len(places) != notes.count(b"loci"):
        raise ValueError("a place that cannot be read")
    for lon, lat in places:
        yield from _place_facts(
            *(int.from_bytes(value, "big", signed=True) / 65536 for value in (lat, lon))
        )
