"""GROUPING_STRATEGY_VERSION "21" — two shots of one scene with the camera moved a little.

Their pHash is near, their dHash is not, and until "20" they stayed apart. Each picture
here is a window cut from a larger drawn scene.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from scanner.dedup import classify
from scanner.grey_store import GreyBytes
from tests.test_dedup_exact_pixels import _hr

SCENE = 200
PHASH_A, PHASH_B = "ffffffff00000000", "fffffffe00000001"  # 2 bits apart
DHASH_A, DHASH_B = "ffffffff00000000", "ffff000000000000"  # 16 bits apart


def _blobs(seed: int, count: int, size: float) -> np.ndarray:
    """Soft light and dark spots: the things in a scene."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:SCENE, 0:SCENE]
    out = np.zeros((SCENE, SCENE))
    for cy, cx, sign in zip(rng.uniform(0, SCENE, count), rng.uniform(0, SCENE, count), rng.choice([-1, 1], count), strict=True):
        out += sign * np.exp(-((y - cy) ** 2 + (x - cx) ** 2) / (2 * size**2))
    return out


ROOM = _blobs(1, 6, 40) * 60  # the light in the room
THINGS = _blobs(2, 150, 4) * 40
OTHER_THINGS = _blobs(3, 150, 4) * 40


def _window(scene: np.ndarray, down: int = 0, right: int = 0) -> GreyBytes:
    part = scene[20 + down:148 + down, 20 + right:148 + right]
    return GreyBytes(np.clip(part + 128, 0, 255).astype(np.uint8).tobytes())


def _grouped(grey_a: GreyBytes | None, grey_b: GreyBytes | None, file_type: str = "jpeg") -> bool:
    rows = classify([
        _hr(f"/a/one.{file_type}", "s1", phash=PHASH_A, dhash=DHASH_A, grey128=grey_a, file_type=file_type),
        _hr(f"/a/two.{file_type}", "s2", phash=PHASH_B, dhash=DHASH_B, grey128=grey_b, file_type=file_type),
    ])
    groups = {Path(row.source_path).name: row.group_id for row in rows}
    assert len(groups) == 2
    return None not in groups.values() and len(set(groups.values())) == 1


@pytest.mark.parametrize(("down", "right"), [(0, 0), (0, 13), (-12, 0), (9, -11)])
def test_a_small_move_of_the_camera_keeps_two_shots_together(down, right):
    assert _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, down, right))


def test_a_darker_shot_is_still_the_same_scene():
    assert _grouped(_window(ROOM + THINGS), _window((ROOM + THINGS) * 0.6 - 30, 8, 5))


def test_other_things_in_the_same_light_are_another_picture():
    """Catches: two photos on the same sofa, days apart, become one group."""
    assert not _grouped(_window(ROOM + THINGS), _window(ROOM + OTHER_THINGS))


def test_the_same_things_in_another_place_are_another_picture():
    """Catches: a shared detail (a logo, a frame) is enough for one group."""
    assert not _grouped(_window(ROOM + THINGS), _window(THINGS - ROOM * 1.5))


def test_screens_of_one_app_stay_apart():
    """Their frame is the same on every screen, so they would all fit each other."""
    assert not _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 5), file_type="png")


@pytest.mark.parametrize("other", [None, GreyBytes(bytes([90]) * 128 * 128)], ids=["no small picture", "one flat colour"])
def test_a_picture_that_cannot_be_compared_joins_nothing(other):
    assert not _grouped(_window(ROOM + THINGS), other)
    assert not _grouped(other, other)
