"""A fingerprint of everything in a picture file except its metadata.

Two files with the same fingerprint are copies of one picture, even when a tool
rewrote the date, the place or the keywords of one of them. Auto-select reads it
to decide that a file may go (``core.services.auto_select``), so the rule here is
the safe way round: a short list names the metadata that MAY differ, and every
other byte of the file counts. Colour profiles, bit depth, RAW rendering tags, a
second picture, the HDR layer and bytes this reader does not know are all in it,
without being named. What only hangs on a picture counts one way: the file without it
may go for the one that has it, never the other way round. That is the maker note (in a
TIFF or RAW it counts both ways), and in a JPEG what a phone or an editor put after the picture (the HDR layer, a motion clip,
a depth map) with the segments that point to it. An app that hands out a photo often
passes the compressed picture on as it is and drops these.

It is taken in the hash pass from bytes already in memory. Nothing is decoded and
no file is read twice. ``None`` (a damaged file, an unknown format) matches
nothing. What must not be lost of the metadata comes with it: the dates and places
(:mod:`scanner.facts`) and what people wrote (:mod:`scanner.written`).
"""
from __future__ import annotations

import hashlib
import re
import struct
from collections import deque
from collections.abc import Iterator
from itertools import chain
from xml.etree import ElementTree

from PIL import Image

from scanner.facts import (
    EXIF_DATES,
    EXIF_PLACE,
    FACTS_MAX,
    Fact,
    Fingerprint,
    date_facts,
    exif_facts,
    fingerprint,
    iptc_facts,
    iptc_fields,
    raw_exif,
    xmp_facts,
)
from scanner.written import (
    EXIF_WRITTEN,
    comment_written,
    exif_field,
    exif_written,
    iptc_written,
    png_written,
    xmp_written,
)

# A piece of the picture, or under the name ``_FACT`` something the metadata says.
Part = tuple[str, "memoryview | bytes | Fact"]
_FACT = "a fact"

# --- What may differ -------------------------------------------------------

# XMP properties of these vocabularies are no part of the picture: titles, keywords, dates,
# people and their faces, ratings, places and copies of EXIF fields. All others count:
# Lightroom keeps its edits in XMP, phones the place of a motion clip, and how the
# HDR layer or the depth map is applied.
_XMP_METADATA = frozenset({
    "http://purl.org/dc/elements/1.1/",
    "http://ns.adobe.com/xap/1.0/",
    "http://ns.adobe.com/xap/1.0/mm/",
    "http://ns.adobe.com/xap/1.0/rights/",
    "http://ns.adobe.com/photoshop/1.0/",
    "http://ns.adobe.com/exif/1.0/",
    "http://ns.adobe.com/exif/1.0/aux/",
    "http://cipa.jp/exif/1.0/",
    "http://ns.adobe.com/tiff/1.0/",
    "http://ns.adobe.com/lightroom/1.0/",
    "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/",
    "http://iptc.org/std/Iptc4xmpExt/2008-02-29/",
    "http://ns.microsoft.com/photo/1.0/",
    "http://ns.microsoft.com/photo/1.0",
    "http://www.digikam.org/ns/1.0/",
    "http://www.metadataworkinggroup.com/schemas/regions/",
})
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_XMP_ROOTS = ((b"<x:xmpmeta", b"</x:xmpmeta>"), (b"<rdf:RDF", b"</rdf:RDF>"))
# Real packets have some kilobytes. Reading a damaged one must not cost gigabytes.
_XMP_BYTES_MAX = 1 << 20
_XMP_LONG_NAME = re.compile(rb"""xmlns[^=<>]{0,99}=\s{0,9}["'][^"'<>]{512}""")
XMP_WRAPPER = re.compile(rb"<\?xpacket[^<>]*\?>|\xef\xbb\xbf|[\s\0]+")
# Photoshop's block: IPTC text, its checksum and the print resolution. Clipping
# paths and layers live there too, and count.
_IPTC = 0x0404
_PHOTOSHOP_METADATA = frozenset({_IPTC, 0x0425, 0x03ED})

