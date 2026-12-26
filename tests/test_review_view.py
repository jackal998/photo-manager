"""Behaviour tests for core/app_service/review_view.py.

``pick_ref_winner`` decides which row a group displays as "Ref"; drift there
reorders every group in the review tree and changes which file the user is
steered to keep. ``compute_similarity`` produces the per-row similarity the
UI renders, and ``serialize_groups`` is the exact shape ``GET /api/manifest``
returns.

Until #646 each case was ALSO asserted against the desktop tree-model builder
as a parity oracle. That second implementation is gone; what remains is the
explicit expected value every case already carried, so the pins are unchanged
in substance.
"""

from __future__ import annotations

from dataclasses import dataclass


import pytest

import core.app_service.review_view as rv
from scanner.dedup import BURST_PREFIX


# ---------------------------------------------------------------------------
# Minimal PhotoRecord stand-in for tests (no DB)
# ---------------------------------------------------------------------------

@dataclass
class _FakeRecord:
    file_path: str
    action: str = ""
    user_decision: str = ""
    is_locked: bool = False
    phash: str | None = None
    hamming_distance: int | None = None
    score: float | None = None
    folder_path: str = "/fake/"
    file_size_bytes: int = 1024
    pixel_width: int | None = None
    pixel_height: int | None = None
    shot_date: object = None
    creation_date: object = None
    # #680 — per-dimension scoring signals; same types/defaults as
    # core.models.PhotoRecord so the fake cannot drift from the real record.
    exif_tag_count: int | None = None
    gps_present: bool = False
    xmp_derived: bool = False
    # #1047 — same types/defaults as core.models.PhotoRecord.
    reason: str = ""
    match_confidence: str | None = None
    # The number the scan stored (manifest ``similarity``); None = not measured.
    similarity: int | None = None
    # GROUPING 20 — which picture of a burst-joined group this is.
    content_group_id: str | None = None
    source_hash: str | None = None
    content_identifier: str | None = None


# Phashes for deterministic hamming-distance tests
_PHASH_A = "0" * 16  # 64 zero bits
_PHASH_B = "f" * 16  # 64 one bits  — hamming = 64 → 0%
_PHASH_NEAR = "0" * 15 + "f"  # 60 zeros + 4 ones → hamming = 4 → 94%


# ---------------------------------------------------------------------------
# pick_ref_winner
# ---------------------------------------------------------------------------

class TestPickRefWinner:
    def test_exact_duplicate_group_no_ref(self):
        items = [
            _FakeRecord("/a.jpg", action="EXACT"),
            _FakeRecord("/b.jpg", action="EXACT"),
        ]
        # An all-EXACT group has no Ref tier, so there is no winner to
        # promote: the contract is an explicit None, not "the first row".
        assert rv.pick_ref_winner(items) is None

        # serialize_groups for an all-EXACT group must mark every row
        # is_ref_winner=False (there is no Ref winner to label).
        class _Group:
            group_number = 1
            items = []  # filled below
        g = _Group()
        g.items = items
        serialized = rv.serialize_groups([g])
        for row in serialized[0]["items"]:
            assert row["is_ref_winner"] is False, (
                f"Expected is_ref_winner=False for all-EXACT group, got True on {row['file_path']!r}"
            )

    def test_single_ref_tier_winner(self):
        items = [
            _FakeRecord("/ref.jpg", action="", score=0.9),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE"),
        ]
        assert rv.pick_ref_winner(items) is items[0]

    def test_score_based_tiebreak(self):
        """Higher score wins among Ref-tier items."""
        items = [
            _FakeRecord("/low.jpg", action="", score=0.3),
            _FakeRecord("/high.jpg", action="", score=0.9),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE"),
        ]
        assert rv.pick_ref_winner(items) is items[1]  # highest score

    def test_path_lexicographic_tiebreak_when_score_equal(self):
        """When scores are equal, lex-min file_path wins."""
        items = [
            _FakeRecord("/z.jpg", action="", score=0.5),
            _FakeRecord("/a.jpg", action="", score=0.5),
        ]
        assert rv.pick_ref_winner(items) is items[1]  # "/a.jpg" < "/z.jpg"

    def test_unscored_loses_to_scored(self):
        """Unscored (score=None) ranks last among Ref-tier items."""
        items = [
            _FakeRecord("/scored.jpg", action="", score=0.1),
            _FakeRecord("/unscored.jpg", action=""),
        ]
        assert rv.pick_ref_winner(items) is items[0]

    def test_keep_action_is_ref_tier(self):
        items = [
            _FakeRecord("/keep.jpg", action="KEEP", score=0.8),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE"),
        ]
        assert rv.pick_ref_winner(items) is items[0]

    def test_undated_action_is_ref_tier(self):
        items = [
            _FakeRecord("/undated.jpg", action="UNDATED", score=0.5),
        ]
        # UNDATED is a Ref-tier action, so a lone UNDATED row wins its
        # own group rather than leaving the group without a Ref.
        assert rv.pick_ref_winner(items) is items[0]


