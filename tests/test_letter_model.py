"""Reading letters, without the real model: two stand-ins that know dark from light. What the real one reads is in docs/library/search.md."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw
import pytest

from infrastructure import letter_model
from infrastructure.image_service import NoLongerWanted
from infrastructure.letter_model import LetterModel
from infrastructure.model_files import LETTERS_SIGNS, ModelFiles


class _Find:
    """Every dark spot is a line."""

    def run(self, _names, given):
        return [(given["x"].mean(axis=1, keepdims=True) < 0).astype(np.float32)]


class _Read:
    """Says one thing for a line of each width, in steps of 8 pixels as the real one: nothing, a, a, nothing, a, b."""

    said = np.array([0, 1, 1, 0, 1, 2])
    sure = 0.9

    def __init__(self):
        self.lines = []

    def run(self, _names, given):
        self.lines += list(given["x"])
        return [np.tile(np.eye(4, dtype=np.float32)[self.said] * self.sure, (len(given["x"]), 1, 1))]


@pytest.fixture
def reader(tmp_path, monkeypatch):
    files = ModelFiles(tmp_path)
    files.path(LETTERS_SIGNS).write_text("PostProcess:\n  character_dict:\n  - a\n  - ''''\n  other: 1\n", encoding="utf-8")
    sessions = [_Find(), _Read()]
    monkeypatch.setattr(letter_model, "_session", lambda path: sessions[path.name == "letters_read.onnx"])
    return LetterModel(files), sessions[1]


def _page(*lines) -> Image.Image:
    """Dark bars on white, each given by its four corners."""
    image = Image.new("RGB", (900, 600), "white")
    for corners in lines:
        ImageDraw.Draw(image).polygon(corners, "black")
    return image


def test_a_sign_that_is_said_twice_without_a_gap_is_one(reader):
    assert reader[0].read(_page([(100, 100), (400, 100), (400, 130), (100, 130)])) == ["aa'"]


def test_a_line_the_model_is_not_sure_of_is_left_out(reader):
    reader[1].sure = 0.6
    assert reader[0].read(_page([(100, 100), (400, 100), (400, 130), (100, 130)])) == []


@pytest.mark.parametrize("corners", [
    [(100, 100), (500, 100), (500, 140), (100, 140)],
    [(100, 100), (446, 300), (426, 335), (80, 135)],  # slanted
    [(200, 50), (240, 50), (240, 450), (200, 450)],  # from top to bottom
], ids=["level", "slanted", "upright"])
def test_a_line_is_cut_out_level_at_any_angle(reader, corners):
    """Catches: the corners in another order, so the line is mirrored, stands on its head or is pulled out of shape."""
    image = _page(corners)
    a, b, _, d = (np.array(corner, float) for corner in corners)
    along, across = (b - a, d - a) if np.linalg.norm(b - a) > np.linalg.norm(d - a) else (d - a, b - a)
    mark = (a + b + d + (b + d - a)) / 4 - along * 0.35 + across * (-0.2 if along[0] > abs(along[1]) else 0.2)
    ImageDraw.Draw(image).ellipse([*(mark - 6), *(mark + 6)], "red")

    reader[0].read(image)

    line, = reader[1].lines
    assert line.shape[1] == 48 and 4 < line.shape[2] / line.shape[1] < 6
    red = np.argwhere(line[2] - line[0] > 1)  # the model wants blue, green, red
    high, wide = red.mean(axis=0) / line.shape[1:]
    assert 0.1 < wide < 0.35 and 0.2 < high < 0.5


def test_a_page_of_text_is_broken_off_when_it_is_not_wanted_any_more(reader):
    lines = [[(100, y), (400, y), (400, y + 20), (100, y + 20)] for y in range(50, 550, 50)]

    def is_wanted() -> bool:
        return len(reader[1].lines) < 4

    with pytest.raises(NoLongerWanted):
        reader[0].read(_page(*lines), is_wanted)
    assert len(reader[1].lines) == 4


def test_a_picture_without_letters_has_none(reader):
    assert reader[0].read(Image.new("RGB", (50, 2000), "white")) == []
