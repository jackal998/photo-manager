"""Opens HEIC files with Pillow, except those that would end the program.

``pillow_heif`` turns the type of each item in the file, and what it says about its
content, into Python text. When damaged bytes are no text any more, it reads from address
zero: Windows ends the process, and no ``except`` can catch that. One such file stopped a
whole scan. So these texts are looked at first, and a file with damaged ones is refused
like any other file that cannot be read.
"""
from __future__ import annotations

import struct
from typing import BinaryIO

from PIL import Image
from pillow_heif import register_heif_opener
from pillow_heif.as_plugin import HeifImageFile

# The list of items has some kilobytes, also in a photo of many tiles.
_META_BYTES_MAX = 64 << 20


class _CheckedHeifImageFile(HeifImageFile):
    def _open(self) -> None:
        self.fp.seek(0)
        if has_damaged_text(self.fp):
            raise SyntaxError("damaged HEIF item")
        self.fp.seek(0)
        super()._open()


def register() -> None:
    """Let Pillow open HEIC files. Used instead of ``register_heif_opener``."""
    register_heif_opener()
    _, accept = Image.OPEN[HeifImageFile.format]
    Image.register_open(HeifImageFile.format, _CheckedHeifImageFile, accept)


def has_damaged_text(file: BinaryIO) -> bool:
    """True when an item (``infe`` box) has a type, a name or a content type that is no text."""
    meta = _meta(file)
    at = meta.find(b"infe")
    while at >= 0:
        size = int.from_bytes(meta[max(at - 4, 0):at], "big")
        # The number of the item has two bytes, from version 3 on four.
        start = at + 4 + 4 + (4 if meta[at + 4:at + 5] >= b"\3" else 2) + 2
        try:
            meta[start:start + 4].decode()
            meta[start + 4:at - 4 + size].decode()
        except UnicodeDecodeError:
            return True
        at = meta.find(b"infe", at + 4)
    return False


def _meta(file: BinaryIO) -> bytes:
    """The box at the top of the file that lists its items."""
    while len(head := file.read(8)) == 8:
        size, kind = struct.unpack(">I4s", head)
        taken = 8
        if size == 1:
            size, taken = int.from_bytes(file.read(8), "big"), 16
        if kind == b"meta":
            return file.read(min(size - taken, _META_BYTES_MAX) if size > taken else _META_BYTES_MAX)
        if size < taken:
            break
        file.seek(size - taken, 1)
    return b""
