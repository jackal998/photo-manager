"""``scanner.written``: may this file go without losing what somebody wrote into it?

The files are built here byte by byte. The layouts were checked against files that
exiftool, ffmpeg and Pillow wrote.
"""
from __future__ import annotations

import hashlib
import io
import struct
import time
import zlib
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from core.app_service.review_service import load_review
from core.services.auto_select_rules import DEFAULT_RULES
from infrastructure.copies_facts import read_copies
from scanner.facts import Fingerprint, held_by
from scanner.picture_digest import picture_digest
from tests.test_movie_digest import _box, _digest, _movie, _packet
from tests.test_other_shot import _photo, _scan
from tests.test_picture_digest import PHOTOSHOP, XMP_HEAD, _chunk, _raw, _resource, _saved, _segment

PLAIN = _saved(Image.new("RGB", (64, 48), (90, 120, 30)), "JPEG")
SPACES = {
    "xmp": "http://ns.adobe.com/xap/1.0/", "dc": "http://purl.org/dc/elements/1.1/", "tiff": "http://ns.adobe.com/tiff/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/", "lr": "http://ns.adobe.com/lightroom/1.0/", "digiKam": "http://www.digikam.org/ns/1.0/",
    "MicrosoftPhoto": "http://ns.microsoft.com/photo/1.0/", "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "xmpRights": "http://ns.adobe.com/xap/1.0/rights/", "xmpMM": "http://ns.adobe.com/xap/1.0/mm/",
    "Iptc4xmpExt": "http://iptc.org/std/Iptc4xmpExt/2008-02-29/", "mwg-rs": "http://www.metadataworkinggroup.com/schemas/regions/",
    "stArea": "http://ns.adobe.com/xmp/sType/Area#", "MP": "http://ns.microsoft.com/photo/1.2/",
    "MPRI": "http://ns.microsoft.com/photo/1.2/t/RegionInfo#", "MPReg": "http://ns.microsoft.com/photo/1.2/t/Region#",
    "xmpNote": "http://ns.adobe.com/xmp/note/", "Iptc4xmpCore": "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/",
}


def _read(data: bytes) -> Fingerprint | None:
    with Image.open(io.BytesIO(data)) as opened:
        return picture_digest(data, opened)


def _facts(data: bytes) -> frozenset:
    found = _read(data)
    assert found is not None
    return found.facts


def jpeg(*segments: bytes) -> bytes:
    return PLAIN[:2] + b"".join(segments) + PLAIN[2:]


def exif(fields: dict, details: dict | None = None, order: str = "MM") -> bytes:
    block = Image.Exif()
    block.endian = "<" if order == "II" else ">"
    block.update(fields)
    if details:
        block[0x8769] = details
    return jpeg(_segment(0xE1, block.tobytes()))


def xmp(inner: str) -> bytes:
    names = " ".join(f'xmlns:{name}="{space}"' for name, space in SPACES.items())
    return jpeg(_segment(0xE1, XMP_HEAD + (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        f"<rdf:Description {names}>{inner}</rdf:Description></rdf:RDF></x:xmpmeta>"
    ).encode()))


def bag(name: str, *values: str, kind: str = "Bag") -> str:
    language = ' xml:lang="x-default"' if kind == "Alt" else ""
    entries = "".join(f"<rdf:li{language}>{value}</rdf:li>" for value in values)
    return f"<{name}><rdf:{kind}>{entries}</rdf:{kind}></{name}>"


def iptc(*fields: tuple[int, str | bytes]) -> bytes:
    texts = [(number, text.encode() if isinstance(text, str) else text) for number, text in fields]
    block = b"".join(b"\x1c\x02" + struct.pack(">BH", number, len(text)) + text for number, text in texts)
    return jpeg(_segment(0xED, PHOTOSHOP + _resource(0x0404, block)))


