"""``scanner.heif``: a damaged HEIC is a file that cannot be read, not the end of the program."""
from __future__ import annotations

import io
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image
from pillow_heif import options

from scanner import heif

REPO = Path(__file__).resolve().parent.parent
XMP = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"></x:xmpmeta>'


def _heic() -> bytes:
    heif.register()
    exif = Image.Exif()
    exif[0x0110] = "camera"
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (70, 110, 160)).save(buffer, "HEIF", exif=exif.tobytes(), xmp=XMP)
    return buffer.getvalue()


def _with(old: bytes, new: bytes) -> bytes:
    data = _heic()
    assert data.count(old) >= 1
    assert len(old) == len(new)
    return data.replace(old, new, 1)


DAMAGED = {
    "the type of an item": (b"\0Exif", b"\0E\xf3if"),
    "the type of its content": (b"rdf+xml", b"rdf\xffxml"),
}


@pytest.mark.parametrize("module", ["scanner.hasher", "infrastructure.image_service"])
@pytest.mark.parametrize("damage", DAMAGED.values(), ids=DAMAGED.keys())
def test_a_damaged_heic_does_not_end_the_program(tmp_path, module, damage):
    """One flipped byte ended the whole app, during a scan and when a preview was shown.
    Python cannot catch it, so this runs in a process of its own."""
    path = tmp_path / "damaged.heic"
    path.write_bytes(_with(*damage))
    code = (
        f"import sys, {module}\nfrom PIL import Image, UnidentifiedImageError\n"
        "try:\n    Image.open(sys.argv[1])\nexcept UnidentifiedImageError:\n    print('refused')"
    )
    done = subprocess.run([sys.executable, "-c", code, str(path)], cwd=REPO, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout.strip()) == (0, "refused"), done.stderr[-500:]


def test_an_ordinary_heic_opens():
    with Image.open(io.BytesIO(_heic())) as image:
        assert image.format == "HEIF"
        assert image.getexif()[0x0110] == "camera"


def _box(kind: bytes, body: bytes, long: bool = False) -> bytes:
    if long:
        return b"\0\0\0\1" + kind + (len(body) + 16).to_bytes(8, "big") + body
    return (len(body) + 8).to_bytes(4, "big") + kind + body


def _item(version: int, number: bytes, rest: bytes, long: bool = False) -> bytes:
    return _box(b"infe", bytes((version, 0, 0, 0)) + number + b"\0\0" + rest, long)


def _file(*items: bytes, long: bool = False, before: bytes = b"") -> io.BytesIO:
    listed = _box(b"iinf", b"\0\0\0\0" + len(items).to_bytes(2, "big") + b"".join(items), long)
    # What stands outside the list is picture data: the same letters mean nothing there.
    data = _box(b"mdat", _item(2, b"\0\1", b"\xff\xff\xff\xff"))
    return io.BytesIO(_box(b"ftyp", b"heic") + before + data + _box(b"meta", b"\0\0\0\0" + listed, long) + data)


@pytest.mark.parametrize(("file", "damaged"), [
    (_file(_item(2, b"\0\xff", b"hvc1\0")), False),
    (_file(_item(3, b"\0\0\0\xff", b"hvc1\0")), False),
    (_file(_item(2, b"\0\1", b"mime" + "照片".encode() + b"\0text/plain\0")), False),
    (_file(_item(2, b"\0\1", b"mimecaf\xe9\0text/plain\0")), False),
    (_file(_item(2, b"\0\1", b"hvc1winfe.jpg\0"), _item(2, b"\xff\xff", b"hvc1\0")), False),
    (_file(_item(0, b"\0\1", "照片".encode() + b"\0text/plain\0")), False),
    (_file(_item(2, b"\0\1", b"hvc1\0"), _item(2, b"\0\2", b"mime\0te\x80t\0")), True),
    (_file(_item(0, b"\0\1", b"name\0te\x80t\0")), True),
    (_file(_item(3, b"\0\0\0\1", b"\xc3vc1\0")), True),
    (_file(_item(2, b"\0\1", b"hvc\xe7\0"), long=True), True),
    (_file(_item(2, b"\0\1", b"hvc\xe7\0", long=True)), True),
    (_file(_item(2, b"\0\1", b"hvc\xe7\0"), before=_box(b"meta", b"")), True),
    (io.BytesIO(b"\0\0\0\x04ftypheic"), False),
], ids=["an item with a high number", "a long number", "a name in Chinese", "a name in another code", "a name with infe",
        "an old item", "the second item", "a damaged old item", "a damaged type", "a list with a long size",
        "an item with a long size", "an empty list before", "an impossible size"])
def test_only_text_that_is_no_text_counts_as_damage(file, damaged):
    """Refusing too much would hide good photos from the scan."""
    assert heif.has_damaged_text(file) is damaged


@pytest.mark.parametrize(("file", "threads"), [
    (_file(_item(2, b"\0\1", b"hvc1\0"), _item(2, b"\0\2", b"grid\0")), options.DECODE_THREADS),
    (_file(_item(2, b"\0\1", b"hvc1\0")), 1),
    (io.BytesIO(b"no photo"), 1),
], ids=["in tiles, as a camera stores it", "in one piece", "damaged"])
def test_only_a_photo_in_tiles_keeps_several_threads_busy(file, threads):
    """Catches: a page of photos without tiles is decoded one by one on an idle processor."""
    assert heif.decoding_threads(file.getvalue()) == threads


def test_a_hostile_file_does_not_take_long():
    """Catches: 937 KB of item letters took 12 seconds, because each one read all that follows."""
    def seconds(items: int) -> float:
        file = _file(*[_item(2, b"\0\1", b"mime" + b"\0\0\0\xffinfe" * 8)] * items)
        start = time.perf_counter()
        heif.has_damaged_text(file)
        return time.perf_counter() - start

    assert seconds(16_000) < 40 * max(seconds(2_000), 0.001)
