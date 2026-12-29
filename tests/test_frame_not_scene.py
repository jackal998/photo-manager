"""GROUPING_STRATEGY_VERSION "25" — what is around a picture is not the picture.

The owner found groups with pictures that have nothing to do with each other. They were
slides of a lecture shot from one seat, and the pages of one screen on many days: the screen
and the bench below it are the same in all of them. The pictures here are drawn that way.
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from scanner import one_scene
from scanner.camera_moved import Scene, fit, shared_detail
from scanner.dedup import HashResult, classify
from scanner.grey_store import GreyBytes
from tests.test_dedup_exact_pixels import _hr

T0 = datetime(2024, 6, 12, 20, 38)
SIDE = 148
NEAR, FAR = 0xFFFFFFFF00000000, 0x00FFFF00FFFF0000


def _page(seed: int) -> np.ndarray:
    """What is on a slide: some strokes and dots, elsewhere for each seed."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    out = np.zeros((SIDE, SIDE))
    for cy, cx, turn in zip(rng.uniform(30, 90, 5), rng.uniform(25, 125, 5), rng.uniform(0, np.pi, 5), strict=True):
        along, across = (x - cx) * np.cos(turn) + (y - cy) * np.sin(turn), (y - cy) * np.cos(turn) - (x - cx) * np.sin(turn)
        out = np.minimum(out, -np.exp(-(across**2) / 8 - (along / 25) ** 4))
    for cy, cx in zip(rng.uniform(30, 90, 6), rng.uniform(25, 125, 6), strict=True):
        out = np.minimum(out, -np.exp(-((y - cy) ** 2 + (x - cx) ** 2) / 50))
    return out * 110


def _on_the_screen(page: np.ndarray, light: float = 1.0, move: int = 0) -> GreyBytes:
    """A bright screen in a dark room, and what is on it."""
    room = np.full((SIDE, SIDE), 20.0)
    room[18:102, 14:136] = 200 + page[18:102, 14:136]
    room[118:124, :] = 120  # the bench
    part = room[10 + move:138 + move, 10:138] * light
    return GreyBytes(np.clip(part, 0, 255).astype(np.uint8).tobytes())


SLIDES = [_on_the_screen(_page(seed)) for seed in range(6)]


def _shot(n: int, grey: GreyBytes, seconds: float | None, dhash: int = NEAR) -> HashResult:
    """Its pHash is 2 bits from every other one, as measured for such slides."""
    hashed = _hr(f"/a/{n:02}.jpg", f"s{n}", phash=f"{NEAR ^ (1 << n):016x}", dhash=f"{dhash:016x}", grey128=grey)
    date = None if seconds is None else T0 + timedelta(seconds=seconds)
    return replace(hashed, exif_date=date, camera="maker|phone")


def _groups(records: list[HashResult]) -> list[list[int]]:
    found: dict[str, list[int]] = {}
    for row in classify(records):
        found.setdefault(row.group_id or row.source_path, []).append(int(Path(row.source_path).stem))
    return sorted(sorted(group) for group in found.values())


def test_the_drawn_slides_are_the_ones_that_fooled_the_scan():
    """The frame makes two slides fit as well as one scene does; the detail does not agree."""
    one, other = Scene(SLIDES[0].bytes()), Scene(SLIDES[1].bytes())
    assert fit(one, other) >= 1
    assert shared_detail(one, other) < one_scene.SHARED_DETAIL_MIN
    moved = Scene(_on_the_screen(_page(0), light=0.8, move=6).bytes())
    assert shared_detail(one, moved) >= one_scene.SHARED_DETAIL_MIN


@pytest.mark.parametrize("dhashes", [pytest.param((NEAR, NEAR), id="look-alikes"), pytest.param((NEAR, FAR), id="moved-camera")])
def test_two_slides_from_one_seat_are_two_pictures(dhashes):
    shots = [_shot(n, SLIDES[n], n * 300, dhashes[n]) for n in range(2)]
    assert _groups(shots) == [[0], [1]]
    assert {row.action for row in classify(shots)} == {""}  # and neither is a duplicate


@pytest.mark.parametrize("dhashes", [pytest.param((NEAR, NEAR), id="look-alikes"), pytest.param((NEAR, FAR), id="moved-camera")])
def test_one_slide_shot_twice_is_one_group(dhashes):
    """Catches: the camera moved a little and the light went down between the two shots."""
    later = _on_the_screen(_page(0), light=0.8, move=6)
    assert _groups([_shot(0, SLIDES[0], 0, dhashes[0]), _shot(1, later, 300, dhashes[1])]) == [[0, 1]]


@pytest.mark.parametrize("seconds", [
    pytest.param(30, id="within-a-minute"),
    pytest.param(None, id="no-date"),
    pytest.param(8 * 3600 + 3, id="the-same-moment-in-another-time-zone"),
])
def test_look_alikes_that_time_does_not_part_stay_together(seconds):
    """Catches: people who turned their heads between two shots become two groups."""
    assert _groups([_shot(0, SLIDES[0], 0), _shot(1, SLIDES[1], seconds)]) == [[0, 1]]