_JPEG_COMMENT = 0xFE
# In picture data FF 00 is a value and FF D0 to D7 a restart: neither ends anything.
_JPEG_MARKER = re.compile(rb"\xff([^\x00\x01\xd0-\xd7\xff])", re.DOTALL)
_JPEG_EXIF = (0xE1, b"Exif\0\0")
_JPEG_XMP = (0xE1, b"http://ns.adobe.com/xap/1.0/\0")
_JPEG_PHOTOSHOP = (0xED, b"Photoshop 3.0\0")
# The list of the pictures behind the first one, and the values for the HDR layer there.
_JPEG_ATTACHED = ((0xE2, b"MPF\0"), (0xE2, b"urn:iso:std:iso:ts:21496"))
# How the values are packed: the frame, its tables, and the restart interval.
_JPEG_PACKING = frozenset({"picture", *(f"segment {marker:x}" for marker in (0xC0, 0xC1, 0xC2, 0xC4, 0xDB, 0xDD))})
_PNG_TEXTS = (b"tEXt", b"zTXt", b"iTXt")
# The keywords of the PNG standard. A program may keep a whole document under its own.
_PNG_KEYWORDS = frozenset({
    b"Title", b"Author", b"Description", b"Copyright", b"Creation Time", b"Software", b"Disclaimer", b"Warning",
    b"Source", b"Comment",
})
_PNG_XMP = b"XML:com.adobe.xmp"
_PNG_DATE = b"Creation Time"
# A small text may unpack to a large one, and a file may hold thousands.
_PNG_UNPACKED_MAX = 50
# Only the first EXIF block is read. What another one says is then not known: the file that
# stays must hold the same one, also when only the pictures are compared.
_UNREAD_EXIF = "second EXIF"
# TIFF-based RAW: description, software, dates, people, IPTC, ratings, the
# Windows XP* fields, the original file name, comments and time zones.
_TIFF_METADATA = frozenset({
    270, 305, 306, 315, 316, 18246, 18249, 33432, 33723,
    36867, 36868, 36880, 36881, 36882, 37510, 37520, 37521, 37522,
    40091, 40092, 40093, 40094, 40095, 42016, 50827, 50971,
})
_TIFF_EXIF, _TIFF_GPS = 34665, 34853
_TIFF_GPS_FIELDS = range(32)
_TIFF_XMP = 700
_TIFF_IPTC = 33723
_TIFF_PHOTOSHOP = 34377

# --- TIFF layout -----------------------------------------------------------

_TIFF_SIZES = {
    1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8,
}
# Tags that hold file positions: the data there counts, not the position.
_TIFF_IMAGES = {273: 279, 324: 325, 513: 514}
_TIFF_POSITIONS = {3: "H", 4: "I", 13: "I"}
_INTEROP, _INTEROP_INDEX = 40965, 1
_TIFF_DIRECTORIES = (330, _TIFF_EXIF, _INTEROP, _TIFF_GPS)
# Apple's maker note is a directory of its own, with positions counted from its
# start. A tool that rewrites the file may store the same fields in another order.
_MAKER_NOTE = 37500
# EXIF ColorSpace, and the mark of a plain sRGB file beside the one of Adobe RGB.
_COLOUR_SPACE, _SRGB, _SRGB_FILE = 0xA001, 1, "R98"
_APPLE_NOTE = b"Apple iOS\0\0\x01MM"
# What is read of a picture's EXIF block, by the directory it stands in; 0 is the first.
_ORIENTATION = 0x0112
_LOOKED_UP = {
    0: EXIF_DATES | {_ORIENTATION, _TIFF_EXIF, _TIFF_GPS},
    _TIFF_EXIF: EXIF_DATES | {_MAKER_NOTE, _COLOUR_SPACE, _INTEROP},
    _TIFF_GPS: EXIF_PLACE,
    _INTEROP: frozenset({_INTEROP_INDEX}),
}
_THUMBNAIL_NEVER = EXIF_DATES | {_TIFF_EXIF, _TIFF_GPS}
# Apple writes this between the header and the first directory; a tool drops it.
_APPLE_SIGNATURE = b"APPLEDNG\0\0"


