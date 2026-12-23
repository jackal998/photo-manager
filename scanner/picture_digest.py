"""A fingerprint of everything in a picture file except its metadata.

Two files with the same fingerprint are copies of one picture, even when a tool
rewrote the date, the place or the keywords of one of them. Auto-select reads it
to decide that a file may go (``core.services.auto_select``), so the rule here is
the safe way round: a short list names the metadata that MAY differ, and every
other byte of the file counts. Colour profiles, bit depth, RAW rendering tags, a
second picture, the HDR layer, a motion clip after the picture and bytes this
reader does not know are all in it, without being named.

It is taken in the hash pass from bytes already in memory. Nothing is decoded and
no file is read twice. ``None`` (a damaged file, an unknown format) matches
nothing.
"""
from __future__ import annotations

import hashlib
import struct
from collections.abc import Iterator

from PIL import Image

Part = tuple[str, "memoryview | bytes"]

# --- What may differ -------------------------------------------------------

# JPEG: comments, EXIF, XMP and the Photoshop/IPTC block. Extended XMP is not
# here: phones keep a depth map or a second picture in it.
_JPEG_COMMENT = 0xFE
_JPEG_METADATA = (
    (0xE1, b"Exif\0\0"),
    (0xE1, b"http://ns.adobe.com/xap/1.0/\0"),
    (0xED, b"Photoshop 3.0\0"),
)
_PNG_METADATA = (b"tEXt", b"zTXt", b"iTXt", b"tIME", b"eXIf")
_WEBP_METADATA = (b"EXIF", b"XMP ")
# TIFF-based RAW: description, software, dates, people, XMP, IPTC, ratings, the
# Windows XP* fields, the original file name, comments and time zones.
_TIFF_METADATA = frozenset({
    270, 305, 306, 315, 316, 700, 18246, 18249, 33432, 33723, 34377,
    36867, 36868, 36880, 36881, 36882, 37510, 37520, 37521, 37522,
    40091, 40092, 40093, 40094, 40095, 42016, 50827, 50971,
})
_TIFF_GPS = 34853

# --- TIFF layout -----------------------------------------------------------

_TIFF_SIZES = {
    1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8,
}
# Tags that hold file positions: the data there counts, not the position.
_TIFF_IMAGES = {273: 279, 324: 325, 513: 514}
_TIFF_DIRECTORIES = (330, 34665, 40965, _TIFF_GPS)
# Apple's maker note is a directory of its own, with positions counted from its
# start. A tool that rewrites the file may store the same fields in another order.
_MAKER_NOTE = 37500
_APPLE_NOTE = b"Apple iOS\0\0\x01MM"
# Apple writes this between the header and the first directory; a tool drops it.
_APPLE_SIGNATURE = b"APPLEDNG\0\0"


def picture_digest(data: bytes, opened: Image.Image | None = None) -> bytes | None:
    """Fingerprint the file ``data``; ``None`` when it cannot be read with
    certainty. ``opened`` is the same file opened by Pillow, for the two EXIF
    fields that change how a picture looks; a RAW keeps those in its own tags."""
    try:
        digest = hashlib.sha256()
        for name, part in (*_shown_as(opened), *_parts(data)):
            digest.update(f"{name} {len(part)}\n".encode())
            digest.update(part)
        return digest.digest()
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        # Deliberately broad, as for the thumbnail. The fingerprint is an extra: a
        # damaged file keeps its hashes, and without one it stays for the user.
        return None


def _shown_as(opened: Image.Image | None) -> Iterator[Part]:
    """The EXIF orientation and colour space: metadata by place, look by effect.
    Read before the picture is turned upright, which clears the first."""
    if opened is None:
        return
    exif = opened.getexif()
    look = (exif.get(0x0112, 1), opened.info.get("original_orientation"), exif.get_ifd(0x8769).get(0xA001))
    yield "shown as", repr(look).encode()


def _parts(data: bytes) -> Iterator[Part]:
    """Every byte of the file that is not known metadata, piece by piece."""
    view = memoryview(data)
    if data[:2] == b"\xff\xd8":
        return _jpeg_parts(data, view)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return _png_parts(data, view)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_parts(data, view)
    if data[:4] in (b"II*\0", b"MM\0*"):
        return _tiff_parts(data, view)
    if data[4:8] == b"ftyp":
        return _heif_parts(data, view)
    raise ValueError("unknown format")


