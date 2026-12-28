"""``scanner.repeats``: one file on the disk is one row, whatever path led to it.

Listed twice, a file is its own exact copy, and one of the two rows gets marked for
delete although there is only one file.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image

from scanner.dedup import HashResult
from scanner.hasher import run_hash_for_record
from scanner.repeats import without_repeats
from scanner.walker import FileRecord, scan_sources


def _found(sources: dict[str, Path]) -> list[str]:
    results = [run_hash_for_record(0, record)[1] for record in scan_sources(sources)]
    assert all(isinstance(result, HashResult) for result in results)
    return [f"{r.record.source_label}/{r.record.path.name}" for r in without_repeats(results)]


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    folder = tmp_path / "2020"
    folder.mkdir()
    (folder / "a.mov").write_bytes(b"\0\0\0\x14ftypqt  " + bytes(200))
    return folder


def test_a_source_inside_another_one(tmp_path, clip):
    assert _found({"all": tmp_path, "one": clip}) == ["all/a.mov"]


@pytest.mark.skipif(os.name != "nt", reason="a junction is a Windows folder; elsewhere no real link leads a scan to one file twice")
def test_a_source_that_is_a_junction_to_another_one(tmp_path, clip):
    """The walk enters no junction, except one that the user chose."""
    import _winapi

    _winapi.CreateJunction(str(clip), str(tmp_path / "again"))
    assert _found({"one": clip, "two": tmp_path / "again"}) == ["one/a.mov"]


@pytest.mark.skipif(os.name != "nt", reason="elsewhere two spellings are two folders")
def test_the_same_folder_in_other_letter_case(clip):
    assert _found({"one": clip, "two": Path(str(clip).upper())}) == ["one/a.mov"]


def test_a_copy_is_a_file_of_its_own(tmp_path, clip):
    (tmp_path / "copy").mkdir()
    (tmp_path / "copy" / "a.mov").write_bytes((clip / "a.mov").read_bytes())
    assert len(_found({"all": tmp_path})) == 2


def test_two_names_of_one_file_are_one_row(tmp_path, clip):
    """Seen by two paths there were four rows for this one file. Three were marked for
    delete, the fourth name was one of them under its other path, and the file was gone."""
    (tmp_path / "favourites").mkdir()
    os.link(clip / "a.mov", tmp_path / "favourites" / "best.mov")
    assert _found({"all": tmp_path, "one": clip}) == ["all/a.mov"]


@pytest.mark.parametrize("kind", ["jpeg", "mov"])
def test_the_scan_asks_the_system_which_file_it_reads(tmp_path, kind):
    """Only this number tells that a drive letter and a network path are one place."""
    path = tmp_path / f"a.{kind}"
    Image.new("RGB", (64, 64), (100, 150, 200)).save(path, "JPEG")
    seen = path.stat()
    _, found = run_hash_for_record(0, FileRecord(path=path, source_label="", file_type=kind))
    assert found.record.file_id == (seen.st_ino, getattr(seen, "st_birthtime_ns", seen.st_ctime_ns))


def _result(path: str, file_id: tuple[int, int] | None, sha256: str = "same") -> HashResult:
    record = FileRecord(path=Path(path), source_label="", file_type="mov", file_id=file_id)
    return HashResult(record=record, sha256=sha256, phash=None, exif_date=None)


@pytest.mark.parametrize(("first", "second", "left"), [
    (("/disk/a.jpg", (7, 5)), ("/network/A.JPG", (7, 5)), 1),
    (("/disk/IMG.jpg", (7, 5)), ("/disk/img.jpg", (8, 5)), 2),
    (("/disk/a.jpg", (7, 5)), ("/other/a.jpg", (7, 5), "other"), 2),
    (("/disk/a.jpg", (7, 5)), ("/other/a.jpg", (7, 6)), 2),
    (("/disk/a.jpg", (0, 5)), ("/network/A.JPG", (0, 5)), 1),
    (("/disk/a.jpg", (0, 5)), ("/disk/b.jpg", (0, 5)), 2),
    (("/disk/a.jpg", (0, 5)), ("/disk/a.jpg", (0, 6)), 2),
    (("/disk/a.jpg", (0, 0)), ("/other/a.jpg", (0, 0)), 2),
    (("/disk/a.jpg", None), ("/disk/./a.jpg", None), 1),
], ids=["a share under two names", "a folder that tells upper from lower case", "a number used twice",
        "a copy on another disk that got the same number",
        "no numbers, a share under two names", "no numbers, another name", "no numbers, made at another moment",
        "nothing known, two paths", "nothing known, one path"])
def test_what_the_system_says_decides(first, second, left):
    """These need a share or a special disk, so its answer is given here."""
    assert len(without_repeats([_result(*first), _result(*second)])) == left
