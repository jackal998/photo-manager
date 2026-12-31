"""scripts/against_suggestion.py: how often the user decides otherwise than the app suggests."""
from __future__ import annotations

from collections import Counter
import hashlib
from pathlib import Path

import pytest

from core.app_service.group_decision import GroupChoice, decide_group, decide_groups
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from scripts.against_suggestion import count, table


def _row(name: str, group: str, action: str = "", score: float = 0.5, **more) -> ManifestRow:
    return ManifestRow(source_path=name, source_label="s", action=action, source_hash=name, phash=None,
                       hamming_distance=None, duplicate_of=None, reason="", group_id=group, score=score,
                       file_size_bytes=1, **more)


def _copies(group: str, kind: str = "jpg") -> list[ManifestRow]:
    """best stays, copy goes."""
    return [_row(f"{group}/best.{kind}", group, score=0.9), _row(f"{group}/copy.{kind}", group, "EXACT", 0.3)]


@pytest.fixture
def listed(tmp_path: Path) -> Path:
    path = tmp_path / "list.sqlite"
    write_manifest([
        *(row for number in range(7) for row in _copies(f"c{number}")),
        *_copies("v", "mp4"),
        _row("a/1.jpg", "a", score=0.9), _row("a/2.jpg", "a", "REVIEW_DUPLICATE", 0.8, match_confidence="low"),
        _row("b/1.jpg", "b", score=0.9, content_group_id="p1"),
        _row("b/2.jpg", "b", "REVIEW_DUPLICATE", 0.8, content_group_id="p2"),
    ], path)
    ManifestRepository().ensure_schema(str(path))
    return path


def _decide(path: Path, files: list[str], *deleted: str) -> None:
    """As a press in "Decide one by one": what stays is locked when the choice is the suggestion."""
    decide_group(str(path), files, delete_paths=deleted, lock_paths=[one for one in files[:1] if one not in deleted])


def test_each_answer_is_counted_with_its_kind(listed: Path):
    _decide(listed, ["c0/best.jpg", "c0/copy.jpg"], "c0/copy.jpg")
    _decide(listed, ["c1/best.jpg", "c1/copy.jpg"], "c1/best.jpg")
    _decide(listed, ["c2/best.jpg", "c2/copy.jpg"], "c2/best.jpg", "c2/copy.jpg")
    _decide(listed, ["c3/best.jpg", "c3/copy.jpg"])
    _decide(listed, ["v/best.mp4", "v/copy.mp4"], "v/copy.mp4")
    _decide(listed, ["a/1.jpg", "a/2.jpg"], "a/2.jpg")
    _decide(listed, ["b/1.jpg", "b/2.jpg"])
    # "Leave the rest as is": nobody looked at it.
    decide_groups(str(listed), [GroupChoice(["c4/best.jpg", "c4/copy.jpg"])], as_marked=True)

    answers, gone = count(listed)

    assert answers == {
        "copies": Counter(same=1, other_kept=1, more_deleted=1, more_kept=1, unsaid=1),
        "video": Counter(same=1), "look-alike": Counter(more_deleted=1), "burst": Counter(same=1),
    }
    assert gone == 0
    assert "| copies | 4 | 3 (75%) |" in table(answers, gone)


def test_marks_of_the_scan_are_no_answer_and_a_deleted_file_ends_the_comparison(listed: Path):
    repo = ManifestRepository()
    with repo.write_txn(str(listed), verb="set_decision") as txn:  # before the scan: another list
        txn.write_decisions([DecisionWrite("c5/copy.jpg", "delete")], confirmed=())
    with repo.write_txn(str(listed), verb="scan_auto_select", source="auto_select") as txn:
        txn.write_decisions([DecisionWrite("c6/copy.jpg", "delete")], confirmed=())
    _decide(listed, ["c0/best.jpg", "c0/copy.jpg"], "c0/copy.jpg")
    with repo.delete_session(str(listed), verb="execute_delete") as session:
        session.record_deleted("c0/copy.jpg")

    assert count(listed) == ({}, 1)


def test_the_list_itself_is_only_read(listed: Path):
    before = hashlib.sha256(listed.read_bytes()).digest()

    count(listed)

    assert hashlib.sha256(listed.read_bytes()).digest() == before
