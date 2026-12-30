"""Opens HEIC files with Pillow, except those that would end the program.

``pillow_heif`` turns the type of each item in the file, and the type of its content, into
Python text. When damaged bytes are no text any more, it reads from address zero: Windows
ends the process, and no ``except`` can catch that. One such file stopped a whole scan. So
these texts are looked at first, and a file with damaged ones is refused like any other
file that cannot be read. The name of an item may be anything: the library copes with it.
"""
from __future__ import annotations

import io
import os
from collections.abc import Iterator
from typing import BinaryIO

from PIL import Image
from pillow_heif import options, register_heif_opener
from pillow_heif.as_plugin import HeifImageFile

# The list of items holds at most 65,535 in a photo, some 25 bytes each.
_ITEM_LIST_BYTES_MAX = 16 << 20


class _CheckedHeifImageFile(HeifImageFile):
    def _open(self) -> None:
        if has_damaged_text(self.fp):
            raise SyntaxError("damaged HEIF item")
        self.fp.seek(0)
        super()._open()


def register() -> None:
    """Let Pillow open HEIC files. Used instead of ``register_heif_opener``."""
    register_heif_opener()
    _, accept = Image.OPEN[HeifImageFile.format]
    Image.register_open(HeifImageFile.format, _CheckedHeifImageFile, accept)


def decoding_threads(data: bytes) -> int:
    """How many threads the decoder keeps busy with this photo: a camera stores it in tiles,
    which are decoded side by side, and other programs in one piece."""
    file = io.BytesIO(data)
    for kind, start, end in _boxes(file, 0, len(data)):
        if kind == b"meta":
            items = [(first, last) for inner, first, last in _boxes(file, start + 4, end) if inner == b"iinf"]
            if any(data.find(b"grid", first, last) >= 0 for first, last in items):
                return options.DECODE_THREADS
    return 1


def has_damaged_text(file: BinaryIO) -> bool:
    """True when an item has a type, or a content type, that is no text."""
    file_end = file.seek(0, os.SEEK_END)
    for kind, start, end in _boxes(file, 0, file_end):
        if kind != b"meta":
            continue
        for inner, first, last in _boxes(file, start + 4, end):
            if inner != b"iinf":
                continue
            if last - first > _ITEM_LIST_BYTES_MAX:
                return True
            file.seek(first)
            if _damaged_items(file.read(last - first)):
                return True
    return False


def _damaged_items(items: bytes) -> bool:
    """The same for the content of an ``iinf`` box."""
    # Version and flags, then the number of items: two bytes, from version 1 on four.
    for kind, start, end in _boxes(io.BytesIO(items), 8 if items[:1] > b"\0" else 6, len(items)):
        if kind != b"infe":
            continue
        item = items[start:end]
        version = item[:1]
        if version < b"\2":
            texts = [_text_after_name(item[8:])]
        else:
            at = 10 if version > b"\2" else 8
            texts = [item[at:at + 4]]
            if texts[0] == b"mime":
                texts.append(_text_after_name(item[at + 4:]))
        if not all(_is_text(text) for text in texts):
            return True
    return False


def _text_after_name(strings: bytes) -> bytes:
    """The second of the strings that end with a zero: what kind of content the item has."""
    return strings.partition(b"\0")[2].partition(b"\0")[0]


def _is_text(raw: bytes) -> bool:
    try:
        raw.decode()
    except UnicodeDecodeError:
        return False
    return True


def _boxes(file: BinaryIO, at: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """``(type, start, end)`` of the content of each box between two places in the file."""
    while at + 8 <= end:
        file.seek(at)
        head = file.read(16)
        size, kind, start = int.from_bytes(head[:4], "big"), head[4:8], at + 8
        if size == 1:
            size, start = int.from_bytes(head[8:16], "big"), at + 16
        elif size == 0:
            size = end - at
        if at + size < start:
            return
        yield kind, start, min(at + size, end)
        at += size