def _jpeg_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    at = 2
    while data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:  # fill byte before a marker
            at += 1
            continue
        if marker == 0xDA:
            # The picture data, and whatever a phone or an editor put after it.
            if data.find(b"\xff\xd9", at) < 0:
                raise ValueError("cut off")
            # Zeros at the very end are padding.
            yield "picture", view[at:len(data.rstrip(b"\0"))]
            return
        after = at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        body = data[at + 4:at + 40]
        if marker != _JPEG_COMMENT and not any(
            marker == kind and body.startswith(start) for kind, start in _JPEG_METADATA
        ):
            yield f"segment {marker:x}", view[at:after]
        at = after
    raise ValueError("no picture data")


def _png_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    at = 8
    while True:
        size, kind = struct.unpack_from(">I4s", data, at)
        after = at + 12 + size
        if after > len(data):
            raise ValueError("cut off")
        if kind not in _PNG_METADATA:
            yield kind.hex(), view[at + 8:after - 4]
        at = after
        if kind == b"IEND":
            yield "after", view[at:]
            return


def _webp_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    end = 8 + int.from_bytes(data[4:8], "little")
    if end > len(data):
        raise ValueError("cut off")
    at = 12
    while at + 8 <= end:
        kind, size = struct.unpack_from("<4sI", data, at)
        body = view[at + 8:at + 8 + size]
        if kind == b"VP8X":  # its first byte also says whether EXIF and XMP follow
            yield kind.hex(), bytes((body[0] & ~0x0C,)) + bytes(body[1:])
        elif kind not in _WEBP_METADATA:
            yield kind.hex(), body
        at += 8 + size + size % 2
    yield "after", view[end:]


def _unread(view: memoryview, spans: list[tuple[int, int]]) -> Iterator[Part]:
    """The bytes no part of the reader has claimed. They count too: nobody knows
    what they are."""
    at = 0
    for start, end in sorted(spans):
        if start > at and any(view[at:start]):
            yield "unread", view[at:start]
        at = max(at, end)
    if at > len(view):
        raise ValueError("cut off")
    if any(view[at:]):
        yield "unread", view[at:]


def _tiff_entries(data: bytes, order: str, at: int) -> tuple[int, list[tuple[int, int, int, int, int]]]:
    """The end of the directory at ``at`` and its fields:
    ``(tag, kind, count, start of the value, size of the value)``."""
    fields = []
    number = struct.unpack_from(order + "H", data, at)[0]
    for entry in range(at + 2, at + 2 + number * 12, 12):
        tag, kind, count = struct.unpack_from(order + "HHI", data, entry)
        size = _TIFF_SIZES[kind] * count
        start = entry + 8 if size <= 4 else struct.unpack_from(order + "I", data, entry + 8)[0]
        if start + size > len(data):
            raise ValueError("cut off")
        fields.append((tag, kind, count, start, size))
    return at + 2 + number * 12 + 4, fields


def _tiff_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    order = "<" if data[:2] == b"II" else ">"
    first = struct.unpack_from(order + "I", data, 4)[0]
    spans = [(0, 8)]
    if data.startswith(_APPLE_SIGNATURE, 8):
        spans.append((8, 8 + len(_APPLE_SIGNATURE)))
    todo = [(first, True)]
    seen: set[int] = set()
    yield "tiff", view[:4]
    while todo:
        offset, counts = todo.pop(0)
        if not offset or offset in seen:
            continue
        seen.add(offset)
        end, fields = _tiff_entries(data, order, offset)
        spans.append((offset, end))
        numbers: dict[int, tuple[int, ...]] = {}
        for tag, kind, count, start, size in fields:
            if size > 4:
                spans.append((start, start + size))
            if tag in _TIFF_DIRECTORIES or tag in _TIFF_IMAGES or tag in _TIFF_IMAGES.values():
                numbers[tag] = struct.unpack_from(f"{order}{count}{'H' if kind == 3 else 'I'}", data, start)
        for tag, kind, _, start, size in fields:
            if tag in _TIFF_DIRECTORIES:
                todo += [(target, counts and tag != _TIFF_GPS) for target in numbers[tag]]
            elif tag in _TIFF_IMAGES:
                for at, length in zip(numbers[tag], numbers[_TIFF_IMAGES[tag]], strict=True):
                    spans.append((at, at + length))
                    yield f"image {tag}", view[at:at + length]
            elif counts and tag == _MAKER_NOTE and data.startswith(_APPLE_NOTE, start):
                yield from _apple_note_parts(data[start:start + size])
            elif counts and tag not in _TIFF_METADATA:
                yield f"tag {tag} {kind}", view[start:start + size]
        todo.append((struct.unpack_from(order + "I", data, end - 4)[0], counts))
    yield from _unread(view, spans)


