"""A fingerprint of an MP4 or MOV file except its metadata.

The counterpart of :mod:`scanner.picture_digest` for videos, with the same promise:
two files with one fingerprint play the same sound and picture in the same way,
even when a tool rewrote the date or the place of one of them.

A video is read once, in pieces, for its SHA-256; this reader is fed the same pieces
and keeps none of them but the index (``moov``). ``None`` (another container, a
fragmented or damaged file) matches nothing.
"""
from __future__ import annotations

import hashlib
import struct
from bisect import bisect_right
from collections.abc import Callable, Iterator

# What may differ: at the top of the file, and anywhere in the index. Anything
# else counts, also what this module does not know.
_IGNORED = frozenset({b"ftyp", b"free", b"skip", b"wide", b"udta"})
_INDEX_IGNORED = frozenset({b"free", b"skip", b"wide", b"udta", b"meta"})
_CONTAINERS = frozenset({b"trak", b"mdia", b"minf", b"stbl"})
# Where each piece of sound and picture starts in the file.
_OFFSETS = {b"stco": "I", b"co64": "Q"}
# Fragmented, compressed or encrypted: these hold positions this module does not read.
_UNREADABLE = frozenset({b"mvex", b"cmov", b"saio"})
# Real indexes have some megabytes for hours of video.
_INDEX_BYTES_MAX = 64 << 20
_NAME = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -_\xa9"


class MovieDigest:
    """Feed it the file from start to end, then ask for :meth:`digest`."""

    def __init__(self) -> None:
        self._data = hashlib.sha256()
        self._head = b""
        self._kind = b""
        self._left = 0  # bytes of the current box still to come; -1: up to the end
        self._index: bytearray | None = None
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

    def digest(self) -> bytes | None:
        complete = self._left <= 0 and not self._head
        if not (self._valid and complete and self._places and self._index):
            return None
        try:
            for name, part in _played(memoryview(bytes(self._index)), self._in_the_data):
                self._data.update(name + struct.pack(">Q", len(part)))
                self._data.update(part)
        except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
            # Deliberately broad, as in ``picture_digest``. The fingerprint is an
            # extra: a damaged video keeps its SHA-256 and stays in the scan.
            return None
        return self._data.digest()

    def _in_the_data(self, positions: tuple[int, ...]) -> bytes:
        """Positions in the file as positions in the sound and picture data: a tool
        that rewrites the metadata may move the data, but not what is played."""
        starts, before, total = [], [], 0
        for start, end in self._places:
            starts.append(start)
            before.append(total)
            total += end - start
        found = []
        for position in positions:
            part = bisect_right(starts, position) - 1
            if part < 0 or position >= self._places[part][1]:
                raise ValueError("points outside the data")
            found.append(before[part] + position - starts[part])
        return struct.pack(f">{len(found)}Q", *found)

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
        self._valid = size == 0 or size >= wanted
        self._head = b""
        self._start()
        return view

    def _start(self) -> None:
        kind = self._kind
        if not self._valid or any(letter not in _NAME for letter in kind) or kind == b"moof":
            self._valid = False
        elif kind == b"moov":
            self._valid = self._index is None and 0 < self._left <= _INDEX_BYTES_MAX
            self._index = bytearray()
        elif kind not in _IGNORED:
            self._data.update(kind + struct.pack(">q", self._left))
            if kind == b"mdat":
                self._places.append((self._at, self._at))

    def _body(self, part: memoryview) -> None:
        if self._kind == b"moov" and self._index is not None:
            self._index += part
        elif self._kind not in _IGNORED:
            self._data.update(part)
            if self._kind == b"mdat":
                self._places[-1] = (self._places[-1][0], self._at + len(part))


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


def _played(
    index: memoryview, in_the_data: Callable[[tuple[int, ...]], bytes]
) -> Iterator[tuple[bytes, memoryview | bytes]]:
    """Everything the index says except names, places, dates and free space."""
    for kind, body in _boxes(index):
        if kind in _INDEX_IGNORED:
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
