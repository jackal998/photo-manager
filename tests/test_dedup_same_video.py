"""GROUPING_STRATEGY_VERSION "24" — two videos of one recording are one group.

Like a burst it only joins groups. A copy may have a smaller picture or no sound, so
nothing here may make a video a delete candidate, neither at the scan nor for "Keep best".
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app_service.review_view import pick_ref_winner
from core.services.auto_select import best_copy_plan, plan_auto_select
from core.services.auto_select_rules import DEFAULT_RULES
from scanner.dedup import VIDEO_JOIN_REASON, HashResult, classify
from scanner.facts import Fingerprint
from scanner.scoring import apply_scoring_to_rows
from scanner.walker import FileRecord

T1 = datetime(2024, 6, 12, 20, 38, 0)


def _file(name: str, sha: str, date: datetime | None = T1, cid: str | None = None) -> HashResult:
    kind = {"mp4": "mp4", "mov": "mov", "jpg": "jpeg"}[name.rpartition(".")[2]]
    return HashResult(FileRecord(Path(f"/a/{name}"), "src", kind), sha, None, date, content_identifier=cid)


def _rows(files: list[HashResult], *pairs: tuple[str, str]) -> dict:
    named = [(str(Path(f"/a/{a}")), str(Path(f"/a/{b}"))) for a, b in pairs]
    rows = classify(files, source_priority={"src": 0}, same_videos=named)
    return {Path(row.source_path).name: row for row in rows}


def _groups(rows: dict) -> set[frozenset[str]]:
    groups: dict[str, set[str]] = {}
    for name, row in rows.items():
        if row.group_id is not None:
            groups.setdefault(row.group_id, set()).add(name)
    return {frozenset(g) for g in groups.values()}


def test_a_converted_copy_joins_its_original_and_says_why():
    rows = _rows([_file("a.mov", "1"), _file("b.mp4", "2", date=None), _file("c.mp4", "3")],
                 ("a.mov", "b.mp4"))
    assert _groups(rows) == {frozenset({"a.mov", "b.mp4"})}
    assert rows["a.mov"].reason == rows["b.mp4"].reason == VIDEO_JOIN_REASON
    assert rows["c.mp4"].reason == "unique"
    assert {row.action for row in rows.values()} == {"", "UNDATED"}


def test_groups_of_equal_files_go_in_whole():
    files = [_file("a.mov", "1"), _file("a2.mov", "1"), _file("b.mp4", "2"), _file("b2.mp4", "2"),
             _file("c.mp4", "3")]
    assert _groups(_rows(files, ("a.mov", "b.mp4"), ("b.mp4", "c.mp4"))) == {
        frozenset({"a.mov", "a2.mov", "b.mp4", "b2.mp4", "c.mp4"})
    }


def test_without_a_pair_every_row_is_as_before():
    files = [_file("a.mov", "1"), _file("a2.mov", "1"), _file("b.jpg", "2")]
    assert _rows(files) == {Path(r.source_path).name: r for r in classify(files, source_priority={"src": 0})}


@pytest.mark.parametrize("digest", [None, Fingerprint(b"same", frozenset())],
                         ids=["converted", "only the notes differ"])
@pytest.mark.parametrize("press", ["the scan", "Keep best"])
def test_only_equal_files_are_ever_marked(press, digest):
    """a and b show one recording, each with an equal copy. One file of each must stay,
    whichever of the four the app likes best."""
    files = [_file("a.mov", "1"), _file("a2.mov", "1"), _file("b.mp4", "2"), _file("b2.mp4", "2")]
    files = [replace(file, picture_digest=digest) for file in files]
    before, after = _rows(files), _rows(files, ("a.mov", "b.mp4"))

    def marked(rows: dict) -> set[str]:
        listed = list(rows.values())
        apply_scoring_to_rows(listed, {})
        if press == "the scan":
            deletes = plan_auto_select(
                listed, aggressive=True, confirm_below="low", rules=DEFAULT_RULES
            )[1]
        else:
            deletes = set()
            for group in _groups(rows):
                deletes |= best_copy_plan(
                    SimpleNamespace(file_path=rows[name].source_path, **vars(rows[name]))
                    for name in sorted(group)
                )[1]
        return {Path(path).name for path in deletes}

    assert marked(before) == {"a2.mov", "b2.mp4"}
    assert marked(after) <= marked(before)


def test_which_of_two_equal_files_is_the_better_one_does_not_change():
    """The better one stays, the other can be marked. Both have about the lowest score
    there is, so a score that is lowered when a larger file joins would make them equal."""
    def file(path: str, sha: str) -> HashResult:
        return HashResult(FileRecord(Path(path), "src", "mp4"), sha, None, None)

    large = file("/Camera/VID.mp4", "large")
    copies = [file(f"/{folder}/VID copy (1).avi", "small") for folder in ("Downloads", "Videos")]
    pair = (str(large.record.path), str(copies[0].record.path))

    def better(same_videos: list) -> list[str]:
        rows = classify([large, *copies], source_priority={"src": 0}, same_videos=same_videos)
        for row in rows:
            row.file_size_bytes = 9_000 if row.source_hash == "large" else 1_000
        apply_scoring_to_rows(rows, {})
        low, high = sorted((r for r in rows if r.source_hash == "small"), key=lambda r: r.score)
        assert low.score < high.score
        return [low.source_path, high.source_path]

    assert better([pair]) == better([])


def test_the_larger_file_of_a_recording_is_the_ref():
    """The names and all else are equal, and the small one comes first by name."""
    small, large = _file("a small.mp4", "1"), _file("b.mp4", "2")
    rows = _rows([small, large], ("a small.mp4", "b.mp4"))
    rows["a small.mp4"].file_size_bytes, rows["b.mp4"].file_size_bytes = 1_000, 9_000
    apply_scoring_to_rows(list(rows.values()), {})
    assert pick_ref_winner(list(rows.values())) is rows["b.mp4"]

