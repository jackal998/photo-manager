"""Which videos of a scan are read, and what is kept for the next one."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from core.app_service.video_pass import find_same_videos, videos_to_compare
from infrastructure.video_look_cache import VideoLookCache
from scanner.dedup import HashResult
from scanner.video_look import VideoLook
from scanner.walker import FileRecord
from tests.test_video_look import _saved_again, _views


def _video(name: str, sha: str, cid: str | None = None, kind: str = "mp4") -> HashResult:
    return HashResult(FileRecord(Path(name), "src", kind), sha, None, None, content_identifier=cid)


class _Reader:
    """Knows the looks by file name, and which files it was asked for."""

    def __init__(self, looks: dict[str, np.ndarray]) -> None:
        self.looks = looks
        self.asked: list[str] = []

    def read(self, path: Path) -> VideoLook | None:
        self.asked.append(path.name)
        views = self.looks.get(path.name)
        return None if views is None else VideoLook(9.0, views)


def _find(videos, reader, cache=None):
    return find_same_videos(videos, reader, cache, lambda: False, lambda done, total: None)


def test_equal_files_are_read_once_and_live_clips_never():
    files = [
        _video("b.mp4", "1"), _video("a.mp4", "1"), _video("c.mov", "2", kind="mov"),
        _video("live.mov", "3", cid="X", kind="mov"), _video("photo.jpg", "4", kind="jpeg"),
        # An equal copy of the clip whose identifier was not read, and a chat app's "GIF".
        _video("a live copy.mov", "3", kind="mov"), _video("party.gif", "5"),
    ]
    assert [v.record.path.name for v in videos_to_compare(files)] == ["a.mp4", "c.mov"]


def test_a_single_video_is_not_read():
    assert videos_to_compare([_video("a.mp4", "1"), _video("b.mp4", "1")]) == []


def test_a_video_that_cannot_be_read_does_not_stop_the_others():
    views = _views(1, 1)
    reader = _Reader({"a.mp4": views, "c.mp4": _saved_again(views, 2)})
    videos = [_video(f"{n}.mp4", n) for n in "abc"]
    assert _find(videos, reader) == ([("a.mp4", "c.mp4")], 1)


@pytest.mark.parametrize("broken", ["the reader", "the temporary file", "the cache"])
def test_a_failure_costs_the_comparison_and_never_the_scan(broken, tmp_path, monkeypatch):
    """This step is an extra: a full disk or one odd file must not lose the whole scan."""
    views = _views(1, 1)
    reader, cache = _Reader({"a.mp4": views, "b.mp4": _saved_again(views, 2)}), None
    if broken == "the reader":
        reader.looks["odd.mp4"] = "not a picture"
    elif broken == "the temporary file":
        def full(self, data):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr("scanner.thumb_store.ThumbStore.put", full)
    else:
        (tmp_path / "file").write_bytes(b"")
        cache = VideoLookCache(tmp_path / "file")
    videos = [_video(n, n * 9) for n in ("a.mp4", "b.mp4", "odd.mp4")]
    pairs, _ = _find(videos, reader, cache)
    assert pairs == ([] if broken == "the temporary file" else [("a.mp4", "b.mp4")])


def test_the_next_scan_reads_only_what_is_new(tmp_path):
    views = _views(1, 1)
    looks = {"a.mp4": views, "b.mp4": _saved_again(views, 2)}
    cache, videos = VideoLookCache(tmp_path), [_video("a.mp4", "a" * 64), _video("b.mp4", "b" * 64)]
    first = _find(videos, _Reader(looks), cache)

    moved = [_video("elsewhere.mp4", "a" * 64), videos[1], _video("new.mp4", "c" * 64)]
    reader = _Reader(looks | {"new.mp4": _views(2, 1)})
    assert _find(moved, reader, cache) == ([("elsewhere.mp4", "b.mp4")], 0)
    assert reader.asked == ["new.mp4"]
    assert first == ([("a.mp4", "b.mp4")], 0)


def test_a_damaged_file_in_the_cache_is_read_again(tmp_path):
    views = _views(1, 1)
    looks = {"a.mp4": views, "b.mp4": _saved_again(views, 2)}
    cache, videos = VideoLookCache(tmp_path), [_video("a.mp4", "a" * 64), _video("b.mp4", "b" * 64)]
    _find(videos, _Reader(looks), cache)
    (kept,) = tmp_path.glob("v*/aaaa*")
    kept.write_bytes(kept.read_bytes()[:100])

    reader = _Reader(looks)
    assert _find(videos, reader, cache) == ([("a.mp4", "b.mp4")], 0)
    assert reader.asked == ["a.mp4"]


def test_old_looks_are_removed_like_every_cache_file(tmp_path):
    import os

    cache = VideoLookCache(tmp_path)
    cache.put("a" * 64, b"old")
    cache.put("b" * 64, b"new")
    (old,) = tmp_path.glob("v*/aaaa*")
    os.utime(old, (1, 1))
    assert cache.trim_disk_cache() == 3
    assert cache.get("a" * 64) is None
    assert cache.get("b" * 64) == b"new"
