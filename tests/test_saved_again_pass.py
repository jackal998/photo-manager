"""core.app_service.saved_again_pass — which files are asked about, and what is written down.

Every "not asked" case is a file whose loss the comparison of the pictures could not see."""
from __future__ import annotations

from dataclasses import replace

import pytest

from core.app_service.saved_again_pass import name_saved_again
from core.services.auto_select import (
    SAVED_AGAIN_REASON,
    best_copy_plan,
    call_saved_again,
    saved_again_candidates,
)
from core.services.auto_select_rules import DEFAULT_RULES
from infrastructure.manifest_repository import ManifestRepository
from qa.web._small_copy import write_saved_again
from scanner.dedup import ManifestRow
from scanner.facts import Fingerprint
from scanner.manifest import write_manifest

_DAY = "2024-05-06T07:08:09"
_DATE, _ZONE_APART, _LATER = ("date", 1e9), ("date", 1e9 - 8 * 3600), ("date", 1e9 + 100)
_NOTE, _OTHER_NOTE = ("text", "note: " + "a" * 64), ("text", "note: " + "b" * 64)


def _row(path: object, score: float, action: str, *facts: tuple, **more) -> ManifestRow:
    known = {
        "source_label": "a", "duplicate_of": None, "source_hash": str(path), "phash": "", "hamming_distance": 0,
        "reason": "", "group_id": "g", "shot_date": _DAY, "pixel_width": 1500, "pixel_height": 2000,
        "file_size_bytes": 1_000_000, "exif_tag_count": 5, "picture_digest": Fingerprint(str(path).encode(), frozenset(facts)),
    }
    return ManifestRow(source_path=str(path), score=score, action=action, **{**known, **more})


def _doubted(path: object, score: float, *facts: tuple, **more) -> ManifestRow:
    return _row(path, score, "EXACT", *facts, **{"match_confidence": "low", **more})


KEPT = _row("/kept.jpg", 0.9, "", _DATE, _NOTE, gps_present=True)
COPY = _doubted("/copy.jpg", 0.5, _DATE)


def _asked(*rows: ManifestRow, confirm_below: str = "high", **rules: bool) -> list[tuple[str, str]]:
    pairs = saved_again_candidates(list(rows), confirm_below=confirm_below, rules=replace(DEFAULT_RULES, **rules))
    return [(copy.source_path, kept.source_path) for copy, kept in pairs]


class TestWhichFilesAreAskedAbout:
    @pytest.mark.parametrize("copy", [
        COPY,
        _doubted("/copy.jpg", 0.5, shot_date=None),
        _doubted("/copy.jpg", 0.5, _ZONE_APART, shot_date="2024-05-05T23:08:09"),
        _doubted("/copy.jpg", 0.5, _DATE, _OTHER_NOTE),
        _doubted("/copy.jpg", 0.5, _DATE, pixel_width=2000, pixel_height=1500),
    ], ids=["the same date", "no date", "in UTC", "a rewritten maker note", "turned for good"])
    def test_a_doubted_copy_that_brings_nothing_of_its_own(self, copy):
        assert _asked(copy, KEPT) == [("/copy.jpg", "/kept.jpg")]

    @pytest.mark.parametrize("copy", [
        _doubted("/copy.jpg", 0.5, _LATER),
        _doubted("/copy.jpg", 0.5, _DATE, ("lat", 25.0), ("lon", 121.5), gps_present=True),
        _doubted("/copy.jpg", 0.5, _DATE, ("text", "after the picture: " + "c" * 64)),
        _doubted("/copy.jpg", 0.5, _DATE, exif_tag_count=None),
        _doubted("/copy.jpg", 0.5, _DATE, file_size_bytes=1_100_000),
        _doubted("/copy.jpg", 0.5, _DATE, pixel_width=750, pixel_height=1000),
        _doubted("/copy.jpg", 0.5, _DATE, pixel_width=None, pixel_height=None),
        _doubted("/copy.jpg", 0.5, _DATE, content_group_id="another picture of the burst"),
        _doubted("/copy.jpg", 0.5, _DATE, match_confidence="high"),
        _row("/copy.jpg", 0.5, "REVIEW_DUPLICATE", _DATE, match_confidence="high"),
        _row("/copy.jpg", 0.5, "", _DATE),
    ], ids=["another date", "another place", "an HDR layer", "metadata not read", "larger", "fewer pixels",
            "unknown size", "another shot", "proven already", "only similar", "an original of its own"])
    def test_not_asked(self, copy):
        assert _asked(copy, KEPT) == []

    def test_a_maker_note_counts_when_the_kept_file_has_none(self):
        assert _asked(_doubted("/copy.jpg", 0.5, _DATE, _NOTE), _row("/kept.jpg", 0.9, "", _DATE)) == []

    def test_a_photo_with_its_own_live_video_is_left_alone(self):
        clip = replace(_row("/copy.mov", 0.0, ""), score=None, content_identifier="live")
        assert _asked(replace(COPY, content_identifier="live"), KEPT, clip) == []

    def test_the_original_of_the_scan_when_its_copy_is_the_better_file(self):
        original, better = _row("/original.jpg", 0.5, "", _DATE), _doubted("/better.jpg", 0.9, _DATE)
        assert _asked(original, better) == [("/original.jpg", "/better.jpg")]

    def test_nothing_when_the_user_lets_the_scan_mark_similar_photos(self):
        """Catches: the scan itself marks a file for this reason."""
        assert _asked(COPY, KEPT, confirm_below="medium", b8=False) == []
        assert _asked(COPY, KEPT, confirm_below="medium", b8=True) != []


class TestWhatIsWrittenDown:
    def test_the_original_and_the_better_file_change_places(self):
        """Catches: another order of the files, after new weights, offers the better
        file as the copy of the one that was made from it."""
        original = _row("/original.jpg", 0.5, "UNDATED", shot_date=None)
        better = _doubted("/better.jpg", 0.9, _DATE)
        call_saved_again(original, better)
        assert (better.action, better.match_confidence) == ("", None)
        assert (original.action, original.reason) == ("REVIEW_DUPLICATE", SAVED_AGAIN_REASON)

    def test_a_copy_leaves_the_kept_file_as_it_is(self):
        kept, copy = replace(KEPT, reason="unique"), replace(COPY)
        call_saved_again(copy, kept)
        assert (kept.action, kept.reason) == ("", "unique")

    def _named(self, folder, *, changed: bool = False, **more):
        photo, saved = write_saved_again(folder, changed=changed)
        rows = [_row(photo, 0.9, "", _DATE), _doubted(saved, 0.5, _DATE)]
        return rows, name_saved_again(rows, confirm_below="high", rules=DEFAULT_RULES, **more)

    def test_keep_best_offers_it_and_the_list_remembers_why(self, tmp_path):
        heard: list[int] = []
        rows, found = self._named(tmp_path, starting=heard.append)
        assert (found[:2], heard) == ((1, {rows[1].source_path}), [1])
        out = tmp_path / "list.sqlite"
        write_manifest(rows, out)
        records = list(ManifestRepository().load(str(out)))
        assert best_copy_plan(records) == ({rows[0].source_path}, {rows[1].source_path})

    def test_a_copy_with_another_amount_stays_in_doubt(self, tmp_path):
        rows, found = self._named(tmp_path, changed=True)
        assert found[:2] == (1, set())
        assert (rows[1].action, rows[1].match_confidence) == ("EXACT", "low")

    def test_after_a_cancel_nothing_is_changed(self, tmp_path):
        rows, found = self._named(tmp_path, cancelled=lambda: True)
        assert found[1] == set() and rows[1].action == "EXACT"