def picture_digest(data: bytes, opened: Image.Image | None = None) -> Fingerprint | None:
    """Fingerprint the file ``data``; ``None`` when it cannot be read with
    certainty. ``opened`` is the same file opened by Pillow, for the two EXIF
    fields that change how a picture looks and for its date and place; a RAW keeps
    those in its own tags."""
    try:
        digest = hashlib.sha256()
        facts: set[Fact] = set()
        # Overlapping pieces could make a small damaged file cost minutes.
        budget = 2 * len(data) + (1 << 16)
        # The date and place come last: Pillow copies each field of a RAW, so the
        # pieces must be known not to overlap.
        for name, part in chain(_shown_as(opened), _parts(data), _exif_facts(data, opened)):
            if name == _FACT:
                facts.add(part)
                if len(facts) > FACTS_MAX:
                    raise ValueError("too many facts")
                continue
            budget -= len(part) + 32
            if budget < 0:
                raise ValueError("pieces overlap")
            digest.update(f"{name} {len(part)}\n".encode())
            digest.update(part)
        return fingerprint(digest.digest(), facts)
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        # Deliberately broad, as for the thumbnail. The fingerprint is an extra: a
        # damaged file keeps its hashes, and without one it stays for the user.
        return None


def beside_the_jpeg(data: bytes, opened: Image.Image) -> frozenset[tuple[str, bytes]]:
    """What counts in the fingerprint of a JPEG besides the picture itself: the colour
    profile, how it is shown, the mark of a 360 degree photo, edits kept in XMP, any part
    this reader does not know. The facts are left out. Raises on a damaged file."""
    found = set()
    for name, part in chain(_shown_as(opened), _parts(data)):
        if name == "picture" and bytes(part).find(b"\xff\xd9") != len(part) - 2:
            raise ValueError("no certain end")  # what hangs behind it is then no fact
        if name != _FACT and name not in _JPEG_PACKING and not (name == "segment e0" and part[4:9] == b"JFIF\0"):
            found.add((name, bytes(part)))
    return frozenset(found)


def _exif_facts(data: bytes, opened: Image.Image | None) -> Iterator[Part]:
    """The date and place in the EXIF block. Pillow answers a second ``getexif()`` of
    a damaged block with an empty one, so it is read anew here."""
    if data[:4] in (b"II*\0", b"MM\0*"):
        exif = raw_exif(data)  # the other fields of a RAW are read one by one
        _check_all_read(data, exif, {_TIFF_EXIF: EXIF_DATES, _TIFF_GPS: EXIF_PLACE})
    elif opened is not None and opened.info.get("exif"):
        block = opened.info["exif"]
        while block.startswith(b"Exif\0\0"):  # Pillow takes off each one too
            block = block[6:]
        exif = raw_exif(block)
        _check_all_read(block, exif, _LOOKED_UP)
        for fact in exif_written(block):
            yield _FACT, fact
    else:
        return
    for fact in exif_facts(exif):
        yield _FACT, fact


def _check_all_read(block: bytes, exif: Image.Exif, looked_up: dict[int, frozenset[int]]) -> None:
    """Raise when a directory lists a field that is looked up and Pillow did not read it,
    or lists it twice: what is lost with the file is then not known. Pillow says nothing of a
    damaged field, and a date, a colour space or a whole directory would seem not to be
    there. Up to 13.0 it leaves out that field and all behind it, later it shows that one as
    empty. Here nothing behind a damaged field counts as read, with any version. The key 0 is
    the first directory, any other one the field that points to it."""
    order = "<" if block[:2] == b"II" else ">"
    for directory, tags in looked_up.items():
        if directory == 0:
            at, fields = struct.unpack_from(order + "I", block, 4)[0], exif
            # The next one describes the thumbnail. Pillow does not read it.
            after = at + 2 + 12 * len(_listed(block, at))
            thumbnail = int.from_bytes(block[after:after + 4], "little" if order == "<" else "big")
            if thumbnail and not _THUMBNAIL_NEVER.isdisjoint(_listed(block, thumbnail)):
                raise ValueError("a second EXIF block")
        else:
            at = (exif.get_ifd(_TIFF_EXIF) if directory == _INTEROP else exif).get(directory)
            if at is None:
                continue
            fields = exif.get_ifd(directory)
        listed, damaged = _listed(block, at), False
        for number, tag in enumerate(listed):
            kind, count, start = struct.unpack_from(order + "HII", block, at + 4 + 12 * number)
            size = count * _TIFF_SIZES.get(kind, 1)
            apart = size > 4  # the value stands elsewhere in the block
            damaged = damaged or (apart and start + size > len(block))
            if tag not in tags:
                continue
            # A short text may be empty. One that stands apart never is, so Pillow did not read it.
            if damaged or tag not in fields or listed.count(tag) > 1 or (apart and fields[tag] in ("", b"", ())):
                raise ValueError("EXIF cannot be read")