def wide(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\0\0"


def faces(*people: tuple[str, float]) -> str:
    entries = "".join(
        f'<rdf:li><rdf:Description {f"""mwg-rs:Name="{name}" """ if name else ""}mwg-rs:Type="Face">'
        f'<mwg-rs:Area stArea:x="{x}" stArea:y="0.4" stArea:w="0.2" stArea:h="0.2" stArea:unit="normalized"/></rdf:Description></rdf:li>'
        for name, x in people
    )
    return (
        '<mwg-rs:Regions rdf:parseType="Resource"><mwg-rs:AppliedToDimensions stArea:w="64" stArea:h="48"/>'
        f"<mwg-rs:RegionList><rdf:Bag>{entries}</rdf:Bag></mwg-rs:RegionList></mwg-rs:Regions>"
    )


def region(name: str, x: float, more: str = "") -> str:
    """One of the regions the IPTC defines."""
    named = bag("Iptc4xmpExt:Name", name, kind="Alt") if name else ""
    return (
        f'<Iptc4xmpExt:ImageRegion><rdf:Bag><rdf:li rdf:parseType="Resource">{named}<Iptc4xmpExt:RegionBoundary '
        f'Iptc4xmpExt:rbShape="rectangle" Iptc4xmpExt:rbX="{x}" Iptc4xmpExt:rbY="0.3" Iptc4xmpExt:rbW="0.2" Iptc4xmpExt:rbH="0.2"/>'
        f"{more}</rdf:li></rdf:Bag></Iptc4xmpExt:ImageRegion>"
    )


def outline(name: str, *sides: str) -> str:
    """A region of the IPTC with another form: its sides, or its corners in a list."""
    if len(sides) > 1:
        inside = f'<Iptc4xmpExt:rbVertices><rdf:Seq>{"".join(f"<rdf:li {side}/>" for side in sides)}</rdf:Seq></Iptc4xmpExt:rbVertices>'
        boundary = f"<Iptc4xmpExt:RegionBoundary>{inside}</Iptc4xmpExt:RegionBoundary>"
    else:
        boundary = f"<Iptc4xmpExt:RegionBoundary {sides[0]}/>"
    return (
        f'<Iptc4xmpExt:ImageRegion><rdf:Bag><rdf:li rdf:parseType="Resource">{bag("Iptc4xmpExt:Name", name, kind="Alt")}'
        f"{boundary}</rdf:li></rdf:Bag></Iptc4xmpExt:ImageRegion>"
    )


def corner(x: float, y: float) -> str:
    return f'Iptc4xmpExt:rbX="{x}" Iptc4xmpExt:rbY="{y}"'


def round_face(name: str, size: float) -> str:
    return (
        f'<mwg-rs:Regions><mwg-rs:RegionList><rdf:Bag><rdf:li mwg-rs:Name="{name}"><mwg-rs:Area stArea:x="0.5" '
        f'stArea:y="0.4" stArea:d="{size}"/></rdf:li></rdf:Bag></mwg-rs:RegionList></mwg-rs:Regions>'
    )


AUTUMN = "京都 的 秋天"
# An EXIF block without a field for the picture; the part on the thumbnail has a caption.
THUMBNAIL = b"Exif\0\0" + struct.pack(">2sHIHIHHHIII", b"MM", 42, 8, 0, 14, 1, 270, 2, 7, 32, 0) + b"autumn\0"


@pytest.mark.parametrize("files", [
    [exif({18246: 5}), exif({18249: 99}), exif({18246: 5}, order="II"), xmp("<xmp:Rating>5</xmp:Rating>"),
     xmp("<MicrosoftPhoto:Rating>99</MicrosoftPhoto:Rating>")],
    [exif({18249: 50}), xmp("<xmp:Rating>3</xmp:Rating>")],
    [exif({270: AUTUMN.encode()}), iptc((120, AUTUMN)), xmp(bag("dc:description", AUTUMN, kind="Alt")),
     exif({40092: wide(AUTUMN)}), exif({}, {37510: b"UNICODE\0" + AUTUMN.encode("utf-16-be")}),
     exif({}, {37510: b"UNICODE\0" + AUTUMN.encode("utf-16-le")}, "II"), jpeg(_segment(0xFE, AUTUMN.encode())),
     xmp(bag("exif:UserComment", AUTUMN, kind="Alt")), xmp(bag("dc:title", f"\n {AUTUMN.replace(' ', '  ')} ", kind="Alt"))],
    [exif({}, {37510: b"UNICODE\0" + "plain".encode("utf-16-le")}), exif({}, {37510: b"ASCII\0\0\0plain  "})],
    [iptc((25, "trip"), (25, "Kyoto")), xmp(bag("dc:subject", "Kyoto", "trip")), exif({40094: wide("trip;Kyoto")})],
    [xmp(bag("lr:hierarchicalSubject", "People|Anna")), xmp(bag("digiKam:TagsList", "People/Anna", kind="Seq"))],
    [exif({315: "Anna; Bob"}), iptc((80, "Bob"), (80, "Anna")), xmp(bag("dc:creator", "Anna", "Bob", kind="Seq"))],
    [exif({33432: "(c) Anna"}), iptc((116, "(c) Anna")), xmp(bag("dc:rights", "(c) Anna", kind="Alt"))],
    [xmp(faces(("Anna", 0.5), ("", 0.9))), xmp(
        "<MP:RegionInfo><rdf:Description><MPRI:Regions><rdf:Bag><rdf:li MPReg:Rectangle='0.4, 0.3, 0.2, 0.2' "
        "MPReg:PersonDisplayName='Anna'/></rdf:Bag></MPRI:Regions></rdf:Description></MP:RegionInfo>"),
     xmp(region("Anna", 0.4))],
    [exif({}, {42038: "autumn"}), exif({270: "autumn"}), exif({270: b"\xff\xfe" + "autumn".encode("utf-16-le")}),
     exif({270: "autumn".encode("utf-16-le")}), exif({}, {37510: b"UNICODE\0\xfe\xff" + "autumn".encode("utf-16-be")})],
    [exif({}, {37510: b"UNICODE\0" + "plain".encode("utf-16-be") + b"\0"}), exif({270: "plain"}), exif({40091: wide("plain") + b"\0"})],
    [iptc((122, "Anna")), xmp("<photoshop:CaptionWriter>Anna</photoshop:CaptionWriter>")],
    [iptc((115, "an agency")), xmp("<photoshop:Source>an agency</photoshop:Source>")],
], ids=["five stars", "three stars", "a caption", "a comment in the other byte order", "keywords", "a keyword below another",
        "two authors", "the owner", "a face", "a title in UTF-16", "half a letter too much", "who wrote the caption", "the source"])
def test_the_same_in_another_field_is_not_lost(files):
    """Catches: a copy that Explorer, Lightroom or digiKam wrote in its own fields never goes."""
    found = [_facts(data) for data in files]
    assert found[0]
    assert set(found) == {found[0]}


@pytest.mark.parametrize("file", [
    exif({18246: 5}),
    exif({18246: 5}, order="II"),
    xmp("<xmp:Rating>-1</xmp:Rating>"),
    xmp("<xmp:Rating>very good</xmp:Rating>"),
    xmp("<xmp:Label>Red</xmp:Label>"),
    xmp("<digiKam:PickLabel>3</digiKam:PickLabel>"),
    exif({270: "autumn"}),
    exif({40091: wide("autumn")}),
    exif({40093: wide("Anna")}),
    exif({40095: wide("trip")}),
    exif({}, {37510: b"ASCII\0\0\0a comment"}),
    exif({}, {37510: b"\0" * 8 + b"a comment"}),
    exif({}, {42032: "Anna"}),
    exif({}, {42039: "Anna"}), exif({}, {42040: "Anna"}), exif({269: "autumn"}), exif({285: "autumn"}), exif({50898: "autumn"}),
    exif({}, {65000: "Anna"}),
    exif({700: b"<x:xmpmeta/>"}), exif({33723: b"\x1c\x02\x78\0\1a"}), exif({34377: b"8BIM"}),
    jpeg(_segment(0xE1, THUMBNAIL)),
    exif({315: "Anna"}),
    exif({33432: "Anna\0Bob"}),
    iptc((5, "autumn")), iptc((105, "autumn")), iptc((15, "TRV")), iptc((20, "travel")), iptc((110, "an agency")),
    iptc((85, "a photographer")), iptc((118, "a phone number")), iptc((121, "autumn")), iptc((230, "autumn")), iptc((255, "trip")),
    xmp("<photoshop:Headline>autumn</photoshop:Headline>"),
    xmp("<photoshop:Credit>an agency</photoshop:Credit>"),
    xmp("<tiff:Artist>Anna</tiff:Artist>"),
    xmp(bag("xmpRights:UsageTerms", "ask first", kind="Alt")),
    xmp(bag("Iptc4xmpExt:PersonInImage", "Anna")),
    xmp(bag("Iptc4xmpExt:Event", "a wedding", kind="Alt")),
    xmp(bag("Iptc4xmpExt:OrganisationInImageName", "a club")),
    xmp("<Iptc4xmpCore:CreatorContactInfo Iptc4xmpCore:CiAdrRegion='Tyrol'/>"),
    xmp(region("", 0.4, bag("dc:description", "autumn", kind="Alt"))),
    xmp(region("", 0.4, bag("Iptc4xmpExt:PersonInImage", "Anna"))),
    xmp('<Iptc4xmpExt:ImageRegion rdf:parseType="Resource"><Iptc4xmpExt:Name>Anna</Iptc4xmpExt:Name></Iptc4xmpExt:ImageRegion>'),
    xmp('<mwg-rs:Regions rdf:parseType="Resource"><mwg-rs:RegionList mwg-rs:Name="Anna"/></mwg-rs:Regions>'),
    xmp(faces(("", 0.5)).replace('mwg-rs:Type="Face"', 'mwg-rs:Type="Face" mwg-rs:Description="autumn"')),
    xmp(faces(("Anna", 0.5))),
    jpeg(_segment(0xFE, b"a comment")),
])
def test_what_somebody_wrote_is_lost_with_the_file(file):
    full, bare = _read(file), _read(exif({}))
    assert full.content == bare.content, "it is still the same picture"
    assert held_by(full.facts, bare.facts)
    assert not held_by(bare.facts, full.facts)


@pytest.mark.parametrize(("going", "kept"), [
    (xmp("<xmp:Rating>5</xmp:Rating>"), xmp("<xmp:Rating>4</xmp:Rating>")),
    (xmp(bag("dc:subject", "Kyoto", "trip")), xmp(bag("dc:subject", "Kyoto"))),
    (xmp(bag("dc:creator", "Anna", kind="Seq")), xmp(bag("dc:subject", "Anna"))),
    (xmp(faces(("Anna", 0.5))), xmp(bag("Iptc4xmpExt:PersonInImage", "Anna"))),
    (xmp(faces(("Anna", 0.5), ("Bob", 0.2))), xmp(faces(("Anna", 0.2), ("Bob", 0.5)))),
    (xmp(region("Anna", 0.4)), xmp(region("Anna", 0.1))),
    (xmp(round_face("Anna", 0.1)), xmp(round_face("Anna", 0.3))),
    (xmp(outline("Anna", corner(0.5, 0.5) + ' Iptc4xmpExt:rbRx="0.1"')), xmp(outline("Anna", corner(0.5, 0.5) + ' Iptc4xmpExt:rbRx="0.3"'))),
    (xmp(outline("Anna", corner(0.1, 0.2), corner(0.3, 0.4), corner(0.1, 0.6))), xmp(outline("Anna", corner(0.1, 0.4), corner(0.3, 0.2), corner(0.1, 0.6)))),
    (exif({40091: b"a\0\x01\xd8b\0"}), exif({40091: b"a\0\x02\xd8b\0"})),
    (jpeg(_segment(0xFE, "dog in 2012".encode("utf-16-le"))), jpeg(_segment(0xFE, "god in 2210".encode("utf-16-le")))),
    (iptc((120, "あ".encode("shift_jis"))), iptc((120, "ｅ".encode("shift_jis")))),
    (xmp("<digiKam:PickLabel>3</digiKam:PickLabel>"), xmp("<digiKam:ColorLabel>3</digiKam:ColorLabel>")),
    (exif({270: "a" * 200 + "b"}), exif({270: "a" * 200 + "c"})),
], ids=["another rating", "one keyword less", "who made it is no keyword", "a name without its face", "the names changed places",
        "another place in the picture", "another size", "another circle", "other corners", "two letters that are none", "the same letters in UTF-16", "half a letter looks like a space",
        "a pick is no colour", "a long text that ends otherwise"])
def test_something_else_does_not_stand_in_for_it(going, kept):
    assert not held_by(_facts(kept), _facts(going))


@pytest.mark.parametrize("file", [
    exif({18246: 0, 18249: 0, 270: " " * 31, 315: "", 33432: "\0", 40092: wide("")}, {37510: b"ASCII\0\0\0" + b" " * 40}),
    exif({}, {37510: b"\0" * 64}),
    exif({}, {37510: b"UNICODE\0" + bytes(9)}),
    iptc((120, " "), (25, "")),
    xmp("<xmp:Rating>0</xmp:Rating><xmp:Label></xmp:Label><digiKam:PickLabel>0</digiKam:PickLabel>" + bag("dc:subject", "")),
    xmp("<xmp:CreatorTool>a program</xmp:CreatorTool><exif:SubjectDistance>3/1</exif:SubjectDistance>"
        "<xmpMM:History><rdf:Seq><rdf:li xmpMM:title='saved'/></rdf:Seq></xmpMM:History>"),
    xmp(faces(("", 0.5))),
    exif({305: "a program"}),
], ids=["empty EXIF fields", "an empty comment", "an empty comment in UTF-16", "empty IPTC fields", "empty XMP fields", "what programs write",
        "a face the camera found", "the program"])
def test_nothing_was_written(file):
    """Catches: hardly any copy goes, as cameras write empty fields."""
    assert _facts(file) == frozenset()


@pytest.mark.parametrize("left", [b"autumn trip\0junk", b"autumn trip" + bytes(20) + b"x"])
def test_a_caption_that_a_tool_cleaned_is_not_lost(left):
    """Catches: no copy goes, as a camera left the rest of an older text behind the caption."""
    assert held_by(_facts(exif({270: left})), _facts(xmp(bag("dc:description", "autumn trip", kind="Alt"))))


@pytest.mark.parametrize("fields", [
    [(270, 2, 20, 9_999)],
    [(tag, 2, 60, 8) for tag in (269, 270, 285, 315, 33432)],
], ids=["cut off", "all in the same bytes"])
def test_a_text_that_cannot_be_read_leaves_no_fingerprint(fields):
    """What is lost with the file is then not known. The picture still counts as one."""
    block = struct.pack(">2sHIH", b"MM", 42, 8, len(fields)) + b"".join(struct.pack(">HHII", *field) for field in fields) + bytes(4)
    assert _read(jpeg(_segment(0xE1, b"Exif\0\0" + block))) is None


def _with_blocks(kind: str, *blocks: bytes) -> bytes:
    if kind == "JPEG":
        return jpeg(*(_segment(0xE1, block) for block in blocks))
    data = _saved(Image.new("RGB", (8, 8)), kind, **({"exif": blocks[-1]} if kind == "WEBP" else {}))
    if kind == "WEBP":  # the file says that it holds none
        return data[:20] + bytes((data[20] & ~8,)) + data[21:]
    return data[:33] + b"".join(_chunk(b"eXIf", block[6:]) for block in blocks) + data[33:]


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_an_exif_block_that_is_not_read_must_be_in_both(kind):
    """Catches: Keep best deletes the small copy that holds the rating in its second block."""
    camera, rated = Image.Exif(), Image.Exif()
    camera[271], rated[18246] = "Maker", 5
    kept = _facts(_with_blocks(kind, camera.tobytes(), camera.tobytes()))
    for blocks in ((camera, rated), (camera, rated, camera), (rated, camera)):
        going, same = (_facts(_with_blocks(kind, *(block.tobytes() for block in blocks))) for _ in "ab")
        assert held_by(same, going)
        if kind != "WEBP" or blocks[-1] is rated:  # there only one is written
            assert not held_by(kept, going)


def test_a_file_with_very_many_places_has_no_fingerprint():
    """Keywords may be many. Dates and places are compared one by one."""
    assert len(_facts(xmp(bag("dc:subject", *map(str, range(500)))))) == 500
    assert _read(xmp(bag("Iptc4xmpExt:LocationShownCity", *map(str, range(101))))) is None


def test_a_note_that_the_rest_stands_elsewhere_counts():
    """The second part of a long XMP text is not read: a smaller copy may not lose it."""
    assert _facts(xmp("<xmpNote:HasExtendedXMP>0123</xmpNote:HasExtendedXMP>")) == {("text", "0123")}


@pytest.mark.parametrize(("chunk", "found"), [
    (_chunk(b"tEXt", b"Title\0autumn"), {("words", "autumn")}),
    (_chunk(b"zTXt", b"Author\0\0" + zlib.compress(b"Anna")), {("creator", "Anna")}),
    (_chunk(b"iTXt", b"Comment\0\0\0\0\0" + AUTUMN.encode()), {("words", AUTUMN)}),
    (_chunk(b"iTXt", b"Copyright\0\1\0\0\0" + zlib.compress(b"Anna")), {("rights", "Anna")}),
    (_chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"a" * 70_000)),
     {("words", hashlib.sha256(b"\0" + zlib.compress(b"a" * 70_000)).hexdigest())}),
    (_chunk(b"zTXt", b"Comment\0\0damaged"), {("words", hashlib.sha256(b"\0damaged").hexdigest())}),
    (_chunk(b"tEXt", b"Software\0a program"), set()),
    (_chunk(b"tEXt", b"date:modify\x002024-01-01"), set()),
])
def test_the_texts_of_a_png(chunk, found):
    data = _saved(Image.new("RGB", (8, 8)), "PNG")
    assert _facts(data[:33] + chunk + data[33:]) == found