# ---------------------------------------------------------------------------
# compute_similarity
# ---------------------------------------------------------------------------

class TestComputeSimilarity:
    def _sim(self, action, record, is_ref_winner, ref_phash):
        return rv.compute_similarity(action, record, is_ref_winner, ref_phash)

    def test_exact_action_gives_100_percent(self):
        rec = _FakeRecord("/a.jpg", action="EXACT")
        sim = self._sim("EXACT", rec, False, None)
        assert sim == {"kind": "percent", "percent": 100}

    def test_review_duplicate_with_phash_recomputed(self):
        # 4 bits different → (64-4)/64*100 = 93.75 → round = 94
        rec = _FakeRecord("/b.jpg", action="REVIEW_DUPLICATE", phash=_PHASH_NEAR)
        sim = self._sim("REVIEW_DUPLICATE", rec, False, _PHASH_A)
        assert sim["kind"] == "percent"
        assert sim["percent"] == round((64 - 4) / 64 * 100)

    def test_review_duplicate_falls_back_to_stored_hamming(self):
        """When ref_phash is None and record has stored hamming_distance."""
        rec = _FakeRecord("/b.jpg", action="REVIEW_DUPLICATE", hamming_distance=8)
        sim = self._sim("REVIEW_DUPLICATE", rec, False, None)
        assert sim["kind"] == "percent"
        assert sim["percent"] == round((64 - 8) / 64 * 100)

    def test_review_duplicate_near_dup_when_no_phash(self):
        """No phash on either side → near_dup kind."""
        rec = _FakeRecord("/b.jpg", action="REVIEW_DUPLICATE")
        sim = self._sim("REVIEW_DUPLICATE", rec, False, None)
        assert sim == {"kind": "near_dup", "percent": None}

    def test_ref_winner_returns_ref_kind(self):
        rec = _FakeRecord("/ref.jpg", action="")
        sim = self._sim("", rec, True, None)
        assert sim == {"kind": "ref", "percent": None}

    def test_ref_tier_passenger_with_phash_gives_starred_percent(self):
        """Ref-tier non-winner + phash → passenger kind with percent."""
        rec = _FakeRecord("/passenger.jpg", action="KEEP", phash=_PHASH_NEAR)
        sim = self._sim("KEEP", rec, False, _PHASH_A)
        assert sim["kind"] == "passenger"
        assert sim["percent"] == round((64 - 4) / 64 * 100)

    def test_ref_tier_passenger_no_phash_gives_none_kind(self):
        """Ref-tier non-winner + no phash → none kind ('—')."""
        rec = _FakeRecord("/mov.mov", action="")
        sim = self._sim("", rec, False, None)
        assert sim == {"kind": "none", "percent": None}

    def test_keep_action_ref_winner(self):
        rec = _FakeRecord("/keep.jpg", action="KEEP")
        sim = self._sim("KEEP", rec, True, _PHASH_A)
        assert sim["kind"] == "ref"

    def test_undated_action_ref_winner(self):
        rec = _FakeRecord("/undated.jpg", action="UNDATED")
        sim = self._sim("UNDATED", rec, True, None)
        assert sim["kind"] == "ref"


