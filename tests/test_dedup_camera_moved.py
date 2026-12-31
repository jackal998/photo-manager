"""GROUPING_STRATEGY_VERSION "21" — two shots of one scene with the camera moved a little.

Their pHash is near, their dHash is not, and until "20" they stayed apart. Each picture
here is a window cut from a larger drawn scene.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from core.services.auto_select import non_keepers_for_aggressive_delete, top_score_path_per_group
from core.services.auto_select_rules import LEGACY_RULES
from scanner import dedup
from scanner.camera_moved import best_shift
from scanner.dedup import MOVED_JOIN_REASON, classify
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


def _grouped(grey_a, grey_b, type_a: str = "jpeg", type_b: str = "jpeg", **options) -> bool:
    rows = classify([
        _hr(f"/a/one.{type_a}", "s1", phash=PHASH_A, dhash=DHASH_A, grey128=grey_a, file_type=type_a),
        _hr(f"/a/two.{type_b}", "s2", phash=PHASH_B, dhash=DHASH_B, grey128=grey_b, file_type=type_b),
    ], screenshot_demotion=False, **options)
    groups = {Path(row.source_path).name: row.group_id for row in rows}
    assert len(groups) == 2
    return None not in groups.values() and len(set(groups.values())) == 1


@pytest.mark.parametrize(("down", "right"), [(0, 0), (0, 13), (-12, 0), (9, -11)])
def test_a_small_move_of_the_camera_keeps_two_shots_together(down, right):
    assert _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, down, right))


def test_the_burst_setting_does_not_switch_it_off():
    assert _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 13), group_bursts=False)


def test_a_cancelled_scan_stops_comparing():
    """Catches: Cancel does nothing for minutes on a set of many look-alikes."""
    assert not _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 13), cancelled=lambda: True)


def test_a_darker_shot_is_still_the_same_scene():
    assert _grouped(_window(ROOM + THINGS), _window((ROOM + THINGS) * 0.6 - 30, 8, 5))


def test_other_things_in_the_same_light_are_another_picture():
    """Catches: two photos on the same sofa, days apart, become one group."""
    assert not _grouped(_window(ROOM + THINGS), _window(ROOM + OTHER_THINGS))


def test_the_same_things_in_another_place_are_another_picture():
    """Catches: a shared detail (a logo, a frame) is enough for one group."""
    assert not _grouped(_window(ROOM + THINGS), _window(THINGS - ROOM * 1.5))


@pytest.mark.parametrize("types", [("png", "png"), ("png", "jpeg"), ("jpeg", "png")])
def test_screens_of_one_app_stay_apart(types):
    """Their frame is the same on every screen, so they would all fit each other."""
    assert not _grouped(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 5), *types)


@pytest.mark.parametrize("other", [None, GreyBytes(bytes([90]) * 128 * 128)], ids=["no small picture", "one flat colour"])
def test_a_picture_that_cannot_be_compared_joins_nothing(other):
    assert not _grouped(_window(ROOM + THINGS), other)
    assert not _grouped(other, other)


class _BrokenStore:
    name = "gone"

    def bytes(self) -> bytes:
        raise OSError("disk gone")


def test_a_small_picture_that_cannot_be_read_joins_nothing():
    assert not _grouped(_window(ROOM + THINGS), _BrokenStore())


def _four_shots() -> list:
    """Two copies of one shot, and two of the next one with the camera moved."""
    here, there = _window(ROOM + THINGS), _window(ROOM + THINGS, 0, 13)
    return [
        _hr("/a/1.jpg", "s1", phash=PHASH_A, dhash=DHASH_A, grey128=here),
        _hr("/a/1 smaller.jpg", "s2", phash=PHASH_A, dhash=DHASH_A, grey128=here, width=2000, height=1500),
        _hr("/a/2.jpg", "s3", phash=PHASH_B, dhash=DHASH_B, grey128=there),
        _hr("/a/2 smaller.jpg", "s4", phash=PHASH_B, dhash=DHASH_B, grey128=there, width=2000, height=1500),
    ]


def test_a_joined_shot_is_never_marked_for_delete():
    """Catches: Keep best deletes the second shot, or the better of its two copies,
    because the group has a better shot."""
    rows = {Path(r.source_path).name: r for r in classify(_four_shots())}
    assert len({r.group_id for r in rows.values()}) == 1
    assert rows["2.jpg"].action == ""
    assert rows["2.jpg"].reason == MOVED_JOIN_REASON
    for name, score in {"1.jpg": 0.9, "1 smaller.jpg": 0.4, "2.jpg": 0.1, "2 smaller.jpg": 0.5}.items():
        rows[name].score = score
        if rows[name].action == "REVIEW_DUPLICATE":  # a similar photo is never marked anyway
            rows[name].action = "EXACT"
    scored = list(rows.values())
    keepers = top_score_path_per_group(scored)
    marked = non_keepers_for_aggressive_delete(scored, keepers, rules=LEGACY_RULES)
    assert {Path(p).name for p in marked} == {"1 smaller.jpg"}


def test_a_copy_keeps_its_verdict():
    """Catches: shots seconds apart, joined by the moved camera, turn into a stack to
    keep, and the smaller copy of one of them is no longer called a copy."""
    here = _window(ROOM + THINGS)
    records = [
        _hr("/a/1.jpg", "s1", phash=PHASH_A, dhash=DHASH_A, grey128=here),
        _hr("/a/1 export.jpg", "s2", phash=PHASH_A, dhash=DHASH_A, grey128=here, width=2000, height=1500),
        _hr("/a/2.jpg", "s3", phash=PHASH_B, dhash=DHASH_B, grey128=_window(ROOM + THINGS, 0, 13)),
        _hr("/a/3.jpg", "s4", phash="fffffffc00000003", dhash="00000000ffffffff", grey128=_window(ROOM + THINGS, 9, 0)),
    ]
    for record, second in zip(records, (0, 0, 2, 4), strict=True):
        record.exif_date = datetime(2024, 5, 1, 12, 0, second)
    rows = {Path(r.source_path).name: r for r in classify(records, group_bursts=False)}
    assert len({r.group_id for r in rows.values()}) == 1
    assert {name: r.action for name, r in rows.items()} == {"1.jpg": "", "1 export.jpg": "REVIEW_DUPLICATE", "2.jpg": "", "3.jpg": ""}


def test_two_groups_are_not_compared_again_once_a_pair_of_theirs_fits(monkeypatch):
    """Catches: a day of look-alike photos takes minutes, every pair compared."""
    asked = []
    monkeypatch.setattr(dedup, "same_scene", lambda a, b: not asked.append(1))
    near = ["ffffffff00000000", "fffffffe00000000", "fffffffd00000000"]  # content alone groups these
    picture = _window(ROOM + THINGS)
    rows = classify([
        _hr(f"/a/{n}{dhash[4:6]}.jpg", f"s{n}{dhash}", phash=phash, dhash=dhash, grey128=picture)
        for dhash, last in ((DHASH_A, "0"), (DHASH_B, "8"))
        for n, phash in enumerate(value[:-1] + last for value in near)
    ])
    assert len({r.group_id for r in rows}) == 1
    assert len(asked) == 1  # of nine pairs


def test_only_the_shared_part_counts():
    """Catches: the edge that left the picture is compared with the opposite edge."""
    here, there = (
        np.frombuffer(grey.data, np.uint8).reshape(128, 128).astype(float)
        for grey in (_window(ROOM + THINGS), _window(ROOM + THINGS, 9, -11))
    )
    fit, down, right = best_shift(here, there)
    assert (down, right) == (9, -11)
    assert fit > 0.999
