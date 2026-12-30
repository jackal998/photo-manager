"""scanner.movie_digest — two videos are one only when they play the same."""
from __future__ import annotations

import struct
import time

import pytest

from scanner.facts import Fingerprint, held_by
from scanner.hasher import compute_from_bytes, compute_hashes
from scanner.movie_digest import MovieDigest
from scanner.walker import FileRecord

MEDIA = bytes(range(256)) * 40
UPRIGHT = struct.pack(">9i", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
TURNED = struct.pack(">9i", 0, 0x10000, 0, -0x10000, 0, 0, 0, 0, 0x40000000)


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def _long_box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I4sQ", 1, kind, len(body) + 16) + body


def _index(*, date: int = 1, offset: int = 28, matrix: bytes = UPRIGHT, starts_at: int = 0,
           description: bytes = b"hvc1", place: bytes = b"", more: bytes = b"") -> bytes:
    track = _box(
        b"trak",
        _box(b"tkhd", struct.pack(">4x5I", date, date, 1, 0, 600), bytes(16), matrix, struct.pack(">II", 1920 << 16, 1080 << 16)),
        _box(b"edts", _box(b"elst", struct.pack(">IIIiI", 0, 1, 600, starts_at, 0x10000))),
        _box(
            b"mdia",
            _box(b"mdhd", struct.pack(">4x4II", date, date, 600, 600, 0)),
            _box(b"minf", _box(
                b"stbl",
                _box(b"stsd", description),
                _box(b"stsz", struct.pack(">III", 0, len(MEDIA), 1)),
                _box(b"stco", struct.pack(">III", 0, 1, offset)),
            )),
        ),
        more,
    )
    header = _box(b"mvhd", struct.pack(">4x4II", date, date, 600, 600, 0x10000), bytes(12), UPRIGHT, bytes(24), struct.pack(">I", 2))
    return _box(b"moov", header, track, *([_box(b"udta", place)] if place else []))


NESTED = b""
for _ in range(1500):
    NESTED = _box(b"trak", NESTED)


# What exiftool writes into an MP4 for a rating.
XMP_NUMBER = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
RATED = (
    b"<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x='adobe:ns:meta/'>"
    b"<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description rdf:about=''"
    b" xmlns:xmp='http://ns.adobe.com/xap/1.0/'><xmp:Rating>4</xmp:Rating></rdf:Description></rdf:RDF>"
    b"</x:xmpmeta><?xpacket end='w'?>"
)
XMP_AT_THE_FRONT = 12 + len(_index()) + 24 + len(RATED) + 8


def _movie(media: bytes = MEDIA, **index) -> bytes:
    return _box(b"ftyp", b"qt  ") + _box(b"wide") + _box(b"mdat", media) + _index(**index)


def _digest(data: bytes, step: int = 1 << 16) -> Fingerprint | None:
    movie = MovieDigest()
    for at in range(0, len(data), step):
        movie.feed(data[at:at + step])
    return movie.digest()


def _content(data: bytes) -> bytes | None:
    found = _digest(data)
    return found and found.content


@pytest.mark.parametrize("other", [
    _movie(date=99, place=b"+25+121/", more=_box(b"free", bytes(9))),
    _box(b"ftyp", b"mp42") + _box(b"free", bytes(20)) + _box(b"free", bytes(22)) + _box(b"mdat", MEDIA) + _index(offset=78),
    _movie() + _box(b"uuid", XMP_NUMBER, RATED),
    _box(b"ftyp", b"mp42") + _index(offset=XMP_AT_THE_FRONT) + _box(b"uuid", XMP_NUMBER, RATED) + _box(b"mdat", MEDIA),
], ids=["dates and place rewritten", "the data moved, the positions too", "XMP at the end", "XMP before the data"])
def test_a_copy_with_other_metadata_is_the_same_movie(other):
    assert _content(other) == _content(_movie()) is not None


@pytest.mark.parametrize("other", [
    _movie(MEDIA[:-1] + b"\0"),
    _movie(matrix=TURNED),
    _movie(starts_at=300),
    _movie(description=b"avc1"),
    _movie() + _box(b"uuid", b"edit"),
    _movie() + _box(b"uuid", bytes(16), RATED),
    _movie() + _box(b"uuid", XMP_NUMBER, b"no text of that kind"),
    _movie() + _box(b"uuid", XMP_NUMBER, RATED.replace(b"http://ns.adobe.com/xap/1.0/", b"http://ns.google.com/photos/1.0/panorama/")),
    _movie() + _box(b"uuid", XMP_NUMBER, RATED, b"something else"),
    _movie() + _box(b"uuid", XMP_NUMBER, RATED, bytes(1 << 20)),
    _movie(more=_box(b"uuid", b"a view of 360 degrees")),
    _movie(offset=528),
    _movie() + _box(b"free", b"something"),
    _movie(more=_box(b"free", b"something")),
    _box(b"mdat", MEDIA[:9]) + _box(b"mdat", MEDIA[9:]) + _index(offset=8),
], ids=["one byte of the picture", "turned", "trimmed", "another codec", "an unknown part", "XMP under another number", "the number without XMP", "a 360 degree mark in XMP", "more behind the XMP", "an endless XMP", "an unknown part of the track",
        "plays from another place", "bytes in the free space", "bytes in the free space of the index",
        "another layout of the data"])
def test_what_changes_the_movie_counts(other):
    assert None is not _content(other) != _content(_movie())


def test_a_movie_whose_positions_were_not_moved_with_the_data_is_no_copy():
    """A tool that puts data in front and forgets the positions leaves a file that
    does not play. It must never count as the twin of the good one."""
    broken = _box(b"ftyp", b"qt  ") + _box(b"free", bytes(500)) + _box(b"mdat", MEDIA) + _index(offset=28)
    assert _digest(broken) is None


@pytest.mark.parametrize("data", [
    b"",
    b"GIF89a" + bytes(200),
    _movie()[:-5],
    _box(b"ftyp", b"qt  ") + _box(b"mdat", MEDIA),
    _movie() + _box(b"moof", bytes(8)),
    _box(b"ftyp", b"qt  ") + _box(b"mdat", MEDIA) + _box(b"moov", struct.pack(">I4s", 5000, b"trak")),
    _movie(more=_box(b"tkhd")),
    _movie(more=NESTED),
    _movie(more=_box(b"saio", bytes(12))),
    _movie(more=_box(b"mvex", bytes(12))),
    _movie(more=_box(b"cmov", bytes(12))),
    _movie() + struct.pack(">I4sQ", 1, b"uuid", (1 << 64) - 1) + bytes(9),
    _movie(place=b"x" * (1 << 20) + b"y"),
    _movie() + _box(b"udta", bytes((1 << 20) + 1)),
    _movie(more=_box(b"udta", bytes(1 << 19)) * 3),
    _movie() + _index(),
    _movie(place=b"<x:xmpmeta " * 9),
    _movie(more=_box(b"free", bytes(16 << 20))),
    _movie() + _box(b"mdat") * 1000,
    _movie(place=b"".join(b"+%02d.%02d+100.5/" % divmod(n, 100) for n in range(1001))),
    _index(offset=len(_index()) + 8) + struct.pack(">I4s", 7, b"mdat") + MEDIA,
    _box(b"mdat", MEDIA[:9]) + _box(b"free", bytes(99)) + _box(b"mdat", MEDIA[9:]) + _index(offset=30),
], ids=["empty", "no movie", "cut off", "no index", "fragmented", "damaged index", "empty header", "nested without end",
        "encrypted", "in fragments", "compressed index", "a size beyond all disks", "endless notes", "endless notes at the end", "many notes",
        "two indexes", "a text without end", "a huge index", "thousands of blocks", "thousands of places", "impossible size", "plays from between the data"])
def test_a_file_it_cannot_read_has_no_fingerprint(data):
    """No fingerprint matches nothing, so such a file always stays."""
    assert _digest(data) is None


def _packet(*properties: str) -> bytes:
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description '
        'xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/" ' + " ".join(properties) + "/></rdf:RDF></x:xmpmeta>"
    ).encode()