def _apple_note_parts(note: bytes) -> Iterator[Part]:
    view = memoryview(note)
    at = len(_APPLE_NOTE)
    end, fields = _tiff_entries(note, ">", at)
    spans = [(0, end)]
    for tag, kind, _, start, size in fields:
        if size > 4:
            spans.append((start, start + size))
        yield f"note {tag} {kind}", view[start:start + size]
    yield from _unread(view, spans)


def _boxes(data: bytes, at: int, end: int) -> Iterator[tuple[bytes, int, int, int]]:
    """``(type, start, body start, end)`` of each ISO media box in a range."""
    while at + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, at)
        body = at + 8
        if size == 1:
            size, body = struct.unpack_from(">Q", data, at + 8)[0], at + 16
        after = end if size == 0 else at + size
        if after > end or after < body:
            raise ValueError("cut off")
        yield kind, at, body, after
        at = after


def _heif_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    spans: list[tuple[int, int]] = []
    found = False
    for kind, start, body, end in _boxes(data, 0, len(data)):
        if kind == b"mdat":
            spans.append((start, body))
        elif kind in (b"free", b"skip"):
            spans.append((start, end))
        elif kind == b"meta" and not found:
            found = True
            spans.append((start, end))
            yield from _heif_items(data, view, body + 4, end, spans)
        else:
            spans.append((start, end))
            yield kind.hex(), view[start:end]
    if not found:
        raise ValueError("no picture items")
    yield from _unread(view, spans)


def _heif_items(
    data: bytes, view: memoryview, at: int, end: int, spans: list[tuple[int, int]]
) -> Iterator[Part]:
    """The items of a HEIF file (tiles, HDR layer, depth map, preview) and their
    properties. Only the EXIF and XMP items may differ."""
    inner = {}
    for kind, start, body, after in _boxes(data, at, end):
        inner[kind] = (body, after)
        if kind not in (b"iinf", b"iloc", b"iref", b"free", b"skip"):
            yield kind.hex(), view[start:after]
    body, after = inner[b"iinf"]
    first = body + (6 if data[body] == 0 else 8)
    items, metadata = {}, set()
    for _, _, info, info_end in _boxes(data, first, after):
        item, kind = struct.unpack_from(">HxxI" if data[info] == 2 else ">IxxI", data, info + 4)
        if data[info] not in (2, 3):
            raise ValueError("unknown item entry")
        items[item] = view[info:info_end]
        if kind == int.from_bytes(b"Exif", "big") or (
            kind == int.from_bytes(b"mime", "big") and b"\0application/rdf+xml\0" in data[info:info_end]
        ):
            metadata.add(item)
    places = _heif_places(data, *inner[b"iloc"])
    for item, info in sorted(items.items()):
        in_file, pieces = places.pop(item, (False, []))
        if in_file:
            spans += [(start, start + size) for start, size in pieces]
        if item in metadata:
            continue
        yield f"item {item}", info
        for start, size in pieces:  # an item inside the meta box: "idat" is hashed whole
            yield "data", view[start:start + size] if in_file else repr((start, size)).encode()
    if places:
        raise ValueError("a place without an item")
    if b"iref" in inner:
        body, after = inner[b"iref"]
        for kind, start, reference, reference_end in _boxes(data, body + 4, after):
            source = struct.unpack_from(">H" if data[body] == 0 else ">I", data, reference)[0]
            if source not in metadata:
                yield kind.hex(), view[start:reference_end]


def _heif_places(data: bytes, at: int, end: int) -> dict[int, tuple[bool, list[tuple[int, int]]]]:
    """Where each item is: ``item -> (in the file rather than in idat, pieces)``."""
    version, sizes = data[at], int.from_bytes(data[at + 4:at + 6], "big")
    offset_size, length_size, base_size, index_size = (sizes >> shift & 15 for shift in (12, 8, 4, 0))
    at += 6

    def number(size: int) -> int:
        nonlocal at
        at += size
        if at > end:
            raise ValueError("cut off")
        return int.from_bytes(data[at - size:at], "big")

    places = {}
    for _ in range(number(4 if version == 2 else 2)):
        item = number(4 if version == 2 else 2)
        method = number(2) & 15 if version else 0
        other_file = number(2)
        base = number(base_size)
        pieces = []
        for _ in range(number(2)):
            number(index_size if version else 0)
            start, size = base + number(offset_size), number(length_size)
            if not size:
                raise ValueError("a piece without a length")
            pieces.append((start, size))
        if method > 1 or other_file:
            raise ValueError("data outside the file")
        places[item] = (method == 0, pieces)
    return places
