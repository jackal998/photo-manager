"""GROUPING_STRATEGY_VERSION "22" — one scene, although the hashes are further apart or
the pictures are dark.

The hashes say less there, so the pictures must fit better than in
``tests/test_dedup_camera_moved.py``, and hold enough detail to be told from others.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

import numpy as np
import pytest

from core.services.auto_select import non_keepers_for_aggressive_delete, top_score_path_per_group
from core.services.auto_select_rules import LEGACY_RULES
from scanner import dedup
from scanner.dedup import MOVED_JOIN_REASON, classify
from scanner.grey_store import GreyBytes
from scanner.hash_search import far_pairs
from tests.test_dedup_camera_moved import OTHER_THINGS, ROOM, THINGS, _BrokenStore, _window
from tests.test_dedup_exact_pixels import _hr

HASH = 0xFFFFFFFF00000000
# How a pair can reach the closer look: bits of pHash and of dHash apart, contrast.
FURTHER_OFF = (14, 20, 50.0)
BRIGHTER = (30, 6, 50.0)  # only the dHash is near, as after a change of exposure
DARK = (4, 4, 9.0)
DARK_BRIGHTER = (30, 6, 9.0)
WAYS = pytest.mark.parametrize("way", [FURTHER_OFF, BRIGHTER, DARK, DARK_BRIGHTER])


def _apart(bits: int) -> str:
    """HASH with that many bits changed, and as many set as before."""
    low = (1 << bits // 2) - 1
    return f"{HASH ^ low ^ (low << 32):016x}"


def _pair(grey_a, grey_b, way, type_a: str = "jpeg", type_b: str = "jpeg") -> list:
    phash, dhash, contrast = way
    pair = [
        _hr(f"/a/one.{type_a}", "s1", phash=_apart(0), dhash=_apart(0), grey128=grey_a, file_type=type_a),
        _hr(f"/a/two.{type_b}", "s2", phash=_apart(phash), dhash=_apart(dhash), grey128=grey_b, file_type=type_b),
    ]
    for picture in pair:
        picture.phash_quality = contrast
    return pair


def _joined(records: list, **options) -> bool:
    groups = {row.group_id for row in classify(records, screenshot_demotion=False, **options)}
    return None not in groups and len(groups) == 1


@WAYS
def test_a_small_move_of_the_camera_keeps_two_shots_together(way):
    assert _joined(_pair(_window(ROOM + THINGS), _window((ROOM + THINGS) * 0.7, 6, -9), way))


@WAYS
def test_a_half_match_is_not_enough(way):
    """Catches: the limits for near hashes also decide here, and people in one room, or
    two slides of one talk, become one group."""
    here, there = _window(ROOM + THINGS), _window(ROOM + 0.55 * THINGS + 0.85 * OTHER_THINGS)
    assert _joined(_pair(here, there, (4, 20, 50.0)))
    assert not _joined(_pair(here, there, way))


def test_pictures_whose_hashes_are_both_far_are_not_compared():
    """Catches: every picture is compared with every other, and a scan takes hours."""
    assert not _joined(_pair(_window(ROOM + THINGS), _window(ROOM + THINGS), (18, 12, 50.0)))


@WAYS
@pytest.mark.parametrize("types", [("png", "png"), ("jpeg", "png")])
def test_screens_of_one_app_stay_apart(way, types):
    assert not _joined(_pair(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 5), way, *types))


def _spot(y: float, x: float, size: float, glow: float) -> GreyBytes:
    """The moon, or a lamp at night."""
    down, right = np.mgrid[0:128, 0:128]
    far = np.hypot(down - y, right - x)
    return GreyBytes(np.where(far < size, 255, glow * np.exp(-far / 12)).astype(np.uint8).tobytes())


def _wall(y: float, x: float, fall: float) -> GreyBytes:
    """A plain wall with the light of a lamp on it."""
    down, right = np.mgrid[0:128, 0:128] / 128
    return GreyBytes((150 - fall * ((down - y) ** 2 + (right - x) ** 2)).astype(np.uint8).tobytes())


def _black(seed: int) -> GreyBytes:
    """A shot with the lens covered: noise of a few levels."""
    return GreyBytes(np.random.default_rng(seed).integers(0, 5, (128, 128), dtype=np.uint8).tobytes())


@WAYS
@pytest.mark.parametrize(("a", "b"), [
    (_spot(60, 66, 5, 40), _spot(72, 60, 6, 60)),
    (_wall(0.5, 0.5, 90), _wall(0.45, 0.55, 70)),
    (_black(1), _black(2)),
], ids=["a spot on black", "a plain wall", "almost black"])
def test_pictures_with_next_to_nothing_on_them_stay_apart(way, a, b):
    """Catches: the moon of two nights, two bare walls or two covered lenses in one group."""
    assert not _joined(_pair(a, b, way))


def test_a_picture_that_cannot_be_read_again_joins_nothing():
    assert not _joined(_pair(_window(ROOM + THINGS), _BrokenStore(), FURTHER_OFF))


def test_a_stricter_setting_does_not_look_further():
    """Catches: someone asks for fewer look-alikes and gets pairs back through this rule."""
    pair = _pair(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 13), FURTHER_OFF)
    assert _joined(pair)
    assert not _joined(pair, threshold=8)


def test_a_cancelled_scan_stops_comparing(monkeypatch):
    asked = []
    monkeypatch.setattr(dedup, "surely_same_scene", lambda a, b, dark: bool(asked.append(1)))
    records = [  # each two 14 apart in pHash and 22 in dHash
        _hr(f"/a/{n}.jpg", f"s{n}", phash=f"{HASH ^ (0x7F << 7 * n):016x}", dhash=f"{HASH ^ (0x7FF << 11 * n):016x}")
        for n in range(5)
    ]
    classify(records, cancelled=lambda: len(asked) >= 3)
    assert len(asked) == 3


def test_the_search_says_how_far_it_is():
    heard = []
    classify(_pair(_window(THINGS), _window(ROOM), FURTHER_OFF), progress=lambda done, total: heard.append((done, total)))
    assert heard == [(0, 2), (1, 2)]


def test_a_joined_shot_is_never_marked_for_delete():
    """Catches: Keep best deletes the only copy of a second shot."""
    rows = classify(_pair(_window(ROOM + THINGS), _window(ROOM + THINGS, 0, 13), FURTHER_OFF))
    for row, score in zip(rows, (0.9, 0.1), strict=True):
        row.score = score
    assert [(row.action, row.reason) for row in rows] == [("", MOVED_JOIN_REASON)] * 2
    assert not non_keepers_for_aggressive_delete(rows, top_score_path_per_group(rows), rules=LEGACY_RULES)


def _library(rng: random.Random) -> list:
    """Copies, second shots and strangers, bright and dark, in no order."""
    scenes = [ROOM + THINGS, ROOM + OTHER_THINGS, OTHER_THINGS - ROOM]
    out = []
    for n in range(24):
        scene, copy = rng.randrange(3), rng.random() < 0.3 and out
        if copy:
            old = rng.choice(out)
            new = _hr(f"/a/{n}.jpg", rng.choice([old.sha256, f"s{n}"]), phash=old.phash, dhash=old.dhash, grey128=old.grey128)
            new.phash_quality = old.phash_quality
        else:
            new = _hr(
                f"/a/{n}.jpg", f"s{n}", phash=_apart(rng.choice([0, 4, 8, 14, 20, 30])), dhash=_apart(rng.choice([0, 6, 14, 24])),
                grey128=_window(scenes[scene], rng.randrange(-9, 9), rng.randrange(-9, 9)),
            )
            new.phash_quality = rng.choice([9.0, 50.0])
        new.exif_date = rng.choice([None, datetime(2024, 5, 1) + timedelta(seconds=rng.randrange(400))])
        out.append(new)
    return out


def test_groups_are_only_merged_and_every_verdict_stays(monkeypatch):
    """Catches: the wider look splits a group, changes what is called a copy, or gives
    another answer when the files come in another order."""
    rng, merged = random.Random(4), 0
    for _ in range(25):
        records = _library(rng)
        after = {row.source_path: row for row in classify(records)}
        again = {row.source_path: row for row in classify(rng.sample(records, len(records)), source_priority={"src_a": 0})}
        assert {p: (r.group_id, r.action, r.reason) for p, r in again.items()} == {p: (r.group_id, r.action, r.reason) for p, r in after.items()}
        with monkeypatch.context() as off:
            # All of the second look. Without the wider part only, other pairs fit best, and
            # since GROUPING 24 a group may then take in others than before.
            off.setattr(dedup, "_moved_edges", lambda *_: [])
            before = {row.source_path: row for row in classify(records)}
        assert {p: (r.action, r.match_confidence, r.duplicate_of) for p, r in before.items()} == {
            p: (r.action, r.match_confidence, r.duplicate_of) for p, r in after.items()
        }
        now = {}
        for path, row in before.items():
            if row.group_id is not None:
                assert now.setdefault(row.group_id, after[path].group_id) == after[path].group_id is not None
        merged += len({r.group_id for r in before.values()}) != len({r.group_id for r in after.values()})
    assert merged > 5  # else this compares nothing


def test_the_search_finds_what_a_plain_loop_finds():
    rng = random.Random(8)
    near = lambda value: value ^ sum(1 << bit for bit in rng.sample(range(64), rng.randrange(20)))  # noqa: E731
    phashes, dhashes = ([near(HASH) if rng.random() < 0.7 else rng.getrandbits(64) for _ in range(80)] for _ in range(2))
    dark = [rng.random() < 0.3 for _ in range(80)]
    expected = []
    for i in range(80):
        for j in range(i + 1, 80):
            p, d = (phashes[i] ^ phashes[j]).bit_count(), (dhashes[i] ^ dhashes[j]).bit_count()
            if (p <= 10 or d <= 10) if dark[i] or dark[j] else (p > 10 and (p <= 16 or d <= 10)):
                expected.append((i, j, dark[i] or dark[j]))
    assert list(far_pairs(phashes, dhashes, dark, 10)) == expected