def _listed(block: bytes, at: int) -> list[int]:
    """The tags the EXIF directory at ``at`` says it holds. Pillow leaves out what it
    cannot read, without a word; a phone with its location off writes an empty one."""
    order = "<" if block[:2] == b"II" else ">"
    number = struct.unpack_from(order + "H", block, at)[0]
    return [struct.unpack_from(order + "H", block, at + 2 + 12 * n)[0] for n in range(number)]


def _shown_as(opened: Image.Image | None) -> Iterator[Part]:
    """The EXIF orientation, colour space (with the Adobe RGB marker) and maker
    note: metadata by place, look by effect. An iPhone keeps in its maker note how
    the HDR layer is applied. A file that names no colour space is shown as sRGB, so
    it is the same as one that names that. Read before the picture is turned upright,
    which clears the orientation."""
    if opened is None:
        return
    exif = opened.getexif()
    details = exif.get_ifd(0x8769)
    adobe_rgb = exif.get_ifd(_INTEROP).get(_INTEROP_INDEX) if _INTEROP in details else None
    colours = (details.get(_COLOUR_SPACE) or _SRGB, None if adobe_rgb == _SRGB_FILE else adobe_rgb)
    yield "shown as", repr((exif.get(_ORIENTATION, 1), opened.info.get("original_orientation"), *colours)).encode()
    note = details.get(_MAKER_NOTE, b"")
    if note.startswith(_APPLE_NOTE):
        # One piece: the fields together say how the HDR layer is applied.
        fields, room = [], 2 * len(note)
        for name, part in _apple_note_parts(note):
            room -= len(part)
            if room < 0:  # copying them could take gigabytes
                raise ValueError("pieces overlap")
            fields.append((name, bytes(part)))
        note = repr(fields).encode()
    if note:
        yield _attached("note", note)


def _attached(what: str, data: bytes | memoryview) -> Part:
    """Something beside the picture that the file that stays must hold too."""
    return _FACT, ("text", f"{what}: {hashlib.sha256(data).hexdigest()}")


def _xmp_properties(packet: bytes) -> Iterator[tuple[tuple[str, ...], str]]:
    """``(path of the property, value)`` of everything in an XMP packet."""
    if len(packet) > _XMP_BYTES_MAX or _XMP_LONG_NAME.search(packet):
        raise ValueError("XMP too large")
    if not XMP_WRAPPER.sub(b"", packet):
        return
    opening, closing = next(root for root in _XMP_ROOTS if root[0] in packet)
    start, end = packet.index(opening), packet.rindex(closing) + len(closing)
    if XMP_WRAPPER.sub(b"", packet[:start] + packet[end:]):
        raise ValueError("unknown XMP packet")
    root = ElementTree.fromstring(packet[start:end])
    rdf = [root] if root.tag == _RDF + "RDF" else list(root)
    if len(rdf) != 1 or rdf[0].tag != _RDF + "RDF":
        raise ValueError("unknown XMP packet")
    room = 4 * _XMP_BYTES_MAX
    for path, value in _xmp_values(rdf[0], ()):
        room -= sum(map(len, path)) + len(value)
        if room < 0:
            raise ValueError("XMP too large")
        yield path, value


def _xmp_part(packet: bytes) -> Iterator[Part]:
    """The properties of an XMP packet that are not plain metadata, in one order
    and one spelling: a tool that rewrites the packet may change both."""
    properties = list(_xmp_properties(packet))
    for fact in xmp_written(properties):
        yield _FACT, fact
    for path, value in properties:
        if path and path[0].partition("}")[0][1:] in _XMP_METADATA:
            for fact in xmp_facts(path, value):
                yield _FACT, fact
    if kept := sorted(_unknown(properties)):
        yield "xmp", repr(kept).encode()