def test_a_raw_file_says_the_same_as_a_photo():
    bare = picture_digest(_raw())
    full = picture_digest(_raw((315, 2, b"Anna\0"), (18246, 3, b"\x05\0")))
    assert full.content == bare.content
    assert full.facts - bare.facts == {("creator", "Anna"), ("rating", 5.0)}


# --- Videos ----------------------------------------------------------------


def _data(text: str | bytes, kind: int = 1) -> bytes:
    return _box(b"data", struct.pack(">II", kind, 0), text if isinstance(text, bytes) else text.encode())


def _named(name: str, value: bytes) -> bytes:
    """A note with a name of its own, as iTunes and Music apps write it."""
    return _box(b"----", _box(b"mean", bytes(4), b"com.example"), _box(b"name", bytes(4), name.encode()), value)


def _list(*entries: bytes) -> bytes:
    return _box(b"meta", bytes(4), _box(b"hdlr", bytes(24)), _box(b"ilst", *entries))


def _keys(*entries: tuple[str, bytes]) -> bytes:
    names = b"".join(_box(b"mdta", name.encode()) for name, _ in entries)
    values = b"".join(_box(struct.pack(">I", number), value) for number, (_, value) in enumerate(entries, 1))
    return _box(b"hdlr", bytes(8), b"mdta", bytes(12)) + _box(b"keys", struct.pack(">II", 0, len(entries)), names) + _box(b"ilst", values)


