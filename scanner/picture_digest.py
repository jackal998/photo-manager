"""A fingerprint of the picture inside a file, without its metadata.

Two files with the same fingerprint show exactly the same pixels, so one is a
copy of the other even when a tool rewrote the date, the place or the keywords.
It is taken in the hash pass from bytes already in memory: no file is read
twice. Auto-select reads it to decide that a file may go (``core.services.
auto_select``), so every doubt answers ``None``, which matches nothing.

* JPEG: the compressed picture up to its end marker, with the segments that
  change how it looks. No decode.
* TIFF-based RAW (DNG, CR2, NEF, ARW, ...): every image in the file, sensor data
  and previews, with the tags that change how it looks. No decode.
* PNG, WebP, HEIC: the decoded pixels and the colour profile.

What a file carries BESIDE its picture (a motion clip after a JPEG, the HDR layer
of a HEIC) is not in here. The caller compares file sizes for that.
"""
from __future__ import annotations

import hashlib
import io

from PIL import Image, TiffImagePlugin

# TIFF tags that change how the picture looks: size, bit depth, compression,
# colour model, orientation, channels, then the DNG black and white level, crop,
# colour matrices, white balance and exposure.
_LOOK_TAGS = (
    256, 257, 258, 259, 262, 274, 277,
    50714, 50717, 50719, 50720, 50721, 50722, 50728, 50730,
)
# Where an IFD keeps its image bytes: strips, tiles, or one embedded JPEG.
_IMAGE_TAGS = ((273, 279), (324, 325), (513, 514))
_SUB_IFDS = 330

# Rows hashed at a time: a second copy of a 48 MP picture would cost 144 MB.
_STRIP_ROWS = 512

# Decoded modes that hold the whole picture in 8 bits per channel.
_EXACT_MODES = frozenset({"RGB", "RGBA", "RGBX", "L", "LA", "P", "1"})


def jpeg_digest(data: bytes, orientation: int) -> bytes | None:
    """Fingerprint a JPEG. ``None`` when it is not one or has no end marker."""
    if data[:2] != b"\xff\xd8":
        return None
    view = memoryview(data)
    digest = hashlib.sha256(f"jpeg {orientation}".encode())
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:  # fill byte before a marker
            at += 1
            continue
        if marker == 0xDA:
            # Inside the picture data FF is always escaped, so the first end
            # marker is the real one. A preview sits in the segments above.
            end = data.find(b"\xff\xd9", at)
            if end < 0:
                return None
            digest.update(view[at:end])
            return digest.digest()
        after = at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        if _changes_the_look(marker, data[at + 4:at + 16]):
            digest.update(view[at:after])
        at = after
    return None


def _changes_the_look(marker: int, head: bytes) -> bool:
    """False for the metadata segments (APPn, comment) of a JPEG, except the
    colour profile (APP2) and the Adobe colour transform (APP14)."""
    if marker == 0xE2:
        return head.startswith(b"ICC_PROFILE")
    return marker == 0xEE or not (0xE0 <= marker <= 0xEF or marker == 0xFE)


def tiff_digest(data: bytes) -> bytes | None:
    """Fingerprint a TIFF-based RAW. ``None`` when it is not one, or when the
    images found are less than half of the file: the sensor data then sits
    somewhere this reader does not know, and equal previews prove nothing."""
    if data[:4] not in (b"II*\x00", b"MM\x00*"):
        return None
    view = memoryview(data)
    stream = io.BytesIO(data)
    digest = hashlib.sha256(b"tiff")
    todo = [int.from_bytes(data[4:8], "little" if data[:2] == b"II" else "big")]
    seen: set[int] = set()
    covered = 0
    while todo:
        offset = todo.pop(0)
        if not offset or offset in seen:
            continue
        seen.add(offset)
        ifd = TiffImagePlugin.ImageFileDirectory_v2(data[:8])
        stream.seek(offset)
        ifd.load(stream)
        digest.update(repr([(tag, ifd.get(tag)) for tag in _LOOK_TAGS]).encode())
        for offsets_tag, sizes_tag in _IMAGE_TAGS:
            for start, size in zip(_numbers(ifd, offsets_tag), _numbers(ifd, sizes_tag)):
                if start + size > len(data):
                    return None
                digest.update(view[start:start + size])
                covered += size
        todo += [*_numbers(ifd, _SUB_IFDS), ifd.next]
    return digest.digest() if covered * 2 >= len(data) else None


def _numbers(ifd: TiffImagePlugin.ImageFileDirectory_v2, tag: int) -> tuple[int, ...]:
    """The tag's value as a tuple; empty when the tag is absent."""
    value = ifd.get(tag)
    if value is None:
        return ()
    return tuple(value) if isinstance(value, tuple) else (value,)


def pixel_digest(source: Image.Image, upright: Image.Image, kind: str) -> bytes | None:
    """Fingerprint a decoded picture. ``source`` is the opened file (its mode,
    colour profile and transparency), ``upright`` its RGB pixels at full size,
    ``kind`` the file type: a converted copy is never its original's twin.

    ``None`` for more than 8 bits per channel, which RGB cannot hold, and for a
    file with several pictures, of which only the first was decoded."""
    if source.mode not in _EXACT_MODES or getattr(source, "n_frames", 1) != 1:
        return None
    profile = source.info.get("icc_profile") or b""
    pixels = source.convert("RGBA") if source.has_transparency_data else upright
    digest = hashlib.sha256(f"{kind} {pixels.mode} {pixels.size} {len(profile)}".encode())
    digest.update(profile)
    width, height = pixels.size
    for top in range(0, height, _STRIP_ROWS):
        strip = pixels.crop((0, top, width, min(top + _STRIP_ROWS, height)))
        digest.update(strip.tobytes())
    return digest.digest()


def digest_or_none(make, *args) -> bytes | None:
    """``make(*args)``, or ``None`` when it fails. The fingerprint is an extra:
    a damaged file must keep its hashes, and without a fingerprint it simply
    stays for the user to decide."""
    try:
        return make(*args)
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        # Deliberately broad, as for the thumbnail: Pillow reports a damaged
        # file with whatever its parser tripped on.
        return None