def _unknown(properties: list[tuple[tuple[str, ...], str]]) -> Iterator[tuple[tuple[str, ...], str]]:
    return (entry for entry in properties if not entry[0] or entry[0][0].partition("}")[0][1:] not in _XMP_METADATA)


def xmp_unknown(packet: bytes) -> Iterator[tuple[tuple[str, ...], str]]:
    """The properties, each with its value, that are not plain metadata."""
    return _unknown(list(_xmp_properties(packet)))


def xmp_all_facts(packet: bytes) -> Iterator[Fact]:
    """Those of an XMP text of which nothing else counts, so all of its names do."""
    properties = list(_xmp_properties(packet))
    yield from (fact for path, value in properties if path for fact in xmp_facts(path, value))
    yield from xmp_written(properties)


def _iptc_part(block: bytes) -> Iterator[Part]:
    for fact in chain(iptc_facts(block), iptc_written(iptc_fields(block))):
        yield _FACT, fact


def _xmp_values(element: ElementTree.Element, path: tuple[str, ...]) -> Iterator[tuple[tuple[str, ...], str]]:
    """``(path of the property, value)`` of everything below ``element``. The two
    spellings of a property, attribute and element, give the same result."""
    for name, value in element.attrib.items():
        if name not in (_RDF + "about", _RDF + "parseType"):
            yield (*path, name), value
    text = (element.text or "").strip()
    if text or not (len(element) or element.attrib):
        yield path, text
    for number, child in enumerate(element):
        if (child.tail or "").strip():
            raise ValueError("text between properties")
        if child.tag == _RDF + "Description":
            yield from _xmp_values(child, path)
        else:
            name = f"{child.tag} {number}" if child.tag == _RDF + "li" else child.tag
            yield from _xmp_values(child, (*path, name))


def _photoshop_parts(block: bytes) -> Iterator[Part]:
    """The resources of a Photoshop block that are not plain metadata."""
    at, end = 0, len(block.rstrip(b"\0"))
    while at < end:
        name = 1 + block[at + 6]
        body = at + 6 + name + name % 2 + 4
        size = int.from_bytes(block[body - 4:body], "big")
        if block[at:at + 4] != b"8BIM" or body + size > len(block):
            raise ValueError("not a Photoshop block")
        number = int.from_bytes(block[at + 4:at + 6], "big")
        if number == _IPTC:
            yield from _iptc_part(block[body:body + size])
        elif number not in _PHOTOSHOP_METADATA:
            yield "photoshop", block[at:body + size]
        at = body + size + size % 2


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
    at, exif_read = 2, False
    while data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:  # fill byte before a marker
            at += 1
            continue
        if marker == 0xDA:
            end = _jpeg_end(data, at)
            yield "picture", view[at:end]
            # Zeros at the very end are padding.
            if more := view[end:len(data.rstrip(b"\0"))]:
                yield _attached("after the picture", more)
            return
        after = at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        kind = next(
            (known for known in (_JPEG_EXIF, _JPEG_XMP, _JPEG_PHOTOSHOP)
             if marker == known[0] and data.startswith(known[1], at + 4)), None,
        )
        if kind == _JPEG_XMP:
            yield from _xmp_part(data[at + 4 + len(kind[1]):after])
        elif kind == _JPEG_PHOTOSHOP:
            yield from _photoshop_parts(data[at + 4 + len(kind[1]):after])
        elif kind == _JPEG_EXIF and not exif_read:
            exif_read = True
        elif any(marker == known[0] and data.startswith(known[1], at + 4) for known in _JPEG_ATTACHED):
            yield _attached("segment", view[at:after])
        elif marker == _JPEG_COMMENT:
            for fact in comment_written(data[at + 4:after]):
                yield _FACT, fact
        else:
            if kind == _JPEG_EXIF:
                yield _attached(_UNREAD_EXIF, view[at:after])
            yield f"segment {marker:x}", view[at:after]
        at = after
    raise ValueError("no picture data")