def _xtra(name: str, kind: int, *values: bytes) -> bytes:
    body = struct.pack(">I", len(name)) + name.encode() + struct.pack(">I", len(values))
    body += b"".join(struct.pack(">IH", len(value) + 6, kind) + value for value in values)
    return _box(b"Xtra", struct.pack(">I", len(body) + 4) + body)


@pytest.mark.parametrize(("notes", "found"), [
    ({"place": _box(b"\xa9nam", struct.pack(">HH", 6, 0) + b"autumn")}, {("words", "autumn")}),
    ({"place": _box(b"meta", bytes(4), _box(b"hdlr", bytes(24)), _box(b"ilst", _box(b"\xa9cmt", _data(AUTUMN)), _box(b"\xa9too", _data("a program"))))},
     {("words", AUTUMN)}),
    ({"more": _box(b"meta", _keys(
        ("com.apple.quicktime.title", _data("autumn")), ("com.apple.quicktime.author", _data("Anna")),
        ("com.apple.quicktime.keywords", _data("trip".encode("utf-16-be"), 2)), ("com.apple.quicktime.rating.user", _data(struct.pack(">f", 4), 23)),
        ("com.apple.quicktime.software", _data("17.1")), ("com.apple.quicktime.content.identifier", _data("ABC"))))},
     {("words", "autumn"), ("creator", "Anna"), ("keyword", "trip"), ("rating", 4.0)}),
    ({"place": _xtra("WM/SharedUserRating", 19, struct.pack("<Q", 99)) + _xtra("WM/Category", 8, wide("trip"), wide("Kyoto"))},
     {("rating", 5.0), ("keyword", "trip"), ("keyword", "Kyoto")}),
    ({"place": _box(b"titl", bytes(4), b"\x15\xc7", AUTUMN.encode() + b"\0") + _box(b"kywd", bytes(4), b"\x15\xc7\x02", b"\x05trip\0\x06Kyoto\0")},
     {("words", AUTUMN), ("keyword", "trip"), ("keyword", "Kyoto")}),
    ({"place": _list(_box(b"auth", _data("Anna")), _box(b"perf", _data("Bob")), _box(b"\xa9pub", _data("Eve")), _box(b"sdes", _data("autumn")),
                     _named("RATING", _data("80")), _named("Lyrics", _data("la la")))},
     {("creator", "Anna"), ("person", "Bob"), ("creator", "Eve"), ("words", "autumn"), ("rating", 4.0), ("words", "la la")}),
    ({"place": _list(_box(b"rate", _data("100")))}, {("rating", 5.0)}),
    ({"place": _box(b"\xa9com", _data("Anna"))}, {("creator", "Anna")}),
    ({"place": _box(b"urat", bytes(7), b"\4") + _box(b"titl", bytes(4), b"\x15\xc7\xfe\xff", AUTUMN.encode("utf-16-be") + b"\0\0")},
     {("rating", 4.0), ("words", AUTUMN)}),
    ({"place": _box(b"titl", b"\1\0\0\0", b"autumn")}, {("words", hashlib.sha256(b"\1\0\0\0autumn").hexdigest())}),
    ({"place": _packet('xmp:Rating="4"', 'photoshop:Headline="autumn"')}, {("rating", 4.0), ("words", "autumn")}),
], ids=["QuickTime", "iTunes and ffmpeg", "an iPhone", "Windows Explorer", "a mobile phone", "a list with other names", "a list with a rating", "a box in the box", "a phone with a rating",
        "a version nobody knows", "the XMP text of a photo"])
