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
    (_RIGHTS, {"copyright", "rights", "credit", "usage", "statement", "marked", "licensor", "license", "terms"}),
    (_CREATOR, {"creator", "author", "authors", "artist", "contributor", "publisher", "director", "producer", "owner",
                "composer", "writer", "lyricist", "conductor", "photographer"}),
    (_PERSON, {"person", "people", "performer", "performers"}),
    (_KEYWORD, {"keyword", "keywords", "subject", "tags", "category", "categories", "genre", "collection", "collections",
                "catalog"}),
    (_WORDS, {"title", "subtitle", "headline", "caption", "captions", "description", "comment", "comments", "notes",
              "event", "information", "displayname", "accessibility", "text", "transcript", "lyrics", "abstract", "summary",
              "album", "nickname", "organisation", "organization", "product", "addl"}),
)
# "WM/SharedUserRating", "ImageDescription", "com.apple.quicktime.title": one by one.
_NAME_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")

_LONG = 100
_ODD = "backslashreplace"  # what is no letter stays what it is: two of them are not the same
_TEXT_BYTES_MAX = 1 << 16


def _named(names: Iterable[str]) -> set[str]:
    return {word.lower() for name in names for word in _NAME_WORDS.findall(name)}


def _kind(words: set[str]) -> str | None:
    return next((kind for kind, known in _NAMED if words & known), None)


def _said(kind: str, text: str | bytes) -> Iterator[Fact]:
    """``text`` as facts of this kind; nothing for an empty one. A long one is kept as its
    checksum: equal or not is all that is asked."""
    known = True
    if isinstance(text, bytes):
        text, known = _decoded(text)
    # EXIF separates two owners with a zero. Behind the last letter a camera may leave the
    # rest of an older text, which a tool cuts off: so this is a text of its own.
    for part in re.split("[\0;]" if kind in _LISTS or kind == _RIGHTS else "\0", text):
        # In unknown letters a byte that looks like a space may be half of one.
        words = " ".join(unicodedata.normalize("NFC", part).split()) if known else part.strip(" \t\r\n\0")
        if words:
            yield kind, words if len(words) <= _LONG else hashlib.sha256(words.encode("utf-8", "replace")).hexdigest()


def _unread(kind: str, body: bytes) -> Fact:
    """Something that must be equal as it is."""
    return kind, hashlib.sha256(body).hexdigest()


