"""Two files of one video, with the same sound and picture byte for byte.

A tool wrote a rating into the second, the way exiftool does it in an MP4: as XMP in a box
of its own. Nothing here can be played. A scan reads the boxes only. Used by web scenario s57.
"""
from __future__ import annotations

import struct
from pathlib import Path

_XMP_NUMBER = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
_RATED = (
    b"<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x='adobe:ns:meta/'>"
    b"<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description rdf:about=''"
    b" xmlns:xmp='http://ns.adobe.com/xap/1.0/'><xmp:Rating>4</xmp:Rating></rdf:Description></rdf:RDF>"
    b"</x:xmpmeta><?xpacket end='w'?>"
)
_UPRIGHT = struct.pack(">9i", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
_TAKEN = 3_797_737_689  # 2024-05-05, in seconds since 1904


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def _movie(picture: bytes) -> bytes:
    start = _box(b"ftyp", b"mp42", bytes(4), b"mp42")
    dates = struct.pack(">4x2I", _TAKEN, _TAKEN)
    table = _box(
        b"stbl", _box(b"stsd", b"avc1"), _box(b"stsz", struct.pack(">III", 0, len(picture), 1)),
        _box(b"stco", struct.pack(">III", 0, 1, len(start) + 8)),
    )
    track = _box(
        b"trak",
        _box(b"tkhd", dates, struct.pack(">3I", 1, 0, 600), bytes(16), _UPRIGHT, struct.pack(">II", 640 << 16, 480 << 16)),
        _box(b"mdia", _box(b"mdhd", dates, struct.pack(">3I", 600, 600, 0)), _box(b"minf", table)),
    )
    header = _box(b"mvhd", dates, struct.pack(">3I", 600, 600, 0x10000), bytes(12), _UPRIGHT, bytes(24), struct.pack(">I", 2))
    return start + _box(b"mdat", picture) + _box(b"moov", header, track)


def write_movie_twins(folder: Path, *, other_take: bool) -> tuple[Path, Path]:
    """The plain file and the rated one. ``other_take``: one byte of the picture differs."""
    plain, rated = folder / "a_plain.mp4", folder / "b_rated.mp4"
    picture = bytes(range(256)) * 400
    plain.write_bytes(_movie(picture))
    if other_take:
        picture = picture[:-1] + b"\0"
    rated.write_bytes(_movie(picture) + _box(b"uuid", _XMP_NUMBER, _RATED))
    return plain, rated
