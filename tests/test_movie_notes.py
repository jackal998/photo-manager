"""scanner.movie_notes and the step of the scan that uses it: before one of two videos with the
same sound and picture goes, what stands in its notes must be in the other one too, also what
the app does not understand. The scan would mark the file otherwise."""
from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest

from core.app_service.movie_notes_pass import add_all_notes
from infrastructure.read_files import ReadFiles
from scanner.dedup import HashResult
from scanner.facts import held_by
from scanner.movie_notes import MOVIE_NOTES_RECIPE
from scanner.walker import FileRecord
from tests.test_movie_digest import RATED, XMP_NUMBER, _box, _digest, _movie

TAKEN = 3_600_000_000


def _entry(name: bytes, text: bytes, kind: int = 1) -> bytes:
    return _box(name, _box(b"data", struct.pack(">II", kind, 0), text))


def _keys(name: bytes, value: bytes) -> bytes:
    """A long name in Apple's way."""
    handler = _box(b"hdlr", bytes(8), b"mdta", bytes(12))
    keys = _box(b"keys", struct.pack(">II", 0, 1), _box(b"mdta", name))
    return _box(b"meta", handler, keys, _box(b"ilst", _entry(struct.pack(">I", 1), value)))


def _text(value: bytes) -> bytes:
    """In the old way: its length and its language come first."""
    return struct.pack(">HH", len(value), 0x15C7) + value


def _free(name: str, value: bytes) -> bytes:
    name_of = _box(b"mean", bytes(4), b"com.apple.iTunes") + _box(b"name", bytes(4), name.encode())
    return _box(b"----", name_of, _box(b"data", struct.pack(">II", 1, 0), value))


def _listed(*entries: bytes) -> bytes:
    return _box(b"meta", bytes(4), _box(b"hdlr", bytes(8), b"mdir", bytes(12)), _box(b"ilst", *entries))


def _noted(place: bytes, date: int = TAKEN) -> bytes:
    return _movie(place=place, date=date)


def _recorded(when: bytes, written: int = 0, day: bytes = b"") -> bytes:
    """A phone wrote down when it recorded, and ``written`` seconds later the file."""
    more = _box(b"\xa9day", _text(day)) if day else b""
    return _noted(_keys(b"com.apple.quicktime.creationdate", when) + more, TAKEN + written)


def _language(code: int) -> bytes:
    plain = _noted(b"")
    at = plain.index(b"mdhd") + 4 + 20
    return plain[:at] + struct.pack(">H", code) + plain[at + 2:]


def _dates(movie: int, track: int) -> bytes:
    data = bytearray(_noted(b"", track))
    data[data.index(b"mvhd") + 8:][:4] = b""
    at = data.index(b"mvhd") + 8
    data[at:at + 4] = struct.pack(">I", movie)
    return bytes(data)


def _hashed(folder: Path, name: str, data: bytes) -> HashResult:
    path = folder / name
    path.write_bytes(data)
    seen = path.stat()
    record = FileRecord(path, "src", "mp4", size=seen.st_size, mtime_ns=seen.st_mtime_ns)
    return HashResult(record, hashlib.sha256(data).hexdigest(), None, None, picture_digest=_digest(data))


def _pair(folder: Path, going: bytes, kept: bytes) -> list[HashResult]:
    found = [_hashed(folder, "going.mp4", going), _hashed(folder, "kept.mp4", kept)]
    assert found[0].picture_digest.content == found[1].picture_digest.content, "no copies: nothing is tested"
    return found