def test_the_pages_of_one_screen_do_not_mix_over_the_days():
    """Catches: on one day both pages were shot within seconds, and that one link brought all
    pages of all days together."""
    first, second = [(0, 0), (2, 86400), (4, 2 * 86400)], [(1, 2), (3, 86400 + 90), (5, 2 * 86400 + 90)]
    shots = [_shot(n, SLIDES[0], seconds) for n, seconds in first] + [_shot(n, SLIDES[1], seconds) for n, seconds in second]
    assert _groups(shots) == [[0, 2, 4], [1, 3, 5]]


def test_a_view_from_dusk_to_night_stays_one_group():
    """Catches: a time-lapse of an hour from one spot falls apart because the light goes."""
    shots = [_shot(n, _on_the_screen(_page(0), light=1 - n * 0.06), n * 300) for n in range(10)]
    assert _groups(shots) == [list(range(10))]


def test_a_picture_with_a_copy_from_another_day_is_judged_by_what_it_shows():
    """Catches: a copy with a wrong date, half a minute before the next slide, takes it into its group."""
    first = _shot(0, SLIDES[0], 0)
    copy = replace(_shot(1, SLIDES[0], 86400), phash=first.phash)
    assert _groups([first, copy, _shot(2, SLIDES[1], 86400 + 30)]) == [[0, 1], [2]]


def test_a_burst_stays_whole_when_one_of_its_shots_was_taken_again_later():
    """Catches: people move in a burst, and one more shot minutes later takes those shots of the
    burst away that look like it."""
    shots = [_shot(n, SLIDES[n % 2], n) for n in range(6)]
    assert _groups([*shots, _shot(6, SLIDES[0], 360)]) == [list(range(7))]


def test_the_frames_of_a_burst_are_all_kept_also_in_two_groups():
    """Catches: without a camera in the files nothing joins the burst again, and its frames, no
    longer right after each other in their groups, become duplicates that can be marked."""
    shots = [replace(_shot(n, SLIDES[n % 2], n * 2), camera=None) for n in range(6)]
    records = [*shots, replace(_shot(6, SLIDES[0], 360), camera=None)]
    assert _groups(records) == [[0, 2, 4, 6], [1, 3, 5]]
    assert [row.action for row in classify(records) if not row.source_path.endswith("06.jpg")] == [""] * 6


def test_a_copy_that_a_tool_dated_later_does_not_split_a_series():
    """Catches: three shots within a minute stay together, but not once one of them has an
    edited or downloaded copy with the date of the next day."""
    shots = [_shot(n, SLIDES[n], n * 20) for n in range(3)]
    copy = replace(_shot(3, SLIDES[1], 86400), phash=shots[1].phash)
    assert _groups([*shots, copy]) == [[0, 1, 2, 3]]


@pytest.mark.parametrize("changes", [
    pytest.param({"exif_date": None}, id="no-date"), pytest.param({"camera": None}, id="no-camera"),
])
def test_a_copy_without_its_facts_does_not_change_a_burst(changes):
    """Catches: such a copy is in no burst, and the shot after which the phone was turned is left alone."""
    shots = [_shot(n, SLIDES[0], n * 2) for n in range(40)]
    turned = replace(_shot(40, SLIDES[1], 80), phash="0f0f0f0f0f0f0f0f", dhash="0f0f0f0f0f0f0f0f")
    copy = replace(shots[0], record=replace(shots[0].record, path=Path("/a/99.jpg")), **changes)
    assert _groups([*shots, turned]) == [list(range(41))]
    assert _groups([*shots, turned, copy]) == [[*range(41), 99]]


def test_the_order_of_the_files_does_not_matter():
    shots = [_shot(n, SLIDES[n % 3], n * 40) for n in range(12)]
    expected = _groups(shots)
    assert len(expected) > 1
    for seed in range(5):
        assert _groups(random.Random(seed).sample(shots, len(shots))) == expected


def test_many_look_alikes_are_not_all_compared(monkeypatch):
    """Catches: pages of one screen, shot day after day, stop the scan for minutes."""
    asked = []
    monkeypatch.setattr(one_scene, "shared_detail", lambda a, b: asked.append(1) or 0.0)
    paths = [f"{n:03}" for n in range(300)]
    links = [(a, b) for i, a in enumerate(paths) for b in paths[i + 1:]]
    when = {path: T0 + timedelta(days=n) for n, path in enumerate(paths)}
    assert one_scene.only_a_frame(links, [], lambda path: path, when) == set(links)
    assert len(asked) < len(links) / 3


def test_what_was_refused_is_not_compared_once_more(monkeypatch):
    """Catches: every refused pair was laid over each other again, minutes for 1,000 pictures."""
    from scanner import dedup

    monkeypatch.setattr(dedup, "same_scene", lambda a, b: pytest.fail("compared again"))
    assert _groups([_shot(n, SLIDES[n], n * 86400) for n in range(4)]) == [[0], [1], [2], [3]]


def test_the_look_at_the_detail_can_be_stopped(monkeypatch):
    monkeypatch.setattr(one_scene, "shared_detail", lambda a, b: pytest.fail("still looking"))
    when = {"a": T0, "b": T0 + timedelta(hours=1)}
    assert one_scene.only_a_frame([("a", "b")], [], lambda path: path, when, lambda: True) == set()
