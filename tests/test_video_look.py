"""Which videos ``scanner.video_look`` calls one recording.

The looks are made here, without a video file: a still background, and a spot that is
somewhere else in the second picture of every place.
"""

from __future__ import annotations

import numpy as np
import pytest

from scanner.thumb_store import ThumbBytes
from scanner.video_look import PLACES, SIDE, StoredLook, VideoLook, same_recordings


def _views(scene: int, take: int, *, cut: bool = False) -> np.ndarray:
    """One view of a recording: ``scene`` is the background, ``take`` what moves in it."""
    fixed = np.random.default_rng(scene).integers(100, 800, (SIDE, SIDE))
    moves = np.random.default_rng((scene, take))
    pictures = np.broadcast_to(fixed, (1, len(PLACES), 2, SIDE, SIDE)).copy()
    for place in range(len(PLACES)):
        for picture in range(2):
            y, x = moves.integers(0, SIDE - 12, 2)
            pictures[0, place, picture, y:y + 12, x:x + 12] = 1000
    if cut:  # the middle, as large as the whole was
        middle = pictures[..., 8:-8, 8:-8]
        pictures = np.repeat(np.repeat(middle, 2, -1), 2, -2)[..., :SIDE, :SIDE]
    return pictures.astype("u2")


def _saved_again(views: np.ndarray, seed: int) -> np.ndarray:
    """Less contrast, brighter, and the noise of another codec."""
    noise = np.random.default_rng(seed).normal(0, 8, views.shape)
    return (views * 0.8 + 90 + noise).clip(0, 1020).astype("u2")


def _same(*looks: VideoLook) -> list[tuple[int, int]]:
    return same_recordings([StoredLook(k.length, ThumbBytes(k.to_bytes())) for k in looks])


def test_a_copy_saved_again_is_the_same_recording():
    original = _views(1, 1)
    assert _same(VideoLook(12.0, original), VideoLook(12.1, _saved_again(original, 5))) == [(0, 1)]


def test_a_second_take_from_the_same_tripod_is_not():
    """It looks the same at every place; only what moves is different."""
    assert _same(VideoLook(12.0, _views(1, 1)), VideoLook(12.0, _views(1, 2))) == []


def test_two_takes_in_which_nothing_moves_are_not():
    still = np.repeat(_views(1, 1)[:, :, :1], 2, axis=2)
    assert _same(VideoLook(12.0, _saved_again(still, 1)), VideoLook(12.0, _saved_again(still, 2))) == []


def test_black_videos_are_not():
    black = np.zeros((1, len(PLACES), 2, SIDE, SIDE), "u2")
    assert _same(VideoLook(3.0, black), VideoLook(3.0, black)) == []


def test_another_length_is_not():
    views = _views(1, 1)
    assert _same(VideoLook(12.0, views), VideoLook(12.3, views)) == []


@pytest.mark.parametrize("obeyed", [True, False])
def test_a_copy_may_obey_the_crop_note_or_ignore_it(obeyed):
    whole, shown = _views(1, 1), _views(1, 1, cut=True)
    original = VideoLook(3.0, np.concatenate([whole, shown]))
    copy = VideoLook(3.0, _saved_again(shown if obeyed else whole, 3))
    assert _same(original, copy) == [(0, 1)]


def test_every_pair_of_near_length_is_compared_in_a_long_list():
    """Videos are compared in blocks of 512. The copies here lie in one block, in two
    neighbouring ones and in two further apart."""
    looks = [VideoLook(15.0 + i / 1e5, _views(i, 1)) for i in range(1100)]
    copies = {(3, 40), (500, 520), (5, 1090)}
    for a, b in copies:
        looks[b] = VideoLook(looks[b].length, _saved_again(looks[a].views, b))
    assert set(_same(*looks)) == copies


def test_a_cancelled_scan_stops_comparing():
    look = VideoLook(12.0, _views(1, 1))
    stored = [StoredLook(12.0, ThumbBytes(look.to_bytes()))] * 2
    assert same_recordings(stored, cancelled=lambda: True) == []


def test_a_look_comes_back_from_the_disk_unchanged():
    look = VideoLook(12.5, _views(1, 1))
    again = VideoLook.from_bytes(look.to_bytes())
    assert again.length == look.length
    assert np.array_equal(again.views, look.views)


@pytest.mark.parametrize("damage", [lambda d: b"", lambda d: d[:-9], lambda d: d[:8] + b"\x02" + d[9:]],
                         ids=["empty", "cut off", "another number of views"])
def test_a_damaged_one_is_noticed(damage):
    with pytest.raises(ValueError):
        VideoLook.from_bytes(damage(VideoLook(12.5, _views(1, 1)).to_bytes()))
