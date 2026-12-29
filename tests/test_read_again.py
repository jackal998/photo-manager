"""A file that the scan did not read is read before it is deleted (R-DELETE-3).

On a NAS the time of the last change can be a copy of the modification date. A program that
writes into a photo and puts the old date back is then not noticed by a scan, and the list
still calls the photo a copy. This is the last place where it can be noticed.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3
import time

import pytest

from core.app_service import cleaning, known_files, read_again
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.execute_service import execute_decisions
from core.app_service.read_again import ReadAgain
from core.app_service.review_service import set_decisions
from core.app_service.scan_runner import run_pipeline
from infrastructure.read_files import ReadFiles
from scanner import file_stamp
from scanner.hasher import compute_sha256
from tests.test_cleaning import bin_folder  # noqa: F401 - what goes is moved to a folder
from tests.test_known_files import _one_byte, _photo, _with_its_old_date
from tests.test_scan_runner import _SpyBus


@pytest.fixture(autouse=True)
def nas(monkeypatch) -> None:
    """Every file here lies on a drive that does not tell of every change."""
    real = file_stamp._stamp

    def as_a_nas_says(seen, fd):  # Linux has the time of the last change in ``created_ns`` too
        return real(seen, fd)._replace(changed_ns=seen.st_mtime_ns, created_ns=0)

    monkeypatch.setattr(file_stamp, "_stamp", as_a_nas_says)
    monkeypatch.setattr(known_files, "_SETTLED_NS", 0)


def _scan(folder: Path) -> str:
    out = folder.parent / "list.sqlite"
    run_pipeline(
        ScanConfig(sources={"src": folder}, output_path=out, auto_select_enabled=True, auto_select_aggressive_delete=True),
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


def _hashes(list_path: str) -> set[str]:
    with sqlite3.connect(list_path) as conn:
        return {sha for (sha,) in conn.execute("SELECT source_hash FROM migration_manifest")}
