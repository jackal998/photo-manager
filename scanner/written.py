"""What people wrote into a file: ratings, labels, titles, captions, comments, keywords,
names and the faces they belong to, who made the picture and who owns it.

Two copies of one picture may differ in these, and a rating is as lost with a deleted copy
as a date is. So they are facts like dates and places (:mod:`scanner.facts`): the file that
stays must hold each of them. What counts is what is said, not the field it is said in: a
caption in EXIF is the same as that caption in IPTC or XMP, and keywords have no order.

A text may also come from a camera or a program. Nothing here tries to tell the two apart,
as every list of such texts would be wrong for somebody: when in doubt, the copy stays.
"""
from __future__ import annotations

import hashlib
import math
import re
import struct
import unicodedata
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator

from scanner.facts import Fact, names_a_date

# The kinds of facts, beside "rating" (stars), "label" and "face".
_WORDS, _KEYWORD, _PERSON, _CREATOR, _RIGHTS = "words", "keyword", "person", "creator", "rights"
_LISTS = frozenset({_KEYWORD, _CREATOR})  # may stand in one text, with ";" between them

# Words in the name of a field, in any vocabulary, that say what people put there. The
# first kind that fits counts: a CopyrightOwner is no creator.
_NAMED = (
    (_RIGHTS, {"copyright", "rights", "credit", "usage", "statement", "marked"}),
    (_CREATOR, {"creator", "author", "authors", "artist", "contributor", "publisher", "director", "producer", "owner"}),
    (_PERSON, {"person", "people", "performer"}),
    (_KEYWORD, {"keyword", "keywords", "subject", "tags", "category", "categories", "genre"}),
    (_WORDS, {"title", "headline", "caption", "captions", "description", "comment", "comments", "notes", "event",
              "information", "displayname", "accessibility"}),
)
# "WM/SharedUserRating", "ImageDescription", "com.apple.quicktime.title": one by one.
_NAME_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")

_LONG = 100
_TEXT_BYTES_MAX = 1 << 16


def _named(names: Iterable[str]) -> set[str]:
    return {word.lower() for name in names for word in _NAME_WORDS.findall(name)}


def _kind(words: set[str]) -> str | None:
    return next((kind for kind, known in _NAMED if words & known), None)