@pytest.mark.parametrize("going, kept", [
    (_noted(_box(b"chpl", b"\1\0\0\0\0\0\0\0\1", bytes(8), b"\4Cake")), _noted(b"")),
    (_noted(_listed(_entry(b"covr", b"\xff\xd8 a picture", 13))), _noted(b"")),
    (_noted(_keys(b"com.android.capture.fps", b"\x42\xf0\0\0")), _noted(b"")),
    (_noted(_keys(b"com.android.capture.fps", b"\x42\xf0\0\0")), _noted(_keys(b"com.android.capture.fps", b"\x41\xf0\0\0"))),
    (_noted(_box(b"XMP_", RATED.replace(b"http://ns.adobe.com/xap/1.0/", b"http://ns.google.com/photos/1.0/panorama/"))), _noted(b"")),
    (_noted(_box(b"XMP_", RATED, b"behind it")), _noted(_box(b"XMP_", RATED))),
    (_noted(_box(b"\xa9mod", b"\0\4\0\0Cam1")), _noted(b"")),
    (_noted(_box(b"name", b"x") + b"\0\0\0\1loose ends"), _noted(_box(b"name", b"x"))),
    (_language(0x1885), _language(0x1A41)),
    (_noted(_box(b"\xa9cmt", b"\0\x1a\0\0Edited 2024-01-15 10:00:00")),
     _noted(_box(b"\xa9cmt", b"\0\x1a\0\0Edited 2024-01-15 10:00:00"), TAKEN + 90_000_000)),
    (_dates(0, TAKEN), _dates(0, 0)),
    (_dates(TAKEN, TAKEN - 90_000_000), _dates(TAKEN, TAKEN)),
    (_language(0), _language(0x55C4)),
    (_noted(_box(b"\xa9day", _text("2020年5月1日".encode()))), _noted(_box(b"\xa9day", _text(b"2020")))),
    (_noted(_box(b"\xa9day", _text(b"2020") + _text(b"May"))), _noted(_box(b"\xa9day", _text(b"2020")))),
    (_noted(_box(b"loci", bytes(6), b"Grandma's house\0\0", bytes(12), b"earth\0\0")),
     _noted(_box(b"loci", bytes(6), b"\0\0", bytes(12), b"earth\0\0"))),
    (_noted(_listed(_entry(b"\xa9enc", b"Anna"))), _noted(b"")),
    (_noted(_listed(_free("creationdate", b"May 1999"))), _noted(b"")),
    (_noted(_listed(_free("tooltip", b"this"))), _noted(b"")),
    (_noted(_listed(_entry(b"gnre", b"\0\n", 0))), _noted(b"")),
    (_noted(_listed(_entry(b"urat", b"4"))), _noted(b"")),
    (_noted(_box(b"udta", _box(b"\xa9nam", _text(b"Cake")))), _noted(b"")),
    (_noted(_listed(_box(b"\xa9nam", _box(b"data", bytes(8), b"x"), _box(b"itif", b"y")))), _noted(_listed(_entry(b"\xa9nam", b"x", 0)))),
    (_noted(_keys(b"com.apple.quicktime.creationdate", b"May 1999") + _box(b"\xa9cmt", _text(b"1999-05-02"))),
     _noted(_box(b"\xa9cmt", _text(b"1999-05-02")))),
    (_noted(struct.pack(">I4sQ", 1, b"\xa9day", 24) + _text(b"2020")), _noted(b"")),
    (_recorded(b"2018-01-29T16:00:00+0900", 64), _recorded(b"2018-01-29T07:00:00+0000")),
    (_recorded(b"2018-01-29T16:00:01+0900", 64), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T16:00:00", 64), _recorded(b"2018-01-29T16:00:00")),
    (_recorded(b"2018-01-29T16:00:00+0900", 64), _noted(_box(b"\xa9day", _text(b"2018-01-29T16:00:00+0900")))),
    (_noted(b"", TAKEN + 64), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T07:00:00Z", 64, b"2018-01-29T16:00:00+0900"), _recorded(b"2018-01-29T07:00:00Z")),
    (_recorded(b"2018-01-29T16:00:00+0900", 64, b"2017-05-05T10:00:07"), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018:01:29 16:00:00+09:00", 64), _recorded(b"2018:01:29 16:00:00+09:00")),
    (_recorded(b"1970-01-01T00:00:00Z", 64), _recorded(b"1970-01-01T00:00:00Z")),
], ids=["chapters", "a cover", "the speed it was filmed with", "another speed", "a 360 degree mark", "more behind XMP",
        "the camera", "loose ends", "the language", "the date behind a comment with a date", "the date of a track",
        "another date of a track", "English in the old way", "a date that is cut", "a date and another text", "the name of a place",
        "who encoded it", "a vague date under a free name", "a word with tool in it", "a genre by number", "a rating where nobody looks",
        "a title further down", "two parts under one name", "a vague date beside a full one", "a box with a long size",
        "written later, and the zone", "written later, recorded a second later", "written later, recorded in no zone",
        "written later, no word on the recording in the other", "written later, no word on the recording",
        "written later, and the zone in another field", "written later, and another day",
        "written later, recorded in no standard form", "written later, recorded on the day all clocks start"])
def test_what_only_one_file_holds_is_not_held_by_the_other(tmp_path, going, kept):
    going, kept = _pair(tmp_path, going, kept)
    add_all_notes([going, kept])
    assert not held_by(kept.picture_digest.facts, going.picture_digest.facts)


@pytest.mark.parametrize("going, kept", [
    (_noted(b""), _noted(_box(b"XMP_", RATED))),
    (_noted(b""), _noted(b"") + _box(b"uuid", XMP_NUMBER, RATED)),
    (_noted(_listed(_entry(b"\xa9too", b"Lavf60"))), _noted(b"")),
    (_noted(_keys(b"com.apple.quicktime.software", b"17.1")), _noted(b"")),
    (_noted(_box(b"chpl", b"Cake")), _noted(_box(b"\xa9nam", b"\0\1\0\0x") + _box(b"chpl", b"Cake"))),
    (_language(0x55C4), _language(0x1885)),
    (_noted(b"", TAKEN), _noted(b"", TAKEN + 8 * 3600)),
    (_dates(TAKEN, TAKEN), _dates(TAKEN, 0)),
    (_noted(_box(b"free", bytes(30))), _noted(b"")),
    (_noted(_box(b"\xa9nam", _text(b"Cake"))), _noted(_listed(_entry(b"\xa9nam", b"Cake")))),
    (_noted(_box(b"\xa9xyz", _text(b"+25.0330+121.5654/"))), _noted(_keys(b"com.apple.quicktime.location.ISO6709", b"+25.03301+121.56541+009.1/"))),
    (_noted(_keys(b"com.apple.quicktime.creationdate", b"2020-05-01T12:00:00+0800")), _noted(_box(b"\xa9day", _text(b"2020-05-01T04:00:00Z")))),
    (_recorded(b"2018-01-29T16:00:00+0900", 64), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T16:00:00+0900", 400_000), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T07:00:00Z", 64), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T07:00:00Z", 64), _recorded(b"2018-01-29T07:00:00+0000")),
    (_recorded(b"2018-01-29T16:00:00+0900"), _recorded(b"2018-01-29T07:00:00+0000")),
    (_recorded(b"2018-01-29T07:00:00Z", 64, b"2018-01-29T07:00:00Z"), _recorded(b"2018-01-29T16:00:00+0900")),
    (_recorded(b"2018-01-29T07:00:00Z", 64, b"2018-01-29T16:00:00"), _recorded(b"2018-01-29T16:00:00+0900")),
], ids=["rated", "rated in a box of its own", "the program that wrote it", "its version", "both hold the chapters",
        "no language", "another zone", "the header still says when", "padding", "the title in another field",
        "the place in another field", "the date in another field and zone",
        "written later", "written days later", "written later, and the other names the zone", "written later, both in UTC",
        "another zone and nothing else", "written later, in UTC in two fields",
        "written later, and the time in the other's zone"])
def test_nothing_is_lost_with_the_file(tmp_path, going, kept):
    going, kept = _pair(tmp_path, going, kept)
    add_all_notes([going, kept])
    assert held_by(kept.picture_digest.facts, going.picture_digest.facts)


def test_only_videos_that_play_the_same_are_opened_and_only_once(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "app"))
    memory = ReadFiles("this version")
    chapters = _noted(_box(b"chpl", b"Cake"))
    files = {"a.mp4": _noted(b""), "b.mp4": chapters, "b copy.mp4": chapters, "other.mp4": _movie(b"other sound")}

    def scan() -> tuple[int, list]:
        results = [_hashed(tmp_path, name, data) for name, data in files.items()]
        known = memory.movie_notes(MOVIE_NOTES_RECIPE)
        count = add_all_notes(results, known=known)
        memory.keep_movie_notes(known, MOVIE_NOTES_RECIPE)
        return count, [result.picture_digest for result in results]

    first, second = scan(), scan()
    assert (first[0], second[0]) == (2, 0)
    assert first[1] == second[1]
    assert first[1][1] == first[1][2] != _hashed(tmp_path, "b.mp4", chapters).picture_digest
    assert memory.movie_notes(MOVIE_NOTES_RECIPE + 1) == {}


@pytest.mark.parametrize("trouble", ["gone", "changed"])
def test_a_video_that_cannot_be_read_now_is_no_copy_and_is_asked_again(tmp_path, trouble):
    going, kept = _pair(tmp_path, _noted(_box(b"chpl", b"Cake")), _noted(b""))
    if trouble == "gone":
        going.record.path.unlink()
    else:
        os.utime(going.record.path, ns=(1, 1))
    known = {}
    add_all_notes([going, kept], known=known)
    assert going.picture_digest is None and kept.picture_digest is not None
    assert set(known) == {kept.sha256}


def test_a_copy_answers_for_an_equal_file_that_cannot_be_read(tmp_path):
    going, kept = _pair(tmp_path, _noted(_box(b"chpl", b"Cake")), _noted(b""))
    copy = _hashed(tmp_path, "copy.mp4", going.record.path.read_bytes())
    going.record.path.unlink()
    add_all_notes([going, copy, kept])
    assert going.picture_digest == copy.picture_digest
    assert not held_by(kept.picture_digest.facts, going.picture_digest.facts)
