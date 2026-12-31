"""scripts/against_suggestion.py: how often the user decides otherwise than the app suggests."""
from __future__ import annotations

from collections import Counter
import hashlib
from pathlib import Path
import subprocess
import sys

import pytest

from core.app_service.group_decision import GroupChoice, decide_group, decide_groups
from core.app_service.review_service import set_decisions
from infrastructure.manifest_repository import ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from scripts import against_suggestion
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
        *(row for number in range(5) for row in _copies(f"c{number}")),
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


def test_an_answer_taken_back_or_of_the_scan_before_is_none(listed: Path):
    pair = ["c0/best.jpg", "c0/copy.jpg"]
    answer = decide_group(str(listed), pair, delete_paths=pair[1:], lock_paths=pair[:1])
    rows = answer["before"]
    set_decisions(  # Undo
        str(listed), {row["file_path"]: row["decision"] for row in rows}, confirmed_locked=pair,
        lock_after={row["file_path"]: row["locked"] for row in rows}, handled=(answer["opened_by_undo"], False),
    )
    assert count(listed) == ({}, 0)

    write_manifest(_copies("c0"), listed, keepers={"c0/best.jpg"}, non_keepers_for_delete={"c0/copy.jpg"})
    ManifestRepository().ensure_schema(str(listed))
    _decide(listed, pair)
    _decide(listed, pair, "c0/copy.jpg")
    write_manifest(_copies("c0"), listed)  # a new scan: it keeps the log and no mark
    ManifestRepository().ensure_schema(str(listed))
    assert count(listed) == ({}, 0)
    decide_groups(str(listed), [GroupChoice(pair)], as_marked=True)
    assert count(listed) == ({"copies": Counter(unsaid=1)}, 0)


@pytest.mark.parametrize("outcome", ["deleted", "ignored"])
def test_a_group_that_lost_a_file_since_is_left_out(listed: Path, outcome: str):
    """The suggestion is another one without that file."""
    _decide(listed, ["c0/best.jpg", "c0/copy.jpg"], "c0/copy.jpg")
    with ManifestRepository().write_txn(str(listed), verb="skip_now") as tx:
        tx.transition(["c0/copy.jpg"], from_outcome="", to_outcome=outcome, confirmed=())

    assert count(listed) == ({}, 1)
    assert "Nothing decided yet" in table({}, 1)


def test_the_clip_of_a_live_photo_follows_its_photo(tmp_path: Path):
    """The app suggests nothing for it, and deletes it with its photo."""
    path = tmp_path / "list.sqlite"
    write_manifest([
        _row(f"{folder}/{name}", "g", action, score, content_identifier="LIVE")
        for folder, action, score in (("x", "", 0.9), ("y", "EXACT", 0.3))
        for name, score in (("1.heic", score), ("1.mov", None))
    ], path)
    ManifestRepository().ensure_schema(str(path))
    _decide(path, ["x/1.heic", "x/1.mov", "y/1.heic", "y/1.mov"], "y/1.heic", "y/1.mov")

    assert count(path) == ({"copies": Counter(same=1)}, 0)


def test_no_file_is_named(listed: Path):
    """The app warns by name of a file without a date that is gone."""
    done = subprocess.run(
        [sys.executable, against_suggestion.__file__, listed], capture_output=True, text=True, check=True, timeout=60)

    assert done.stdout.startswith("Nothing decided yet")
    assert ".jpg" not in done.stdout + done.stderr


def test_the_list_itself_is_only_read(listed: Path):
    before = hashlib.sha256(listed.read_bytes()).digest()

    count(listed)

    assert hashlib.sha256(listed.read_bytes()).digest() == before
