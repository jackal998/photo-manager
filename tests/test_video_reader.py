"""Our side of reading a video: the crop note, and what is done with ffmpeg's answers.

No ffmpeg here. ``tests/integration/test_video_reader_integration.py`` runs it.
"""

from __future__ import annotations

import json
import struct
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from infrastructure.video_reader import VideoReader, _turn, crop_note


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def _movie(tmp_path: Path, *note: int, size: tuple[int, int] = (1920, 1440), large: bool = False) -> Path:
    """A MOV with a sound track, then a picture track with ``note`` as its crop note."""
    def track(entry: bytes) -> bytes:
        table = _box(b"stsd", struct.pack(">II", 0, 1), entry)
        return _box(b"trak", _box(b"mdia", _box(b"minf", _box(b"stbl", table))))

    clap = _box(b"clap", struct.pack(">8i", *note)) if note else b""
    picture = _box(b"hvc1", bytes(24), struct.pack(">HH", *size), bytes(50), _box(b"hvcC", bytes(9)), clap)
    data = bytes(500)
    media = struct.pack(">I4sQ", 1, b"mdat", len(data) + 16) + data if large else _box(b"mdat", data)
    path = tmp_path / "clip.mov"
    path.write_bytes(
        _box(b"ftyp", b"qt  ") + media + _box(b"moov", track(_box(b"mp4a", bytes(28))), track(picture))
    )
    return path


@pytest.mark.parametrize("large", [False, True], ids=["small", "over 4 GB"])
def test_the_crop_note_of_a_phone(tmp_path, large):
    """1920x1440 of which 1744x1308 is shown: 88 off each side, 66 off top and bottom."""
    part = crop_note(_movie(tmp_path, 1744, 1, 1308, 1, 0, 1, 0, 1, large=large))
    assert part == pytest.approx((88 / 1920, 66 / 1440, 1832 / 1920, 1374 / 1440))


def test_the_shown_part_can_be_off_the_middle(tmp_path):
    part = crop_note(_movie(tmp_path, 100, 1, 100, 1, 10, 1, -20, 1, size=(200, 200)))
    assert part == pytest.approx((60 / 200, 30 / 200, 160 / 200, 130 / 200))


@pytest.mark.parametrize("note", [
    (), (1920, 1, 1440, 1, 0, 1, 0, 1), (1744, 0, 1308, 1, 0, 1, 0, 1), (4000, 1, 1308, 1, 0, 1, 0, 1),
    (1744, 1, 1308, 1, 500, 1, 0, 1), (-5, 1, 1308, 1, 0, 1, 0, 1),
], ids=["none", "whole picture", "divided by 0", "too wide", "outside", "negative"])
def test_a_note_that_says_nothing_usable_is_ignored(tmp_path, note):
    assert crop_note(_movie(tmp_path, *note)) is None


@pytest.mark.parametrize("cut", [0, 5, 30, -60, -1])
def test_a_cut_off_file_has_no_note(tmp_path, cut):
    path = _movie(tmp_path, 1744, 1, 1308, 1, 0, 1, 0, 1)
    path.write_bytes(path.read_bytes()[:cut])
    assert crop_note(path) is None


def test_a_box_longer_than_any_file_ends_the_search(tmp_path):
    path = tmp_path / "odd.mp4"
    path.write_bytes(struct.pack(">I4sQ", 1, b"mdat", 2**64 - 1) + bytes(99))
    assert crop_note(path) is None


def test_the_shown_part_turns_with_the_picture():
    part = (0.1, 0.2, 0.5, 0.9)
    assert _turn(part, 0) == part
    assert _turn(part, 90) == pytest.approx((0.2, 0.5, 0.9, 0.9))
    assert _turn(part, -90) == pytest.approx((0.1, 0.1, 0.8, 0.5))
    assert _turn(part, 180) == pytest.approx((0.5, 0.1, 0.9, 0.8))


class _Answers(VideoReader):
    """Gets ``about`` from ffprobe and ``pictures`` from ffmpeg."""

    def __init__(self, about: bytes | None, pictures: bytes | None) -> None:
        super().__init__("no-ffmpeg", "no-ffprobe", lambda: False)
        self.about, self.pictures = about, pictures

    def _run(self, command):
        return self.about if command[0] == "no-ffprobe" else self.pictures


ABOUT = json.dumps({"streams": [{"duration": "12.5"}], "format": {"duration": "13"}}).encode()


def test_pictures_become_sums_of_four_grey_levels(tmp_path):
    first, second = np.zeros((128, 128), "u1"), np.full((128, 128), 255, "u1")
    first[:2, 2:4] = [[1, 2], [3, 4]]
    look = _Answers(ABOUT, first.tobytes() + second.tobytes()).read(_movie(tmp_path))
    assert look.length == 12.5
    assert look.views.shape == (1, 5, 2, 64, 64)
    assert look.views[0, 3, 0, 0, :3].tolist() == [0, 10, 0]
    assert (look.views[0, :, 1] == 1020).all()


def test_a_container_without_a_length_per_stream_has_one_of_its_own(tmp_path):
    about = json.dumps({"streams": [{}], "format": {"duration": "13"}}).encode()
    assert _Answers(about, bytes(2 * 128 * 128)).read(_movie(tmp_path)).length == 13


@pytest.mark.parametrize("about", [
    None, b"", b"{}", b"not json", b'{"streams": []}', b'{"streams": [{"duration": "N/A"}]}',
    b'{"streams": [{"duration": "0.04"}]}', b'{"streams": [{}], "format": {}}',
])
def test_a_file_without_a_playable_video_is_not_read(tmp_path, about):
    assert _Answers(about, bytes(2 * 128 * 128)).read(_movie(tmp_path)) is None


@pytest.mark.parametrize("pictures", [None, b"", bytes(128 * 128)], ids=["failed", "none", "only one"])
def test_a_place_without_two_pictures_leaves_the_video_out(tmp_path, pictures):
    assert _Answers(ABOUT, pictures).read(_movie(tmp_path)) is None


def test_a_cancelled_scan_does_not_wait_for_ffmpeg():
    reader = VideoReader("x", "y", cancelled=lambda: True)
    start = time.monotonic()
    assert reader._run([sys.executable, "-c", "import time; time.sleep(60)"]) is None
    assert time.monotonic() - start < 20


def test_a_program_that_fails_or_is_missing_gives_nothing():
    reader = VideoReader("x", "y", cancelled=lambda: False)
    assert reader._run([sys.executable, "-c", "print('half'); raise SystemExit(1)"]) is None
    assert reader._run(["no-such-program-here"]) is None
    assert reader._run([sys.executable, "-c", "print('all', end='')"]) == b"all"
