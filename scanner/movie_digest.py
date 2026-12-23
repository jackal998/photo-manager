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
from collections.abc import Iterator

# Boxes at the top of the file that may differ. Anything else counts.
_IGNORED = frozenset({b"ftyp", b"free", b"skip", b"wide", b"meta", b"udta"})
# The parts of the index that say what is played and how. The rest of it is dates,
# names, places, and the position of the data in the file.
_CONTAINERS = frozenset({b"trak", b"edts", b"mdia", b"minf", b"stbl"})
_PLAYED = frozenset({b"elst", b"stsd", b"stts", b"ctts", b"cslg", b"stsz", b"stz2", b"stsc", b"stss", b"sdtp"})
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
        self._has_data = False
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
            if self._left > 0:
                self._left -= size

    def digest(self) -> bytes | None:
        complete = self._left <= 0 and not self._head
        if not (self._valid and complete and self._has_data and self._index):
            return None
        try:
            for name, part in _played(memoryview(bytes(self._index))):
                self._data.update(name + struct.pack(">Q", len(part)))
                self._data.update(part)
        except (ValueError, struct.error):
            return None
        return self._data.digest()

    def _read_head(self, view: memoryview) -> memoryview:
        wanted = 16 if self._head[:4] == b"\0\0\0\1" else 8
        taken = min(wanted - len(self._head), len(view))
        self._head += bytes(view[:taken])
        view = view[taken:]
        if len(self._head) < wanted or (wanted == 8 and self._head[:4] == b"\0\0\0\1"):
            return view
        size, self._kind = struct.unpack(">I4s", self._head[:8])
        if wanted == 16:
            size = struct.unpack(">Q", self._head[8:])[0]
        self._left = size - wanted if size else -1
        self._head = b""
        self._start()
        return view

    def _start(self) -> None:
        kind = self._kind
        if self._left < -1 or any(letter not in _NAME for letter in kind) or kind == b"moof":
            self._valid = False
        elif kind == b"moov":
            self._valid = self._index is None and 0 < self._left <= _INDEX_BYTES_MAX
            self._index = bytearray()
        elif kind not in _IGNORED:
            self._has_data = self._has_data or kind == b"mdat"
            self._data.update(kind + struct.pack(">q", self._left))

    def _body(self, part: memoryview) -> None:
        if self._kind == b"moov" and self._index is not None:
            self._index += part
        elif self._kind not in _IGNORED:
            self._data.update(part)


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


def _played(index: memoryview) -> Iterator[tuple[bytes, memoryview | bytes]]:
    """What the index says about how the file plays, without its dates."""
    for kind, body in _boxes(index):
        if kind in _CONTAINERS:
            yield kind, b""
            yield from _played(body)
        elif kind in _PLAYED:
            yield kind, body
        elif kind in (b"mvhd", b"tkhd", b"mdhd"):
            yield kind, _without_dates(kind, body)
        elif kind == b"mvex":
            raise ValueError("fragmented")


def _without_dates(kind: bytes, body: memoryview) -> bytes:
    """The header without its two dates: speed, length, size, rotation, volume."""
    long = body[0] == 1
    dates = 16 if long else 8
    rest = bytes(body[4 + dates:])
    if kind == b"mdhd":
        return rest[: 12 if long else 8]
    # The number of the next track is bookkeeping.
    return (bytes(body[1:4]) + rest) if kind == b"tkhd" else rest[:-4]