def _jpeg_end(data: bytes, at: int) -> int:
    """Where the picture whose first scan starts at ``at`` ends. It may come in several
    scans, with tables between them. A damaged one has no certain end: then the rest of
    the file counts as the picture."""
    start = at
    while found := _JPEG_MARKER.search(data, at):
        if found[1] == b"\xd9":
            return found.end()
        length = int.from_bytes(data[found.end():found.end() + 2], "big")
        if length < 2:
            break
        at = found.end() + length
    if data.find(b"\xff\xd9", start) < 0:
        raise ValueError("cut off")
    return len(data.rstrip(b"\0"))


def _png_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    at, exif_read, texts = 8, b"", 0
    while True:
        size, kind = struct.unpack_from(">I4s", data, at)
        after = at + 12 + size
        if after > len(data):
            raise ValueError("cut off")
        if kind in _PNG_TEXTS:
            body = data[at + 8:after - 4]
            keyword, _, rest = body.partition(b"\0")
            if keyword == _PNG_XMP and rest[:1] == b"\0":  # not compressed
                yield from _xmp_part(rest[2:].split(b"\0", 2)[2])
            elif keyword == _PNG_DATE:
                # Only the plain spelling is read; another one must then be equal.
                for fact in date_facts(rest) if kind == b"tEXt" else [("text", body.hex())]:
                    yield _FACT, fact
            else:
                texts += 1
                for fact in png_written(kind, keyword, rest, unpack=texts <= _PNG_UNPACKED_MAX):
                    yield _FACT, fact
                if keyword not in _PNG_KEYWORDS:
                    yield kind.hex(), body
        elif kind == b"eXIf" and not exif_read:
            exif_read = view[at + 8:after - 4]
        elif kind != b"tIME":
            if kind == b"eXIf":  # Pillow reads one of them, and not in every version the same
                yield _attached(_UNREAD_EXIF, exif_read)
                yield _attached(_UNREAD_EXIF, view[at + 8:after - 4])
            yield kind.hex(), view[at + 8:after - 4]
        at = after
        if kind == b"IEND":
            yield "after", view[at:]
            return


def _webp_parts(data: bytes, view: memoryview) -> Iterator[Part]:
    end = 8 + int.from_bytes(data[4:8], "little")
    if end > len(data):
        raise ValueError("cut off")
    at, exif_shown = 12, False
    while at + 8 <= end:
        kind, size = struct.unpack_from("<4sI", data, at)
        body = view[at + 8:at + 8 + size]
        if at + 8 + size > end:
            raise ValueError("cut off")
        if kind == b"VP8X":  # its first byte also says whether EXIF and XMP follow
            exif_shown = bool(body[0] & 0x08)
            yield kind.hex(), bytes((body[0] & ~0x0C,)) + bytes(body[1:])
        elif kind == b"XMP ":
            yield from _xmp_part(bytes(body))
        elif kind == b"EXIF" and exif_shown:  # Pillow reads the first, and only then
            exif_shown = False
        else:
            if kind == b"EXIF":
                yield _attached(_UNREAD_EXIF, body)
            yield kind.hex(), body
        at += 8 + size + size % 2
    yield "after", view[min(at, end):]