def test_what_somebody_wrote_into_a_video_is_lost_with_it(notes, found):
    full, bare = _digest(_movie(date=0, **notes)), _digest(_movie(date=0))
    assert full.content == bare.content
    assert full.facts == found


def test_two_boxes_of_notes_are_both_read():
    """The first one ends with zeros, as QuickTime writes it."""
    note = _box(b"\xa9nam", struct.pack(">HH", 6, 0) + b"autumn")
    data = _movie(date=0) + _box(b"udta", bytes(4)) + _box(b"udta", note)
    assert _digest(data).facts == {("words", "autumn")}


@pytest.mark.parametrize("notes", [
    struct.pack(">I4s", 999, b"\xa9nam") + b"cut off",
    _box(b"\xa9nam", struct.pack(">HH", 99, 0) + b"autumn"),
    _box(b"Xtra", struct.pack(">II", 60, 5) + b"Title" + struct.pack(">IIH", 1, 4, 8) + bytes(40)),
    _box(b"Xtra", struct.pack(">II", 20, 5) + b"Title" + struct.pack(">IIH", 1, 26, 8) + bytes(40)),
    bytes(4) + _box(b"\xa9nam", struct.pack(">HH", 6, 0) + b"autumn"),
], ids=["a damaged box", "a text that is too long", "a damaged value", "a value longer than its entry", "a text behind the end"])
def test_a_video_whose_notes_cannot_be_read_has_no_fingerprint(notes):
    assert _digest(_movie(place=notes)) is None


