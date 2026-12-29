"""A file that the scan did not read is read before it is deleted (R-DELETE-3).

On a NAS the time of the last change can be a copy of the modification date. A program that
writes into a photo and puts the old date back is then not noticed by a scan, and the list
still calls the photo a copy. This is the last place where it can be noticed.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sqlite3
import threading
import time

from PIL import Image
import pytest

from core.app_service import cleaning, read_again
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.execute_service import execute_decisions, remove_from_review
from core.app_service.read_again import ReadAgain
from core.app_service.review_service import set_decisions
from core.app_service.scan_runner import run_pipeline
from infrastructure.read_files import ReadFiles
from scanner import file_stamp, hasher
from scanner.exif import ExiftoolProcess
from scanner.hasher import compute_sha256
from tests.test_cleaning import CID, _clip, _live_photo, bin_folder  # noqa: F401 - what goes is moved to a folder
from tests.test_known_files import _one_byte, _photo, _some_exiftool, _with_its_old_date  # noqa: F401 - used by itself
from tests.test_scan_runner import _SpyBus


@pytest.fixture(autouse=True)
def nas(monkeypatch) -> None:
    """Every file here lies on a drive that does not tell of every change."""
    real = file_stamp._stamp

    def as_a_nas_says(seen, fd):  # Linux has the time of the last change in ``created_ns`` too
        return real(seen, fd)._replace(changed_ns=seen.st_mtime_ns, created_ns=0)

    monkeypatch.setattr(file_stamp, "_stamp", as_a_nas_says)
    monkeypatch.setattr(hasher, "_SETTLED_NS", 0)


def _scan(folder: Path, *, auto_select: bool = True) -> str:
    out = folder.parent / "list.sqlite"
    run_pipeline(
        ScanConfig(sources={"src": folder}, output_path=out, auto_select_enabled=auto_select,
                   auto_select_aggressive_delete=auto_select),
        _CancelToken(), _SpyBus(), known_files=ReadFiles("this version"),
    )
    return str(out)


@pytest.fixture
def library(tmp_path) -> Path:
    """A photo with a copy, and one that was only saved again smaller."""
    folder = tmp_path / "library"
    folder.mkdir()
    _photo(folder / "one.jpg", 1)
    shutil.copy2(folder / "one.jpg", folder / "one copy.jpg")
    _photo(folder / "two.jpg", 2, second=40)
    _photo(folder / "two again.jpg", 2, second=40, quality=60)
    _scan(folder)
    return folder


def _copy_and_original(list_path: str) -> tuple[Path, Path]:
    ((pair,), _) = cleaning.find(list_path)
    return Path(pair.copy.file_path), Path(pair.stays.file_path)


def _clear(list_path: str, folder: Path, copy: Path) -> str | None:
    cleaning.clear(list_path, [str(folder)], cleaning.Progress(list_path, 1), [str(copy)], ())
    left = cleaning.overview(list_path)["last"]["left"]
    return next(iter(left), None)


def _execute(list_path: str, folder: Path, copy: Path) -> str | None:
    result = execute_decisions(list_path, scope_paths=[str(copy)], allowed_roots=[str(folder)])
    return dict(result["failed"]).get(str(copy))


ways = pytest.mark.parametrize("delete", [_clear, _execute])


@ways
def test_a_copy_that_was_edited_unnoticed_stays_and_is_read_by_the_next_scan(library, delete):
    copy, _ = _copy_and_original(_scan(library))
    _with_its_old_date(copy, _one_byte)
    out = _scan(library)
    assert _copy_and_original(out)[0] == copy, "a scan notices it here: nothing is tested"

    assert delete(out, library, copy) == "file_changed"

    assert copy.exists()
    _scan(library)
    assert compute_sha256(copy) in _hashes(out), "the next scan says the same again"


@ways
def test_a_copy_stays_when_the_file_that_was_to_stay_changed_unnoticed(library, delete):
    copy, original = _copy_and_original(_scan(library))
    _with_its_old_date(original, lambda path: path.write_bytes(b"\0" * path.stat().st_size))  # a dying disk
    out = _scan(library)

    assert delete(out, library, copy) == "staying_file_gone"
    assert copy.exists()


@ways
def test_what_is_as_the_list_says_goes(library, delete):
    out = _scan(library)
    copy, original = _copy_and_original(out)
    assert delete(out, library, copy) is None
    assert original.exists() and not copy.exists()


@pytest.mark.parametrize("damaged, reason", [("two.jpg", "staying_file_gone"), ("two again.jpg", "file_changed")])
def test_a_file_that_only_looks_alike_goes_only_while_the_better_one_is_good(library, damaged, reason):
    _with_its_old_date(library / damaged, _one_byte)
    out, worse = _scan(library), library / "two again.jpg"
    set_decisions(out, {str(worse): "delete"})
    assert _execute(out, library, worse) == reason
    assert worse.exists()


def _zeros(path: Path) -> None:
    path.write_bytes(b"\0" * path.stat().st_size)


@pytest.mark.parametrize("delete, marked_by, has_a_comment", [
    (_clear, "scan", False), (_execute, "scan", False), (_execute, "scan", True),
    (_execute, "user", False), (_execute, "user", True), (_execute, "user, without auto-select", True),
])
def test_a_better_shot_in_the_group_does_not_stand_in_for_the_copy_that_stays(
    library, delete, marked_by, has_a_comment
):
    """The scan marks one of two equal files. The other is damaged, and a third photo of the
    group is better than both: with only that one read, the last good copy went."""
    if has_a_comment:  # the same picture, with other bytes
        data = (library / "one.jpg").read_bytes()
        (library / "one copy.jpg").write_bytes(data[:2] + b"\xff\xfe\x00\x07hello" + data[2:])
    with Image.open(library / "one.jpg") as opened:
        larger = opened.resize((1600, 1200))
        larger.paste((255, 0, 0), (700, 500, 860, 620))
        larger.save(library / "better.jpg", quality=95, exif=opened.getexif())
    _scan(library)
    out = _scan(library)  # which has read none of them
    copy, original = _copy_and_original(out)
    if marked_by != "scan":  # then the list does not say which one is the copy
        copy, original = original, copy
        if marked_by != "user":
            out = _scan(library, auto_select=False)
        set_decisions(out, {str(copy): "delete", str(original): ""})
    assert len({group for path, group in _groups(out) if Path(path) in (copy, original, library / "better.jpg")}) == 1
    _with_its_old_date(original, _zeros)

    assert delete(out, library, copy) == "staying_file_gone"
    assert copy.exists()


@pytest.mark.parametrize("quality", [None, 97], ids=["the same bytes", "looks alike"])
def test_an_old_file_goes_when_the_one_that_stays_is_new(library, quality):
    """Only one of the two is read, and Execute has to know the drive of both."""
    old, new = library / "two.jpg", library / "two new.jpg"
    if quality is None:
        (library / "two again.jpg").unlink()
        shutil.copy2(old, new)
    else:
        _photo(new, 2, second=40, quality=quality)
    out = _scan(library)
    set_decisions(out, {str(old): "delete", str(new): ""})
    assert _execute(out, library, old) is None
    assert new.exists() and not old.exists()


@pytest.mark.parametrize("has_a_comment", [False, True])
@pytest.mark.parametrize("settle", ["skip", "remove"])
def test_a_copy_that_was_skipped_before_has_to_be_good_too(library, settle, has_a_comment):
    """It is off the list and still on the disk. Without a look at it, the last good copy went."""
    going, skipped = library / "one.jpg", library / "one copy.jpg"
    if has_a_comment:  # the same picture, with other bytes
        data = going.read_bytes()
        skipped.write_bytes(data[:2] + b"\xff\xfe\x00\x07hello" + data[2:])
    with Image.open(going) as opened:
        larger = opened.resize((1600, 1200))
        larger.paste((255, 0, 0), (700, 500, 860, 620))
        larger.save(library / "better.jpg", quality=95, exif=opened.getexif())
    _scan(library, auto_select=False)
    out = _scan(library, auto_select=False)
    if settle == "skip":
        set_decisions(out, {str(skipped): "ignore"})
        execute_decisions(out, scope_paths=[str(skipped)], allowed_roots=[str(library)])
    else:
        remove_from_review(out, [str(skipped)])
    _with_its_old_date(skipped, _zeros)

    set_decisions(out, {str(going): "delete"})
    assert _execute(out, library, going) == "staying_file_gone"
    assert going.exists()


def test_when_what_stays_goes_meanwhile_the_other_copies_stay(library, monkeypatch):
    """Something else removes the original right after the first copy has gone."""
    copies = [library / f"one copy {n}.jpg" for n in range(3)]
    for copy in copies:
        shutil.copy2(library / "one.jpg", copy)
    (library / "one copy.jpg").unlink()
    _scan(library)
    out = _scan(library)
    set_decisions(out, {str(library / "one.jpg"): "", **{str(copy): "delete" for copy in copies}})
    look = ReadAgain.reason_to_stay

    def look_and_lose_the_original(self, *args):
        reason = look(self, *args)
        (library / "one.jpg").unlink(missing_ok=True)
        return reason

    monkeypatch.setattr(ReadAgain, "reason_to_stay", look_and_lose_the_original)
    execute_decisions(out, scope_paths=[str(copy) for copy in copies], allowed_roots=[str(library)])
    assert sum(copy.exists() for copy in copies) == 2


def test_of_three_that_look_alike_the_best_has_to_be_good(library):
    _photo(library / "two once more.jpg", 2, second=40, quality=30)
    out, worst = _scan(library), library / "two once more.jpg"
    out = _scan(library)
    set_decisions(out, {str(worst): "delete"})
    _with_its_old_date(library / "two.jpg", _one_byte)
    assert _execute(out, library, worst) == "staying_file_gone"


@ways
@pytest.mark.parametrize("which, reason", [(0, "file_changed"), (1, "staying_file_gone")])
def test_a_copy_stays_when_one_of_the_two_cannot_be_read(library, monkeypatch, delete, which, reason):
    out = _scan(library)
    unreadable = _copy_and_original(out)[which]

    def read(path):
        if path == unreadable:
            raise OSError(5, "Input/output error")
        return compute_sha256(path)

    monkeypatch.setattr(read_again, "compute_sha256", read)
    copy, _ = _copy_and_original(out)
    assert delete(out, library, copy) == reason
    assert copy.exists()

    _scan(library)
    with sqlite3.connect(out) as conn:
        taken_over = {path for (path,) in conn.execute("SELECT path FROM unread_files")}
    assert str(unreadable) not in taken_over, "it is refused once more after each scan"


@pytest.mark.parametrize("delete, meanwhile, reason", [
    (_clear, "removed", "staying_file_gone"), (_execute, "removed", "staying_file_gone"), (_clear, "marked", "decided"),
])
def test_what_happens_to_the_file_that_stays_during_a_long_read_counts(
    library, monkeypatch, delete, meanwhile, reason
):
    out = _scan(library)
    copy, original = _copy_and_original(out)
    is_read = threading.Event()

    def read(path):
        found = compute_sha256(path)
        if path == original:
            is_read.set()
        elif path == copy:
            assert is_read.wait(10)
            if meanwhile == "removed":
                original.unlink()
            else:
                set_decisions(out, {str(original): "delete"})
        return found

    monkeypatch.setattr(read_again, "compute_sha256", read)
    assert delete(out, library, copy) == reason
    assert copy.exists()


def test_a_clip_is_read_before_it_goes_with_its_photo(tmp_path, monkeypatch):
    # The checks on Windows have no exiftool, which finds this in the clip.
    monkeypatch.setattr(ExiftoolProcess, "execute", lambda _, args, **__: json.dumps(
        [{"SourceFile": str(args[-1]), "QuickTime:ContentIdentifier": CID}]
    ))
    folder = tmp_path / "library"
    folder.mkdir()
    for name in ("trip", "trip copy"):
        _live_photo(folder / name, _clip())
    _scan(folder)
    ((photo,), _) = cleaning.find(_scan(folder))
    clip = Path(photo.clips[0].copy.file_path)
    _with_its_old_date(clip, _one_byte)
    out = _scan(folder)

    cleaning.clear(out, [str(folder)], cleaning.Progress(out, 2), [photo.copy.file_path], ())

    assert clip.exists()
    assert cleaning.overview(out)["last"]["left"] == {"file_changed": 1}


def test_a_new_file_with_the_old_name_size_and_date_is_noticed(library):
    """Most programs write beside the photo and rename. There such a drive does tell."""
    copy, _ = _copy_and_original(_scan(library))

    def renamed_over(path: Path) -> None:
        shutil.copyfile(path, library / "x")
        _one_byte(library / "x")
        (library / "x").replace(path)

    _with_its_old_date(copy, renamed_over)
    assert compute_sha256(copy) in _hashes(_scan(library))


@pytest.mark.parametrize("later_ns, is_sure", [(0, False), (999_999_999, False), (-1_500_000_000, False), (10**10, True)])
def test_a_time_that_a_server_has_rounded_is_still_a_copy_of_the_date(later_ns, is_sure):
    stamp = file_stamp.FileStamp(1, 10**18, 1, 1, 10**18 + later_ns)
    assert stamp.tells_every_change == is_sure


def test_a_whole_group_that_the_user_marked_goes(library):
    """Nothing stays, so nothing that stays can be asked for."""
    out = _scan(library)
    both = [str(library / "two.jpg"), str(library / "two again.jpg")]
    set_decisions(out, dict.fromkeys(both, "delete"))
    result = execute_decisions(out, scope_paths=both, allowed_roots=[str(library)])
    assert not result["failed"] and not Path(both[0]).exists() and not Path(both[1]).exists()


def test_what_this_scan_has_read_is_not_read_once_more(library, monkeypatch):
    """The first scan of a library reads everything. Its copies are then many thousands."""
    (library / "one copy.jpg").unlink()
    shutil.copy2(library / "one.jpg", library / "new copy.jpg")
    time.sleep(0.02)
    out = _scan(library)
    read = []
    monkeypatch.setattr(read_again, "compute_sha256", lambda path: read.append(path.name) or compute_sha256(path))
    copy, original = _copy_and_original(out)
    assert _execute(out, library, copy) is None
    assert set(read) == {name for name in (copy.name, original.name) if name != "new copy.jpg"}


def test_a_file_on_a_drive_that_is_away_is_not_waited_for(library):
    out = _scan(library)
    copy, original = _copy_and_original(out)
    with ReadAgain(out, [str(copy)], {str(copy): (str(original), "same_file")}) as again:
        assert again.reason_to_stay(str(copy), lambda path: path != str(original)) == "away"


def _groups(list_path: str) -> list[tuple[str, str]]:
    with sqlite3.connect(list_path) as conn:
        return conn.execute("SELECT source_path, group_id FROM migration_manifest").fetchall()


def _hashes(list_path: str) -> set[str]:
    with sqlite3.connect(list_path) as conn:
        return {sha for (sha,) in conn.execute("SELECT source_hash FROM migration_manifest")}
