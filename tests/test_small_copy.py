"""scanner.small_copy — a file is named a smaller copy only when the larger one
shows everything it shows. Nearly every test here is a picture that must NOT pass."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageDraw, ImageEnhance

from qa.web._small_copy import camera_exif, receipt, write_small_copy
from scanner.small_copy import NotCompared, copy_difference, is_reduced_copy


def _saved(picture: Image.Image, path: Path, **save) -> Path:
    """Every file looks like one from a camera, so the pictures alone decide."""
    picture.save(path, **{"exif": camera_exif().tobytes(), **save})
    return path


@pytest.fixture
def photo(tmp_path) -> Path:
    return _saved(receipt(), tmp_path / "photo.jpg", quality=94)


def _reduced(picture: Image.Image, width: int = 960) -> Image.Image:
    return picture.resize((width, width * picture.height // picture.width), Image.Resampling.LANCZOS)


class TestRealCopiesPass:
    @pytest.mark.parametrize("quality", [92, 80, 70])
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

    @pytest.mark.parametrize("moved", [1, 2])
    def test_an_app_that_moves_the_whole_picture_a_little(self, photo, tmp_path, moved):
        """By up to about one pixel of the copy."""
        shifted = np.pad(np.asarray(receipt()), ((moved, 0), (moved, 0), (0, 0)), mode="edge")[:-moved, :-moved]
        assert is_reduced_copy(photo, _saved(_reduced(Image.fromarray(shifted)), tmp_path / "c.jpg", quality=85))

    def test_an_app_that_moves_one_side_more_than_the_other(self, photo, tmp_path):
        moved = receipt().resize((960, 1280), Image.Resampling.LANCZOS, box=(1.4, 1.4, 1500, 2000))
        assert is_reduced_copy(photo, _saved(moved, tmp_path / "c.jpg", quality=85))

    def test_a_photo_that_carries_its_rotation_and_a_copy_turned_for_good(self, tmp_path):
        exif = camera_exif()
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

    @pytest.mark.parametrize("width", [600, 750, 1100])
    @pytest.mark.parametrize(("before", "after"), [("1,300", "1,800"), ("3,000", "8,000"), ("5,120", "6,120")])
    def test_one_digit_in_pale_small_print(self, tmp_path, before, after, width):
        """Close to a dark line, whose contrast must not hide it."""
        photo = _saved(receipt(before), tmp_path / "p.jpg", quality=94)
        assert is_reduced_copy(photo, _saved(_reduced(receipt(before), width), tmp_path / "s.jpg", quality=80))
        assert not is_reduced_copy(photo, _saved(_reduced(receipt(after), width), tmp_path / "c.jpg", quality=80))

    def test_one_pale_digit_between_two_dark_bars(self, tmp_path):
        def framed(balance: str) -> Image.Image:
            image = receipt(balance)
            draw = ImageDraw.Draw(image)
            draw.rectangle((100, 1712, 900, 1738), fill=(10, 10, 10))
            draw.rectangle((100, 1776, 900, 1802), fill=(10, 10, 10))
            return image

        photo = _saved(framed("1,300"), tmp_path / "p.jpg", quality=94)
        assert is_reduced_copy(photo, _saved(_reduced(framed("1,300"), 800), tmp_path / "s.jpg", quality=85))
        assert not is_reduced_copy(photo, _saved(_reduced(framed("1,800"), 800), tmp_path / "c.jpg", quality=85))

    @pytest.mark.parametrize("box", [(1494, 900, 1500, 1500), (0, 1994, 700, 2000), (1476, 1976, 1500, 2000)],
                             ids=["right edge", "bottom edge", "corner"])
    def test_a_mark_at_the_very_edge(self, photo, tmp_path, box):
        marked = receipt()
        ImageDraw.Draw(marked).rectangle(box, fill=(200, 60, 60))
        assert not is_reduced_copy(photo, _saved(_reduced(marked), tmp_path / "c.jpg", quality=85))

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
        ImageDraw.Draw(marked).ellipse((700, 500, 720, 520), fill=(200, 86, 120))
        photo = _saved(plain, tmp_path / "p.jpg", quality=94)
        assert not is_reduced_copy(photo, _saved(marked.resize((800, 600)), tmp_path / "c.jpg", quality=85))


class TestCannotTell:
    @pytest.mark.parametrize("missing", ["make", "model", "exposure time", "everything"])
    def test_a_screenshot_or_a_scan_is_not_judged(self, photo, tmp_path, missing):
        """Two of them may differ in one character and line up exactly."""
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        assert is_reduced_copy(photo, copy)
        exif = Image.Exif() if missing == "everything" else camera_exif()
        if missing in ("make", "model"):
            del exif[{"make": 0x010F, "model": 0x0110}[missing]]
        elif missing == "exposure time":
            del exif.get_ifd(0x8769)[0x829A]
        kept = _saved(receipt(), tmp_path / "k.jpg", quality=94, exif=exif.tobytes())
        assert copy_difference(kept, copy) is None

    def test_a_copy_that_also_carries_a_clip_or_a_second_picture(self, photo, tmp_path):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        assert is_reduced_copy(photo, copy)
        copy.write_bytes(copy.read_bytes() + b"\0\0\0\x18ftypmp42" + bytes(400))
        assert copy_difference(photo, copy) is None
        heic = _saved(_reduced(receipt()), tmp_path / "c.heic", quality=80)
        assert is_reduced_copy(photo, heic)
        heic.write_bytes(heic.read_bytes() + b"\0\0\1\xb0mpvd" + b"\0\0\0\x18ftypmp42" + bytes(400))
        assert copy_difference(photo, heic) is None
        pair = tmp_path / "pair.jpg"
        _reduced(receipt()).save(pair, "MPO", save_all=True, append_images=[_reduced(receipt("7"))])
        assert copy_difference(photo, pair) is None

    def test_a_picture_too_large_to_decode_does_not_stop_the_scan(self, photo, tmp_path, monkeypatch):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)
        with pytest.raises(NotCompared):  # the one error that the scan expects
            copy_difference(photo, copy)

    def test_unreadable_or_cut_files(self, photo, tmp_path):
        copy = _saved(_reduced(receipt()), tmp_path / "c.jpg", quality=85)
        cut = tmp_path / "cut.jpg"
        cut.write_bytes(copy.read_bytes()[:-9000])
        with pytest.raises(NotCompared):  # nobody can tell it from a drive that failed for a moment
            is_reduced_copy(photo, cut)
        with pytest.raises(NotCompared):
            is_reduced_copy(tmp_path / "gone.jpg", copy)
        cut.write_bytes(photo.read_bytes()[:-60_000])
        with pytest.raises(NotCompared):
            is_reduced_copy(cut, copy)

    def test_a_copy_too_large_to_come_from_a_messenger(self, tmp_path):
        """Its fine detail may be better than in the kept file."""
        photo = _saved(receipt().resize((3000, 4000)), tmp_path / "p.jpg", quality=90)
        copy = _saved(receipt().resize((2400, 3200)), tmp_path / "c.jpg", quality=90)
        assert copy_difference(photo, copy) is None

    def test_two_pictures_with_16_bits_per_pixel(self, tmp_path):
        """Converted to 8 bits both would be plain white."""
        deep = Image.fromarray(np.full((1200, 1600), 30_000, dtype=np.uint16))
        photo = _saved(deep, tmp_path / "p.png")
        copy = _saved(Image.fromarray(np.full((600, 800), 50_000, dtype=np.uint16)), tmp_path / "c.png")
        assert copy_difference(photo, copy) is None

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