@pytest.mark.parametrize("text", [
    'photoshop:City="Taipei"', 'exif:DateTimeOriginal="1985-06-12"', 'exif:GPSLatitude="25,2.0N" exif:GPSLongitude="121,33.92E"',
    'xmpDM:shotDate="1998-07-04T12:00:00"', 'xmpDM:shotLocation="Taipei"',
], ids=["a city", "a day", "a place", "a date for video programs", "a place for video programs"])
def test_the_photo_text_in_a_clip_comes_with_it(text):
    """Catches: the clip of a Live Photo goes with its photo, and the only copy of the
    place the user typed in goes too."""
    full, bare = (_digest(_movie(date=0, place=place)) for place in (_packet(text), _packet('xmp:CreatorTool="a program"')))
    assert full.content == bare.content
    assert held_by(full.facts, bare.facts)
    assert not held_by(bare.facts, full.facts)


def test_what_the_xmp_of_an_mp4_says_comes_with_it():
    """It is not lost unseen when the file goes."""
    plain, rated = _digest(_movie()), _digest(_movie() + _box(b"uuid", XMP_NUMBER, RATED), step=7)
    assert rated.facts - plain.facts == {("rating", 4.0)}
    assert held_by(rated.facts, plain.facts) and not held_by(plain.facts, rated.facts)


