"""Leaves the largest table of a model on the disk (used by ``infrastructure/search_model.py``).

The half of the model that reads sentences starts with one row of numbers for each of 256,000 pieces of words: 786 of
its 1,129 MB. A sentence needs 64 of them. So the table is taken out of the model when it is loaded and becomes
an input: the rows of the sentence are read from the file, and the model computes the same as before.

An ONNX file is a message of Protocol Buffers: a row of fields, each a number, a kind and a value. Only
the few fields that matter here are looked at.
"""
from __future__ import annotations

from collections.abc import Iterator
import mmap
from pathlib import Path

import numpy as np

# Numbers of fields in onnx.proto.
_GRAPH = 7
_TABLE, _INPUT = 5, 11
_DIMS, _KIND, _NAME, _RAW = 1, 2, 8, 9
_KINDS = {1: np.dtype("<f4"), 2: np.dtype("u1"), 3: np.dtype("i1")}


def without_table(path: Path) -> tuple[bytes, str, np.ndarray]:
    """The model without its largest table, the name of the input that takes its place, and the table, read from the file when used."""
    with path.open("rb") as handle:
        file = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    first, start, end = next((at, start, end) for number, at, start, end in _fields(file, 0, len(file)) if number == _GRAPH)
    cut, body, stop = max(((at, start, end) for number, at, start, end in _fields(file, start, end) if number == _TABLE),
                          key=lambda field: field[2] - field[1])
    dims, kind, name, raw = [], 0, "", (0, 0)
    for number, _, value, after in _fields(file, body, stop):
        if number == _DIMS:
            dims.append(value)
        elif number == _KIND:
            kind = value
        elif number == _NAME:
            name = file[value:after].decode()
        elif number == _RAW:
            raw = value, after
    table = np.frombuffer(file, _KINDS[kind], (raw[1] - raw[0]) // _KINDS[kind].itemsize, raw[0]).reshape(dims)
    shape = _field(1, _field(2, b"rows")) + _field(1, b"\x08" + _number(dims[1]))
    instead = _field(_INPUT, _field(1, name.encode()) + _field(2, _field(1, b"\x08" + _number(kind) + _field(2, shape))))
    size = _number(end - start - (stop - cut) + len(instead))
    # Copied by plain reading: what is read through the mapping counts as memory of the program.
    with path.open("rb") as handle:
        def piece(at: int, until: int) -> bytes:
            handle.seek(at)
            return handle.read(until - at)
        small = b"".join([piece(0, first), _number(_GRAPH << 3 | 2), size, piece(start, cut), piece(stop, end), instead,
                          piece(end, len(file))])
    return small, name, table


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
