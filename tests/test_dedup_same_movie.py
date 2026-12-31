"""GROUPING_STRATEGY_VERSION "26": two videos with the same sound and picture are copies,
whatever a tool wrote into one of them. No note may be lost with the file that goes."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.services.auto_select import best_copy_plan, doubt_unproven_copies, plan_auto_select, prefer_what_people_wrote
from core.services.auto_select_rules import DEFAULT_RULES
from scanner.dedup import HashResult, classify
from scanner.facts import RECORDED, WRITTEN_AT, Fingerprint
from scanner.scoring import apply_scoring_to_rows
from scanner.walker import FileRecord

T1 = datetime(2024, 6, 12, 20, 38, 0)


def _file(name: str, *facts: tuple, movie: bytes | None = b"same", sha: str = "", cid: str | None = None) -> HashResult:
    kind = {"mp4": "mp4", "mov": "mov", "jpg": "jpeg"}[name.rpartition(".")[2]]
    digest = None if movie is None else Fingerprint(movie, frozenset(facts))
    record = FileRecord(Path(f"/a/{name}"), "src", kind)
    return HashResult(record, sha or name, None, T1, content_identifier=cid, picture_digest=digest)


def _rows(*files: HashResult) -> dict:
    rows = classify(list(files), source_priority={"src": 0})
    for row in rows:
        row.exif_tag_count, row.file_size_bytes = 9, 1000
    return {Path(row.source_path).name: row for row in rows}


def _groups(rows: dict) -> set[frozenset[str]]:
    groups: dict[str, set[str]] = {}
    for name, row in rows.items():
        if row.group_id is not None:
            groups.setdefault(row.group_id, set()).add(name)
    return {frozenset(g) for g in groups.values()}


def _marked(rows: dict, press: str) -> set[str]:
    listed = list(rows.values())
    apply_scoring_to_rows(listed, {})
    prefer_what_people_wrote(listed)
    level = {"confirm_below": "medium", "rules": DEFAULT_RULES}
    doubted = doubt_unproven_copies(listed, **level)
    if press == "the scan":
        deletes = plan_auto_select(listed, aggressive=True, doubted=doubted, **level)[1]
    else:
        deletes = set()
        for group in _groups(rows):
            deletes |= best_copy_plan(
                SimpleNamespace(file_path=rows[name].source_path, **vars(rows[name]))
                for name in sorted(group)
            )[1]
    return {Path(path).name for path in deletes}


DATE = ("date", 1718224680.0)
RATED = ("rating", 4.0)


@pytest.mark.parametrize("press", ["the scan", "Keep best"])
@pytest.mark.parametrize("notes, goes", [
    (((DATE,), (DATE,)), 1),
    (((DATE,), (DATE, RATED)), "a.mp4"),
    (((DATE, RATED), (DATE,)), "b.mp4"),
    (((DATE, RATED), (DATE, ("rating", 2.0))), 0),
], ids=["nothing to lose", "the copy holds more", "the first holds more", "each holds something"])
def test_a_video_with_other_notes_is_a_copy_and_no_note_is_lost(press, notes, goes):
    """Real case: 338 of 353 pairs of videos in one library had the same sound and picture.
    A tool had written the date into one of the two."""
    first, second = notes
    rows = _rows(_file("a.mp4", *first), _file("b.mp4", *second), _file("c.mp4", DATE, movie=b"other"))
    assert _groups(rows) == {frozenset({"a.mp4", "b.mp4"})}
    marked = _marked(rows, press)
    assert len(marked) == goes if isinstance(goes, int) else marked == {goes}


@pytest.mark.parametrize("press", ["the scan", "Keep best"])
@pytest.mark.parametrize("zone, goes", [("0", True), ("32400", False)], ids=["the zone stays", "the zone would be lost"])
def test_the_time_a_phone_wrote_the_file_is_no_reason_to_ask(press, zone, goes):
    """Real case: 29 pairs of videos that differ in nothing but the dates in their headers.
    One of them would have lost the zone it was recorded in."""
    later = _file("a.mp4", DATE, (WRITTEN_AT, DATE[1] + 64), (RECORDED, f"1718224680 {zone}"))
    kept = _file("b.mp4", DATE, RATED, (WRITTEN_AT, DATE[1]), (RECORDED, "1718224680 " + ("32400" if goes else "0")))
    assert _marked(_rows(later, kept), press) == ({"a.mp4"} if goes else set())


def test_a_clip_of_a_live_photo_is_no_copy_by_its_notes():
    """Its identifier is one of the notes. Linked, the groups of two photos became one."""
    clip = _file("a.mov", DATE, cid="X")
    alike = [_file("b.mov", DATE, cid="Y"), _file("c.mov", DATE)]
    assert _groups(_rows(clip, *alike)) == set()


@pytest.mark.parametrize("photo, joined", [("a.jpg", False), ("A.jpg", False), ("other.jpg", True)])
def test_a_video_named_like_the_photo_beside_it_may_be_its_clip(photo, joined):
    """A Live Photo whose identifier could not be read. Its clip was marked, because a copy with
    a title lay in another folder, and the photo lost it."""
    still = replace(_file("a.jpg", movie=None), record=FileRecord(Path(f"/a/{photo}"), "src", "jpeg"))
    rows = _rows(still, _file("a.mov", DATE), _file("titled.mov", DATE, RATED))
    assert _groups(rows) == ({frozenset({"a.mov", "titled.mov"})} if joined else set())


def test_a_byte_copy_keeps_its_own_reason():
    rows = _rows(_file("a.mov", DATE, sha="1"), _file("b.mov", DATE, sha="1"), _file("c.mov", DATE))
    assert (rows["b.mov"].reason, rows["c.mov"].reason) == (
        "exact duplicate of a.mov", "the same sound and picture as a.mov, in another file"
    )


def test_the_file_of_the_first_source_is_the_original():
    files = [_file("a.mov", DATE), _file("b.mov", DATE)]
    files[1].record = replace(files[1].record, source_label="first")
    rows = classify(files, source_priority={"first": 0, "src": 1})
    assert [Path(row.duplicate_of).name for row in rows if row.duplicate_of] == ["b.mov"]


def test_a_damaged_video_is_no_copy_of_another():
    assert _groups(_rows(_file("a.mp4", movie=None), _file("b.mp4", movie=None))) == set()


def test_byte_copies_of_both_files_go_in_too_and_one_of_all_stays():
    files = [_file("a.mov", DATE, sha="1"), _file("a2.mov", DATE, sha="1"),
             _file("b.mov", DATE, sha="2"), _file("b2.mov", DATE, sha="2")]
    rows = _rows(*files)
    assert _groups(rows) == {frozenset(rows)}
    assert len(_marked(rows, "the scan")) == 3