def test_notes_around_the_photo_text_are_read_too():
    alone, around = (_digest(_movie(date=0, place=text)) for text in (b"+25+121/", b"+25+121/" + _packet() + b"2020-05-01"))
    assert alone.facts < around.facts
    assert len(around.facts) == 3


def test_the_date_in_the_photo_text_counts_before_the_header():
    """The header says when the file was written."""
    found = _digest(_movie(date=3_671_172_000, place=_packet('exif:DateTimeOriginal="1985-06-12T10:00:00"')))
    assert len(found.facts) == 1


def test_a_small_file_never_costs_much():
    """This one took more than half a minute: the blocks were listed anew for every part of the index."""
    few = _movie(more=_box(b"stco", struct.pack(">III", 0, 1, 28)) * 10_000)
    times = []
    for data in (few, few + _box(b"mdat") * 990):
        started = time.perf_counter()
        assert _digest(data) is not None
        times.append(time.perf_counter() - started)
    # Compared with each other, so the speed of the machine does not matter.
    assert times[1] < 8 * times[0]


def test_the_size_of_the_pieces_does_not_matter():
    """The scan reads 64 KB at a time; a box may begin anywhere in a piece."""
    data = _box(b"ftyp", b"qt  ") + _long_box(b"mdat", MEDIA) + _index()  # 28: 12 + 16
    data += _box(b"free", b"some\0\0\0thing" + bytes(99)) + _box(b"udta", b"+25+121/")
    assert {_digest(data, step) for step in (1, 7, 4096, len(data))} == {_digest(data)}
    assert _digest(data) is not None


@pytest.mark.parametrize("notes", [
    _movie(date=0, place=b"+25.03+121.56/"),
    _movie(date=0, more=_box(b"meta", b"2020-05-01T10:00:00+0800")),
    _movie(date=0) + _box(b"udta", b"+25.03+121.56/"),
    _movie(date=3_671_172_000),
], ids=["a place", "a date beside a track", "a place at the end", "the date in the header"])
def test_the_dates_and_places_of_a_clip_come_with_it(notes):
    full, bare = _digest(notes), _digest(_movie(date=0))
    assert full.content == bare.content
    assert held_by(full.facts, bare.facts)
    assert not held_by(bare.facts, full.facts)


@pytest.mark.parametrize("kind", ["mp4", "mov"])
def test_the_scan_takes_the_fingerprint_of_a_video(tmp_path, kind):
    """Catches: the scan no longer asks for it, so no copied video is ever proven
    and all of them are left to the user. Both ways the scan reads a file count."""
    path = tmp_path / f"clip.{kind}"
    path.write_bytes(_movie())
    record = FileRecord(path=path, source_label="", file_type=kind)
    _, result = compute_from_bytes(0, record, None)
    assert result.picture_digest == compute_hashes(path, kind)[-1] == _digest(_movie()) is not None


@pytest.mark.parametrize("data", [
    _movie(more=_box(b"mvhd")), _movie(more=NESTED), _movie() + struct.pack(">I4sQ", 1, b"uuid", (1 << 64) - 1) + bytes(9),
], ids=["empty header", "nested without end", "a size beyond all disks"])
def test_a_damaged_video_stays_in_the_scan(tmp_path, data):
    """Catches: the fingerprint fails, and the file is skipped as unreadable."""
    path = tmp_path / "clip.mov"
    path.write_bytes(data)
    _, result = compute_from_bytes(0, FileRecord(path=path, source_label="", file_type="mov"), None)
    assert len(result.sha256) == 64
    assert result.picture_digest is None