def _unread(view: memoryview, spans: list[tuple[int, int]]) -> Iterator[Part]:
    """The bytes no part of the reader has claimed. They count too: nobody knows
    what they are."""
    at = 0
    for start, end in sorted(set(spans)):
        if start < at:
            raise ValueError("pieces overlap")
        if start > at and any(view[at:start]):
            yield "unread", view[at:start]
        at = end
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
        # iOS ends some maker notes with a field that holds a number and nothing else. A
        # tool that writes the date anew leaves it out.
        if not any(data[entry + 2:entry + 12]):
            continue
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
    todo = deque([(first, True)])
    seen: set[int] = set()
    once: set[int] = set()
    room = len(data)  # each text once: they could all name the same bytes
    yield "tiff", view[:4]
    while todo:
        offset, counts = todo.popleft()
        if not offset or offset in seen:
            continue
        seen.add(offset)
        end, fields = _tiff_entries(data, order, offset)
        if len({field[0] for field in fields}) < len(fields):
            raise ValueError("a tag twice")
        spans.append((offset, end))
        numbers: dict[int, tuple[int, ...]] = {}
        for tag, kind, count, start, size in fields:
            if size > 4:
                spans.append((start, start + size))
            if tag in _TIFF_DIRECTORIES or tag in _TIFF_IMAGES or tag in _TIFF_IMAGES.values():
                numbers[tag] = struct.unpack_from(f"{order}{count}{_TIFF_POSITIONS[kind]}", data, start)
        for tag, kind, _, start, size in fields:
            if tag in EXIF_WRITTEN:
                for fact in exif_field(tag, kind, data[start:start + size], order):
                    yield _FACT, fact
            if tag in (_TIFF_XMP, _TIFF_PHOTOSHOP) or tag in _TIFF_METADATA or tag in EXIF_WRITTEN or (not counts and tag in _TIFF_GPS_FIELDS):
                room -= size
                if room < 0:
                    raise ValueError("pieces overlap")
            if tag in (_TIFF_EXIF, _TIFF_GPS):
                if tag in once:
                    raise ValueError("a second EXIF block")  # only the first is read
                once.add(tag)
            if tag in _TIFF_DIRECTORIES:
                todo += [(target, counts and tag != _TIFF_GPS) for target in numbers[tag]]
            elif tag in _TIFF_IMAGES:
                for at, length in zip(numbers[tag], numbers[_TIFF_IMAGES[tag]], strict=True):
                    spans.append((at, at + length))
                    yield f"image {tag}", view[at:at + length]
            elif tag == _TIFF_XMP:
                yield from _xmp_part(data[start:start + size])
            elif tag == _TIFF_PHOTOSHOP:
                yield from _photoshop_parts(data[start:start + size])
            elif tag in EXIF_DATES:
                for fact in date_facts(data[start:start + size]):
                    yield _FACT, fact
            elif tag == _TIFF_IPTC and counts:
                yield from _iptc_part(data[start:start + size])
            elif tag == _MAKER_NOTE and data.startswith(_APPLE_NOTE, start):
                yield from _apple_note_parts(data[start:start + size])
            elif tag not in (_TIFF_METADATA if counts else _TIFF_GPS_FIELDS):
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
        elif kind in (b"free", b"skip"):  # left to _unread: empty unless it holds something
            spans.append((start, body))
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
        if kind in (b"free", b"skip"):
            if any(view[body:after]):
                yield kind.hex(), view[body:after]
        elif kind in inner:
            raise ValueError("a box twice")
        elif kind not in (b"iinf", b"iloc", b"iref"):
            yield kind.hex(), view[start:after]
        inner[kind] = (body, after)
    body, after = inner[b"iinf"]
    first = body + (6 if data[body] == 0 else 8)
    items, metadata, xmp = {}, set(), set()
    for _, _, info, info_end in _boxes(data, first, after):
        item, kind = struct.unpack_from(">HxxI" if data[info] == 2 else ">IxxI", data, info + 4)
        if data[info] not in (2, 3):
            raise ValueError("unknown item entry")
        if item in items:
            raise ValueError("an item twice")
        items[item] = view[info:info_end]
        if kind == int.from_bytes(b"Exif", "big") and metadata <= xmp:  # only the first is read
            metadata.add(item)
        elif kind == int.from_bytes(b"mime", "big") and b"\0application/rdf+xml\0" in data[info:info_end]:
            metadata.add(item)
            xmp.add(item)
    places, room = _heif_places(data, *inner[b"iloc"]), len(data)
    for item, info in sorted(items.items()):
        in_file, pieces = places.pop(item, (False, []))
        if in_file:
            spans += [(start, start + size) for start, size in pieces]
        if item in xmp:
            if not in_file:
                raise ValueError("XMP outside the file data")
            size = sum(size for _, size in pieces)
            room -= size
            if size > _XMP_BYTES_MAX or room < 0:
                raise ValueError("XMP too large")
            yield from _xmp_part(b"".join(data[start:start + size] for start, size in pieces))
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
        if item in places:
            raise ValueError("an item twice")
        places[item] = (method == 0, pieces)
    if at != end:
        raise ValueError("bytes after the last place")
    return places