def test_notes_in_notes_in_notes_are_not_followed_for_ever():
    notes = _box(b"\xa9nam", struct.pack(">HH", 6, 0) + b"autumn")
    for _ in range(300):
        notes = _box(b"meta", bytes(4), _box(b"hdlr", bytes(24)), notes)
    assert _digest(_movie(place=notes)) is None


@pytest.mark.parametrize("size", [1, 4])
def test_the_time_to_read_grows_only_with_the_file(size):
    """Catches: a file of one megabyte that keeps a scan busy for a minute."""
    count = size * 5_000
    long_name = _box(b"keys", struct.pack(">II", 0, 1), _box(b"mdta", b"a" * count * 8))
    movie = _movie(date=0, more=_box(b"meta", _box(b"hdlr", bytes(24)), long_name, _box(b"ilst", struct.pack(">II", 8, 1) * count)))
    text = _chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"a " * 32_000, 9))
    picture = _saved(Image.new("RGB", (8, 8)), "PNG")
    picture = picture[:-12] + text * count + picture[-12:]
    start = time.perf_counter()
    assert _digest(movie) is not None
    assert picture_digest(picture) is not None
    assert time.perf_counter() - start < 5


# --- A whole scan ----------------------------------------------------------


@pytest.mark.parametrize("rated", ["Downloads/IMG_1 copy (1).jpg", "a downloads/IMG_3 copy (1).jpg"])
@pytest.mark.parametrize("marking", [True, False], ids=["the scan marks", "only Keep best"])
def test_the_file_with_the_rating_stays_and_the_other_one_goes(tmp_path: Path, rated, marking):
    """Catches: the file with five stars goes, as its name looks like that of a copy; or
    both stay, though one holds it all; or the scan and Keep best name two files."""
    other = "IMG_2.jpg"
    (tmp_path / rated).parent.mkdir()
    for name in (rated, other):
        _photo(tmp_path / name, 1)
    data = (tmp_path / rated).read_bytes()
    (tmp_path / rated).write_bytes(data[:2] + _segment(0xE1, XMP_HEAD + _packet('xmp:Rating="5"')) + data[2:])
    rows = _scan(tmp_path, auto_select_enabled=marking)
    assert [name for name, row in rows.items() if row["user_decision"] == "delete"] == [other] * marking
    (group,) = load_review(str(tmp_path / "manifest.sqlite"))["groups"]
    suggested = {row["suggestion"]: Path(row["file_path"]).name for row in group["items"]}
    assert suggested == {"keep": Path(rated).name, "delete": other}
    copies = read_copies(str(tmp_path / "manifest.sqlite")) or {}  # what the simple cleanup shows
    assert {Path(copy.path).name: Path(copy.of).name for copy in copies.values()} == (
        {other: Path(rated).name} if marking else {}
    )


