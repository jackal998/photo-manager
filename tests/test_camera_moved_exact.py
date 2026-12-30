"""The comparison of two pictures gives the numbers of the plain way, to the last bit.

It is written for speed. A number that is off by its last digit can move a pair over a limit,
and then the same library has other groups after an update.
"""
from __future__ import annotations

import gc
import weakref
from itertools import product

import numpy as np

from scanner.camera_moved import Answers, Scene, fit, same_scene, shared_detail, surely_same_scene


def _plain_edges(picture: np.ndarray) -> np.ndarray:
    total = np.pad(picture, 4, mode="edge").cumsum(0).cumsum(1)
    window = total[7:, 7:] - total[:-7, 7:] - total[7:, :-7] + total[:-7, :-7]
    return picture - window[:64, :64] / 49


def _plain_best(a: np.ndarray, b: np.ndarray) -> tuple[float, int, int]:
    """The best correlation of the shared parts over all shifts of up to 12 pixels."""
    shifts = np.r_[0:13, -12:0]
    shared = np.outer(64 - abs(shifts), 64 - abs(shifts))

    def over_shared(values: np.ndarray) -> np.ndarray:
        sums = np.pad(values, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        rows = sums[64 + np.minimum(shifts, 0)] - sums[np.maximum(shifts, 0)]
        return rows[:, 64 + np.minimum(shifts, 0)] - rows[:, np.maximum(shifts, 0)]

    a, b = a - a.mean(), b - b.mean()
    total_a, total_b = over_shared(a), over_shared(b)
    spread_a, spread_b = (np.maximum(over_shared(p * p) - t**2 / shared, 1) for p, t in ((a, total_a), (b, total_b)))
    total_b, spread_b = (np.roll(t[::-1, ::-1], 1, (0, 1)) for t in (total_b, spread_b))
    one, other = (np.fft.rfft2(p, (80, 80)).astype(np.complex64) for p in (a, b))
    products = np.fft.irfft2(one * other.conj(), (80, 80))[shifts][:, shifts]
    found = (products - total_a * total_b / shared) / np.sqrt(spread_a * spread_b)
    row, column = np.unravel_index(np.argmax(found), found.shape)
    return float(found[row, column]), int(shifts[row]), int(shifts[column])


def _plain_shared_detail(a: np.ndarray, b: np.ndarray) -> float:
    _, down, right = _plain_best(a, b)
    a, b = a.astype(np.float32), b.astype(np.float32)

    def side(shift: int) -> range:
        first, last = max(shift, 0) + 1, 63 + min(shift, 0)
        return range(first + (last - first) % 8 // 2, last - 7, 8)

    def cell(picture: np.ndarray, y: int, x: int) -> tuple[np.ndarray, np.floating]:
        part = picture[y:y + 8, x:x + 8].reshape(-1)
        part = part - part.mean()
        return part, (part * part).mean()

    alike = []
    for y, x in product(side(down), side(right)):
        here, power = cell(a, y, x)
        around = {step: cell(b, y - down + step[0], x - right + step[1]) for step in product((-1, 0, 1), repeat=2)}
        if max(power, around[0, 0][1]) >= 4:
            best = max((here * there).mean() / np.sqrt(np.maximum(power * other, 1e-3)) for there, other in around.values())
            alike.append(best >= 0.5)
    return float(np.mean(alike)) if alike else 1.0


def _pictures() -> list[bytes]:
    """Shapes that moved, in other light and with noise, some of it just at the limit of what counts
    as detail; and pictures with nothing on them."""
    rng = np.random.default_rng(5)
    y, x = np.mgrid[0:170, 0:170]
    pictures = [bytes(128 * 128), bytes([255]) * (128 * 128)]
    for _ in range(4):
        spots = [np.hypot(y - cy, x - cx) < r for cy, cx, r in rng.uniform((0, 0, 4), (170, 170, 40), (12, 3))]
        room = sum(spot * light for spot, light in zip(spots, rng.uniform(-60, 60, 12), strict=True)) + 120.0
        for _ in range(3):
            top, left = rng.integers(0, 42, 2)
            shot = room[top:top + 128, left:left + 128] * rng.uniform(0.4, 1.1) + rng.normal(0, rng.choice([1, 4, 12]), (128, 128))
            pictures.append(np.clip(shot, 0, 255).astype(np.uint8).tobytes())
    return pictures


def _all_numbers(scenes: list[Scene]) -> list:
    return [
        (fit(a, b), same_scene(a, b), surely_same_scene(a, b, dark=False), surely_same_scene(a, b, dark=True), shared_detail(a, b))
        for a, b in product(scenes, repeat=2)
    ]


def test_what_an_earlier_scan_found_is_the_same_number_and_no_picture_is_read():
    """Catches: a light taken for edges, a pair taken for the same one the other way round,
    or a number that was rounded on its way."""
    pictures = _pictures()[:8]
    first = Answers()
    found = _all_numbers([Scene(grey, str(i), first) for i, grey in enumerate(pictures)])
    assert found == _all_numbers([Scene(grey) for grey in pictures])

    def read() -> bytes:
        raise AssertionError("read again")

    second = Answers(first.asked)
    assert _all_numbers([Scene(read, str(i), second) for i in range(len(pictures))]) == found
    assert second.asked == first.asked, "the next scan would not know it any more"


def test_a_picture_that_is_gone_fits_nothing_and_nobody_remembers_it():
    """The file with the small pictures lies in a temporary folder. A disk that fails for a
    moment must not part two pictures for all scans to come."""
    def gone() -> bytes:
        raise OSError("no such file")

    answers, shot = Answers(), _pictures()[2]
    here, lost = Scene(shot, "a", answers), Scene(gone, "b", answers)
    assert (fit(here, lost), same_scene(lost, here), surely_same_scene(here, lost, dark=False)) == (0.0, False, False)
    assert shared_detail(here, lost) == 1.0, "it says nothing against the pair"
    assert answers.asked == {}
    assert same_scene(here, Scene(shot, "b", answers))


def test_a_scan_that_is_over_holds_no_memory():
    """The app stays open after a scan. The last two pictures held all numbers and the file with
    the small pictures."""
    answers = Answers()
    here, there = (Scene(grey, name, answers) for grey, name in zip(_pictures()[2:4], "ab", strict=True))
    shared_detail(here, there)
    left = weakref.ref(answers)
    del answers, here, there
    gc.collect()
    assert left() is None


def test_a_huge_library_is_compared_again_in_part(monkeypatch):
    """Chance alone makes a hundred times the pairs in a library ten times larger: hundreds of
    megabytes on the disk, and more in memory."""
    monkeypatch.setattr("scanner.camera_moved._REMEMBERED", 7)
    pictures = _pictures()[2:7]
    first = Answers()
    found = _all_numbers([Scene(grey, str(i), first) for i, grey in enumerate(pictures)])
    assert len(first.asked) == 7
    assert _all_numbers([Scene(grey, str(i), Answers(first.asked)) for i, grey in enumerate(pictures)]) == found


def test_every_number_is_the_one_of_the_plain_way():
    """Catches: a faster way that rounds elsewhere, mixes up two shifts, or answers with the
    shift of the pair before."""
    pictures = _pictures()
    scenes = [Scene(grey) for grey in pictures]
    lights = [np.frombuffer(grey, np.uint8).reshape(64, 2, 64, 2).mean((1, 3)) for grey in pictures]
    edges = [_plain_edges(light) for light in lights]
    details = set()
    for a, b in product(range(len(pictures)), repeat=2):
        light = _plain_best(lights[a], lights[b])[0] / 0.70
        assert fit(scenes[a], scenes[b]) == (min(light, _plain_best(edges[a], edges[b])[0] / 0.40) if light > 0 else 0.0)
        details.add(expected := _plain_shared_detail(edges[a], edges[b]))
        assert shared_detail(scenes[a], scenes[b]) == expected
        assert shared_detail(scenes[b], scenes[a]) == _plain_shared_detail(edges[b], edges[a])
    assert len(details) > 20
