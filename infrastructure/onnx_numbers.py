"""Leaves the numbers of a model in its file (used by ``infrastructure/search_model.py``).

The half of the model that reads sentences is 1,129 MB. 786 MB of it are one table with a row for each of 256,000 pieces of words,
of which a sentence needs 64. So that table is taken out and becomes an input: the rows of the sentence are read from the file.
Of the other numbers the model is only told where in the file they are, and the system reads them from there and may drop them
again at any time. What the model computes differs by less than a millionth. It needs 40 MB of its own in place of 690, and is loaded ten times faster.

An ONNX file is a message of Protocol Buffers: a row of fields, each a number, a kind and a value. Only
the few fields that matter here are looked at.
"""
from __future__ import annotations

from collections.abc import Iterator
import mmap
from pathlib import Path
from typing import NamedTuple

import numpy as np

# Numbers of fields in onnx.proto.
_GRAPH = 7
_TABLE, _INPUT = 5, 11
_DIMS, _KIND, _NAME, _RAW, _ELSEWHERE, _WHERE = 1, 2, 8, 9, 13, 14
_KINDS = {1: np.dtype("<f4"), 2: np.dtype("u1"), 3: np.dtype("i1")}
# Smaller ones stay in the model: some of them are looked at while it is loaded.
_LARGE = 1024


class Model(NamedTuple):
    """``small`` is the model without its numbers, and ``folder`` the one that holds its file. ``rows`` is the input that takes
    the place of the ``table``."""

    small: bytes
    folder: Path
    rows: str
    table: np.ndarray


class _Numbers(NamedTuple):
    """Where in the file the field begins, where its content does, where both end, and the same for the numbers in it."""

    at: int
    start: int
    end: int
    raw_at: int
    raw_start: int
    raw_end: int

    @property
    def size(self) -> int:
        return self.raw_end - self.raw_start


def numbers_in_file(path: Path) -> Model:
    path = path.resolve()  # the package refuses a file outside of the folder, and a link is one
    with path.open("rb") as handle:
        file = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    graph_at, start, end = next((at, start, end) for number, at, start, end in _fields(file, 0, len(file)) if number == _GRAPH)
    found = [_Numbers(at, first, last, *raw) for number, at, first, last in _fields(file, start, end) if number == _TABLE
             for raw in [next((field[1:] for field in _fields(file, first, last) if field[0] == _RAW), (0, 0, 0))]]
    largest = max(found, key=lambda one: one.size)
    parts, at = [], start
    for one in found:
        if one is not largest and one.size < _LARGE:
            continue
        parts.append(file[at:one.at])
        at = one.end
        if one is not largest:
            parts.append(_field(_TABLE, b"".join([
                file[one.start:one.raw_at], file[one.raw_end:one.end], _pair(b"location", path.name),
                _pair(b"offset", one.raw_start), _pair(b"length", one.size), _number(_WHERE << 3), b"\x01"])))
    dims, kind, name = [], 0, ""
    for number, _, value, after in _fields(file, largest.start, largest.end):
        if number == _DIMS:
            dims.append(value)
        elif number == _KIND:
            kind = value
        elif number == _NAME:
            name = file[value:after].decode()
    table = np.frombuffer(file, _KINDS[kind], largest.size // _KINDS[kind].itemsize, largest.raw_start).reshape(dims)
    shape = _field(1, _field(2, b"rows")) + _field(1, b"\x08" + _number(dims[1]))
    instead = _field(_INPUT, _field(1, name.encode()) + _field(2, _field(1, b"\x08" + _number(kind) + _field(2, shape))))
    graph = b"".join([*parts, file[at:end], instead])
    return Model(file[:graph_at] + _field(_GRAPH, graph) + file[end:], path.parent, name, table)


def _fields(file: mmap.mmap, at: int, end: int) -> Iterator[tuple[int, int, int, int]]:
    """Number, where the field begins, and where its content begins and ends; for a plain number, its value in place of the beginning."""
    while at < end:
        begin = at
        key, at = _read_number(file, at)
        if key & 7 == 2:
            size, at = _read_number(file, at)
            yield key >> 3, begin, at, at + size
            at += size
        elif key & 7 == 0:
            value, at = _read_number(file, at)
            yield key >> 3, begin, value, at
        else:
            size = {1: 8, 5: 4}[key & 7]
            yield key >> 3, begin, at, at + size
            at += size


def _read_number(file: mmap.mmap, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        part = file[at]
        at += 1
        value |= (part & 127) << shift
        shift += 7
        if part < 128:
            return value, at


def _number(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes([*out, value])


def _field(number: int, content: bytes) -> bytes:
    return _number(number << 3 | 2) + _number(len(content)) + content


def _pair(name: bytes, value: str | int) -> bytes:
    return _field(_ELSEWHERE, _field(1, name) + _field(2, str(value).encode()))
