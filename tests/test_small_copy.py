"""scanner.small_copy — a smaller copy may be deleted only when the larger file shows
everything it shows. Nearly every test here is a picture that must NOT pass."""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageCms, ImageDraw, ImageEnhance

from qa.web._small_copy import receipt, write_small_copy
from scanner.small_copy import copy_difference, is_reduced_copy


def _saved(picture: Image.Image, path: Path, **save) -> Path:
    picture.save(path, **save)
    return path


@pytest.fixture
def photo(tmp_path) -> Path:
    return _saved(receipt(), tmp_path / "photo.jpg", quality=94)


def _reduced(picture: Image.Image, width: int = 960) -> Image.Image:
    return picture.resize((width, width * picture.height // picture.width), Image.Resampling.LANCZOS)


class TestRealCopiesPass:
    @pytest.mark.parametrize("quality", [92, 75, 55])
    @pytest.mark.parametrize("width", [600, 960, 1300])
    def test_reduced_and_compressed(self, photo, tmp_path, width, quality):
        copy = _saved(_reduced(receipt(), width), tmp_path / "c.jpg", quality=quality)
        assert is_reduced_copy(photo, copy)

    def test_sent_twice_and_as_png_or_heic(self, photo, tmp_path):
        once = _saved(_reduced(receipt(), 1300), tmp_path / "once.jpg", quality=80)
        with Image.open(once) as sent:
            twice = _saved(_reduced(sent), tmp_path / "twice.jpg", quality=80)
        assert is_reduced_copy(photo, twice)
        assert is_reduced_copy(photo, _saved(_reduced(receipt()).convert("RGBA"), tmp_path / "c.png"))
        heic = _saved(receipt(), tmp_path / "photo.heic", quality=90)
        assert is_reduced_copy(heic, twice)

    def test_an_app_that_reduces_with_a_shift_of_less_than_a_pixel(self, photo, tmp_path):
        moved = receipt().resize((960, 1280), Image.Resampling.LANCZOS, box=(1.4, 1.4, 1500, 2000))
        assert is_reduced_copy(photo, _saved(moved, tmp_path / "c.jpg", quality=85))

    def test_a_photo_that_carries_its_rotation_and_a_copy_turned_for_good(self, tmp_path):
        exif = Image.Exif()
        exif[0x0112] = 6
        lying = _saved(receipt().rotate(90, expand=True), tmp_path / "p.jpg", quality=94, exif=exif.tobytes())
        assert is_reduced_copy(lying, _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=80))

    def test_a_colour_profile_that_was_dropped_or_applied(self, tmp_path):
        """A messenger removes the profile, with or without converting the colours.
        This profile swaps red and green, so the two copies look very different."""
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        swapped = srgb.tobytes().replace(b"rXYZ", b"????").replace(b"gXYZ", b"rXYZ").replace(b"????", b"gXYZ")
        photo = _saved(receipt(), tmp_path / "p.jpg", quality=94, icc_profile=swapped)
        converted = ImageCms.profileToProfile(receipt(), ImageCms.ImageCmsProfile(io.BytesIO(swapped)), srgb)
        dropped = _saved(_reduced(receipt()), tmp_path / "dropped.jpg", quality=80)
        applied = _saved(_reduced(converted), tmp_path / "applied.jpg", quality=80)
        assert is_reduced_copy(photo, dropped) and is_reduced_copy(photo, applied)
        assert not is_reduced_copy(dropped, _saved(_reduced(converted, 700), tmp_path / "x.jpg", quality=80))


class TestAnotherPictureStays:
    def test_one_changed_digit(self, tmp_path):
        photo, copy = write_small_copy(tmp_path)
        assert is_reduced_copy(photo, copy)
        photo, copy = write_small_copy(tmp_path, changed=True)
        assert not is_reduced_copy(photo, copy)

    @pytest.mark.parametrize("edit", [
        lambda image: ImageEnhance.Brightness(image).enhance(1.08),
        lambda image: ImageEnhance.Contrast(image).enhance(1.2),
        lambda image: image.convert("L").convert("RGB"),
        lambda image: image.crop((15, 20, 1485, 1980)),
        lambda image: image.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
        lambda image: image.rotate(180),
        lambda image: image.resize((1500, 1900)),
    ], ids=["brighter", "contrast", "black and white", "cropped", "mirrored", "turned", "squeezed"])
    def test_an_edit_the_user_made(self, photo, tmp_path, edit):
        assert not is_reduced_copy(photo, _saved(_reduced(edit(receipt())), tmp_path / "c.jpg", quality=85))

    def test_a_mark_in_another_colour_of_the_same_brightness(self, tmp_path):
        """Only the colour planes can see it."""
        plain = Image.new("RGB", (1600, 1200), (120, 120, 120))
        marked = plain.copy()
        ImageDraw.Draw(marked).ellipse((700, 500, 800, 600), fill=(200, 86, 120))
        photo = _saved(plain, tmp_path / "p.jpg", quality=94)
        assert not is_reduced_copy(photo, _saved(marked.resize((800, 600)), tmp_path / "c.jpg", quality=85))


class TestCannotTell:
    def test_a_copy_that_also_carries_a_clip_or_a_second_picture(self, photo, tmp_path):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        assert is_reduced_copy(photo, copy)
        copy.write_bytes(copy.read_bytes() + b"\0\0\0\x18ftypmp42" + bytes(400))
        assert copy_difference(photo, copy) is None
        pair = tmp_path / "pair.jpg"
        _reduced(receipt()).save(pair, "MPO", save_all=True, append_images=[_reduced(receipt("7"))])
        assert copy_difference(photo, pair) is None

    def test_a_picture_too_large_to_decode_does_not_stop_the_scan(self, photo, tmp_path, monkeypatch):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)
        assert copy_difference(photo, copy) is None

    def test_unreadable_or_cut_files(self, photo, tmp_path):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        cut = tmp_path / "cut.jpg"
        cut.write_bytes(copy.read_bytes()[:-9000])
        assert copy_difference(photo, cut) is None and not is_reduced_copy(photo, cut)
        assert copy_difference(tmp_path / "gone.jpg", copy) is None
        cut.write_bytes(photo.read_bytes()[:-60_000])
        assert copy_difference(cut, copy) is None

    def test_a_tiny_copy_and_a_copy_larger_than_the_kept_file(self, photo, tmp_path):
        tiny = _saved(_reduced(receipt(), 300), tmp_path / "tiny.jpg", quality=90)
        assert copy_difference(photo, tiny) is None
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=90)
        assert copy_difference(copy, photo) is None

    def test_transparent_and_animated_pictures(self, photo, tmp_path):
        clear = _reduced(receipt()).convert("RGBA")
        clear.putpixel((5, 5), (238, 240, 244, 0))
        assert copy_difference(photo, _saved(clear, tmp_path / "c.png")) is None
        still = _reduced(receipt())
        moving = _saved(still, tmp_path / "c.webp", save_all=True, append_images=[_reduced(receipt("9"))])
        assert copy_difference(photo, moving) is None
