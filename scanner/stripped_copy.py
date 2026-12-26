"""Is a JPEG the kept one with nothing but attachments taken off?

An app that hands out a photo often passes the compressed picture on as it is and drops
what hangs on it: the HDR layer, the maker note, the preview behind the picture. The two
fingerprints (:mod:`scanner.picture_digest`) differ then, because the kept file holds
more. That is no loss when the file goes that holds less. So this question has a
direction: is everything in the file that goes also in the one that stays?

The answer is yes only when the compressed picture and every table and profile that
decides how it looks are the same bytes in both files, and every date, place and note of
the one that goes is in the other too.
"""
from __future__ import annotations

import io
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from loguru import logger
from PIL import Image

from scanner.facts import Fact, held_by
from scanner.picture_digest import FACT, jpeg_pieces

# What a kept file may have more: the list of its further pictures, and the values for
# its HDR layer. Without them the first picture is shown as it is.
_ATTACHED = (b"MPF\0", b"urn:iso:std:iso:ts:21496")
# What a missing piece of metadata says is what a viewer takes without it.
_LOOK, _NOTE = "shown as", "note"
_SRGB = 1


class _Held(NamedTuple):
    pieces: Counter[tuple[str, bytes]]
    facts: frozenset[Fact]
    orientation: int
    colours: tuple[int, object]
    notes: frozenset[bytes]


def _held(path: Path) -> _Held:
    data = path.read_bytes()
    pieces: Counter[tuple[str, bytes]] = Counter()
    facts, notes = set(), set()
    with Image.open(io.BytesIO(data)) as opened:
        exif = opened.getexif()
        details = exif.get_ifd(0x8769)
        interop = exif.get_ifd(0xA005).get(1) if 0xA005 in details else None
        for name, part in jpeg_pieces(data, opened):
            if name == FACT:
                facts.add(part)
            elif name.startswith(_NOTE):
                notes.add(bytes(part))
            elif name != _LOOK and not bytes(part[4:44]).startswith(_ATTACHED):
                pieces[name, bytes(part)] += 1
    # No colour space means sRGB; any other value has to be the same.
    colours = (details.get(0xA001) or _SRGB, interop if interop != "R98" else None)
    return _Held(pieces, frozenset(facts), exif.get(0x0112, 1), colours, frozenset(notes - {b""}))


def holds_all_of(kept: Path, going: Path) -> bool:
    """True when nothing is lost with ``going`` as long as ``kept`` stays. Two JPEGs only;
    in any doubt, and for a file that cannot be read, the answer is no."""
    try:
        one, other = _held(kept), _held(going)
    except Exception as err:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        # Deliberately broad, as for the fingerprint: a damaged file stays for the user.
        logger.debug("Not compared piece by piece: {}", type(err).__name__)
        return False
    return (
        one.pieces == other.pieces
        and one.orientation == other.orientation
        and one.colours == other.colours
        and other.notes <= one.notes
        and held_by(one.facts, other.facts)
    )