# ---------------------------------------------------------------------------
# serialize_groups shape
# ---------------------------------------------------------------------------

class TestSerializeGroups:
    def _make_group(self, items):
        """Build a minimal group-like object."""
        class _Group:
            def __init__(self, n, its):
                self.group_number = n
                self.items = its
        return _Group(1, items)

    def test_basic_shape(self):
        items = [
            _FakeRecord("/ref.jpg", action="", score=0.9, folder_path="/photos/"),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", hamming_distance=5),
        ]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        assert len(result) == 1
        g = result[0]
        assert g["group_number"] == 1
        assert g["member_count"] == 2
        assert len(g["items"]) == 2

    def test_ref_winner_flagged(self):
        items = [
            _FakeRecord("/ref.jpg", action="", score=0.9),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE"),
        ]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        rows = result[0]["items"]
        assert rows[0]["is_ref_winner"] is True
        assert rows[1]["is_ref_winner"] is False

    def test_all_exact_group_no_ref_winner(self):
        """All-EXACT group: no Ref winner — all rows are 'not is_ref_winner'."""
        items = [
            _FakeRecord("/a.jpg", action="EXACT"),
            _FakeRecord("/b.jpg", action="EXACT"),
        ]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        rows = result[0]["items"]
        assert all(not r["is_ref_winner"] for r in rows)

    def test_file_row_keys(self):
        """FileRow must contain all required keys."""
        required_keys = {
            "file_path", "basename", "folder", "action", "user_decision",
            "is_locked", "is_ref_winner", "similarity", "score",
            "file_size_bytes", "pixel_width", "pixel_height",
            "shot_date", "creation_date", "phash", "hamming_distance",
            "thumbnail_url", "confidence_level",
            "exif_tag_count", "gps_present", "xmp_derived",
            "reason", "match_confidence", "keep_all", "burst_joined",
            "same_file_as_ref",
        }
        items = [_FakeRecord("/x.jpg", action="")]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        row = result[0]["items"][0]
        assert required_keys <= set(row.keys())

    def test_same_file_as_ref_is_read_from_the_file_hash(self):
        """The delete confirmation promises "identical" from this flag. EXACT and a
        stored or computed 100 % are not enough: both also cover another file with
        the same picture, and two unread files have no hash to compare."""
        rows = rv.serialize_groups([self._make_group([
            _FakeRecord("/ref.jpg", score=0.9, source_hash="aa"),
            _FakeRecord("/copy.jpg", action="EXACT", source_hash="aa"),
            _FakeRecord("/saved-again.jpg", action="EXACT", source_hash="bb"),
            _FakeRecord("/live-copy.mov", score=0.1, source_hash="aa"),
            _FakeRecord("/unread.jpg", action="EXACT"),
        ])])[0]["items"]
        assert [r["basename"] for r in rows if r["same_file_as_ref"]] == ["copy.jpg", "live-copy.mov"]

        no_hashes = rv.serialize_groups([self._make_group([
            _FakeRecord("/ref.jpg", score=0.9), _FakeRecord("/b.jpg", action="EXACT"),
        ])])[0]["items"]
        assert not any(r["same_file_as_ref"] for r in no_hashes)

    def test_thumbnail_url_format(self):
        items = [_FakeRecord("/photos/a.jpg", action="")]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        url = result[0]["items"][0]["thumbnail_url"]
        assert url.startswith("/api/image?path=")
        assert "size=512" in url
        # path must be URL-encoded
        assert "%2F" in url or "photos" in url

    def test_legacy_keep_normalized(self):
        """user_decision='keep' must be normalized to '' in the output."""
        items = [_FakeRecord("/x.jpg", action="", user_decision="keep")]
        group = self._make_group(items)
        result = rv.serialize_groups([group])
        assert result[0]["items"][0]["user_decision"] == ""

    def test_empty_groups_list(self):
        assert rv.serialize_groups([]) == []