def _said(kind: str, text: str | bytes) -> Iterator[Fact]:
    """``text`` as facts of this kind; nothing for an empty one. A long one is kept as its
    checksum: equal or not is all that is asked."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            text = text.decode("latin-1")
    for part in re.split("[\0;]" if kind in _LISTS else "\0", text):
        words = " ".join(unicodedata.normalize("NFC", part).split())
        if words:
            yield kind, words if len(words) <= _LONG else hashlib.sha256(words.encode("utf-8", "replace")).hexdigest()


def _rating(value: str | float) -> Iterator[Fact]:
    """In stars. Windows also writes it in percent: 1, 25, 50, 75, 99. Zero is none."""
    try:
        stars = float(value)
        if not math.isfinite(stars):
            raise ValueError("no number")
    except ValueError:
        yield from _said("rating", str(value))
        return
    if stars > 5:
        stars = 1.0 + min(4, (stars + 12) // 25)
    if stars:
        yield "rating", stars


# --- EXIF ------------------------------------------------------------------

_RATINGS, _COMMENT = frozenset({18246, 18249}), 37510
# Description, artist, copyright, and the owner a camera was given.
_EXIF_TEXTS = {270: _WORDS, 315: _CREATOR, 33432: _RIGHTS, 42032: _CREATOR}
# What the Explorer writes: title, comment, author, keywords, subject.
_WINDOWS_TEXTS = {40091: _WORDS, 40092: _WORDS, 40093: _CREATOR, 40094: _KEYWORD, 40095: _WORDS}
EXIF_WRITTEN = frozenset({*_RATINGS, _COMMENT, *_EXIF_TEXTS, *_WINDOWS_TEXTS})
_EXIF_DETAILS, _ASCII, _SHORT = 34665, 2, 3


def exif_field(tag: int, kind: int, value: bytes, order: str) -> Iterator[Fact]:
    """From one field of ``EXIF_WRITTEN``. ``order`` is the one of the block: ``<`` or ``>``."""
    if tag in _RATINGS:
        if kind == _ASCII:
            yield from _rating(value.strip(b"\0 ").decode("latin-1") or 0)
        else:
            yield from _rating(int.from_bytes(value[:2] if kind == _SHORT else value[:4], "little" if order == "<" else "big"))
    elif tag in _WINDOWS_TEXTS:
        yield from _said(_WINDOWS_TEXTS[tag], value.decode("utf-16-le", "replace"))
    elif tag in _EXIF_TEXTS:
        yield from _said(_EXIF_TEXTS[tag], value)
    elif value[:8] == b"UNICODE\0":
        yield from _said(_WORDS, _utf16(value[8:], order))
    else:
        yield from _said(_WORDS, value[8:] if value[:8] in (b"ASCII\0\0\0", bytes(8)) else value)


def _utf16(text: bytes, order: str) -> str:
    """Not every program keeps to the byte order of the block. The half that is zero in
    plain letters tells."""
    if text[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return text.decode("utf-16", "replace")
    first, second = text[::2].count(0), text[1::2].count(0)
    big = order == ">" if first == second else first > second
    return text.decode("utf-16-be" if big else "utf-16-le", "replace")


def exif_written(block: bytes) -> Iterator[Fact]:
    """From an EXIF block. Read here byte by byte, as Pillow changes some of these texts and
    leaves out what it cannot read without a word. A text that is cut off is an error."""
    order, room = "<" if block[:2] == b"II" else ">", 2 * len(block)
    todo = [struct.unpack_from(order + "I", block, 4)[0]]
    for directory in todo:
        for at in range(directory + 2, directory + 2 + 12 * struct.unpack_from(order + "H", block, directory)[0], 12):
            tag, kind, count = struct.unpack_from(order + "HHI", block, at)
            if tag == _EXIF_DETAILS and len(todo) == 1:
                todo.append(struct.unpack_from(order + "I", block, at + 8)[0])
            elif tag in EXIF_WRITTEN:
                size = count * {_SHORT: 2, 4: 4, 9: 4}.get(kind, 1)
                start = at + 8 if size <= 4 else struct.unpack_from(order + "I", block, at + 8)[0]
                room -= size  # they could all name the same bytes
                if start + size > len(block) or room < 0:
                    raise ValueError("cut off")
                yield from exif_field(tag, kind, block[start:start + size], order)


# --- IPTC, XMP, comments ---------------------------------------------------

# Title, categories, keywords, author and what he is, headline, credit, copyright,
# contact, caption and its writer. Not the instructions: some services keep a number there.
_IPTC = {
    5: _WORDS, 15: _KEYWORD, 20: _KEYWORD, 25: _KEYWORD, 80: _CREATOR, 85: _CREATOR, 105: _WORDS, 110: _RIGHTS,
    116: _RIGHTS, 118: _CREATOR, 120: _WORDS, 122: _WORDS,
}
# Vocabularies in which such names speak of the camera, the edits or the program.
_NOT_WRITTEN = re.compile(
    r"\{http://ns\.adobe\.com/(xap/1\.0/mm/|camera-raw|exif/1\.0/\}(?!UserComment))|\}CreatorTool$"
)
_MORE_XMP = "}HasExtendedXMP"
_LIST_ENTRY = "rdf-syntax-ns#}li"


def iptc_written(fields: Iterable[tuple[int, bytes]]) -> Iterator[Fact]:
    for number, value in fields:
        if number in _IPTC:
            yield from _said(_IPTC[number], value)


def xmp_written(properties: Iterable[tuple[tuple[str, ...], str]]) -> Iterator[Fact]:
    """From all properties of an XMP packet, in whatever vocabulary."""
    regions: dict[tuple[str, ...], dict[str, str]] = defaultdict(dict)
    for path, value in properties:
        if not path or path[-1].endswith("}lang") or _NOT_WRITTEN.search(path[0]):
            continue
        if path[0].endswith(_MORE_XMP):  # the rest stands in segments that are not read
            yield "text", value
        names = [name.rpartition("}")[2] for name in path if "rdf-syntax-ns#}" not in name]
        words = _named(names)
        if words & {"region", "regions"}:
            entry = max((at for at, name in enumerate(path) if _LIST_ENTRY in name), default=-1)
            regions[path[:entry + 1]][names[-1]] = value
        elif "rating" in words:
            yield from _rating(value)
        elif "label" in words:
            if value.strip() not in ("", "0"):  # a number means something else in each field
                yield "label", f"{names[-1]} {value.strip()}" if value.strip().isdigit() else value.strip()
        elif (kind := _kind(words)) and not names_a_date(path):
            # Two programs write what a keyword stands under: People|Anna, People/Anna.
            yield from _said(kind, value.replace("|", "/") if words & {"hierarchical", "tags"} else value)
    for region in regions.values():
        yield from _face(region)


def _face(region: dict[str, str]) -> Iterator[Fact]:
    """A name and where it is. Cameras also mark faces nobody named: these are no facts."""
    names = [*_said(_PERSON, region.get("Name") or region.get("PersonDisplayName") or "")]
    yield from names
    yield from _said(_WORDS, region.get("Description") or "")
    if rectangle := region.get("Rectangle"):  # from the upper left corner
        x, y, w, h = (float(part) for part in rectangle.split(","))
        x, y = x + w / 2, y + h / 2
    elif "x" in region:  # around its middle
        x, y, w, h = (float(region.get(side) or region.get("d") or 0) for side in "xywh")
    else:
        return
    for _, name in names:
        yield "face", f"{name} {x:.2f} {y:.2f} {w:.2f} {h:.2f}"


def comment_written(comment: bytes) -> Iterator[Fact]:
    """From the comment of a JPEG file."""
    return _said(_WORDS, comment)


def png_written(chunk: bytes, keyword: bytes, rest: bytes) -> Iterator[Fact]:
    """From a text of a PNG file, under a name of the standard or of a program. ``rest``
    is what stands behind the name."""
    # A tool notes there what it is, and when it changed the file.
    if keyword in (b"Software", b"Source") or keyword.startswith(b"date:"):
        return
    kind = _kind(_named([keyword.decode("latin-1")])) or _WORDS
    text, packed = rest, chunk == b"zTXt"
    if packed:
        text = rest[1:]
    elif chunk == b"iTXt":
        packed, text = rest[:1] == b"\1", rest[2:].split(b"\0", 2)[2]
    if packed:
        reader = zlib.decompressobj()
        try:
            text = reader.decompress(text, _TEXT_BYTES_MAX)
        except zlib.error:
            text = rest
        if reader.unconsumed_tail:  # a whole document: it must then be equal as it is
            text = rest
    yield from _said(kind, text)


# --- Videos ----------------------------------------------------------------

# Apple's short names of the notes, plain or in a list.
_NOTES = {
    b"\xa9nam": _WORDS, b"\xa9cmt": _WORDS, b"\xa9des": _WORDS, b"\xa9inf": _WORDS, b"desc": _WORDS, b"ldes": _WORDS,
    b"\xa9ART": _CREATOR, b"\xa9aut": _CREATOR, b"\xa9dir": _CREATOR, b"\xa9prd": _CREATOR, b"\xa9wrt": _CREATOR,
    b"\xa9prf": _PERSON, b"\xa9cpy": _RIGHTS, b"cprt": _RIGHTS,
    b"\xa9key": _KEYWORD, b"\xa9gen": _KEYWORD, b"catg": _KEYWORD, b"keyw": _KEYWORD,
}
# The names of mobile phones (3GPP): version, language, text.
_MOBILE = {
    b"titl": _WORDS, b"dscp": _WORDS, b"auth": _CREATOR, b"perf": _PERSON, b"cprt": _RIGHTS, b"gnre": _KEYWORD,
}
_MOBILE_KEYWORDS, _WINDOWS, _LIST, _KEYS = b"kywd", b"Xtra", b"ilst", b"keys"
_READ = (*_NOTES, *_MOBILE, _MOBILE_KEYWORDS, _WINDOWS, _LIST)
_XTRA_TEXT, _XTRA_NUMBER = 8, 19
_FLOAT, _DOUBLE, _SIGNED, _UNSIGNED = 23, 24, (21, 65, 66, 67, 74), (22, 75, 76, 77, 78)


def movie_written(kind: bytes, notes: bytes) -> Iterator[Fact]:
    """From one ``udta`` or ``meta`` of a video."""
    if kind == b"meta" and notes[4:8] != b"hdlr":  # MP4 puts a version first, Apple does not
        notes = notes[4:]
    keys: list[str] = []
    for name, body in _boxes(notes):
        if name == b"meta":
            yield from movie_written(name, body)
        elif name == _KEYS:
            keys = [key.decode("latin-1").lower() for _, key in _boxes(body[8:])]
        elif name == _LIST:
            yield from _listed(body, keys)
        elif name == _WINDOWS:
            yield from _xtra(body)
        elif name == _MOBILE_KEYWORDS:
            at = 7
            for _ in range(body[6]):
                yield from _said(_KEYWORD, _mobile_text(body[at + 1:at + 1 + body[at]]))
                at += 1 + body[at]
        elif name in _MOBILE and body[:4] == bytes(4):
            yield from _said(_MOBILE[name], _mobile_text(body[6:]))
        elif name in _NOTES:
            yield from _apple_text(_NOTES[name], body)


def _boxes(notes: bytes) -> Iterator[tuple[bytes, bytes]]:
    """The boxes; zeros may follow. When one is damaged and a name that is read here stands
    behind it, it is not known what the file holds."""
    at = 0
    while at + 8 <= len(notes) and any(notes[at:at + 4]):
        size = int.from_bytes(notes[at:at + 4], "big")
        if size < 8 or at + size > len(notes):
            if any(name in notes[at:] for name in _READ):
                raise ValueError("notes that cannot be read")
            return
        yield notes[at + 4:at + 8], notes[at + 8:at + size]
        at += size


def _listed(body: bytes, keys: list[str]) -> Iterator[Fact]:
    """Each entry has a short name, or the number of a long one, or brings its own."""
    for name, entry in _boxes(body):
        inner = list(_boxes(entry))
        number = int.from_bytes(name, "big")
        long_name = keys[number - 1] if 0 < number <= len(keys) else ""
        if name == b"----":
            long_name = " ".join(value[4:].decode("latin-1").lower() for part, value in inner if part == b"name")
        words = _named([long_name])
        kind = _NOTES.get(name) or _kind(words)
        for part, value in inner:
            if part != b"data":
                continue
            if name == b"rate" or "rating" in words:
                yield from _number(value[3], value[8:])
            elif kind:
                yield from _said(kind, value[8:].decode("utf-16-be", "replace") if value[3] == 2 else value[8:])


def _number(kind: int, value: bytes) -> Iterator[Fact]:
    if kind in (_FLOAT, _DOUBLE):
        return _rating(struct.unpack(">f" if kind == _FLOAT else ">d", value)[0])
    if kind in (*_SIGNED, *_UNSIGNED):
        return _rating(int.from_bytes(value, "big", signed=kind in _SIGNED))
    return _rating(value.decode("latin-1").strip(" \0") or 0)


def _apple_text(kind: str, body: bytes) -> Iterator[Fact]:
    """The text in several languages, each with its size; or in a box of its own."""
    if body[4:8] == b"data":
        yield from _said(kind, body[16:])
        return
    at = 0
    while at + 4 <= len(body):
        size = int.from_bytes(body[at:at + 2], "big")
        if at + 4 + size > len(body):
            raise ValueError("notes that cannot be read")
        yield from _said(kind, body[at + 4:at + 4 + size])
        at += 4 + size


def _mobile_text(text: bytes) -> str | bytes:
    return text.decode("utf-16", "replace") if text[:2] in (b"\xfe\xff", b"\xff\xfe") else text


def _xtra(body: bytes) -> Iterator[Fact]:
    """What the Explorer writes: ``WM/SharedUserRating``, ``WM/Category`` for keywords."""
    at = 0
    while at + 12 <= len(body):
        size, length = struct.unpack_from(">II", body, at)
        words = _named([body[at + 8:at + 8 + length].decode("latin-1")])
        kind, value_at = _kind(words), at + 12 + length
        for _ in range(struct.unpack_from(">I", body, value_at - 4)[0]):
            value_size, value_kind = struct.unpack_from(">IH", body, value_at)
            value = body[value_at + 6:value_at + value_size]
            if value_size < 6:
                raise ValueError("notes that cannot be read")
            if "rating" in words and value_kind == _XTRA_NUMBER:
                yield from _rating(int.from_bytes(value, "little"))
            elif kind and value_kind == _XTRA_TEXT:
                yield from _said(kind, value.decode("utf-16-le", "replace"))
            value_at += value_size
        if value_at > at + size:
            raise ValueError("notes that cannot be read")
        at += size
