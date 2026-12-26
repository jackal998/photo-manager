"""Layer 2: the videos of one recording, read by the real ffmpeg.

What only the real program settles: that it finds the pictures at the asked times in two
different files of one recording, that it turns and crops them as our crop note expects,
and that a scan of such files gives one group.

    PHOTO_MANAGER_RUN_INTEGRATION=1 python -m pytest \\
        tests/integration/test_video_reader_integration.py -m integration --no-cov

The bench-sanity job of web-eval-gates.yml runs it too.
"""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import struct
import subprocess
from pathlib import Path

import pytest

from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from infrastructure.video_look_cache import VideoLookCache
from infrastructure.video_reader import VideoReader, crop_note
from scanner.dedup import VIDEO_JOIN_REASON
from scanner.thumb_store import ThumbBytes
from scanner.video_look import StoredLook, same_recordings
from tests.test_scan_runner import _SpyBus

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
        reason="no ffmpeg on PATH: reading real videos is not checked",
    ),
]


def _ffmpeg(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, timeout=60)


def _film(path: Path, take: int) -> Path:
    """Three seconds of one still scene, in which three bright discs wander. ``take``
    decides how. They move like things in a real video: a picture earlier or later, which
    a converted copy may give, looks nearly the same."""
    discs = "+".join(
        f"255*lt(hypot(X-80-{50 + 5 * k}*sin({1.1 + .37 * k + .61 * take}*T+{take * k}),"
        f"Y-60-{37 - 3 * k}*cos({.9 + .29 * k + .43 * take}*T+{k})),9)"
        for k in range(3)
    )
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=30:duration=3,trim=end_frame=1,loop=89:1:0,setpts=N/30/TB",
        "-f", "lavfi", "-i", f"color=black:s=160x120:r=30:d=3,format=gray,geq=lum='{discs}',scale=640:480",
        "-filter_complex", "[0][1]blend=all_mode=average,format=yuv420p", "-t", 3,
        "-c:v", "libx264", "-crf", 18, path,
    )
    return path


def _with_crop_note(source: Path, target: Path) -> Path:
    """``source`` with a note that its middle 480x360 is what a player shows."""
    data = source.read_bytes()
    note = struct.pack(">I4s8i", 40, b"clap", 480, 1, 360, 1, 0, 1, 0, 1)
    assert data.rindex(b"moov") > data.rindex(b"mdat")  # so that no address moves
    at = data.rindex(b"avc1") - 4
    end = at + struct.unpack_from(">I", data, at)[0]
    out = bytearray(data[:end] + note + data[end:])
    for box in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd", b"avc1"):
        place = data.rindex(box) - 4
        struct.pack_into(">I", out, place, struct.unpack_from(">I", out, place)[0] + len(note))
    target.write_bytes(out)
    return target


def _same(*paths: Path) -> bool:
    reader = VideoReader.find(lambda: False)
    looks = [reader.read(path) for path in paths]
    assert None not in looks
    return same_recordings([StoredLook(k.length, ThumbBytes(k.to_bytes())) for k in looks]) == [(0, 1)]


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    return _film(tmp_path_factory.mktemp("film") / "original.mp4", take=1)


@pytest.mark.parametrize("how", [
    ("-vf", "scale=320:240", "-c:v", "libx264", "-crf", 30, "copy.mp4"),
    ("-r", 15, "-c:v", "libx264", "-crf", 26, "copy.mov"),
    ("-c:v", "mpeg4", "-q:v", 8, "copy.avi"),
], ids=["smaller", "half the pictures", "another codec"])
def test_a_converted_copy_is_the_same_recording(film, tmp_path, how):
    *options, name = how
    _ffmpeg("-i", film, *options, tmp_path / name)
    assert _same(film, tmp_path / name)


def test_a_second_take_is_not(film, tmp_path):
    assert not _same(film, _film(tmp_path / "again.mp4", take=2))


def test_a_copy_that_is_turned_by_a_note_or_for_good_is_the_same(film, tmp_path):
    _ffmpeg("-display_rotation", 90, "-i", film, "-c", "copy", tmp_path / "note.mp4")
    _ffmpeg("-i", tmp_path / "note.mp4", "-c:v", "libx264", tmp_path / "for good.mp4")
    assert _same(tmp_path / "note.mp4", tmp_path / "for good.mp4")
    assert not _same(film, tmp_path / "note.mp4")


@pytest.mark.parametrize("turned", [0, 90, -90, 180])
def test_a_copy_made_from_the_shown_part_is_the_same(film, tmp_path, turned):
    """A player shows the middle; ``shown.mp4`` is what a converter that obeys gives."""
    _ffmpeg("-display_rotation", turned, "-i", film, "-c", "copy", tmp_path / "turned.mp4")
    original = _with_crop_note(tmp_path / "turned.mp4", tmp_path / "original.mov")
    assert crop_note(original) == pytest.approx((0.125, 0.125, 0.875, 0.875))
    _ffmpeg("-i", tmp_path / "turned.mp4", "-vf", "crop=iw*0.75:ih*0.75", "-c:v", "libx264", tmp_path / "shown.mp4")
    _ffmpeg("-i", tmp_path / "turned.mp4", "-c:v", "libx264", tmp_path / "whole.mp4")
    assert _same(original, tmp_path / "shown.mp4")
    assert _same(original, tmp_path / "whole.mp4")


def test_a_cut_off_file_is_left_out(film, tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(film.read_bytes()[:20_000])
    assert VideoReader.find(lambda: False).read(broken) is None


def test_a_scan_puts_the_copies_together_and_marks_none(film, tmp_path):
    folder = tmp_path / "videos"
    folder.mkdir()
    shutil.copy(film, folder / "original.mp4")
    _ffmpeg("-i", film, "-vf", "scale=320:240", "-c:v", "libx264", folder / "small.mp4")
    _film(folder / "again.mp4", take=2)
    cache, bus = VideoLookCache(tmp_path / "looks"), _SpyBus()
    run_pipeline(
        ScanConfig(
            sources={"src": folder}, output_path=tmp_path / "list.sqlite", recursive_map={"src": False},
            workers=1, exif_workers=1, hash_pool="thread",
            auto_select_enabled=True, auto_select_aggressive_delete=True,
        ),
        _CancelToken(), bus, look_cache=cache,
    )
    with contextlib.closing(sqlite3.connect(tmp_path / "list.sqlite")) as db:
        rows = {
            Path(path).name: (group, reason, decision) for path, group, reason, decision in db.execute(
                "SELECT source_path, group_id, reason, user_decision FROM migration_manifest"
            )
        }
    assert rows["original.mp4"][0] == rows["small.mp4"][0] is not None
    assert rows["small.mp4"][1] == VIDEO_JOIN_REASON
    assert rows["again.mp4"][0] is None
    assert "delete" not in {decision for _, _, decision in rows.values()}
    assert [s[1:3] for s in bus.stages if s[0] == "VIDEO"][-1] == (3, 3)
    assert len(list((tmp_path / "looks").glob("v*/*.look"))) == 3
