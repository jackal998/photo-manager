"""The dates and places a file holds, for the question "is anything lost with it?".

A fingerprint says that two files show the same picture whatever their metadata
says. Before one of them goes, every date and every place in it, and all that people
wrote into it (:mod:`scanner.written`), must also be in the one that stays. "Has a date,
has a place" is not enough: a phone may hand out a copy whose coordinates are zero, and a
tool may write a date into one file only.

What may be lost is named here (when a file was last changed, and the like). Every
other field with a date or a place in its name counts. A value this module cannot
read is kept as text and must then be equal; a block it cannot read is an error,
and the file stays.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import NamedTuple

from PIL import Image

# ("date", seconds) | ("lat", degrees) | ("lon", degrees) | ("text", as written), and
# the kinds of ``scanner.written``
Fact = tuple[str, "float | str"]


# A file names a few dates and places, and some dozen keywords. Comparing many thousands
# would take minutes.
PLACES_MAX, FACTS_MAX = 100, 1000


class Fingerprint(NamedTuple):
    """What a file shows, and what its metadata holds that must not be lost."""

    content: bytes
    facts: frozenset[Fact]


def fingerprint(content: bytes, facts: set[Fact]) -> Fingerprint:
    if len(facts) > FACTS_MAX or sum(kind in _PLACES for kind, _ in facts) > PLACES_MAX:
        raise ValueError("too many facts")
    return Fingerprint(content, frozenset(facts))


EXIF_DATES = frozenset({36867, 36868})
# Latitude and longitude, each behind its side, and the time and day the satellites gave.
EXIF_PLACE = frozenset({1, 2, 3, 4, 7, 29})
# Tools round the coordinates; this is about 50 metres.
_PLACE_TOLERANCE = 0.0005
# In a video: when the file was written, and when a phone recorded what is in it.
WRITTEN_AT, RECORDED = "written at", "recorded"
# One tool writes local time, the next one UTC: zones are quarters of an hour apart.
_MEASURED = frozenset({"date", WRITTEN_AT, "lat", "lon"})  # all others must be equal
_PLACES = _MEASURED | {"text", RECORDED}
_ZONE, _ZONE_MAX, _ROUNDING = 900, 14 * 3600, 2
_DATE = re.compile(r"(\d{4})[-:/.](\d\d)[-:/.](\d\d)[T ](\d\d):(\d\d)(?::(\d\d))?")
_NOTHING = re.compile(r"[\s\0:0/.TZ+-]*")
# When somebody changed or imported the file says nothing about the picture.
_XMP_DATE = re.compile(r"\}(?!ModifyDate|MetadataDate|DateAcquired)\w*(date|GPSTimeStamp)", re.IGNORECASE)
_XMP_DEGREES = re.compile(r"\}GPS(?:Dest)?(Lat|Lon)")
_XMP_PLACE = re.compile(r"\}\w*(city|state|country|province|location)", re.IGNORECASE)
_DEGREES = re.compile(r"(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?([NSEW])")
# Day and time the picture was made, and the same for its digital file.
_IPTC_DATES, _IPTC_PLACE = ((55, 60), (62, 63)), (26, 27, 90, 92, 95, 100, 101)
# In the notes of a video: ISO 6709 places, and dates with or without a time.
_VIDEO_PLACE = re.compile(rb"([+-]\d{2}(?:\.\d+)?)([+-]\d{3}(?:\.\d+)?)")
_VIDEO_DATE = re.compile(rb"\d{4}[-:]\d\d[-:]\d\d(?:[T ]\d\d:\d\d(?::\d\d)?)?")
# The date and the place under Apple's old names, with or without a box around the text.
_VIDEO_TEXT = re.compile(rb"\xa9(day|xyz)(?:.{4}data.{8}|.{4})([\x20-\x7e]*)", re.DOTALL)
# A name that is there although no value of its kind was found: not readable here.
_VIDEO_NAMES = ((b"quicktime.creationdate", _VIDEO_DATE), (b"ISO6709", _VIDEO_PLACE))
# Apple's own names for notes, and what in them speaks of a date or a place. The
# values stand elsewhere, so a name that is not known here cannot be read.
_VIDEO_KEY = re.compile(rb"mdta([\x20-\x7e]+)")
_VIDEO_KEY_SPEAKS = re.compile(rb"date|gps|location|city|country|province", re.IGNORECASE)
_VIDEO_KEYS_READ = re.compile(rb"com\.apple\.quicktime\.(creationdate|location\.(ISO6709|accuracy\.horizontal))")
# The box ``loci``: language, name, role, then the two coordinates in 1/65536 degrees.
_VIDEO_BINARY_PLACE = re.compile(rb"loci\0{4}..[^\0]{0,250}\0.(.{4})(.{4})", re.DOTALL)
_SINCE_1904 = datetime(1904, 1, 1)
_EPOCH = datetime(1970, 1, 1)


def held_by(kept: Iterable[Fact], going: Iterable[Fact]) -> bool:
    """True when every fact of the file that goes is in the one that is kept."""
    kept, going = frozenset(kept), frozenset(going)
    missing = {fact for fact in going - kept if fact[0] != RECORDED}
    if _name_one_recording(kept, going):
        missing = {fact for fact in missing if fact[0] != WRITTEN_AT}
    if any(kind not in _MEASURED for kind, _ in missing):
        return False
    return all(any(_close(fact, other) for other in kept) for fact in missing)


def recorded_at(text: str) -> Iterator[Fact]:
    """When a phone recorded a video: the second, and how far the clock was from UTC. Nothing
    for a time without a zone, or of a clock that was never set."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return
    if moment.tzinfo is not None and moment.timestamp() > 0:
        yield RECORDED, f"{int(moment.timestamp())} {int(moment.utcoffset().total_seconds())}"


