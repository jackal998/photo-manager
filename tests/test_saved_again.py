"""scanner.saved_again — a file is called the kept picture saved again only when every
block of it fits. Nearly every test here is a picture that must NOT pass."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageDraw, ImageFont

from qa.web._small_copy import receipt as _receipt
from scanner.saved_again import distance, is_saved_from

_ORIENTATION = 0x0112


def receipt(balance: str = "1,300") -> Image.Image:
    """In mid tones. A save cuts off what would be darker than black or brighter than
    white, and then even a real copy of low quality is not recognised."""
    return _receipt(balance).point(lambda level: 40 + level * 7 // 10)


def _saved(picture: Image.Image, path: Path, **save) -> Path:
    picture.save(path, **{"quality": 80, **save})
    return path


def _pixels(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


@pytest.fixture
def photo(tmp_path) -> Path:
    """With camera noise, so that compression has something to change."""
    noise = np.random.default_rng(3).normal(0, 5, (2000, 1500, 1))
    noisy = np.clip(np.asarray(receipt(), np.float32) + noise, 0, 255).astype(np.uint8)
    return _saved(Image.fromarray(noisy), tmp_path / "photo.jpg", quality=95)


class TestSavedAgain:
    @pytest.mark.parametrize("sampling", [0, 1, 2])
    @pytest.mark.parametrize("quality", [95, 85, 60, 30])
    def test_at_any_quality(self, photo, tmp_path, quality, sampling):
        assert is_saved_from(photo, _saved(_pixels(photo), tmp_path / "c.jpg", quality=quality, subsampling=sampling))

    def test_twice(self, photo, tmp_path):
        """The second save starts from a picture that is itself off by half a step."""
        once = _saved(_pixels(photo), tmp_path / "once.jpg", quality=95)
        assert is_saved_from(photo, _saved(_pixels(once), tmp_path / "twice.jpg", quality=70))

    def test_from_a_heic_and_from_a_png(self, photo, tmp_path):
        for name in ("p.heic", "p.png"):
            kept = _saved(_pixels(photo), tmp_path / name)
            assert is_saved_from(kept, _saved(_pixels(kept), tmp_path / "c.jpg")), name

    def test_a_photo_that_carries_its_rotation_and_a_copy_turned_for_good(self, photo, tmp_path):
        exif = Image.Exif()
        exif[_ORIENTATION] = 6
        lying = _saved(_pixels(photo).rotate(90, expand=True), tmp_path / "p.jpg", quality=95, exif=exif.tobytes())
        upright = _pixels(lying).rotate(-90, expand=True)
        assert is_saved_from(lying, _saved(upright, tmp_path / "c.jpg"))

    def test_an_app_that_converts_the_colours_to_srgb(self, tmp_path):
        """This profile swaps red and green, so a missed conversion cannot pass."""
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        swapped = srgb.tobytes().replace(b"rXYZ", b"????").replace(b"gXYZ", b"rXYZ").replace(b"????", b"gXYZ")
        kept = _saved(receipt(), tmp_path / "p.jpg", quality=95, icc_profile=swapped)
        shown = ImageCms.profileToProfile(_pixels(kept), ImageCms.ImageCmsProfile(io.BytesIO(swapped)), srgb)
        copy = _saved(shown, tmp_path / "c.jpg")
        assert is_saved_from(kept, copy)
        assert not is_saved_from(_saved(receipt(), tmp_path / "plain.jpg", quality=95), copy)


class TestAnotherPictureStays:
    @pytest.mark.parametrize("quality", [95, 80, 60, 30])
    def test_one_changed_digit_in_the_pale_small_print(self, tmp_path, quality):
        kept = _saved(receipt("1,300"), tmp_path / "p.jpg", quality=95)
        assert is_saved_from(kept, _saved(receipt("1,300"), tmp_path / "same.jpg", quality=quality))
        assert not is_saved_from(kept, _saved(receipt("1,800"), tmp_path / "c.jpg", quality=quality))

    def test_a_mark_that_differs_only_in_its_colour(self, photo, tmp_path):
        """A red stamp instead of a grey one of the same brightness."""
        planes = np.asarray(_pixels(photo).convert("YCbCr")).copy()
        stamp = Image.new("L", _pixels(photo).size, 0)
        ImageDraw.Draw(stamp).text((900, 1400), "8 paid", font=ImageFont.load_default(size=40), fill=255)
        planes[np.asarray(stamp) > 128, 1:] = (100, 170)
        changed = Image.fromarray(planes, "YCbCr").convert("RGB")
        assert distance(photo, _saved(changed, tmp_path / "c.jpg", subsampling=2))[1] > 4
        assert not is_saved_from(photo, tmp_path / "c.jpg")

    def test_a_grey_version_of_a_colour_photo(self, photo, tmp_path):
        assert not is_saved_from(photo, _saved(_pixels(photo).convert("L"), tmp_path / "c.jpg"))

    def test_the_file_that_came_first_is_no_copy_of_the_later_one(self, photo, tmp_path):
        """The user would keep the coarse file and lose the fine one."""
        coarse = _saved(_pixels(photo), tmp_path / "coarse.jpg", quality=60)
        assert is_saved_from(photo, coarse)
        assert not is_saved_from(coarse, photo)

    def test_the_same_view_moved_by_one_pixel(self, photo, tmp_path):
        moved = np.roll(np.asarray(_pixels(photo)), 1, axis=1)
        assert not is_saved_from(photo, _saved(Image.fromarray(moved), tmp_path / "c.jpg"))


class TestCannotTell:
    def test_another_size_or_format(self, photo, tmp_path):
        smaller = _pixels(photo).resize((750, 1000))
        assert distance(photo, _saved(smaller, tmp_path / "c.jpg")) is None
        assert distance(photo, _saved(_pixels(photo), tmp_path / "c.png")) is None

    @pytest.mark.parametrize("damaged", ["kept", "copy"])
    def test_a_file_that_is_cut_off(self, photo, tmp_path, damaged):
        """Its lower part is grey on the screen: the user sees another picture."""
        copy = _saved(_pixels(photo), tmp_path / "c.jpg")
        cut = photo if damaged == "kept" else copy
        cut.write_bytes(cut.read_bytes()[: cut.stat().st_size // 2])
        assert distance(photo, copy) is None

    def test_a_copy_with_a_motion_clip(self, photo, tmp_path):
        copy = _saved(_pixels(photo), tmp_path / "c.jpg")
        copy.write_bytes(copy.read_bytes() + b"\0\0\0\x18ftypmp42")
        assert distance(photo, copy) is None