# ---------------------------------------------------------------------------
# #680 — per-dimension scoring signals cross the API boundary
# ---------------------------------------------------------------------------

class TestScoringSignalSerialisation:
    """The three raw signals behind ``score`` must reach GET /api/manifest.

    Without them the web s42 driver can only assert the composite score, so a
    regression that silently kills ONE dimension (e.g. the exiftool args lose
    ``-GPSLatitude``, or the extended census pass is starved as in #556) still
    produces a plausible composite and goes unnoticed — the desktop s42 driver
    catches it only because it reads the SQLite columns directly.
    """

    def _row(self, record):
        class _Group:
            def __init__(self, its):
                self.group_number = 1
                self.items = its
        return rv.serialize_groups([_Group([record])])[0]["items"][0]

    def test_signals_serialised_from_record(self):
        row = self._row(_FakeRecord(
            "/photos/clean.jpg", action="", score=0.8,
            exif_tag_count=11, gps_present=True, xmp_derived=True,
        ))
        assert row["exif_tag_count"] == 11
        assert row["gps_present"] is True
        assert row["xmp_derived"] is True

    def test_gps_absent_is_false_not_missing(self):
        """A GPS-stripped file must serialise ``false``, not drop the key —
        that distinction is what lets s42 assert the no-GPS variant."""
        row = self._row(_FakeRecord(
            "/photos/no_gps.jpg", action="", score=0.4,
            exif_tag_count=6, gps_present=False,
        ))
        assert "gps_present" in row
        assert row["gps_present"] is False

    def test_exif_tag_count_none_is_preserved(self):
        """None ("census pass did not run") must NOT collapse to 0 ("ran,
        found nothing"). #556 was exactly a NULL exif_tag_count on a
        non-deterministic subset of files; coercing it to 0 would hide that
        class of failure behind a legitimate-looking count."""
        row = self._row(_FakeRecord("/photos/x.jpg", action=""))
        assert row["exif_tag_count"] is None

    def test_signals_present_on_unscored_row(self):
        """Live Photo MOV passengers and isolated rows get score=NULL, but
        extraction still ran, so the signals must still be serialised."""
        row = self._row(_FakeRecord(
            "/photos/IMG_0001.MOV", action="", score=None,
            exif_tag_count=3, gps_present=True,
        ))
        assert row["score"] is None
        assert row["exif_tag_count"] == 3
        assert row["gps_present"] is True


# ---------------------------------------------------------------------------
# #1047 — why a row is grouped and how sure the classifier is
# ---------------------------------------------------------------------------