def _name_one_recording(kept: frozenset[Fact], going: frozenset[Fact]) -> bool:
    """True when the kept video says that it was recorded in the same second, and names the zone
    if the other one does (UTC is none: a program may have put it there). Then it says nothing
    about the recording when one of the two files was written later. Any other date of the file
    that goes must be in the kept one as it is: by a zone apart it can be what names the zone."""
    times = [value.split() for kind, value in going if kind == RECORDED]
    there = {tuple(value.split()) for kind, value in kept if kind == RECORDED}
    in_utc = {("date", float(moment)) for moment, _ in times}
    if any(fact[0] == "date" for fact in going - kept - in_utc):
        return False
    return bool(times) and all(
        any(moment == other and zone in ("0", its_zone) for other, its_zone in there) for moment, zone in times
    )


def _close(one: Fact, other: Fact) -> bool:
    kind, its_kind = ("date" if fact[0] == WRITTEN_AT else fact[0] for fact in (one, other))
    if kind != its_kind:
        return False
    gap = abs(float(one[1]) - float(other[1]))
    if kind == "date":
        return gap <= _ZONE_MAX + _ROUNDING and min(gap % _ZONE, -gap % _ZONE) <= _ROUNDING
    return gap <= _PLACE_TOLERANCE


def adds_a_text(one: Iterable[Fact], other: Iterable[Fact]) -> bool:
    """True when ``one`` holds something a person wrote (:mod:`scanner.written`) that
    ``other`` does not."""
    return any(kind not in _PLACES for kind, _ in frozenset(one) - frozenset(other))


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
    details, gps = exif.get_ifd(0x8769), exif.get_ifd(0x8825)
    # A RAW file may keep them beside the camera name instead.
    dates = [fact for tag in sorted(EXIF_DATES) for place in (details, exif) for fact in date_facts(place.get(tag))]
    yield from dates or _satellite_date(gps)
    values = [gps.get(2), gps.get(4)]
    if all(value is None for value in values):
        return
    marks = [_letter(gps.get(1)), _letter(gps.get(3))]
    try:
        sides = [_side(marks[0], "NS"), _side(marks[1], "EW")]
        lat, lon = (side * sum(float(part) / 60**n for n, part in enumerate(value)) for side, value in zip(sides, values))
        if not math.isfinite(lat + lon):
            raise ValueError("no number")
    except (TypeError, ValueError, ZeroDivisionError):  # x/0 is an error or no number: it depends on the version
        if not _NOTHING.fullmatch(re.sub(r"nan|[(),]", "", repr(values))):
            yield "text", repr((*marks, *values))
        return
    yield from _place_facts(lat, lon)


def _letter(mark: object) -> str:
    """The side of a place. Some programs write it as bytes, or with more zeros behind it."""
    if isinstance(mark, bytes):
        mark = mark.decode("latin-1")
    return str(mark or "").strip(" \0").upper()


