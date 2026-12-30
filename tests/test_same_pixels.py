"""scanner.same_pixels — only a file that shows exactly the kept picture passes. Nearly
every test here is a pair that must NOT pass."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageCms

from qa.web._small_copy import receipt
from scanner.same_pixels import show_the_same
from scanner.small_copy import NotCompared


def _again(path: Path, exif: Image.Exif | None = None, **save) -> Path:
    """The same stored values as in ``photo``, packed in another way. Pillow cannot
    repack a JPEG without compressing it again, so both come from one picture."""
    exif = exif or Image.Exif()
    receipt().resize((750, 1000)).save(path, quality=90, optimize=True, exif=exif.tobytes(), **save)
    return path


@pytest.fixture
def photo(tmp_path) -> Path:
    receipt().resize((750, 1000)).save(tmp_path / "photo.jpg", quality=90)
    return tmp_path / "photo.jpg"


@pytest.mark.parametrize("progressive", [False, True])
def test_the_same_picture_packed_in_another_way(photo, tmp_path, progressive):
    exif = Image.Exif()
    exif[0x0131] = "an online album"
    copy = _again(tmp_path / "c.jpg", exif, progressive=progressive)
    assert copy.read_bytes() != photo.read_bytes()
    assert show_the_same(photo, copy) and show_the_same(copy, photo)


@pytest.mark.parametrize("quality", [75, 90, 98])
def test_a_photo_that_was_compressed_again(photo, tmp_path, quality):
    """Catches: Keep best offers the camera's file as the copy of a later save. Neither
    file may pass, because the pictures do not tell which one came first."""
    with Image.open(photo) as image:
        image.convert("RGB").save(tmp_path / "c.jpg", quality=quality)
    assert not show_the_same(photo, tmp_path / "c.jpg")
    assert not show_the_same(tmp_path / "c.jpg", photo)


def test_one_dot_that_differs(tmp_path):
    picture = Image.new("RGB", (640, 480), (120, 130, 140))
    picture.save(tmp_path / "p.jpg", quality=95)
    picture.paste((130, 130, 140), (639, 479, 640, 480))
    picture.save(tmp_path / "c.jpg", quality=95)
    assert not show_the_same(tmp_path / "p.jpg", tmp_path / "c.jpg")


def test_the_same_values_shown_in_another_way(photo, tmp_path):
    """An app that drops or adds a colour profile, a colour space, or the rotation."""
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    turned, adobe, unnamed = Image.Exif(), Image.Exif(), Image.Exif()
    unnamed[0x8769] = {0xA001: 65535}
    turned[0x0112] = 6
    adobe[0x8769] = {0xA005: {1: "R03"}}
    others = [
        _again(tmp_path / "profile.jpg", icc_profile=profile),
        _again(tmp_path / "turned.jpg", turned),
        _again(tmp_path / "adobe.jpg", adobe),
        _again(tmp_path / "unnamed.jpg", unnamed),
    ]
    with Image.open(others[2]) as image:
        assert image.getexif().get_ifd(0xA005)[1] == "R03", "the mark was not written"
    for other in others:
        assert not show_the_same(photo, other), other.name
        assert not show_the_same(other, photo), other.name


def test_the_same_look_named_in_another_way(photo, tmp_path):
    """No colour space means sRGB, and no orientation means upright."""
    plain = Image.Exif()
    plain[0x0112] = 1
    plain[0x8769] = {0xA001: 1}
    copy = _again(tmp_path / "c.jpg", plain)
    assert show_the_same(photo, copy) and show_the_same(copy, photo)


def _xmp(properties: str) -> bytes:
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        f'<rdf:Description {properties}/></rdf:RDF></x:xmpmeta>'
    ).encode()


@pytest.mark.parametrize("more", [
    {"xmp": _xmp('xmlns:G="http://ns.google.com/photos/1.0/panorama/" G:ProjectionType="equirectangular"')},
    {"xmp": _xmp('xmlns:c="http://ns.adobe.com/camera-raw-settings/1.0/" c:Exposure2012="+1.00"')},
    {"extra": b"\xff\xe1\x00\x29http://ns.adobe.com/xmp/extension/\0abcd"},
], ids=["a 360 degree photo", "edits of Lightroom", "a second picture in XMP"])
def test_what_only_one_file_holds_beside_the_picture(photo, tmp_path, more):
    """Catches: the photo that opens as a 360 degree view goes for a flat one."""
    copy = _again(tmp_path / "c.jpg", **more)
    assert not show_the_same(photo, copy)
    assert show_the_same(copy, photo), "the kept file may hold more"


def test_a_clip_behind_a_picture_without_a_certain_end(photo, tmp_path):
    """The scan then takes the clip for a part of the picture and does not list it."""
    copy = _again(tmp_path / "c.jpg")
    assert copy.read_bytes().endswith(b"\xff\xd9")
    copy.write_bytes(copy.read_bytes()[:-2] + b"\xff\xe1\0\0\xff\xd9" + b"\0\0\0\x18ftypmp42")
    with pytest.raises(NotCompared):
        show_the_same(photo, copy)


def test_a_title_is_no_loss(photo, tmp_path):
    copy = _again(tmp_path / "c.jpg", xmp=_xmp('xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="3"'))
    assert show_the_same(photo, copy)


def test_files_that_cannot_be_compared(photo, tmp_path):
    with Image.open(photo) as image:
        image.save(tmp_path / "c.png")
    assert not show_the_same(photo, tmp_path / "c.png") and not show_the_same(tmp_path / "c.png", photo)
    # Cut off: the rest is grey on the screen. Two equal halves prove nothing either.
    half = photo.read_bytes()[: photo.stat().st_size // 2]
    for name in ("a.jpg", "b.jpg"):
        (tmp_path / name).write_bytes(half)
    for kept in (photo, tmp_path / "a.jpg"):
        with pytest.raises(NotCompared):  # nobody can tell it from a drive that failed for a moment
            show_the_same(kept, tmp_path / "b.jpg")