SIMILAR_MAY_GO = {"auto_select_rules": replace(DEFAULT_RULES, b8=False), "auto_select_confirm_below": "medium"}


@pytest.mark.parametrize("options", [
    {}, {"auto_select_enabled": False}, {"auto_select_rules": replace(DEFAULT_RULES, b3=False)},
    {"auto_select_enabled": False, **SIMILAR_MAY_GO}, {"auto_select_aggressive_delete": False, **SIMILAR_MAY_GO},
], ids=["auto-select on", "off", "on, exact copies spared", "off, similar ones let go", "on without marking, the same"])
def test_keep_best_offers_no_file_that_holds_a_text_of_its_own(tmp_path: Path, options):
    """Catches: after a scan without auto-select, "Keep best" offers the only file with
    the five stars, because nothing had asked what is in it."""
    for name, text in (("a.jpg", 'photoshop:Headline="a day out"'), ("b.jpg", 'xmp:Rating="5"')):
        _photo(tmp_path / name, 1)
        data = (tmp_path / name).read_bytes()
        (tmp_path / name).write_bytes(data[:2] + _segment(0xE1, XMP_HEAD + _packet(text)) + data[2:])
    assert "delete" not in {row["user_decision"] for row in _scan(tmp_path, **options).values()}
    (group,) = load_review(str(tmp_path / "manifest.sqlite"))["groups"]
    assert "delete" not in {row["suggestion"] for row in group["items"]}
