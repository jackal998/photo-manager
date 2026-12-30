"""All that stands in the notes of an MP4 or MOV file, also what nothing here understands.

Two videos with one content fingerprint play the same (:mod:`scanner.movie_digest`), and one of
them may go when the other holds all of its facts. But the facts are what a scan can read: dates,
places and what people wrote. A cover, chapters, the frame rate a phone filmed with or the mark of
a 360 degree video stand under names of their own, and nobody can list them all. So before a video
is called a copy its notes are read once more, and what is not known there becomes a fact of the
kind ``note``: a checksum, which the file that stays must have too.

Only the index and the notes are read, some hundred kilobytes, not the sound and the picture.
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from scanner import written
from scanner.facts import WRITTEN_AT, Fact, movie_date, recorded_at
from scanner.movie_digest import FREE, INDEX_BYTES_MAX, NOTES_BYTES_MAX, XMP_NUMBER, XMP_OPENING, xmp_end
from scanner.picture_digest import XMP_WRAPPER, xmp_unknown

# An earlier answer is good while this number stays (``tests/test_read_recipe.py``).
MOVIE_NOTES_RECIPE = 2

NOTE = "note"
# What the other modules read, and compare with more sense than byte by byte: a place may be
# rounded, a date in another zone, a title in another field. Only a box that holds one such value
# and nothing beside it is left to them.
_DATE = re.compile(r"\d{4}([-:]\d\d[-:]\d\d([T ]\d\d:\d\d(:\d\d(\.\d+)?)? ?(Z|[+-]\d\d:?\d\d)?)?)?")
_PLACE = re.compile(r"[+-]\d{2}(\.\d+)?[+-]\d{3}(\.\d+)?([+-]\d+(\.\d+)?)?/?")  # the height counts in no photo either
_SHORT_VALUES = {b"\xa9day": _DATE, b"\xa9xyz": _PLACE}
_RECORDED = b"com.apple.quicktime.creationdate"
_LONG_VALUES = {
    _RECORDED: re.compile(r"\d{4}[-:]\d\d[-:]\d\d([T ]\d\d:\d\d(:\d\d(\.\d+)?)? ?(Z|[+-]\d\d:?\d\d)?)?"),
    b"com.apple.quicktime.location.ISO6709": _PLACE,
    b"com.apple.quicktime.location.accuracy.horizontal": re.compile(r"[\d.]*"),
}
# What programs note about themselves, and the name of the kind of notes that follow.
_OF_A_PROGRAM = frozenset({b"\xa9too", b"\xa9swr", b"hdlr"})
_PROGRAM = re.compile(r"(\b|_)(software|encoder|encoding)(\b|_)", re.IGNORECASE)
_LONG = b"long "  # a box with 64 bits for its size
_NO_LANGUAGE = frozenset({0x55C4, 0x7FFF})  # "und", and none in the old way
_TOP_MAX = 10_000


def notes_of(path: Path) -> frozenset[Fact]:
    """When the file was written (the headers), when a phone recorded it, and a ``note`` for
    everything that is not understood. Raises ValueError for a file that cannot be read in full,
    and OSError."""
    with path.open("rb") as file:
        found: set[Fact] = set()
        for kind, body in _top(file):
            if kind == b"moov":
                found.update(_index(body))
            elif kind == b"udta":
                found.update(_block(kind, body, ""))
            else:
                found.update(_leaf(kind, body[len(XMP_NUMBER):], ""))
    return frozenset(found)


def _top(file: BinaryIO) -> Iterator[tuple[bytes, bytes]]:
    """The boxes of the file that hold notes."""
    at, end = 0, os.fstat(file.fileno()).st_size
    for _ in range(_TOP_MAX):
        if at == end:
            return
        file.seek(at)
        head = file.read(16)
        size, kind = struct.unpack_from(">I4s", head)
        start = 8
        if size == 1:
            size, start = struct.unpack_from(">Q", head, 8)[0], 16
        elif size == 0:
            size = end - at
        if size < start or at + size > end:
            raise ValueError("cut off")
        if kind in (b"moov", b"udta") or (kind == b"uuid" and _has_xmp_number(file, at + start)):
            if size > (INDEX_BYTES_MAX if kind == b"moov" else NOTES_BYTES_MAX) + 16:
                raise ValueError("notes too large")
            file.seek(at + start)
            body = file.read(size - start)
            if len(body) != size - start:
                raise ValueError("cut off")
            yield kind, body
        at += size
    raise ValueError("too many parts")


def _has_xmp_number(file: BinaryIO, at: int) -> bool:
    file.seek(at)
    return file.read(len(XMP_NUMBER)) == XMP_NUMBER


def _index(moov: bytes) -> Iterator[Fact]:
    todo, tracks = [("", moov)], 0
    while todo:
        track, body = todo.pop()
        for name, inner in _boxes(body):
            name = name.removeprefix(_LONG)
            if name == b"trak":
                tracks += 1
                todo.append((str(tracks), inner))
            elif name in (b"mdia", b"minf", b"stbl"):
                todo.append((track, inner))
            elif name in (b"udta", b"meta"):
                yield from _block(name, inner, track)
            elif name in (b"mvhd", b"tkhd", b"mdhd"):
                long = inner[0] == 1
                # Each may be the only one that a tool left alone.
                if created := struct.unpack_from(">Q" if long else ">I", inner, 4)[0]:
                    yield WRITTEN_AT, movie_date(created)[1]
                if name == b"mdhd" and (language := struct.unpack_from(">H", inner, 32 if long else 20)[0]) not in _NO_LANGUAGE:
                    yield _note(track, "language", language)


def _block(kind: bytes, body: bytes, track: str, depth: int = 0, is_read: bool = True) -> Iterator[Fact]:
    """From a ``udta`` or ``meta``. ``is_read``: the other modules look into it too."""
    if depth > 5:
        raise ValueError("notes that cannot be read")
    if kind == b"meta" and body[4:8] != b"hdlr":  # MP4 puts a version first, Apple does not
        body = body[4:]
    keys: list[bytes] = []
    for name, inner in _boxes(body):
        if name in (b"udta", b"meta"):
            yield from _block(name, inner, track, depth + 1, is_read and name == b"meta")
        elif name == b"keys":
            keys = [key for _, key in _boxes(inner[8:])]
        elif name == b"ilst":
            for short, entry in _boxes(inner):
                number = int.from_bytes(short, "big") if len(short) == 4 else 0
                long = keys[number - 1] if 0 < number <= len(keys) else None
                if not (is_read and _is_known_entry(short, long, entry)):
                    yield from _leaf(long or short, entry, track)
                elif long == _RECORDED:
                    ((_, value),) = _boxes(entry)
                    yield from recorded_at(value[8:].rstrip(b"\0").decode("latin-1"))
        elif not (is_read and _is_known_box(name, inner)):
            yield from _leaf(name, inner, track)


def _is_known_box(name: bytes, body: bytes) -> bool:
    """Whether one value stands in it, and the other modules read all of that."""
    if name in _OF_A_PROGRAM or name in written.MOVIE_NUMBERS:
        return True
    if body[4:8] == b"data":
        return _is_known_entry(name, None, body)
    if name in written.MOBILE_NAMES and body[:4] == bytes(4):
        return True  # one text by its layout
    # The length of the text and its language. Behind it another language may follow.
    is_one = name != b"rate" and len(body) >= 4 and not any(body[4 + int.from_bytes(body[:2], "big"):])
    return is_one and _is_known_value(name, None, body[4:4 + int.from_bytes(body[:2], "big")])


def _is_known_entry(short: bytes, long: bytes | None, entry: bytes) -> bool:
    parts = list(_boxes(entry))
    if short in _OF_A_PROGRAM and long is None:
        return True
    if short == b"----" and [part for part, _ in parts] == [b"mean", b"name", b"data"]:
        long = parts[1][1][4:]
        parts = parts[2:]
        if long in _LONG_VALUES:
            return False  # Apple's own names do not stand here
    if len(parts) != 1 or parts[0][0] != b"data":
        return False
    return _is_known_value(short, long, parts[0][1][8:])


def _is_known_value(short: bytes, long: bytes | None, value: bytes) -> bool:
    if form := _SHORT_VALUES.get(short) if long is None else _LONG_VALUES.get(long):
        return bool(form.fullmatch(value.rstrip(b"\0").decode("latin-1")))
    if long is None:
        return short == b"rate" or short in written.MOVIE_TEXTS
    return written.is_read(long) or bool(_PROGRAM.search(long.decode("latin-1")))


def _leaf(name: bytes, body: bytes, track: str) -> Iterator[Fact]:
    rest, at = [], 0
    while opening := XMP_OPENING.search(body, at):
        end = xmp_end(body, opening)
        for path, value in xmp_unknown(body[opening.start():end]):
            yield _note("xmp", path, value)
        rest.append(body[at:opening.start()])
        at = end
    if at:
        # What is wrapped around an XMP text says nothing.
        body = XMP_WRAPPER.sub(b"", b"".join([*rest, body[at:]]))
    if any(body):
        yield _note(track, name, body)


def _boxes(body: bytes) -> Iterator[tuple[bytes, bytes]]:
    """The boxes, and under no name what stands behind them. Zeros may follow. A long box gets
    a name that nobody knows: the other modules do not read it."""
    at = 0
    while at + 8 <= len(body) and any(body[at:at + 4]):
        size, start = int.from_bytes(body[at:at + 4], "big"), 8
        name = body[at + 4:at + 8]
        if size == 1:
            size, start, name = int.from_bytes(body[at + 8:at + 16], "big"), 16, _LONG + name
        if size < start or at + size > len(body):
            break
        if name not in FREE or any(body[at + start:at + size]):
            yield name, body[at + start:at + size]
        at += size
    if any(body[at:]):
        yield b"", body[at:]


def _note(*parts: object) -> Fact:
    return NOTE, hashlib.blake2b(repr(parts).encode("utf-8", "backslashreplace"), digest_size=16).hexdigest()
