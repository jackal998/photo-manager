"""scanner.movie_digest — two videos are one only when they play the same."""
from __future__ import annotations

import struct

import pytest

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


def _index(*, date: int = 1, offset: int = 40, matrix: bytes = UPRIGHT, starts_at: int = 0,
           description: bytes = b"hvc1", place: bytes = b"") -> bytes:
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
    )
    header = _box(b"mvhd", struct.pack(">4x4II", date, date, 600, 600, 0x10000), bytes(12), UPRIGHT, bytes(24), struct.pack(">I", 2))
    return _box(b"moov", header, track, *([_box(b"udta", place)] if place else []))


def _movie(media: bytes = MEDIA, **index) -> bytes:
    return _box(b"ftyp", b"qt  ") + _box(b"wide") + _box(b"mdat", media) + _index(**index)


def _digest(data: bytes, step: int = 1 << 16) -> bytes | None:
    movie = MovieDigest()
    for at in range(0, len(data), step):
        movie.feed(data[at:at + step])
    return movie.digest()


@pytest.mark.parametrize("other", [
    _movie(date=99, offset=77, place=b"+25+121/"),
    _box(b"ftyp", b"mp42") + _box(b"free", bytes(50)) + _box(b"mdat", MEDIA) + _index(),
], ids=["dates, place and position rewritten", "another header and padding"])
def test_a_copy_with_other_metadata_is_the_same_movie(other):
    assert _digest(other) == _digest(_movie()) is not None


@pytest.mark.parametrize("other", [
    _movie(MEDIA[:-1] + b"\0"),
    _movie(matrix=TURNED),
    _movie(starts_at=300),
    _movie(description=b"avc1"),
    _movie() + _box(b"uuid", b"edit"),
    _box(b"mdat", MEDIA[:9]) + _box(b"mdat", MEDIA[9:]) + _index(),
], ids=["one byte of the picture", "turned", "trimmed", "another codec", "an unknown part", "another layout of the data"])
def test_what_changes_the_movie_counts(other):
    assert _digest(other) != _digest(_movie())


@pytest.mark.parametrize("data", [
    b"",
    b"GIF89a" + bytes(200),
    _movie()[:-5],
    _box(b"ftyp", b"qt  ") + _box(b"mdat", MEDIA),
    _movie() + _box(b"moof", bytes(8)),
    _box(b"ftyp", b"qt  ") + _box(b"mdat", MEDIA) + _box(b"moov", struct.pack(">I4s", 5000, b"trak")),
], ids=["empty", "no movie", "cut off", "no index", "fragmented", "damaged index"])
def test_a_file_it_cannot_read_has_no_fingerprint(data):
    """No fingerprint matches nothing, so such a file always stays."""
    assert _digest(data) is None


def test_the_size_of_the_pieces_does_not_matter():
    """The scan reads 64 KB at a time; a box may begin anywhere in a piece."""
    data = _box(b"ftyp", b"qt  ") + _long_box(b"mdat", MEDIA) + _index()
    assert {_digest(data, step) for step in (1, 7, 4096, len(data))} == {_digest(data)}
    assert _digest(data) is not None


@pytest.mark.parametrize("kind", ["mp4", "mov"])
def test_the_scan_takes_the_fingerprint_of_a_video(tmp_path, kind):
    """Catches: the scan no longer asks for it, so no copied video is ever proven
    and all of them are left to the user. Both ways the scan reads a file count."""
    path = tmp_path / f"clip.{kind}"
    path.write_bytes(_movie())
    record = FileRecord(path=path, source_label="", file_type=kind)
    _, result = compute_from_bytes(0, record, None)
    assert result.picture_digest == compute_hashes(path, kind)[-1] == _digest(_movie()) is not None
