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
from scanner.facts import Fact, movie_date
from scanner.movie_digest import FREE, INDEX_BYTES_MAX, NOTES_BYTES_MAX, XMP_NUMBER, XMP_OPENING, xmp_end
from scanner.picture_digest import XMP_WRAPPER, xmp_unknown

# An earlier answer is good while this number stays (``tests/test_read_recipe.py``).
MOVIE_NOTES_RECIPE = 1

NOTE = "note"
# What the other modules read, and compare with more sense than byte by byte: a place may be
# rounded, a date in another zone, a title in another field.
_READ = frozenset({*written.MOVIE_NAMES, b"\xa9day", b"\xa9xyz", b"loci"})
_PLACE_OR_DATE = re.compile(r"creationdate|location\.")
# What programs note about themselves, and the name of the kind of notes that follow.
_OF_A_PROGRAM = frozenset({b"\xa9too", b"\xa9swr", b"\xa9enc", b"hdlr"})
_PROGRAM = re.compile(r"software|encoder|encoding|tool", re.IGNORECASE)
_NO_LANGUAGE = frozenset({0, 0x55C4, 0x7FFF})  # none, "und", none in the old way
_TOP_MAX = 10_000


def notes_of(path: Path) -> frozenset[Fact]:
    """The dates in the headers, and a ``note`` for everything that is not understood. Raises
    ValueError for a file that cannot be read in full, and OSError."""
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
    dates: dict[bytes, list[int]] = {b"mvhd": [], b"tkhd": [], b"mdhd": []}
    todo, tracks = [("", moov)], 0
    while todo:
        track, body = todo.pop()
        for name, inner in _boxes(body):
            if name == b"trak":
                tracks += 1
                todo.append((str(tracks), inner))
            elif name in (b"mdia", b"minf", b"stbl"):
                todo.append((track, inner))
            elif name in (b"udta", b"meta"):
                yield from _block(name, inner, track)
            elif name in dates:
                long = inner[0] == 1
                dates[name].append(struct.unpack_from(">Q" if long else ">I", inner, 4)[0])
                if name == b"mdhd" and (language := struct.unpack_from(">H", inner, 32 if long else 20)[0]) not in _NO_LANGUAGE:
                    yield _note(track, "language", language)
    # Those of the tracks say the same again, or are the only ones left.
    for moments in dates.values():
        if any(moments):
            yield from (movie_date(moment) for moment in moments if moment)
            return


def _block(kind: bytes, body: bytes, track: str, depth: int = 0) -> Iterator[Fact]:
    """From a ``udta`` or ``meta``."""
    if depth > 5:
        raise ValueError("notes that cannot be read")
    if kind == b"meta" and body[4:8] != b"hdlr":  # MP4 puts a version first, Apple does not
        body = body[4:]
    keys: list[bytes] = []
    for name, inner in _boxes(body):
        if name in (b"udta", b"meta"):
            yield from _block(name, inner, track, depth + 1)
        elif name == b"keys":
            keys = [key for _, key in _boxes(inner[8:])]
        elif name == b"ilst":
            for short, entry in _boxes(inner):
                number = int.from_bytes(short, "big")
                if 0 < number <= len(keys):
                    yield from _named(keys[number - 1], entry, track)
                elif short == b"----":
                    yield from _named(b" ".join(value[4:] for part, value in _boxes(entry) if part == b"name"), entry, track)
                elif short != b"rate":
                    yield from _leaf(short, entry, track)
        else:
            yield from _leaf(name, inner, track)


def _named(key: bytes, entry: bytes, track: str) -> Iterator[Fact]:
    name = key.decode("latin-1")
    if not (written.is_read(key) or _PLACE_OR_DATE.search(name) or _PROGRAM.search(name)):
        yield from _leaf(key, entry, track)


def _leaf(name: bytes, body: bytes, track: str) -> Iterator[Fact]:
    if name in _READ or name in _OF_A_PROGRAM:
        return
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
    """The boxes, and under no name what stands behind them. Zeros may follow."""
    at = 0
    while at + 8 <= len(body) and any(body[at:at + 4]):
        size, start = int.from_bytes(body[at:at + 4], "big"), 8
        if size == 1:
            size, start = int.from_bytes(body[at + 8:at + 16], "big"), 16
        if size < start or at + size > len(body):
            break
        if body[at + 4:at + 8] not in FREE or any(body[at + start:at + size]):
            yield body[at + 4:at + 8], body[at + start:at + size]
        at += size
    if any(body[at:]):
        yield b"", body[at:]


def _note(*parts: object) -> Fact:
    return NOTE, hashlib.blake2b(repr(parts).encode("utf-8", "backslashreplace"), digest_size=16).hexdigest()