def _side(letter: str, known: str) -> int:
    """1 for north and east, also when nothing is said; -1 for south and west."""
    letter = letter or known[0]
    if letter not in tuple(known):
        raise ValueError("a place on no side")
    return -1 if letter == known[1] else 1


def _satellite_date(gps: dict) -> Iterator[Fact]:
    """The day and time beside the place, in UTC."""
    day = str(gps.get(29) or "").strip(" \0")
    try:
        clock = " %02d:%02d:%02d" % tuple(int(part) for part in gps.get(7) or ())
    except (TypeError, ValueError, ZeroDivisionError):
        clock = ""
    yield from date_facts(day and day + clock)


def raw_exif(data: bytes) -> Image.Exif:
    """The EXIF fields of a RAW file, which is a TIFF directory itself."""
    exif = Image.Exif()
    exif.load(data)
    return exif


def names_a_date(path: tuple[str, ...]) -> bool:
    return any(map(_XMP_DATE.search, path))


def xmp_facts(path: tuple[str, ...], value: str) -> Iterator[Fact]:
    """The date or place one XMP property holds. ``path`` leads to it from the top."""
    if names_a_date(path):
        yield from date_facts(value)
    elif degrees := _XMP_DEGREES.search(path[0]):
        yield from _written_degrees(value, degrees[1].lower())
    elif any(map(_XMP_PLACE.search, path)) and value.strip():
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


def iptc_fields(block: bytes) -> Iterator[tuple[int, bytes]]:
    """``(number, value)`` of the fields of an IPTC block that describe the picture."""
    at, end = 0, len(block.rstrip(b"\0"))
    while at < end:
        size = int.from_bytes(block[at + 3:at + 5], "big")
        if block[at] != 0x1C or size > 0x7FFF or at + 5 + size > len(block):
            raise ValueError("not an IPTC block")
        if block[at + 1] == 2:
            yield block[at + 2], block[at + 5:at + 5 + size]
        at += 5 + size


def iptc_facts(block: bytes) -> Iterator[Fact]:
    """The dates and the place names of an IPTC block."""
    found = defaultdict(list)
    for name, value in iptc_fields(block):
        found[name].append(value.decode("latin-1").strip(" \0"))
    for name in _IPTC_PLACE:
        yield from (("text", value) for value in found[name] if value)
    for days, times in _IPTC_DATES:
        for number, day in enumerate(found[days]):
            time = found[times][number] if number < len(found[times]) else ""
            if re.fullmatch(r"\d{8}", day) and re.match(r"\d{6}", time):
                day = f"{day[:4]}-{day[4:6]}-{day[6:]} {time[:2]}:{time[2:4]}:{time[4:6]}"
            yield from date_facts(day)


def movie_date(seconds: int) -> Fact:
    """A date in the headers of a video. They count from 1904."""
    return "date", seconds - (_EPOCH - _SINCE_1904).total_seconds()


def video_facts(notes: bytes, created: int) -> Iterator[Fact]:
    """The dates and places in the notes of a video (``udta``, ``meta``).

    ``created`` is the date in its header, in seconds since 1904. It says when the
    file was written, so it only counts when the notes hold no date."""
    dates = {fact for text in _VIDEO_DATE.findall(notes) for fact in date_facts(text)}
    yield from dates
    if created and not any(kind == "date" for kind, _ in dates):
        yield movie_date(created)
    for lat, lon in _VIDEO_PLACE.findall(notes):
        yield from _place_facts(float(lat), float(lon))
    texts, places = _VIDEO_TEXT.findall(notes), _VIDEO_BINARY_PLACE.findall(notes)
    if (
        len(places) != notes.count(b"loci")
        or len(texts) != notes.count(b"\xa9day") + notes.count(b"\xa9xyz")
        or any(name in notes and not value.search(notes) for name, value in _VIDEO_NAMES)
        or any(_VIDEO_KEY_SPEAKS.search(key) and not _VIDEO_KEYS_READ.fullmatch(key) for key in _VIDEO_KEY.findall(notes))
    ):
        raise ValueError("a date or place that cannot be read")
    for name, text in texts:
        if name == b"day":
            yield from date_facts(text)
        elif not _VIDEO_PLACE.match(text) and not _NOTHING.fullmatch(text.decode()):
            yield "text", text.decode()
    for lon, lat in places:
        yield from _place_facts(
            *(int.from_bytes(value, "big", signed=True) / 65536 for value in (lat, lon))
        )