def _decoded(text: bytes) -> tuple[str, bool]:
    """The text, and whether its letters are known: most programs write UTF-8, a few UTF-16
    where it does not belong. Of others only equal or not can be told."""
    text = text.rstrip(b"\0")
    halves = sorted((text[::2].count(0), text[1::2].count(0)))
    if text[:2] in (b"\xff\xfe", b"\xfe\xff") or (sum(halves) > max(1, len(text) // 4) and halves[0] * 8 <= halves[1]):
        return _utf16(text + b"\0" * (len(text) % 2), ">"), True
    try:
        return text.decode("utf-8"), True
    except UnicodeDecodeError:
        return text.decode("latin-1"), False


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
# Names of the document and the page, description, artist, copyright, the owner a camera was
# given; and from EXIF 3.0 title, photographer and editor. Panasonic has two titles of its own.
_EXIF_TEXTS = {
    269: _WORDS, 285: _WORDS, 270: _WORDS, 315: _CREATOR, 33432: _RIGHTS, 42032: _CREATOR, 65000: _CREATOR,
    42038: _WORDS, 42039: _CREATOR, 42040: _CREATOR, 50898: _WORDS, 50899: _WORDS,
}
# What the Explorer writes: title, comment, author, keywords, subject.
_WINDOWS_TEXTS = {40091: _WORDS, 40092: _WORDS, 40093: _CREATOR, 40094: _KEYWORD, 40095: _WORDS}
EXIF_WRITTEN = frozenset({*_RATINGS, _COMMENT, *_EXIF_TEXTS, *_WINDOWS_TEXTS})
_EXIF_DETAILS, _ASCII, _SHORT = 34665, 2, 3
# XMP, IPTC and Photoshop's block belong into a TIFF. Pillow copies them into other files too.
_EXIF_FOREIGN = frozenset({700, 33723, 34377})


def exif_field(tag: int, kind: int, value: bytes, order: str) -> Iterator[Fact]:
    """From one field of ``EXIF_WRITTEN``. ``order`` is the one of the block: ``<`` or ``>``."""
    if tag in _RATINGS:
        if kind == _ASCII:
            yield from _rating(value.strip(b"\0 ").decode("latin-1") or 0)
        else:
            yield from _rating(int.from_bytes(value[:2] if kind == _SHORT else value[:4], "little" if order == "<" else "big"))
    elif tag in _WINDOWS_TEXTS:
        yield from _said(_WINDOWS_TEXTS[tag], _whole(value).decode("utf-16-le", _ODD))
    elif tag in _EXIF_TEXTS:
        yield from _said(_EXIF_TEXTS[tag], value)
    elif value[:8] == b"UNICODE\0":
        yield from _said(_WORDS, _utf16(value[8:], order))
    else:
        yield from _said(_WORDS, value[8:] if value[:8] in (b"ASCII\0\0\0", bytes(8)) else value)


def _whole(text: bytes) -> bytes:
    """Without half a letter of zeros at the end."""
    return text[:-1] if len(text) % 2 and text[-1] == 0 else text


def _utf16(text: bytes, order: str) -> str:
    """Not every program keeps to the byte order of the block. The half that is zero in
    plain letters tells."""
    text = _whole(text)
    if text[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return text.decode("utf-16", _ODD)
    first, second = text[::2].count(0), text[1::2].count(0)
    big = order == ">" if first == second else first > second
    return text.decode("utf-16-be" if big else "utf-16-le", _ODD)


def exif_written(block: bytes) -> Iterator[Fact]:
    """From an EXIF block, also from the part on its thumbnail. Read here byte by byte, as
    Pillow changes some of these texts and leaves out what it cannot read without a word. A
    text that is cut off is an error."""
    order, room = "<" if block[:2] == b"II" else ">", 2 * len(block)
    first = struct.unpack_from(order + "I", block, 4)[0]
    todo, details = [first], False
    for directory in todo:
        after = directory + 2 + 12 * struct.unpack_from(order + "H", block, directory)[0]
        if directory == first and len(todo) == 1:
            thumbnail = int.from_bytes(block[after:after + 4], "little" if order == "<" else "big")
            todo += [thumbnail] if thumbnail else []
        for at in range(directory + 2, after, 12):
            tag, kind, count = struct.unpack_from(order + "HHI", block, at)
            if tag == _EXIF_DETAILS and directory == first and not details:
                details = True
                todo.append(struct.unpack_from(order + "I", block, at + 8)[0])
            elif tag in EXIF_WRITTEN or tag in _EXIF_FOREIGN:
                size = count * {_SHORT: 2, 4: 4, 9: 4}.get(kind, 1)
                start = at + 8 if size <= 4 else struct.unpack_from(order + "I", block, at + 8)[0]
                room -= size  # they could all name the same bytes
                if start + size > len(block) or room < 0:
                    raise ValueError("cut off")
                if tag in EXIF_WRITTEN:
                    yield from exif_field(tag, kind, block[start:start + size], order)
                else:
                    yield _unread("text", block[start:start + size])


# --- IPTC, XMP, comments ---------------------------------------------------

# Title, categories, keywords, author and what he is, headline, credit, source, copyright,
# contact, caption (also in another language) and its writer, notes, collections. Not the instructions: some services keep a number there.
_IPTC = {
    5: _WORDS, 15: _KEYWORD, 20: _KEYWORD, 25: _KEYWORD, 80: _CREATOR, 85: _CREATOR, 105: _WORDS, 110: _RIGHTS, 115: _RIGHTS,
    116: _RIGHTS, 118: _CREATOR, 120: _WORDS, 121: _WORDS, 122: _CREATOR, 230: _WORDS, 255: _KEYWORD,
}
# Vocabularies in which such names speak of the camera, the edits or the program.
_NOT_WRITTEN = re.compile(
    r"\{http://ns\.adobe\.com/(xap/1\.0/mm/|camera-raw|exif/1\.0/\}(?!UserComment))|\}CreatorTool$"
)
_MORE_XMP = "}HasExtendedXMP"
_IPTC_SOURCE = "{http://ns.adobe.com/photoshop/1.0/}Source"
_LIST_ENTRY = "rdf-syntax-ns#}li"
# Lists of regions in a picture (Metadata Working Group, Microsoft, IPTC), and what in an
# entry says who is there and where. The rest of an entry is read like any other property.
_REGIONS = frozenset({"Regions", "RegionInfo", "RegionList", "ImageRegion"})
_REGION_NAME, _REGION_PLACE = ("Name", "PersonDisplayName"), ("Area", "DLYArea", "ALGArea", "RegionBoundary", "Rectangle")


def iptc_written(fields: Iterable[tuple[int, bytes]]) -> Iterator[Fact]:
    for number, value in fields:
        if number in _IPTC:
            yield from _said(_IPTC[number], value)


def xmp_written(properties: Iterable[tuple[tuple[str, ...], str]]) -> Iterator[Fact]:
    """From all properties of an XMP packet, in whatever vocabulary."""
    regions: dict[tuple[str, ...], tuple[list[str], list[tuple[tuple[str, ...], str]]]] = defaultdict(lambda: ([], []))
    for path, value in properties:
        if not path or path[-1].endswith("}lang") or _NOT_WRITTEN.search(path[0]):
            continue
        if path[0].endswith(_MORE_XMP):  # the rest stands in segments that are not read
            yield "text", value
        entry = _region_entry(path)
        names = [name.rpartition("}")[2] for name in path[entry:] if "rdf-syntax-ns#}" not in name]
        words = _named(names)
        if entry and names and names[0] in _REGION_NAME:
            regions[path[:entry]][0].append(value)
        elif entry and names and names[0] in _REGION_PLACE:
            regions[path[:entry]][1].append((path[entry:], value))
        elif "rating" in words:
            yield from _rating(value)
        elif "label" in words:
            if value.strip() not in ("", "0"):  # a number means something else in each field
                yield "label", f"{names[-1]} {value.strip()}" if value.strip().isdigit() else value.strip()
        elif path[-1] == _IPTC_SOURCE:
            yield from _said(_RIGHTS, value)
        elif (kind := _kind(words)) and not names_a_date(path):
            # Two programs write what a keyword stands under: People|Anna, People/Anna.
            yield from _said(kind, value.replace("|", "/") if words & {"hierarchical", "tags"} else value)
    for people, place in regions.values():
        # Cameras also mark faces nobody named: these are no facts.
        for _, name in (fact for person in people for fact in _said(_PERSON, person)):
            yield _PERSON, name
            if place:
                yield "face", f"{name} {_middle(place)}"


def _region_entry(path: tuple[str, ...]) -> int:
    """Where in ``path`` the inside of a region begins; 0 when it leads to none. They
    stand in a list; a single one may also stand there alone."""
    if path[0].rpartition("}")[2] not in _REGIONS:
        return 0
    alone = next((at for at, name in enumerate(path) if name.rpartition("}")[2] not in _REGIONS), len(path))
    return next((at for at, name in enumerate(path, 1) if _LIST_ENTRY in name), alone)


def _middle(place: list[tuple[tuple[str, ...], str]]) -> str:
    """The middle and the size of a region. One of another form must be equal as it is."""
    names = {path[-1].rpartition("}")[2] for path, _ in place}
    sides = {path[-1].rpartition("}")[2].lower().removeprefix("rb"): value for path, value in place}
    try:
        if "rectangle" in sides:
            x, y, w, h = (float(part) for part in sides["rectangle"].split(","))
        else:
            x, y, w, h = (float(sides.get(side) or sides["d"]) for side in "xywh")
        if names & {"Rectangle", "rbW"}:  # from the upper left corner
            x, y = x + w / 2, y + h / 2
        return f"{x:.2f} {y:.2f} {w:.2f} {h:.2f}"
    except (KeyError, ValueError):
        return hashlib.sha256(repr(sorted(place)).encode("utf-8", "replace")).hexdigest()


def comment_written(comment: bytes) -> Iterator[Fact]:
    """From the comment of a JPEG file."""
    return _said(_WORDS, comment)


def png_written(chunk: bytes, keyword: bytes, rest: bytes, *, unpack: bool = True) -> Iterator[Fact]:
    """From a text of a PNG file, under a name of the standard or of a program. ``rest``
    is what stands behind the name; a packed one must be equal as it is without ``unpack``."""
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
            text = reader.decompress(text, _TEXT_BYTES_MAX) if unpack else b""
        except zlib.error:
            unpack = False
        if not unpack or reader.unconsumed_tail:  # a whole document
            yield _unread(kind, rest)
            return
    yield from _said(kind, text)


# --- Videos ----------------------------------------------------------------

# Apple's short names of the notes, plain or in a list.
_NOTES = {
    b"\xa9nam": _WORDS, b"\xa9cmt": _WORDS, b"\xa9des": _WORDS, b"\xa9inf": _WORDS, b"desc": _WORDS, b"ldes": _WORDS,
    b"sdes": _WORDS, b"\xa9alb": _WORDS, b"\xa9lyr": _WORDS, b"\xa9snm": _WORDS, b"\xa9st3": _WORDS, b"\xa9wrk": _WORDS, b"tvsh": _WORDS,
    b"\xa9ART": _CREATOR, b"\xa9aut": _CREATOR, b"\xa9dir": _CREATOR, b"\xa9prd": _CREATOR, b"\xa9wrt": _CREATOR,
    b"\xa9com": _CREATOR, b"\xa9pub": _CREATOR, b"\xa9ope": _CREATOR, b"\xa9arg": _CREATOR, b"\xa9con": _CREATOR, b"\xa9ard": _CREATOR,
    b"\xa9nrt": _CREATOR, b"\xa9sne": _CREATOR, b"\xa9swf": _CREATOR, b"\xa9xpd": _CREATOR, b"\xa9lab": _CREATOR, b"aART": _CREATOR,
    b"ownr": _CREATOR, b"\xa9sol": _PERSON, b"\xa9phg": _RIGHTS, b"\xa9src": _RIGHTS,
    b"\xa9ark": _KEYWORD, b"\xa9cok": _KEYWORD, b"\xa9pdk": _KEYWORD, b"\xa9prk": _KEYWORD, b"\xa9snk": _KEYWORD, b"\xa9swk": _KEYWORD,
    b"\xa9grp": _KEYWORD, b"grup": _KEYWORD,
    b"\xa9prf": _PERSON, b"\xa9cpy": _RIGHTS, b"cprt": _RIGHTS,
    b"\xa9key": _KEYWORD, b"\xa9gen": _KEYWORD, b"catg": _KEYWORD, b"keyw": _KEYWORD,
}
# The names of mobile phones (3GPP): version, language, text.
_MOBILE = {
    b"titl": _WORDS, b"dscp": _WORDS, b"auth": _CREATOR, b"perf": _PERSON, b"cprt": _RIGHTS, b"gnre": _KEYWORD,
    b"albm": _WORDS, b"albr": _CREATOR, b"coll": _KEYWORD,
}
_LISTED = _MOBILE | _NOTES
_MOBILE_KEYWORDS, _MOBILE_RATING, _WINDOWS, _LIST, _KEYS = b"kywd", b"urat", b"Xtra", b"ilst", b"keys"
_READ = (*_NOTES, *_MOBILE, _MOBILE_KEYWORDS, _MOBILE_RATING, _WINDOWS, _LIST)
# For ``scanner.movie_notes``: the names whose text is read here, those of phones, and what is a
# list or a number there. What the Explorer writes is read in part only, and so is a genre that
# is a number.
MOBILE_NAMES = frozenset(_MOBILE)
MOVIE_TEXTS = frozenset(_NOTES)
MOVIE_NUMBERS = frozenset({_MOBILE_KEYWORDS, _MOBILE_RATING})
_NESTED_MAX = 5
_XTRA_TEXT, _XTRA_NUMBER = 8, 19
_FLOAT, _DOUBLE, _SIGNED, _UNSIGNED = 23, 24, (21, 65, 66, 67, 74), (22, 75, 76, 77, 78)


def movie_written(kind: bytes, notes: bytes, depth: int = 0) -> Iterator[Fact]:
    """From one ``udta`` or ``meta`` of a video."""
    if kind == b"meta" and notes[4:8] != b"hdlr":  # MP4 puts a version first, Apple does not
        notes = notes[4:]
    if depth > _NESTED_MAX:
        raise ValueError("notes that cannot be read")
    keys: list[tuple[bool, str | None]] = []
    for name, body in _boxes(notes):
        if name == b"meta":
            yield from movie_written(name, body, depth + 1)
        elif name == _KEYS:
            keys = [_meant(key) for _, key in _boxes(body[8:])]
        elif name == _LIST:
            yield from _listed(body, keys)
        elif name == _WINDOWS:
            yield from _xtra(body)
        elif name == _MOBILE_KEYWORDS:
            at = 7
            for _ in range(body[6]):
                yield from _said(_KEYWORD, body[at + 1:at + 1 + body[at]])
                at += 1 + body[at]
        elif name == _MOBILE_RATING:
            yield from _rating(body[7])
        elif name in _MOBILE and body[4:8] != b"data":
            # Behind a version and the language. No other version is known.
            yield from _said(_MOBILE[name], body[6:]) if body[:4] == bytes(4) else [_unread(_MOBILE[name], body)]
        elif name in _LISTED:
            yield from _apple_text(_LISTED[name], body)


def _boxes(notes: bytes) -> Iterator[tuple[bytes, bytes]]:
    """The boxes; zeros may follow. When a name that is read here stands behind a damaged one
    or behind the zeros, it is not known what the file holds."""
    at = 0
    while at + 8 <= len(notes) and any(notes[at:at + 4]):
        size = int.from_bytes(notes[at:at + 4], "big")
        if size < 8 or at + size > len(notes):
            break
        yield notes[at + 4:at + 8], notes[at + 8:at + size]
        at += size
    if any(name in notes[at:] for name in _READ):
        raise ValueError("notes that cannot be read")


def _meant(name: bytes) -> tuple[bool, str | None]:
    """Whether a long name speaks of a rating, and the kind of its text."""
    words = _named([name.decode("latin-1").lower()])
    return "rating" in words, _kind(words)


def is_read(name: bytes) -> bool:
    """Whether what stands under this long name is among the facts."""
    return _meant(name) != (False, None)


def _listed(body: bytes, keys: list[tuple[bool, str | None]]) -> Iterator[Fact]:
    """Each entry has a short name, or the number of a long one, or brings its own."""
    for name, entry in _boxes(body):
        inner = list(_boxes(entry))
        number = int.from_bytes(name, "big")
        rated, kind = keys[number - 1] if 0 < number <= len(keys) else (name == b"rate", _LISTED.get(name))
        if name == b"----":
            rated, kind = _meant(b" ".join(value[4:] for part, value in inner if part == b"name"))
        for part, value in inner:
            if part != b"data":
                continue
            if rated:
                yield from _number(value[3], value[8:])
            elif kind:
                yield from _said(kind, value[8:].decode("utf-16-be", _ODD) if value[3] == 2 else value[8:])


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
                yield from _said(kind, value.decode("utf-16-le", _ODD))
            value_at += value_size
        if value_at > at + size:
            raise ValueError("notes that cannot be read")
        at += size
