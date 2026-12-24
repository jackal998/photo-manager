"""``scanner.heif``: a damaged HEIC is a file that cannot be read, not the end of the program."""
from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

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


def _item(version: int, number: bytes, rest: bytes) -> bytes:
    body = b"infe" + bytes((version, 0, 0, 0)) + number + b"\0\0" + rest
    return (len(body) + 4).to_bytes(4, "big") + body


def _file(*items: bytes, long_box: bool = False) -> io.BytesIO:
    items_box = b"\0\0\0\0" + b"".join(items)
    head = b"\0\0\0\1meta" + (len(items_box) + 16).to_bytes(8, "big") if long_box else (
        (len(items_box) + 8).to_bytes(4, "big") + b"meta")
    # What stands after the list is picture data: the same letters mean nothing there.
    return io.BytesIO(b"\0\0\0\x0cftypheic" + head + items_box + b"\0\0\0\x20mdat" + _item(2, b"\0\1", b"\xff\xff\xff\xff"))


@pytest.mark.parametrize(("file", "damaged"), [
    (_file(_item(2, b"\0\xff", b"hvc1\0")), False),
    (_file(_item(3, b"\0\0\0\xff", b"hvc1\0")), False),
    (_file(_item(2, b"\0\1", b"mime" + "照片".encode() + b"\0text/plain\0")), False),
    (_file(_item(2, b"\0\1", b"hvc1\0"), _item(2, b"\0\2", b"mime\0te\x80t\0")), True),
    (_file(_item(3, b"\0\0\0\1", b"\xc3vc1\0")), True),
    (_file(_item(2, b"\0\1", b"hvc\xe7\0"), long_box=True), True),
    (io.BytesIO(b"\0\0\0\x04ftypheic"), False),
], ids=["an item with a high number", "a long number", "a name in Chinese", "the second item", "a damaged type",
        "a list with a long size", "an impossible size"])
def test_only_text_that_is_no_text_counts_as_damage(file, damaged):
    """Refusing too much would hide good photos from the scan."""
    assert heif.has_damaged_text(file) is damaged
