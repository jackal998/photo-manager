"""GROUPING_STRATEGY_VERSION "24" — a group holds together as a whole.

A burst and a moved camera link one shot with the next. The owner found groups in which
such links had led from a snow house to a street: every neighbour was right, the group
was not. Here a camera moves along one long scene, so what fits what is known.
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from scanner import one_scene
from scanner.camera_moved import Answers, Scene, fit
from scanner.dedup import HashResult, classify
from scanner.grey_store import GreyBytes
from tests.test_dedup_camera_moved import DHASH_A, DHASH_B, PHASH_A, PHASH_B
from tests.test_dedup_exact_pixels import _hr

T0 = datetime(2024, 6, 12, 20, 38)
LONG = 1200
STEP = 20  # a little less than the camera may move (24 of 128); two steps are too far
# 64 bits, each 20 or more away from the others: content alone groups none of them.
HASHES = [f"{random.Random(n).getrandbits(64):016x}" for n in range(40)]


def _long_scene(seed: int) -> np.ndarray:
    """Soft light and dark spots, all along."""
    rng = np.random.default_rng(seed)
    out = np.zeros((128, LONG))
    for count, size, weight in ((40, 30, 50), (900, 4, 40)):
        down, along = (
            np.exp(-((np.arange(length)[:, None] - rng.uniform(0, length, count)) ** 2) / (2 * size**2))
            for length in (128, LONG)
        )
        out += weight * (down * rng.choice([-1, 1], count)) @ along.T
    return out


STREET, PARK = _long_scene(1), _long_scene(2)


def _picture(scene: np.ndarray, right: int) -> GreyBytes:
    return GreyBytes(np.clip(scene[:, right:right + 128] + 128, 0, 255).astype(np.uint8).tobytes())


def _shot(n: int, grey: GreyBytes, seconds: float | None, **changes) -> HashResult:
    hashed = _hr(f"/a/{n:02}.jpg", f"s{n}", phash=HASHES[n], dhash=HASHES[n], grey128=grey)
    hashed.exif_date = None if seconds is None else T0 + timedelta(seconds=seconds)
    return replace(hashed, camera="maker|phone", **changes)


def _groups(records: list[HashResult], answers: Answers | None = None) -> list[list[int]]:
    found: dict[str, list[int]] = {}
    for row in classify(records, answers=answers):
        number = int(Path(row.source_path).stem)
        found.setdefault(row.group_id or row.source_path, []).append(number)
    return sorted(sorted(group) for group in found.values())


def test_what_an_earlier_scan_compared_counts_for_the_same_picture_only():
    """Catches: a RAW was read without its preview once, or a photo was edited in its place. The
    new picture got the numbers of the old one, in every scan to come."""
    def shots(last: GreyBytes) -> list[HashResult]:
        return [_shot(n, _picture(STREET, 300 + n) if n < 5 else last, n) for n in range(6)]

    first = Answers()
    assert [len(group) for group in _groups(shots(_picture(PARK, 0)), first)] == [5, 1]
    assert _groups(shots(_picture(STREET, 305)), Answers(first.asked)) == [[0, 1, 2, 3, 4, 5]]


def test_a_walk_is_not_one_group():
    """Catches: ten shots along a street, one a second, are one group from end to end."""
    groups = _groups([_shot(n, _picture(STREET, n * STEP), n) for n in range(10)])
    assert all(group[-1] - group[0] <= 1 for group in groups)
    assert sum(len(group) == 2 for group in groups) >= 4  # neighbours still belong together


def test_a_burst_of_one_scene_is_one_group():
    """Catches: a shaking hand splits a burst."""
    rng = random.Random(3)
    shots = [_shot(n, _picture(STREET, 300 + rng.randrange(-9, 10)), n) for n in range(10)]
    assert _groups(shots) == [list(range(10))]


def test_a_burst_that_turns_to_something_else_is_two_groups():
    shots = [_shot(n, _picture(STREET if n < 4 else PARK, 300 + n), n) for n in range(8)]
    assert _groups(shots) == [[0, 1, 2, 3], [4, 5, 6, 7]]


def test_what_looks_alike_is_joined_before_what_time_adds():
    """Catches: the floor, shot by accident at the end, takes the last portrait with it."""
    shots = [_shot(n, _picture(STREET, 300 + n) if n < 5 else _picture(PARK, 0), n) for n in range(6)]
    assert _groups(shots) == [[0, 1, 2, 3, 4], [5]]


def test_two_shots_right_after_each_other_belong_together_whatever_they_show():
    """Catches: the phone was turned between two shots of one thing."""
    assert _groups([_shot(0, _picture(STREET, 0), 0), _shot(1, _picture(PARK, 0), 1)]) == [[0, 1]]


@pytest.mark.parametrize("burst", [True, False])
def test_shots_of_one_burst_need_less(burst):
    """The first and the last picture fit by more than half and less than a moved camera needs."""
    other = 0.3 * STREET + 0.95 * PARK
    first, last = _picture(STREET, 300), _picture(other, 300)
    assert 0.5 < fit(Scene(first.bytes()), Scene(last.bytes())) < 1
    if burst:
        shots = [_shot(n, first if n < 3 else last, n) for n in range(6)]
        assert _groups(shots) == [[0, 1, 2, 3, 4, 5]]
        return
    middle = _picture(0.8 * STREET + 0.5 * PARK, 300)  # fits both; near hashes link it to them
    looks = (PHASH_A, DHASH_A), (PHASH_B, DHASH_B), (PHASH_A[:-1] + "1", HASHES[7])
    shots = [
        _shot(n, grey, None, phash=phash, dhash=dhash)
        for n, (grey, (phash, dhash)) in enumerate(zip((first, middle, last), looks, strict=True))
    ]
    assert sorted(map(len, _groups(shots))) == [1, 2]


def test_a_view_that_moves_over_the_years_is_not_one_group():
    """Catches: without a burst, each picture resembles the next one, and the first and the
    last have nothing in common."""
    phashes = [f"{0xffffffff00000000 ^ (1 << n):016x}" for n in range(6)]  # all near
    shots = [
        _shot(n, _picture(STREET, n * STEP), n * 1e7, phash=phashes[n]) for n in range(6)
    ]
    groups = _groups(shots)
    assert all(group[-1] - group[0] <= 1 for group in groups)
    assert any(len(group) == 2 for group in groups)


def test_what_content_grouped_is_never_split():
    """Catches: a copy leaves its original because the original did not fit the burst."""
    shots = [_shot(n, _picture(STREET, n * STEP), n) for n in range(6)]
    copies = [_shot(n + 10, _picture(PARK, 0), None, phash=shots[n].phash, dhash=shots[n].dhash) for n in range(6)]
    for group in _groups(shots + copies):
        assert {n for n in group if n < 10} == {n - 10 for n in group if n >= 10}


def test_the_order_of_the_files_does_not_matter():
    shots = [_shot(n, _picture(STREET, n * STEP), n) for n in range(12)]
    expected = _groups(shots)
    for seed in range(5):
        assert _groups(random.Random(seed).sample(shots, len(shots))) == expected


def test_the_best_fit_is_joined_first():
    """b fits a a little and c well; a and c do not fit. The names say a, the pictures c."""
    fits = {frozenset("ab"): 1.1, frozenset("bc"): 1.9, frozenset("ac"): 0.0}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(one_scene, "fit", lambda a, b: fits[frozenset((a, b))])
        own = {name: name for name in "abc"}
        held = one_scene.links_that_hold([("a", "b"), ("b", "c")], own, own, [], lambda path: path, {})
    assert ("b", "c") in held
    assert ("a", "b") not in held


def test_a_burst_with_copies_goes_on_after_one_other_picture():
    """Catches: the shot after the next is a copy of the next."""
    shots = [_shot(n, _picture(PARK, 0) if n == 3 else _picture(STREET, 300), n) for n in range(7)]
    copies = [replace(_shot(n, shots[n].grey128, n), record=replace(shots[n].record, path=Path(f"/a/{n + 10}.jpg")), sha256=shots[n].sha256) for n in range(7)]
    assert _groups(shots + copies) == [[0, 1, 2, 4, 5, 6, 10, 11, 12, 14, 15, 16], [3, 13]]


def test_the_clip_of_a_live_photo_does_not_keep_a_group_apart():
    """Catches: a clip has no picture to compare, and counted as one that fits nothing."""
    shots = [
        _shot(0, _picture(STREET, 300), 0, content_identifier="LIVE"),
        _shot(1, _picture(STREET, 302), 1),
        _shot(2, _picture(STREET, 304), 9999, phash=f"{int(HASHES[1], 16) ^ 1:016x}"),
    ]
    clip = replace(_hr("/a/09.mov", "clip", file_type="mov"), content_identifier="LIVE")
    assert _groups(shots) == [[0, 1, 2]]
    assert _groups([*shots, clip]) == [[0, 1, 2, 9]]


def test_the_other_still_of_a_live_photo_can_hold_a_burst_together():
    """Catches: 0 and 4 look alike, and only the still without a camera closes the gap in time
    between them. Without it no burst was seen, and 4 could be marked for delete."""
    alike = {"phash": HASHES[0], "dhash": HASHES[0]}
    shots = [
        _shot(0, _picture(STREET, 0), 0, **alike),
        _shot(1, _picture(PARK, 0), 1, content_identifier="LIVE"),
        replace(_shot(2, _picture(PARK, 300), 2, content_identifier="LIVE"), camera=None),
        _shot(4, _picture(STREET, 2), 4, **alike),
        replace(_hr("/a/09.mov", "clip", file_type="mov"), content_identifier="LIVE"),
    ]
    assert {row.action for row in classify(shots, burst_stacks=True)} == {""}


def test_a_burst_that_falls_apart_still_keeps_all_its_frames():
    """Catches: a look-alike frame of a long burst becomes a file that may be deleted,
    because its own group is too short for a burst."""
    shots = [_shot(n, _picture(STREET, n * 100), n) for n in range(8)]
    shots[1] = _shot(1, shots[1].grey128, 1, phash=HASHES[0], dhash=HASHES[0])
    rows = classify(shots, burst_stacks=True)
    assert len({row.group_id for row in rows}) > 1
    assert {row.action for row in rows} == {""}


def test_a_long_burst_does_not_compare_every_shot_with_every_other(monkeypatch):
    """Catches: a camera that shoots by itself all afternoon stops the scan for minutes."""
    asked = []
    monkeypatch.setattr(one_scene, "fit", lambda a, b: asked.append(1) or 2.0)
    paths = [f"{n:03}" for n in range(300)]
    links, own = list(pairwise(paths)), {path: path for path in paths}
    held = one_scene.links_that_hold(links, own, own, links, lambda path: path, {})
    assert set(links) <= set(held)
    assert len(asked) < 300 * 299 / 2 / 4


def test_the_question_can_be_stopped():
    links, own = [("a", "b")], {"a": "a", "b": "b"}
    assert one_scene.links_that_hold(links, own, own, links, lambda _: None, {})
    assert not one_scene.links_that_hold(links, own, own, links, lambda _: None, {}, lambda: True)


@pytest.mark.parametrize("between", [pytest.param(None, id="damaged"), pytest.param(_picture(PARK, 0), id="somebody-walks-past")])
def test_a_burst_goes_on_after_one_other_picture(between):
    shots = [_shot(n, between if n == 2 else _picture(STREET, 300), n) for n in range(5)]
    assert _groups(shots) == [[0, 1, 3, 4], [2]]
