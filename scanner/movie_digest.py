"""A fingerprint of an MP4 or MOV file except its metadata.

The counterpart of :mod:`scanner.picture_digest` for videos, with the same promise:
two files with one fingerprint play the same sound and picture in the same way,
even when a tool rewrote the date or the place of one of them.

A video is read once, in pieces, for its SHA-256; this reader is fed the same pieces
and keeps none of them but the index (``moov``) and the notes. ``None`` (another
container, a fragmented or damaged file) matches nothing. What must not be lost of the
notes comes with it: the dates and places (:mod:`scanner.facts`) and what people wrote
(:mod:`scanner.written`).
"""
from __future__ import annotations

import hashlib
import re
import struct
from bisect import bisect_right
from collections.abc import Callable, Iterator
from itertools import accumulate

from scanner.facts import Fact, Fingerprint, fingerprint, video_facts
from scanner.picture_digest import xmp_all_facts, xmp_unknown
from scanner.written import movie_written

# What may differ: at the top of the file, and anywhere in the index. Anything
# else counts, also what this module does not know.
_NOTES = b"udta"
_IGNORED = frozenset({b"ftyp", _NOTES})
_INDEX_NOTES = frozenset({_NOTES, b"meta"})
# Free space may differ in size. Bytes in it count: nobody knows what they are,
# and a damaged index can play from there.
FREE = frozenset({b"free", b"skip", b"wide"})
# A box that only its number names. Under this one the XMP standard keeps the notes of an
# MP4; in a MOV they are in the index.
_NUMBERED = b"uuid"
XMP_NUMBER = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
_CONTAINERS = frozenset({b"trak", b"mdia", b"minf", b"stbl"})
# Where each piece of sound and picture starts in the file.
_OFFSETS = {b"stco": "I", b"co64": "Q"}
# Fragmented, compressed or encrypted: these hold positions this module does not read.
_UNREADABLE = frozenset({b"mvex", b"cmov", b"saio"})
# Real indexes have some megabytes for hours of video.
INDEX_BYTES_MAX = 16 << 20
NOTES_BYTES_MAX = 1 << 20
# A camera writes one or two blocks of sound and picture data.
_PLACES_MAX = 1000
_NAME = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -_\xa9"


XMP_OPENING = re.compile(rb"<(x:xmpmeta|rdf:RDF)\b")


def xmp_end(notes: bytes, opening: re.Match[bytes]) -> int:
    """Where the XMP text ends that ``XMP_OPENING`` found."""
    closing = b"</" + opening[1] + b">"
    return notes.index(closing, opening.end()) + len(closing)


def _is_plain_xmp(text: bytes) -> bool:
    """Whether an XMP text holds nothing but notes: no 360 degree mark, no edits. Those count,
    as they do in a photo."""
    try:
        return next(xmp_unknown(text), None) is None
    except (ValueError, SyntaxError, RuntimeError):
        return False


def _noted(notes: bytes, created: int) -> Iterator[Fact]:
    """What the notes say. Programs also put the XMP text of a photo
    there, which has names for both."""
    at, plain, dated = 0, [], False
    while opening := XMP_OPENING.search(notes, at):
        end = xmp_end(notes, opening)
        for fact in xmp_all_facts(notes[opening.start():end]):
            dated |= fact[0] == "date"
            yield fact
        plain.append(notes[at:opening.start()])
        at = end
    yield from video_facts(b"\0".join([*plain, notes[at:]]), 0 if dated else created)