class TestReasonAndConfidenceSerialisation:
    """``reason`` and ``match_confidence`` reach the web tree, and ``keep_all``
    is derived server-side from the scanner's burst prefix — the client never
    parses an English string to decide the keep-whole chip."""

    def _row(self, record):
        class _Group:
            def __init__(self, its):
                self.group_number = 1
                self.items = its
        return rv.serialize_groups([_Group([record])])[0]["items"][0]

    def test_reason_and_confidence_serialised_from_record(self):
        row = self._row(_FakeRecord(
            "/photos/b.jpg", action="REVIEW_DUPLICATE", hamming_distance=3,
            reason="near-duplicate (hamming=3)", match_confidence="high",
        ))
        assert row["reason"] == "near-duplicate (hamming=3)"
        assert row["match_confidence"] == "high"
        assert row["keep_all"] is False

    def test_review_high_row_serialises_medium_confidence_level(self):
        """PR-3 — a REVIEW_DUPLICATE row whose match_confidence is "high" is
        serialised as confidence_level "medium". match_confidence alone cannot
        express the medium tier; the classifier action adds it. Master had no
        confidence_level field at all."""
        row = self._row(_FakeRecord(
            "/photos/near.jpg", action="REVIEW_DUPLICATE", hamming_distance=2,
            reason="near-duplicate (hamming=2)", match_confidence="high",
        ))
        assert row["match_confidence"] == "high"
        assert row["confidence_level"] == "medium"

    def test_burst_reason_sets_keep_all(self):
        """Deleting the BURST_PREFIX derivation in _build_file_row would leave
        keep_all False here and fail this test."""
        row = self._row(_FakeRecord(
            "/photos/burst_2.jpg", action="KEEP",
            reason=BURST_PREFIX + "3 frames over 2 s",
        ))
        assert row["keep_all"] is True

    def test_burst_byte_copy_is_not_keep_all(self):
        """A byte-identical copy is not a burst member: a keep_all that merely
        tested for a non-empty reason would wrongly flag it."""
        row = self._row(_FakeRecord(
            "/photos/copy.jpg", action="EXACT",
            reason="exact duplicate of a.jpg",
        ))
        assert row["keep_all"] is False

    def test_burst_joined_marks_every_picture_but_the_refs(self):
        """003 and 004 are copies of one picture the burst brought in: marking only
        rows without a copy would leave a 35 % row unexplained. The Ref's own copy
        and a Live clip that came with its still are not burst pictures."""
        def rec(name, picture, score):
            return _FakeRecord(f"/photos/{name}", score=score, content_group_id=picture)

        class _Group:
            group_number = 1
            items = [
                rec("001.jpg", "p1", 0.9), rec("002.jpg", "p1", 0.5), rec("003.jpg", "p2", 0.8),
                rec("004.jpg", "p2", 0.4), rec("005.jpg", "p3", 0.7), rec("001.mov", "p4", None),
            ]

        rows = rv.serialize_groups([_Group()])[0]["items"]
        assert [r["basename"] for r in rows if r["is_ref_winner"]] == ["001.jpg"]
        assert [r["basename"] for r in rows if r["burst_joined"]] == ["003.jpg", "004.jpg", "005.jpg"]

    def test_another_file_of_the_refs_recording_is_near_and_not_a_copy(self):
        """b2 is a byte copy of b, not of the Ref a (GROUPING 24). A photo in the group
        of a video says nothing about how they look."""
        def rec(name, content, score, action=""):
            return _FakeRecord(f"/v/{name}", action=action, score=score, content_group_id=content)

        class _Group:
            group_number = 1
            items = [
                rec("a.mov", "a", 0.9), rec("a2.mov", "a", 0.5, "EXACT"),
                rec("b.mp4", "b", 0.8), rec("b2.mp4", "b", 0.4, "EXACT"), rec("p.jpg", "p", 0.1),
            ]

        rows = {r["basename"]: r["similarity"] for r in rv.serialize_groups([_Group()])[0]["items"]}
        assert rows == {
            "a.mov": {"kind": "ref", "percent": None},
            "a2.mov": {"kind": "percent", "percent": 100},
            "b.mp4": {"kind": "near_dup", "percent": None},
            "b2.mp4": {"kind": "near_dup", "percent": None},
            "p.jpg": {"kind": "none", "percent": None},
        }

    def test_clips_of_two_photos_of_one_burst_are_not_near(self):
        """Their photos are gone from the group. The burst put the clips together, not
        what they show."""
        class _Group:
            group_number = 1
            items = [
                _FakeRecord(f"/v/{n}.mov", score=0.5, content_group_id=n, content_identifier=n)
                for n in ("1", "2")
            ]

        rows = rv.serialize_groups([_Group()])[0]["items"]
        assert [r["similarity"]["kind"] for r in rows] == ["ref", "none"]

    @pytest.mark.parametrize("measured", [True, False])
    def test_a_copy_of_a_burst_picture_is_not_shown_as_a_copy_of_the_ref(self, measured):
        """004 is byte-identical to 003, not to the Ref. As "percent" with action
        EXACT the delete confirmation would say "Exact duplicate of 001.jpg"."""
        def rec(name, picture, score, similarity, action=""):
            return _FakeRecord(
                f"/photos/{name}", action=action, score=score, content_group_id=picture,
                phash=_PHASH_A if picture == "p1" else _PHASH_NEAR,
                similarity=similarity if measured else None,
            )

        class _Group:
            group_number = 1
            items = [
                rec("001.jpg", "p1", 0.9, 100), rec("002.jpg", "p1", 0.5, 96, "EXACT"),
                rec("003.jpg", "p2", 0.8, 35), rec("004.jpg", "p2", 0.4, 35, "EXACT"),
            ]

        rows = rv.serialize_groups([_Group()])[0]["items"]
        assert [r["similarity"]["kind"] for r in rows] == ["ref", "percent", "passenger", "passenger"]
        assert rows[3]["action"] == "EXACT"  # the verdict itself is untouched

    def test_a_live_clip_of_another_burst_picture_is_not_a_copy_of_the_ref(self):
        """Without stored numbers an EXACT row reads 100%, and the delete
        confirmation would say "Exact duplicate of 001.jpg"."""
        class _Group:
            group_number = 1
            items = [
                _FakeRecord("/photos/001.jpg", action="", score=0.9, content_group_id="p1"),
                _FakeRecord("/photos/002.jpg", action="", score=0.8, content_group_id="p2"),
                _FakeRecord("/photos/002.mov", action="EXACT", score=0.1, content_group_id="p2"),
            ]

        clip = rv.serialize_groups([_Group()])[0]["items"][2]
        assert clip["similarity"]["kind"] != "percent"
        assert clip["burst_joined"] is False

    def test_no_row_is_marked_once_the_ref_is_gone(self):
        """The Ref and the burst picture were deleted; two copies of the Ref are
        left. "A burst brought this in" would be false for both."""
        class _Group:
            group_number = 1
            items = [
                _FakeRecord(f"/photos/{n}", action="EXACT", score=0.5, content_group_id="p1")
                for n in ("a1.jpg", "a2.jpg")
            ]

        rows = rv.serialize_groups([_Group()])[0]["items"]
        assert [r["burst_joined"] for r in rows] == [False, False]

    def test_group_without_a_burst_marks_no_row(self):
        assert self._row(_FakeRecord("/photos/solo.jpg"))["burst_joined"] is False

    def test_null_reason_serialises_empty_and_confidence_none(self):
        row = self._row(_FakeRecord("/photos/solo.jpg", action="", reason=None, match_confidence=None))
        assert row["reason"] == ""
        assert row["match_confidence"] is None
        assert row["keep_all"] is False


