"""core.app_service.small_copy_pass — the step that reads the few smaller copies."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.app_service.small_copy_pass import REASON, name_reduced_copies
from qa.web._small_copy import write_small_copy
from scanner.dedup import ManifestRow, local_time
from scanner.facts import Fingerprint
from scanner.hasher import compute_sha256


def _rows(folder) -> list[ManifestRow]:
    photo, copy = write_small_copy(folder)
    common = {"source_label": "a", "duplicate_of": None, "source_hash": "", "phash": "", "group_id": "g", "hamming_distance": 0,
              "picture_digest": Fingerprint(b"", frozenset())}
    return [
        ManifestRow(source_path=str(photo), action="", reason="unique", score=0.9, shot_date="2024-05-06T07:08:09",
                    pixel_width=1500, pixel_height=2000, file_size_bytes=photo.stat().st_size, mtime=local_time(photo.stat().st_mtime_ns), **common),
        ManifestRow(source_path=str(copy), action="REVIEW_DUPLICATE", reason="similar", score=0.2, shot_date=None,
                    pixel_width=960, pixel_height=1280, file_size_bytes=copy.stat().st_size, mtime=local_time(copy.stat().st_mtime_ns), **common),
    ]


def test_the_count_is_known_before_the_first_file_is_read(tmp_path):
    rows, heard = _rows(tmp_path), []
    assert name_reduced_copies(rows, starting=lambda count: heard.append((count, rows[1].reason))) == (1, 1)
    assert heard == [(1, "similar")]
    # A hint for the review: the row stays one that is never marked on its own.
    assert (rows[1].action, rows[1].reason) == ("REVIEW_DUPLICATE", REASON)
    assert (rows[0].copy_of, rows[1].copy_of) == (None, rows[0].source_path), "the simple cleanup shows this pair"


def test_a_pair_whose_answer_is_known_is_not_announced(tmp_path):
    rows, known, heard = _rows(tmp_path), {}, []
    for row in rows:
        row.source_hash = compute_sha256(Path(row.source_path))
    name_reduced_copies(rows, starting=heard.append, known=known)
    name_reduced_copies(rows, starting=heard.append, known=known)
    assert heard == [1]


def test_after_a_cancel_nothing_is_read_or_changed(tmp_path):
    rows = _rows(tmp_path)
    assert name_reduced_copies(rows, lambda: True) == (1, 0)
    assert rows[1].reason == "similar"


@pytest.mark.parametrize("changed", [0, 1], ids=["the kept one", "the copy"])
def test_an_answer_for_a_photo_that_changed_unnoticed_is_not_kept(tmp_path, changed):
    """Some drives do not tell of a change, so the hash can be that of the old bytes. The
    answer would come back with an old copy of the file."""
    rows, known = _rows(tmp_path), {}
    for row in rows:
        row.source_hash = compute_sha256(Path(row.source_path))
    name_reduced_copies(rows, known=known)
    assert known == {(rows[0].source_hash, rows[1].source_hash): 1}

    rows, known = _rows(tmp_path), {}
    for row in rows:
        row.source_hash = compute_sha256(Path(row.source_path))
    rows[changed].source_hash = "of the old bytes"
    name_reduced_copies(rows, known=known)
    assert known == {}


def test_what_a_stopped_scan_did_not_compare_is_no_answer(tmp_path):
    """Kept as "no", the hint for the user would be gone for good."""
    known = {}
    name_reduced_copies(_rows(tmp_path), lambda: True, known=known)
    assert known == {}


def test_an_answer_is_for_one_pair_and_stays_while_it_is_asked_for(tmp_path):
    rows = _rows(tmp_path)
    for row, name in zip(rows, ("photo", "copy"), strict=True):
        row.source_hash = name
    known = {("photo", "copy"): 0, ("photo", "another copy"): 1, ("gone", "copy"): 1}
    assert name_reduced_copies(rows, known=known) == (1, 0)
    assert known == {("photo", "copy"): 0}