class MovieDigest:
    """Feed it the file from start to end, then ask for :meth:`digest`."""

    def __init__(self) -> None:
        self._data = hashlib.sha256()
        self._head = b""
        self._kind = b""
        self._left = 0  # bytes of the current box still to come; -1: up to the end
        self._index: bytearray | None = None
        self._notes: list[bytearray] = []
        self._texts: list[bytearray] = []  # XMP that lies beside the notes
        self._free = hashlib.sha256()
        self._free_counts = False
        self._numbered: bytearray | None = None  # the box of that kind that is being read
        self._at = 0  # position in the file
        self._places: list[tuple[int, int]] = []  # start and end of each ``mdat``
        self._valid = True

    def feed(self, piece: bytes) -> None:
        view = memoryview(piece)
        while self._valid and view:
            if self._left == 0:
                view = self._read_head(view)
                continue
            size = len(view) if self._left < 0 else min(self._left, len(view))
            self._body(view[:size])
            view = view[size:]
            self._at += size
            if self._left > 0:
                self._left -= size

    def digest(self) -> Fingerprint | None:
        complete = self._left <= 0 and not self._head
        if not (self._valid and complete and self._places and self._index):
            return None
        try:
            self._end_box()
            index = memoryview(bytes(self._index))
            for name, part in _played(index, _in_the_data(self._places)):
                self._data.update(name + struct.pack(">Q", len(part)))
                self._data.update(part)
            created, notes = _created_and_notes(index)
            notes = [*((_NOTES, bytes(body)) for body in self._notes), *notes]
            facts = {fact for kind, body in notes for fact in movie_written(kind, body)}
            facts.update(_noted(b"".join([*self._texts, *(body for _, body in notes)]), created))
            return fingerprint(self._data.digest(), facts)
        except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
            # Deliberately broad, as in ``picture_digest``. The fingerprint is an
            # extra: a damaged video keeps its SHA-256 and stays in the scan.
            return None

    def _read_head(self, view: memoryview) -> memoryview:
        wanted = 16 if self._head[:4] == b"\0\0\0\1" else 8
        taken = min(wanted - len(self._head), len(view))
        self._head += bytes(view[:taken])
        self._at += taken
        view = view[taken:]
        if len(self._head) < wanted or (wanted == 8 and self._head[:4] == b"\0\0\0\1"):
            return view
        size, self._kind = struct.unpack(">I4s", self._head[:8])
        if wanted == 16:
            size = struct.unpack(">Q", self._head[8:])[0]
        self._left = size - wanted if size else -1
        self._valid = size == 0 or wanted <= size < 1 << 63
        self._head = b""
        self._start()
        return view

    def _end_box(self) -> None:
        if self._numbered is not None:
            whole, self._numbered = self._numbered, None
            if whole.startswith(XMP_NUMBER) and _is_plain_xmp(bytes(whole[len(XMP_NUMBER):])):
                self._texts.append(whole[len(XMP_NUMBER):])
            else:
                self._data.update(_NUMBERED + struct.pack(">q", len(whole)))
                self._data.update(whole)
        if self._free_counts:
            self._data.update(b"free" + self._free.digest())
        self._free, self._free_counts = hashlib.sha256(), False

    def _start(self) -> None:
        self._end_box()
        kind = self._kind
        if not self._valid or any(letter not in _NAME for letter in kind) or kind == b"moof":
            self._valid = False
        elif kind == b"moov":
            self._valid = self._index is None and 0 < self._left <= INDEX_BYTES_MAX
            self._index = bytearray()
        elif kind == _NOTES:
            self._notes.append(bytearray())
        elif kind == _NUMBERED and 0 <= self._left <= NOTES_BYTES_MAX - sum(map(len, self._texts)):
            self._numbered = bytearray()
        elif kind not in _IGNORED and kind not in FREE:
            self._data.update(kind + struct.pack(">q", self._left))
            if kind == b"mdat":
                self._places.append((self._at, self._at))
                self._valid = len(self._places) <= _PLACES_MAX

    def _body(self, part: memoryview) -> None:
        if self._kind == b"moov" and self._index is not None:
            self._index += part
        elif self._kind == _NOTES:
            self._notes[-1] += part
            self._valid = sum(map(len, self._notes)) <= NOTES_BYTES_MAX
        elif self._numbered is not None:
            self._numbered += part
        elif self._kind in FREE:
            self._free.update(part)
            self._free_counts = self._free_counts or bool(bytes(part).strip(b"\0"))
        elif self._kind not in _IGNORED:
            self._data.update(part)
            if self._kind == b"mdat":
                self._places[-1] = (self._places[-1][0], self._at + len(part))


def _in_the_data(places: list[tuple[int, int]]) -> Callable[[tuple[int, ...]], bytes]:
    """Turns positions in the file into positions in the sound and picture data: a
    tool that rewrites the metadata may move the data, but not what is played."""
    starts = [start for start, _ in places]
    before = [0, *accumulate(end - start for start, end in places)]

    def moved(positions: tuple[int, ...]) -> bytes:
        found = []
        for position in positions:
            part = bisect_right(starts, position) - 1
            if part < 0 or position >= places[part][1]:
                raise ValueError("points outside the data")
            found.append(before[part] + position - starts[part])
        return struct.pack(f">{len(found)}Q", *found)

    return moved


def _boxes(view: memoryview) -> Iterator[tuple[bytes, memoryview]]:
    at = 0
    while at + 8 <= len(view):
        size, kind = struct.unpack_from(">I4s", view, at)
        start = at + 8
        if size == 1:
            size, start = struct.unpack_from(">Q", view, start)[0], at + 16
        elif size == 0:
            size = len(view) - at
        if size < start - at or at + size > len(view):
            raise ValueError("cut off")
        yield kind, view[start:at + size]
        at += size


def _created_and_notes(index: memoryview) -> tuple[int, list[tuple[bytes, bytes]]]:
    """The date in the header, in seconds since 1904, and all notes in the index, each
    with the name of its box."""
    created, size, notes, todo = 0, 0, [], [index]
    for view in todo:
        for kind, body in _boxes(view):
            if kind in _INDEX_NOTES:
                notes.append((kind, bytes(body)))
                size += len(body)
                if size > NOTES_BYTES_MAX:
                    raise ValueError("notes too large")
            elif kind == b"mvhd":
                created = struct.unpack_from(">Q" if body[0] == 1 else ">I", body, 4)[0]
            elif kind in _CONTAINERS:
                todo.append(body)
    return created, notes


def _played(
    index: memoryview, in_the_data: Callable[[tuple[int, ...]], bytes]
) -> Iterator[tuple[bytes, memoryview | bytes]]:
    """Everything the index says except names, places, dates and free space."""
    for kind, body in _boxes(index):
        if kind in _INDEX_NOTES or (kind in FREE and not any(body)):
            continue
        if kind in _UNREADABLE:
            raise ValueError("not readable here")
        if kind in _CONTAINERS:
            yield kind, b""
            yield from _played(body, in_the_data)
            yield b"/" + kind, b""
        elif kind in _OFFSETS:
            count = struct.unpack_from(">I", body, 4)[0]
            yield b"offsets", in_the_data(struct.unpack_from(f">{count}{_OFFSETS[kind]}", body, 8))
        elif kind in (b"mvhd", b"tkhd", b"mdhd"):
            yield kind, _without_dates(kind, body)
        else:
            yield kind, body


def _without_dates(kind: bytes, body: memoryview) -> bytes:
    """The header without its two dates: speed, length, size, rotation, volume."""
    long = body[0] == 1
    dates = 16 if long else 8
    rest = bytes(body[4 + dates:])
    if kind == b"mdhd":
        return rest[: 12 if long else 8]
    # The number of the next track is bookkeeping.
    return (bytes(body[1:4]) + rest) if kind == b"tkhd" else rest[:-4]