# ---------------------------------------------------------------------------
# Measured groups: the scan stored a number per row (manifest ``similarity``)
# ---------------------------------------------------------------------------

def _serialize_one(items):
    class _Group:
        group_number = 1

    _Group.items = items
    return rv.serialize_groups([_Group])[0]["items"]


class TestMeasuredGroupSimilarity:
    """A measured group: the scan stored 100 on the Ref it measured against
    (and on rows with that Ref's own bytes), at most 99 on anything else."""

    def test_stored_numbers_show_and_exact_is_not_forced_to_100(self):
        """A stored 99 on an EXACT row shows 99: the scan keeps 100 for the
        same bytes only, so a row that is not byte-identical must not read 100."""
        rows = _serialize_one([
            _FakeRecord("/ref.jpg", action="", score=0.9, similarity=100),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=87),
            _FakeRecord("/exact.jpg", action="EXACT", similarity=99),
            _FakeRecord("/copy.jpg", action="EXACT", similarity=100),
        ])
        assert rows[0]["similarity"] == {"kind": "ref", "percent": None}
        assert rows[1]["similarity"] == {"kind": "percent", "percent": 87}
        assert rows[2]["similarity"] == {"kind": "percent", "percent": 99}
        assert rows[3]["similarity"] == {"kind": "percent", "percent": 100}

    def test_ref_tier_passenger_shows_its_stored_number_with_a_star(self):
        """A Ref-tier non-winner with a stored 64 shows the passenger form."""
        rows = _serialize_one([
            _FakeRecord("/ref.jpg", action="", score=0.9, similarity=100),
            _FakeRecord("/passenger.jpg", action="", score=0.5, similarity=64),
        ])
        assert rows[1]["similarity"] == {"kind": "passenger", "percent": 64}

    def test_member_without_a_stored_number_shows_a_dash(self):
        """A video in a measured group has no number and shows a dash, not a
        pHash figure computed from a picture it cannot be measured against."""
        rows = _serialize_one([
            _FakeRecord("/ref.jpg", action="", score=0.9, similarity=100),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=80),
            _FakeRecord("/clip.mov", action="REVIEW_DUPLICATE", phash=_PHASH_NEAR),
        ])
        assert rows[2]["similarity"] == {"kind": "none", "percent": None}

    def test_a_row_the_scan_could_not_measure_shows_a_dash_not_a_phash_figure(self):
        """Only the Ref carries a number (the other picture's thumbnail could
        not be made): the group still counts as measured, so the row shows a
        dash and not a pHash percentage beside rows of other groups that
        show the new measure."""
        rows = _serialize_one([
            _FakeRecord("/ref.jpg", action="", score=0.9, similarity=100, phash=_PHASH_A),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", phash=_PHASH_NEAR),
        ])
        assert rows[1]["similarity"] == {"kind": "none", "percent": None}

    def test_a_measured_passenger_taking_over_as_ref_blanks_the_group(self):
        """The measured Ref was deleted and a row measured at 70 against it
        is now shown as Ref: the stored numbers describe a picture that is
        gone, so no row may show one."""
        rows = _serialize_one([
            _FakeRecord("/new_ref.jpg", action="", score=0.9, similarity=70),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=80),
        ])
        assert rows[0]["similarity"] == {"kind": "ref", "percent": None}
        assert rows[1]["similarity"] == {"kind": "none", "percent": None}

    def test_no_ref_left_blanks_the_group(self):
        """The measured Ref was deleted and no Ref-tier row remains: the
        copies must not go on showing 100 and 93 against a deleted file."""
        rows = _serialize_one([
            _FakeRecord("/copy.jpg", action="EXACT", similarity=100),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=93),
        ])
        assert [r["similarity"] for r in rows] == [{"kind": "none", "percent": None}] * 2

    def test_an_unmeasured_row_taking_over_as_ref_blanks_the_group(self):
        """The measured Ref was deleted and the Live Photo video beside it,
        which carries no number, is now shown as Ref."""
        rows = _serialize_one([
            _FakeRecord("/clip.mov", action=""),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=93),
        ])
        assert rows[0]["similarity"] == {"kind": "ref", "percent": None}
        assert rows[1]["similarity"] == {"kind": "none", "percent": None}

    def test_a_byte_identical_copy_taking_over_as_ref_keeps_the_numbers(self):
        """The measured Ref was deleted and its byte-identical copy (stored
        100, kept by auto-select) is now shown as Ref: every number was
        taken against exactly these bytes and still holds."""
        rows = _serialize_one([
            _FakeRecord("/copy.jpg", action="KEEP", similarity=100),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", similarity=93),
        ])
        assert rows[0]["similarity"] == {"kind": "ref", "percent": None}
        assert rows[1]["similarity"] == {"kind": "percent", "percent": 93}

    def test_unmeasured_group_keeps_the_phash_behaviour(self):
        """A group with no stored number at all keeps the old display: EXACT
        is 100 and a near duplicate shows the pHash formula (hamming 4 -> 94)."""
        rows = _serialize_one([
            _FakeRecord("/ref.jpg", action="", score=0.9, phash=_PHASH_A),
            _FakeRecord("/exact.jpg", action="EXACT", phash=_PHASH_A),
            _FakeRecord("/dup.jpg", action="REVIEW_DUPLICATE", phash=_PHASH_NEAR),
        ])
        assert rows[1]["similarity"] == {"kind": "percent", "percent": 100}
        assert rows[2]["similarity"] == {"kind": "percent", "percent": 94}
