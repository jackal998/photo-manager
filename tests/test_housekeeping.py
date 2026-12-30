"""The app removes what it made and no longer needs, and nothing else."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from infrastructure import housekeeping
from infrastructure.housekeeping import clean_up, mark_used, trim_cache, trim_logs
from infrastructure.image_service import ImageService

DAY = 24 * 60 * 60


def _file(path: Path, age_days: float, data: bytes = b"x" * 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    then = time.time() - age_days * DAY
    os.utime(path, (then, then))
    return path


def _key(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()


class TestCache:
    def test_files_nobody_used_for_a_month_go(self, tmp_path):
        recent = _file(tmp_path / "v1" / f"{_key('a')}.jpg", 29)
        unused = _file(tmp_path / "v1" / f"{_key('b')}.jpg", 31)
        assert trim_cache(tmp_path) == 100
        assert recent.exists() and not unused.exists()

    def test_over_the_limit_the_longest_unused_go_first(self, tmp_path):
        files = [_file(tmp_path / "v1" / f"{_key(str(age))}.mp4", age) for age in (1, 2, 3, 4)]
        trim_cache(tmp_path, limit_bytes=250)
        assert [f.exists() for f in files] == [True, True, False, False]

    def test_the_video_being_shown_stays_even_when_it_is_over_the_limit(self, tmp_path):
        shown = _file(tmp_path / "v1" / f"{_key('big')}.mp4", 0)
        trim_cache(tmp_path, limit_bytes=10)
        assert shown.exists()

    def test_files_left_half_written_by_a_killed_app_go(self, tmp_path):
        picture = _file(tmp_path / "v1" / f"{_key('a')}.{'0' * 32}.tmp", 2)
        video = _file(tmp_path / "v1" / f"{_key('b')}_tmp.mp4", 2)
        being_written = _file(tmp_path / "v1" / f"{_key('c')}_tmp.mp4", 0)
        trim_cache(tmp_path)
        assert not picture.exists() and not video.exists() and being_written.exists()

    def test_other_files_in_a_folder_the_user_chose_are_never_touched(self, tmp_path):
        """The cache folder is a setting; it can point at a photo folder."""
        photos = [
            _file(tmp_path / name, 900)
            for name in ("IMG_0001.jpg", "v1/IMG_0002.jpg", "v1/clip.mp4", "v2 trip/a.jpg")
        ]
        ImageService({"thumbnail_disk_cache_dir": str(tmp_path)})
        trim_cache(tmp_path, limit_bytes=0)
        assert all(p.exists() for p in photos)

    def test_a_video_opened_while_the_clean_up_runs_stays(self, tmp_path, monkeypatch):
        opened = _file(tmp_path / "v1" / f"{_key('old')}.mp4", 40)
        _file(tmp_path / "v1" / f"{_key('new')}.mp4", 0)
        remove = housekeeping._remove

        def opened_just_before(path, seen):
            mark_used(path)
            return remove(path, seen)

        monkeypatch.setattr(housekeeping, "_remove", opened_just_before)
        trim_cache(tmp_path)
        assert opened.exists()

    def test_looking_at_a_picture_keeps_it(self, tmp_path):
        photo = tmp_path / "photo.jpg"
        Image.new("RGB", (900, 600), "teal").save(photo)
        cache = {"thumbnail_disk_cache_dir": str(tmp_path / "cache")}
        ImageService(cache).get_image_bytes(str(photo), 512)
        (cached,) = (tmp_path / "cache" / "v1").iterdir()
        _file(cached, 29, cached.read_bytes())

        later = ImageService(cache)
        later.get_image_bytes(str(photo), 512)

        assert time.time() - cached.stat().st_mtime < DAY

    def test_a_used_file_is_written_to_at_most_once_a_day(self, tmp_path):
        path = _file(tmp_path / "a.jpg", 0.5)
        before = path.stat().st_mtime_ns
        mark_used(path)
        assert path.stat().st_mtime_ns == before


class TestLogs:
    def test_logs_older_than_ten_days_go(self, tmp_path):
        old = _file(tmp_path / "logs" / "app_20260101.log", 11)
        new = _file(tmp_path / "logs" / "app_20260110.log", 9)
        other = _file(tmp_path / "logs" / "notes.txt", 99)
        trim_logs(tmp_path / "logs", tmp_path / "delete_logs")
        assert not old.exists() and new.exists() and other.exists()
        assert not (tmp_path / "delete_logs").exists()

    def test_the_only_record_of_an_old_deletion_is_moved_not_lost(self, tmp_path):
        """Before the delete CSVs (#505) the app log was the only record."""
        record = "12:00 | INFO | Deleted file: D:\\照片\\a.jpg\r\n".encode()
        old = _file(tmp_path / "logs" / "app_20260101.log", 200, b"start\r\n" + record + b"end\r\n")
        trim_logs(tmp_path / "logs", tmp_path / "delete_logs")
        assert not old.exists()
        assert (tmp_path / "delete_logs" / "from_app_20260101.log.txt").read_bytes() == record

    def test_a_rotated_log_keeps_its_deletions_too(self, tmp_path):
        """loguru zips a log that reaches the rotation size."""
        old = tmp_path / "logs" / "app_20260101.2026-01-01_10-00-00_000000.log.zip"
        old.parent.mkdir()
        with zipfile.ZipFile(old, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("app_20260101.log", b"start\nDeleted file: a.jpg\n")
        broken = _file(old.with_name("app_20260102.log.zip"), 20, b"not a zip")
        _file(old, 20, old.read_bytes())
        trim_logs(tmp_path / "logs", tmp_path / "delete_logs")
        assert not old.exists() and broken.exists()
        (saved,) = (tmp_path / "delete_logs").iterdir()
        assert saved.read_bytes() == b"Deleted file: a.jpg\n"

    def test_a_damaged_zip_does_not_keep_the_other_old_logs(self, tmp_path):
        damaged = tmp_path / "logs" / "app_20260101.log.zip"
        damaged.parent.mkdir()
        with zipfile.ZipFile(damaged, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.log", b"Deleted file: a.jpg\n" * 50)
        data = bytearray(damaged.read_bytes())
        start = 30 + len("a.log")  # the compressed data follows the file header
        data[start : start + 8] = b"\xff" * 8
        _file(damaged, 20, bytes(data))
        next_log = _file(tmp_path / "logs" / "app_20260102.log", 20)
        trim_logs(tmp_path / "logs", tmp_path / "delete_logs")
        assert damaged.exists() and not next_log.exists()

    def test_a_full_disk_never_empties_a_record_saved_earlier(self, tmp_path, monkeypatch):
        _file(tmp_path / "logs" / "app_20260101.log", 20, b"Deleted file: a\n")
        saved = _file(tmp_path / "delete_logs" / "from_app_20260101.log.txt", 0, b"Deleted file: a\n")

        def disk_full(_handle):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(housekeeping.os, "fsync", disk_full)
        trim_logs(tmp_path / "logs", tmp_path / "delete_logs")
        assert saved.read_bytes() == b"Deleted file: a\n"
        assert list((tmp_path / "delete_logs").iterdir()) == [saved]

    def test_a_log_stays_when_its_deletions_cannot_be_saved(self, tmp_path):
        old = _file(tmp_path / "logs" / "app_20260101.log", 200, b"Deleted file: a\n")
        blocked = _file(tmp_path / "delete_logs", 0)  # a file where the folder should be
        trim_logs(tmp_path / "logs", blocked)
        assert old.exists()


def test_a_failing_step_does_not_stop_the_others():
    done = []

    def broken() -> int:
        raise ValueError("anything")

    clean_up(broken, lambda: done.append(1) or 0)
    assert done == [1]


def test_starting_the_app_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path))
    old = [
        _file(tmp_path / "logs" / "app_20260101.log", 40),
        _file(tmp_path / "thumbs" / "v1" / f"{_key('a')}.jpg", 40),
        _file(tmp_path / "transcodes" / "v1" / f"{_key('b')}.mp4", 40),
        _file(tmp_path / "video_looks" / "v1" / f"{_key('c')}.look", 40),
    ]
    _file(tmp_path / "thumbs" / "v1" / f"{_key('new')}.jpg", 0)
    _file(tmp_path / "transcodes" / "v1" / f"{_key('new')}.mp4", 0)
    _file(tmp_path / "video_looks" / "v1" / f"{_key('new')}.look", 0)
    record = _file(tmp_path / "delete_logs" / "delete_20250101_000000.csv", 400)
    from app.web.main import create_app

    with TestClient(create_app()):
        deadline = time.time() + 10
        while any(p.exists() for p in old) and time.time() < deadline:
            time.sleep(0.02)
    assert not any(p.exists() for p in old)
    assert record.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="relies on Windows removing the file")
@pytest.mark.parametrize(
    "make", ["grey_store import GreySigStore as S", "thumb_store import ThumbStore as S"]
)
def test_a_killed_scan_leaves_no_temporary_file(make):
    # The process ends itself abruptly: in a venv, sys.executable is a starter
    # and killing that from here would leave the real process running.
    code = (
        f"import os, signal\nfrom scanner.{make}\ns = S()\ns.put(b'x' * (128 * 128))\n"
        "print(s.path.is_file(), s.path, flush=True)\nos.kill(os.getpid(), signal.SIGTERM)\n"
    )
    ended = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False
    )
    existed, path = ended.stdout.strip().split(" ", 1)
    assert existed == "True"
    assert not Path(path).exists()
