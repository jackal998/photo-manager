"""Two presses of the shutter, or one photo and an edit of it (scanner/two_shots.py)?

"Two shots" ends a question of the review, so most cases here are one photo that was
changed: each of them must stay "cannot tell".
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter
import pytest

from scanner.two_shots import Photo, are_two_shots
from tests.two_shots_scene import SIZE, save, scene

WIDTH, HEIGHT = SIZE


def _portrait(image: Image.Image) -> Image.Image:
    """The background blurred, as a camera does it for a portrait."""
    mask = Image.new("L", SIZE, 0)
    mask.paste(255, (WIDTH // 3, HEIGHT // 5, WIDTH * 2 // 3, HEIGHT))
    return Image.composite(image, image.filter(ImageFilter.GaussianBlur(5)), mask)


EDITS = {
    "saved again": lambda image: image,
    "smaller": lambda image: image.resize((800, 600)),
    "brighter": lambda image: ImageEnhance.Contrast(ImageEnhance.Brightness(image).enhance(1.3)).enhance(1.25),
    "cropped": lambda image: image.crop((110, 60, 1070, 780)),
    "straightened": lambda image: image.rotate(2, Image.Resampling.BICUBIC).crop((60, 60, WIDTH - 60, HEIGHT - 60)),
    "portrait": _portrait,
    "another picture": lambda image: scene(seed=7),
    "nothing on it": lambda image: Image.new("RGB", SIZE, (90, 90, 90)),
}


@pytest.fixture(scope="module")
def first(tmp_path_factory) -> Photo:
    return Photo(save(scene(), tmp_path_factory.mktemp("first") / "a.jpg"))


@pytest.mark.parametrize("edit", EDITS)
def test_one_photo_that_was_changed_is_never_two_shots(first: Photo, tmp_path: Path, edit: str):
    changed = Photo(save(EDITS[edit](scene()), tmp_path / "b.jpg", 80))
    assert not are_two_shots(first, changed)


def test_what_is_in_front_moved_further_in_a_second_shot(first: Photo, tmp_path: Path):
    assert are_two_shots(first, Photo(save(scene(hand=8), tmp_path / "b.jpg", 80)))


def test_a_sideways_and_smaller_second_shot_is_still_found(first: Photo, tmp_path: Path):
    """A phone stores a picture on its side and says so in the EXIF."""
    exif = Image.Exif()
    exif[0x0112] = 6
    second = scene(hand=10).resize((1000, 750)).rotate(90, expand=True)
    second.save(tmp_path / "b.jpg", quality=88, exif=exif)
    assert are_two_shots(first, Photo(tmp_path / "b.jpg"))
