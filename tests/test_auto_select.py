"""Tests for core/services/auto_select.py (photo-manager#212, #393).

Each test catches a real user-visible bug — see the docstring on every
case below for the failure mode it pins. No defensive-branch padding.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

import pytest

from scanner.facts import Fingerprint
from core.services.auto_select import top_score_path_per_group


@dataclass
class _Row:
    """Minimal ManifestRow stand-in carrying the three attributes the
    helper reads. Using a dataclass instead of ManifestRow itself keeps
    the test independent of the scanner module — auto_select.py is
    deliberately shape-agnostic, and this proves it."""

    source_path: str
    group_id: Optional[str]
    score: Optional[float]
    match_confidence: Optional[str] = None  # #517
    # #536 — the classifier action. Defaults to "" (Ref-tier / undecided):
    # the conservative, safe default, since only EXACT / REVIEW_DUPLICATE rows
    # are eligible for aggressive auto-delete. Tests that model a deletable
    # duplicate set this explicitly.
    action: str = ""
    # PR-4b — the Apple ContentIdentifier that pairs a Live still with its video.
    content_identifier: str | None = None
    # GROUPING 20 — which rows of a burst are one picture's copies.
    content_group_id: str | None = None


class TestTopScorePathPerGroup:
    def test_picks_highest_score_in_group_of_three(self):
        """Catches: helper picks the wrong row (off-by-one in the sort,
        or asc-vs-desc inversion). This is the headline correctness
        case — if it ever fails, auto-select is marking the wrong file
        as KEEP and downstream the user deletes the keeper."""
        rows = [
            _Row("/a.jpg", "g1", 0.40),
            _Row("/b.jpg", "g1", 0.90),
            _Row("/c.jpg", "g1", 0.60),
        ]
        assert top_score_path_per_group(rows) == {"/b.jpg"}

    def test_tie_break_picks_alphabetically_first_path(self):
        """Catches: non-deterministic tie-break. Two rows with the same
        score must resolve to the same keeper every run; otherwise the
        same scan re-run flips which file is marked KEEP, which would
        manifest as flaky qa scenarios and surprised users."""
        rows = [
            _Row("/zebra.jpg", "g1", 0.75),
            _Row("/apple.jpg", "g1", 0.75),
            _Row("/mango.jpg", "g1", 0.75),
        ]
        # All three tied; helper must pick the lexicographically
        # earliest path. (Matches select_paths_top_n's tie-break.)
        assert top_score_path_per_group(rows) == {"/apple.jpg"}

    def test_none_scored_row_excluded_but_group_still_resolves(self):
        """Catches: helper picks the None row (Python sort of mixed
        types raises, OR the None gets treated as 'highest'). Live
        Photo MOV passengers have score=None and must NOT be selected
        as keepers — they inherit the HEIC's decision at action-execute
        time, but at auto-select they're a no-op."""
        rows = [
            _Row("/photo.heic", "g1", 0.80),
            _Row("/photo.mov", "g1", None),         # passenger
            _Row("/photo_dup.heic", "g1", 0.50),
        ]
        assert top_score_path_per_group(rows) == {"/photo.heic"}

    def test_group_with_all_none_scores_yields_no_keeper(self):
        """Catches: helper crashes on an empty ranked list, or invents
        a keeper from None rows. A group where every row is unscored
        (synthetic but possible — Live Photo cluster of all-MOV peers
        before the HEIC is added) must produce no keeper. The action
        column for those rows stays whatever the classifier set."""
        rows = [
            _Row("/a.mov", "g1", None),
            _Row("/b.mov", "g1", None),
        ]
        assert top_score_path_per_group(rows) == set()

    def test_isolated_rows_with_group_id_none_are_ignored(self):
        """Catches: helper auto-selects on isolated rows. Isolated
        files (group_id is None) have no peers to compete with — the
        user did not ask the system to make a choice. Marking them
        KEEP would silently flip every solitary file's action away
        from its undecided '' state (#433 — was MOVE)."""
        rows = [
            _Row("/lone1.jpg", None, 0.95),         # isolated
            _Row("/lone2.jpg", None, 0.10),         # isolated
            _Row("/grp_a.jpg", "g1", 0.40),
            _Row("/grp_b.jpg", "g1", 0.70),
        ]
        assert top_score_path_per_group(rows) == {"/grp_b.jpg"}

    def test_single_row_group_returns_that_row(self):
        """Catches: helper requires N≥2 to operate (a min-size guard
        that mistakenly excludes single-member groups). Two-row Live
        Photo pairs can drop to one scored row if the partner is a
        score=None video — the surviving scored row IS the keeper
        of the group, and the helper must return it."""
        rows = [
            _Row("/solo.jpg", "g1", 0.55),
        ]
        assert top_score_path_per_group(rows) == {"/solo.jpg"}

    def test_multiple_groups_pick_independent_top_each(self):
        """Catches: cross-group bleed (e.g. helper picks the global
        top instead of per-group tops). Every duplicate group must
        get its own keeper independently."""
        rows = [
            _Row("/g1_low.jpg", "g1", 0.20),
            _Row("/g1_high.jpg", "g1", 0.80),
            _Row("/g2_low.jpg", "g2", 0.30),
            _Row("/g2_high.jpg", "g2", 0.90),
            _Row("/g3_only.jpg", "g3", 0.10),
        ]
        assert top_score_path_per_group(rows) == {
            "/g1_high.jpg",
            "/g2_high.jpg",
            "/g3_only.jpg",
        }

    def test_empty_input_returns_empty_set(self):
        """Catches: helper crashes on empty input (e.g. an
        unconditional ``rows[0]`` access). Scans on a source with no
        duplicates produce zero grouped rows, and the helper must
        return cleanly so the worker's auto-select branch is a no-op
        rather than blowing up the whole pipeline."""
        assert top_score_path_per_group([]) == set()


class TestWorkerIntegrationShape:
    """The helper is duck-typed but the production caller passes
    scanner.dedup.ManifestRow. Pin the contract: ManifestRow has the
    three attributes the helper reads, so the helper works on real
    rows without an adapter. If this ever fails the helper or
    ManifestRow drifted apart and the worker integration is broken."""

    def test_helper_reads_real_manifestrow(self):
        """Catches: ManifestRow renames any of group_id / source_path /
        score, or the worker integration starts passing a different
        shape. The production code path between scan_worker._run_pipeline
        and top_score_path_per_group depends on this contract."""
        from scanner.dedup import ManifestRow

        rows = [
            ManifestRow(
                source_path="/grp/a.jpg",
                source_label="src",
                action="REVIEW_DUPLICATE",
                source_hash="h1",
                phash="p1",
                hamming_distance=2,
                duplicate_of="/grp/b.jpg",
                reason="near-dup",
                group_id="/grp/b.jpg",
                score=0.42,
            ),
            ManifestRow(
                source_path="/grp/b.jpg",
                source_label="src",
                action="",
                source_hash="h2",
                phash="p2",
                hamming_distance=None,
                duplicate_of=None,
                reason="unique",
                group_id="/grp/b.jpg",
                score=0.87,
            ),
        ]
        assert top_score_path_per_group(rows) == {"/grp/b.jpg"}
class TestNonKeepersForAggressiveDelete:
    """#517 — the aggressive-delete target set excludes low-confidence
    (pHash-only) near-dups so they are never auto-marked for deletion."""

    def test_low_confidence_non_keeper_excluded(self):
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/keep.jpg", "g1", 0.9, match_confidence="high",
                 action="REVIEW_DUPLICATE"),
            _Row("/hi.jpg", "g1", 0.5, match_confidence="high",
                 action="REVIEW_DUPLICATE"),
            _Row("/lo.jpg", "g1", 0.4, match_confidence="low",
                 action="REVIEW_DUPLICATE"),
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/keep.jpg"})
        assert targets == {"/hi.jpg"}            # high-confidence non-keeper deleted
        assert "/lo.jpg" not in targets          # low-confidence spared

    def test_missing_confidence_attr_stays_eligible(self):
        """EXACT / older rows with no match_confidence behave as before:
        eligible, PROVIDED the action is a duplicate action (#536)."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/keep.jpg", "g1", 0.9, action="EXACT"),
            # match_confidence defaults to None; EXACT action → still eligible.
            _Row("/dup.jpg", "g1", 0.5, action="EXACT"),
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/keep.jpg"})
        assert targets == {"/dup.jpg"}

    def test_ref_tier_passenger_excluded_from_aggressive_delete(self):
        """#536 — a Ref-tier passenger (action "" / KEEP / UNDATED) pulled into
        a group by the ungated, filename-based pair edge (same-stem RAW+JPG /
        HEIC+JPG, Live Photo) renders as the "—" passenger. It carries a real
        score and a group_id but match_confidence=None, so before this guard it
        slipped past the #517 ``!= "low"`` filter and a complementary ORIGINAL
        was aggressive-delete eligible (the observed DSC_0101 → "—" → delete).
        Only EXACT / REVIEW_DUPLICATE rows may be auto-deleted; both Ref-tier
        passengers here must be spared while the genuine duplicate is not."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/DSC_0101.nef", "g1", 0.92, action="UNDATED"),     # Ref winner (keeper)
            _Row("/DSC_0101.jpg", "g1", 0.71, action=""),            # "—" passenger (undecided)
            _Row("/IMG.heic", "g1", 0.65, action="UNDATED"),         # "—" passenger (undated)
            _Row("/real_dup.jpg", "g1", 0.40, action="REVIEW_DUPLICATE",
                 match_confidence="high"),                            # genuine duplicate
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/DSC_0101.nef"})
        # Complementary originals spared; only the asserted duplicate deleted.
        assert "/DSC_0101.jpg" not in targets
        assert "/IMG.heic" not in targets
        assert targets == {"/real_dup.jpg"}

    def test_unscored_and_isolated_excluded(self):
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/keep.jpg", "g1", 0.9, match_confidence="high"),
            _Row("/passenger.jpg", "g1", None, match_confidence="high"),  # score None
            _Row("/isolated.jpg", None, 0.5, match_confidence="high"),    # group None
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/keep.jpg"})
        assert targets == set()

    def test_burst_frames_never_delete_eligible(self):
        """GROUPING 7 — a same-moment burst is a keep-all stack. Its frames are
        "" / high, so none is aggressive-delete eligible; only the byte copy
        (EXACT / high, same sha as a frame) is. Master: the frames were
        REVIEW_DUPLICATE / high and the non-keepers all delete-eligible."""
        from datetime import datetime, timedelta
        from pathlib import Path

        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from scanner.dedup import classify
        from tests.test_dedup_hint_edges import _hr

        t0 = datetime(2024, 6, 12, 20, 38, 0)
        records = [
            _hr("/a/f0.jpg", "s0", "00000000ffffffff", t0),
            _hr("/a/f1.jpg", "s1", "00000001fffffffe", t0 + timedelta(seconds=2)),
            _hr("/a/f2.jpg", "s2", "00000003fffffffc", t0 + timedelta(seconds=4)),
            _hr("/z/copy.jpg", "s1", "00000001fffffffe", t0 + timedelta(seconds=2)),
        ]
        rows = classify(records, source_priority={"src_a": 0})
        scores = {"/a/f0.jpg": 0.9, "/a/f1.jpg": 0.5, "/a/f2.jpg": 0.4, "/z/copy.jpg": 0.3}
        for row in rows:
            row.score = scores[Path(row.source_path).as_posix()]
        keepers = top_score_path_per_group(rows)
        targets = non_keepers_for_aggressive_delete(rows, keepers=keepers)
        assert targets == {str(Path("/z/copy.jpg"))}

    def test_raw_keeper_does_not_demote_the_best_lossy_copy(self):
        """#824 — a RAW that merges in via the new exact-tier complementary
        edge can outscore the incumbent and take keepership. The lossy row it
        displaced must NOT become delete-eligible: it was protected only by
        being the keeper, and #536's allowlist does not cover it because it
        carries a real EXACT (a byte-identical sibling exists).

        Without the guard the delete set here is {"/p/A.JPG"} — measured, and
        the review-time "Keep best" then wrote decision='delete' onto
        that JPEG export."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/p/A.DNG", "g1", 0.95, action=""),          # RAW, new keeper
            _Row("/p/A.JPG", "g1", 0.50, action="EXACT"),     # was the keeper
            _Row("/p/A copy.JPG", "g1", 0.40, action=""),     # its SHA keeper
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/p/A.DNG"})
        assert targets == set(), (
            "a RAW keeper demoted the best lossy copy into the delete set"
        )

    def test_raw_keeper_still_deletes_a_duplicate_that_was_never_keeper(self):
        """The #824 guard is narrow: it spares only the row that WOULD have
        been keeper without the RAW. A genuine duplicate ranked below that row
        stays deletable — otherwise a RAW anywhere in a group would silently
        disable aggressive delete for the whole group."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/p/A.DNG", "g1", 0.95, action=""),           # RAW keeper
            _Row("/p/best.jpg", "g1", 0.70, action="EXACT"),   # displaced → spared
            _Row("/p/worse.jpg", "g1", 0.30, action="EXACT",
                 match_confidence="high"),                      # never keeper → deleted
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/p/A.DNG"})
        assert targets == {"/p/worse.jpg"}

    def test_all_lossy_group_still_deletes_the_exact_copy(self):
        """False-positive half of the #824 guard: with no RAW in the group,
        nothing extra is spared and the asserted duplicate is still deleted."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/p/A.JPG", "g1", 0.95, action=""),
            _Row("/p/A copy.JPG", "g1", 0.40, action="EXACT",
                 match_confidence="high"),
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/p/A.JPG"})
        assert targets == {"/p/A copy.JPG"}

    def test_tiff_keeper_counts_as_raw(self):
        """``scanner.media.get_file_type`` maps .tif/.tiff to ``raw`` even
        though ``LOSSY_EXTENSIONS`` also lists them, so the guard's extension
        set must include them — otherwise a TIFF keeper would demote its JPEG
        export exactly the way a DNG keeper did."""
        from core.services.auto_select import non_keepers_for_aggressive_delete
        rows = [
            _Row("/p/A.tiff", "g1", 0.95, action=""),
            _Row("/p/A.JPG", "g1", 0.50, action="EXACT"),
        ]
        targets = non_keepers_for_aggressive_delete(rows, keepers={"/p/A.tiff"})
        assert targets == set()


class TestConfidenceThreshold:
    """PR-3 — the confirm threshold, the #1047 aggressive half, and the
    keeper-lock removal. Pure functions only; no I/O."""

    def test_row_confidence_level_maps_action_and_confidence(self):
        """Catches: a level mapping that drops the medium tier (REVIEW_DUPLICATE
        read as high would let a pixels-differ near-duplicate be deleted as a
        copy, #1047) or that ranks a low row above its action."""
        from core.services.auto_select import row_confidence_level as level

        assert level(_Row("/a", "g", 0.5, "high", "EXACT")) == "high"
        assert level(_Row("/a", "g", 0.5, "high", "REVIEW_DUPLICATE")) == "medium"
        assert level(_Row("/a", "g", 0.5, "low", "REVIEW_DUPLICATE")) == "low"
        assert level(_Row("/a", "g", 0.5, "low", "UNDATED")) == "low"
        assert level(_Row("/a", "g", 0.5, None, "")) is None
        assert level(_Row("/a", "g", 0.5, None, "EXACT")) == "high"
        assert level(_Row("/a", "g", 0.5, "high", "")) == "high"

    def test_review_high_not_delete_eligible_when_threshold_high(self):
        """#1047 — at confirm-below "high", a REVIEW_DUPLICATE/high row (same
        pHash, pixels differ) is a near-duplicate, not a copy, so it must NOT be
        marked delete. The EXACT copy in the same group stays eligible.
        Flipped by PR-3 threshold; master deleted both."""
        from core.services.auto_select import non_keepers_for_aggressive_delete

        rows = [
            _Row("/p/keep.jpg", "g1", 0.9, "high", "EXACT"),
            _Row("/p/copy.jpg", "g1", 0.5, "high", "EXACT"),
            _Row("/p/near.jpg", "g1", 0.4, "high", "REVIEW_DUPLICATE"),
        ]
        targets = non_keepers_for_aggressive_delete(
            rows, keepers={"/p/keep.jpg"}, confirm_below="high"
        )
        assert "/p/near.jpg" not in targets
        assert "/p/copy.jpg" in targets

    def test_review_high_delete_eligible_when_threshold_medium(self):
        """#517 parity — at confirm-below "medium" the REVIEW_DUPLICATE/high
        row is admitted and deleted exactly as before PR-3."""
        from core.services.auto_select import non_keepers_for_aggressive_delete

        rows = [
            _Row("/p/keep.jpg", "g1", 0.9, "high", "EXACT"),
            _Row("/p/copy.jpg", "g1", 0.5, "high", "EXACT"),
            _Row("/p/near.jpg", "g1", 0.4, "high", "REVIEW_DUPLICATE"),
        ]
        targets = non_keepers_for_aggressive_delete(
            rows, keepers={"/p/keep.jpg"}, confirm_below="medium"
        )
        assert targets == {"/p/copy.jpg", "/p/near.jpg"}

    def test_low_row_never_eligible_at_either_threshold(self):
        """A low-confidence row is never a delete candidate, whichever threshold
        is set; a pHash-only match stays a manual decision (#517)."""
        from core.services.auto_select import non_keepers_for_aggressive_delete

        rows = [
            _Row("/p/keep.jpg", "g1", 0.9, "high", "EXACT"),
            _Row("/p/low.jpg", "g1", 0.4, "low", "REVIEW_DUPLICATE"),
        ]
        for threshold in ("high", "medium"):
            targets = non_keepers_for_aggressive_delete(
                rows, keepers={"/p/keep.jpg"}, confirm_below=threshold
            )
            assert "/p/low.jpg" not in targets, threshold

    def test_plan_auto_select_auto_stamps_no_keeper_in_a_below_threshold_group(self):
        """Catches: the keeper of an uncertain group is stamped KEEP anyway,
        which is the PR-3 bug (auto mode decides a group it cannot judge).
        g1 holds a REVIEW/high row so at "high" it gets no stamp; g2 is all EXACT
        and is stamped."""
        from core.services.auto_select import plan_auto_select

        rows = [
            _Row("/p/a1.jpg", "g1", 0.9, "high", "REVIEW_DUPLICATE"),
            _Row("/p/a2.jpg", "g1", 0.4, "high", "EXACT"),
            _Row("/p/b1.jpg", "g2", 0.8, "high", "EXACT"),
            _Row("/p/b2.jpg", "g2", 0.3, "high", "EXACT"),
        ]
        stamped, deletes = plan_auto_select(
            rows, aggressive=False, confirm_below="high"
        )
        assert stamped == {"/p/b1.jpg"}
        assert deletes == set()

    def test_plan_auto_select_aggressive_never_deletes_the_unstamped_keeper(self):
        """Catches: an unstamped keeper is treated as an ordinary non-keeper and
        deleted. Delete protection uses every group's top scorer, stamped or not,
        so the uncertain group's keeper survives while its EXACT copy is removed."""
        from core.services.auto_select import plan_auto_select

        rows = [
            _Row("/p/a1.jpg", "g1", 0.9, "high", "REVIEW_DUPLICATE"),
            _Row("/p/a2.jpg", "g1", 0.4, "high", "EXACT"),
        ]
        stamped, deletes = plan_auto_select(
            rows, aggressive=True, confirm_below="high"
        )
        assert "/p/a1.jpg" not in stamped
        assert "/p/a1.jpg" not in deletes
        assert deletes == {"/p/a2.jpg"}

    def test_plan_auto_select_aggressive_mixed_group_deletes_only_admitted_rows(self):
        """Catches: a below-threshold row (REVIEW/high at "high") is deleted
        just because its group has an admitted EXACT copy. The group needs a look,
        so it gets no stamp; only the admitted EXACT non-keeper is deleted."""
        from core.services.auto_select import plan_auto_select

        rows = [
            _Row("/p/keep.jpg", "g1", 0.9, "high", "EXACT"),
            _Row("/p/copy.jpg", "g1", 0.5, "high", "EXACT"),
            _Row("/p/near.jpg", "g1", 0.4, "high", "REVIEW_DUPLICATE"),
        ]
        stamped, deletes = plan_auto_select(
            rows, aggressive=True, confirm_below="high"
        )
        assert stamped == set()
        assert deletes == {"/p/copy.jpg"}

    def test_groups_needing_look_ignores_unrated_rows(self):
        """Catches: an unrated row (no level, e.g. a Ref-tier passenger) marks
        its whole group as needing a look. g2 has only unrated rows and must
        stay quiet; g1's REVIEW row counts at "high" but not at "medium"."""
        from core.services.auto_select import groups_needing_look

        rows = [
            _Row("/p/a1.jpg", "g1", 0.9, "high", "REVIEW_DUPLICATE"),
            _Row("/p/a2.jpg", "g1", 0.4, "high", "EXACT"),
            _Row("/p/b1.jpg", "g2", 0.5, None, ""),
        ]
        assert groups_needing_look(rows, "high") == {"g1"}
        assert groups_needing_look(rows, "medium") == set()

    def test_resolve_confirm_below_falls_back_to_high(self):
        """Catches: a junk or missing stored value widening the threshold. Only
        "high" and "medium" are accepted; anything else resolves to "high"."""
        from core.services.auto_select import resolve_confirm_below

        assert resolve_confirm_below(None) == "high"
        assert resolve_confirm_below("junk") == "high"
        assert resolve_confirm_below("low") == "high"
        assert resolve_confirm_below("medium") == "medium"

    def test_build_writes_without_lock_returns_no_lock_states(self):
        """Catches: the scan path still locking its keepers. PR-3 writes the
        KEEP stamp without a lock; lock_keepers=True keeps the best-copy lock."""
        from core.services.auto_select import build_auto_select_writes

        decisions, locks = build_auto_select_writes({"/a"}, lock_keepers=False)
        assert decisions == {"/a": ""}
        assert locks == {}
        _, locks_default = build_auto_select_writes({"/a"})
        assert locks_default == {"/a": True}


class TestRuleToggles:
    """PR-4a — the B3 / B4 / B8 rules narrow the aggressive delete set, and
    ``rule_trace`` names the rule behind each decision. Built on the same
    rows as the classes above; the default call keeps the legacy set."""

    @staticmethod
    def _scene():
        """A B4 group (RAW keeper, lossy EXACT displaced), a REVIEW group at
        high and medium, and an EXACT copy in its own group."""
        return [
            _Row("/p/keep.dng", "g1", 0.95, match_confidence="high", action="EXACT"),
            _Row("/p/lossy.jpg", "g1", 0.80, match_confidence="high", action="EXACT"),
            _Row("/p/rev_pair.jpg", "g2", 0.90, match_confidence="high",
                 action="REVIEW_DUPLICATE"),
            _Row("/p/rev_other.jpg", "g2", 0.50, match_confidence="high",
                 action="REVIEW_DUPLICATE"),
            _Row("/p/copy_keep.jpg", "g3", 0.90, match_confidence="high", action="EXACT"),
            _Row("/p/copy.jpg", "g3", 0.40, match_confidence="high", action="EXACT"),
        ]

    def test_function_defaults_are_legacy_rules(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import LEGACY_RULES

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        default = non_keepers_for_aggressive_delete(rows, keepers, confirm_below="medium")
        explicit = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium", rules=LEGACY_RULES
        )
        assert default == explicit

    def test_b3_off_spares_exact_rows(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import RuleToggles

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        rules = RuleToggles(b3=False, b4=True, b5=True, b7=True, b8=False)
        deleted = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium", rules=rules
        )
        assert "/p/copy.jpg" not in deleted
        assert "/p/rev_other.jpg" in deleted

    def test_b3_off_keeps_the_keeper_stamp(self):
        from core.services.auto_select import plan_auto_select
        from core.services.auto_select_rules import RuleToggles

        rows = self._scene()
        rules = RuleToggles(b3=False, b4=True, b5=True, b7=True, b8=True)
        stamped, _ = plan_auto_select(
            rows, aggressive=True, confirm_below="medium", rules=rules
        )
        assert "/p/copy_keep.jpg" in stamped

    def test_b4_off_drops_raw_displaced_protection(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import RuleToggles

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        on = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium",
            rules=RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=False),
        )
        off = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium",
            rules=RuleToggles(b3=True, b4=False, b5=True, b7=True, b8=False),
        )
        assert "/p/lossy.jpg" not in on
        assert "/p/lossy.jpg" in off

    def test_b8_on_excludes_review_at_medium(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import RuleToggles

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        deleted = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium",
            rules=RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=True),
        )
        assert "/p/rev_other.jpg" not in deleted
        assert "/p/copy.jpg" in deleted

    def test_b8_on_changes_nothing_at_high(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import RuleToggles

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        with_b8 = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="high",
            rules=RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=True),
        )
        without_b8 = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="high",
            rules=RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=False),
        )
        assert with_b8 == without_b8

    def test_b8_off_at_medium_equals_517_set(self):
        from core.services.auto_select import (
            non_keepers_for_aggressive_delete,
            top_score_path_per_group,
        )
        from core.services.auto_select_rules import LEGACY_RULES

        rows = self._scene()
        keepers = top_score_path_per_group(rows)
        legacy = non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium", rules=LEGACY_RULES
        )
        assert "/p/rev_other.jpg" in legacy
        assert legacy == non_keepers_for_aggressive_delete(
            rows, keepers, confirm_below="medium"
        )

    def test_rule_trace_attributes_rules(self):
        from core.services.auto_select import plan_auto_select, rule_trace
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = self._scene()
        stamped, _ = plan_auto_select(rows, aggressive=True, confirm_below="medium")
        trace = rule_trace(
            rows, stamped, aggressive=True, confirm_below="medium", rules=DEFAULT_RULES
        )
        assert trace["/p/copy.jpg"] == "B3:delete"
        assert trace["/p/rev_other.jpg"] == "B8:spared"
        assert trace["/p/lossy.jpg"] == "B4:spared"
        assert trace["/p/keep.dng"] == "B1:keep"

        high = rule_trace(
            rows, stamped, aggressive=True, confirm_below="high", rules=DEFAULT_RULES
        )
        # At high the REVIEW row is held back by the threshold, not by B8.
        assert "/p/rev_other.jpg" not in high

    def test_rule_trace_is_keep_only_when_not_aggressive(self):
        from core.services.auto_select import plan_auto_select, rule_trace
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = self._scene()
        stamped, deletes = plan_auto_select(rows, aggressive=False, confirm_below="medium")
        assert deletes == set()
        trace = rule_trace(
            rows, stamped, aggressive=False, confirm_below="medium", rules=DEFAULT_RULES
        )
        assert set(trace.values()) == {"B1:keep"}


def _live_row(path, group, score, *, action="", cid=None, confidence="high"):
    # Clips of one capture are copies of one file unless a test says otherwise.
    return _File(
        path, group, score, match_confidence=confidence, action=action,
        content_identifier=cid, source_hash=path[-4:],
    )


def _live_scene(*, video_cid="C1", still_cid="C1", keep_motion=True):
    """A capture: keeper still + deleted EXACT copy, each with a MOV beside it.

    ``/a`` holds the keeper, ``/b`` the copy. ``keep_motion=False`` drops the
    keeper's MOV, so the copy's MOV is the capture's only motion clip.
    """
    rows = [
        _live_row("/a/IMG_1.HEIC", "g1", 0.90, action="EXACT", cid="C1"),
        _live_row("/b/IMG_1.HEIC", "g1", 0.60, action="EXACT", cid=still_cid),
        _live_row("/b/IMG_1.MOV", "g1", None, cid=video_cid),
    ]
    if keep_motion:
        rows.append(_live_row("/a/IMG_1.MOV", "g1", None, cid="C1"))
    return rows


def _live_plan(rows, rules, *, aggressive=True):
    """Return ``(deletes, trace)`` for the aggressive pass at the high threshold."""
    from core.services.auto_select import (
        plan_auto_select,
        rule_trace,
    )

    stamped, deletes = plan_auto_select(
        rows, aggressive=aggressive, confirm_below="high", rules=rules
    )
    trace = rule_trace(
        rows, stamped, aggressive=aggressive, confirm_below="high", rules=rules
    )
    return deletes, trace


class TestLiveVideoRule:
    """PR-4b rule B6: a Live video follows its photo into aggressive delete.

    Each decision of the design (follower filter, motion guard, several
    stills) has its own test here, besides the cases the design lists.
    """

    def test_b6_video_follows_deleted_photo(self):
        """Catches: B6 leaving the copy's MOV as an orphan passenger in
        the copy folder, the case the rule exists to fix."""
        from core.services.auto_select_rules import DEFAULT_RULES

        deletes, trace = _live_plan(_live_scene(), DEFAULT_RULES)
        assert deletes == {"/b/IMG_1.HEIC", "/b/IMG_1.MOV"}
        assert trace["/b/IMG_1.MOV"] == "B6:delete"

    def test_b6_video_of_keeper_photo_stays(self):
        """Catches: B6 deleting the video of the photo that is kept."""
        from core.services.auto_select_rules import DEFAULT_RULES

        deletes, trace = _live_plan(_live_scene(), DEFAULT_RULES)
        assert "/a/IMG_1.MOV" not in deletes
        assert trace.get("/a/IMG_1.MOV") != "B6:delete"

    @pytest.mark.parametrize(
        ("video_cid", "still_cid"),
        [("C2", "C1"), (None, "C1"), ("C1", None)],
        ids=["cid-mismatch", "video-cid-missing", "still-cid-missing"],
    )
    def test_b6_cid_mismatch_or_missing_not_paired(self, video_cid, still_cid):
        """Catches: pairing by stem alone, which would delete a clip that
        belongs to a different capture."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene(video_cid=video_cid, still_cid=still_cid)
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/b/IMG_1.MOV" not in deletes

    def test_b6_off_is_today(self):
        """Catches: B6 changing the delete set when its toggle is off. RuleToggles
        built without b6 must equal the v1 set, so the copy's MOV stays."""
        from core.services.auto_select_rules import RuleToggles

        rules = RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=True)
        deletes, trace = _live_plan(_live_scene(), rules)
        assert deletes == {"/b/IMG_1.HEIC"}
        assert "B6:delete" not in trace.values()

    def test_b6_not_aggressive_no_change(self):
        """Catches: B6 adding deletes outside aggressive mode."""
        from core.services.auto_select_rules import DEFAULT_RULES

        deletes, trace = _live_plan(_live_scene(), DEFAULT_RULES, aggressive=False)
        assert deletes == set()
        assert "B6:delete" not in trace.values()

    def test_b6_renamed_video_follows_its_still(self):
        """Catches: reading the file name. A clip renamed on export is still
        the video of its capture (same ContentIdentifier) and sits beside the
        deleted copy, so it follows that copy; the keeper's clip stays."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows[2] = _live_row("/b/clip.MOV", "g1", None, cid="C1")
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/b/clip.MOV" in deletes
        assert "/a/IMG_1.MOV" not in deletes

    def test_b6_video_in_other_folder_not_paired(self):
        """Catches: pairing across folders. A copy's still must not pull in a
        clip that sits in a different directory."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows[2] = _live_row("/c/IMG_1.MOV", "g1", None, cid="C1")
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/c/IMG_1.MOV" not in deletes

    def test_b6_never_deletes_a_keeper_video(self):
        """Catches: B6 deleting a video that is itself the group keeper, even
        when its still is deleted. The keeper is scored, so it is never a
        follower."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = [
            _live_row("/b/IMG_1(1).MOV", "g1", 0.95, cid="C1"),
            _live_row("/b/IMG_1.HEIC", "g1", 0.60, action="EXACT", cid="C1"),
        ]
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/b/IMG_1(1).MOV" not in deletes

    def test_b6_photo_spared_by_threshold_keeps_video(self):
        """Catches: B6 following a photo the threshold already spared. A video
        follows only a photo that is itself in the delete set."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows[1] = _live_row(
            "/b/IMG_1.HEIC", "g1", 0.60, action="REVIEW_DUPLICATE", cid="C1"
        )
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/b/IMG_1.HEIC" not in deletes
        assert "/b/IMG_1.MOV" not in deletes

    def test_decision1_exact_video_follows_when_b3_on(self):
        """Decision 1: an EXACT byte-copy video follows its deleted photo while
        B3 is on, so a copy folder keeps no orphan clip."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows[2] = _live_row("/b/IMG_1.MOV", "g1", None, action="EXACT", cid="C1")
        deletes, trace = _live_plan(rows, DEFAULT_RULES)
        assert "/b/IMG_1.MOV" in deletes
        assert trace["/b/IMG_1.MOV"] == "B6:delete"

    def test_decision1_exact_video_spared_when_b3_off(self):
        """Decision 1: with B3 off an EXACT video is left alone. Its photo is
        deleted here (a REVIEW_DUPLICATE with B8 off, at the medium threshold),
        so only the EXACT-video clause keeps the MOV."""
        from core.services.auto_select import plan_auto_select
        from core.services.auto_select_rules import RuleToggles

        rules = RuleToggles(b3=False, b4=True, b5=True, b7=True, b8=False, b6=True)
        rows = [
            _live_row("/a/IMG_1.HEIC", "g1", 0.90, action="REVIEW_DUPLICATE", cid="C1"),
            _live_row("/b/IMG_1.HEIC", "g1", 0.60, action="REVIEW_DUPLICATE", cid="C1"),
            _live_row("/a/IMG_1.MOV", "g1", None, cid="C1"),
            _live_row("/b/IMG_1.MOV", "g1", None, action="EXACT", cid="C1"),
        ]
        _, deletes = plan_auto_select(
            rows, aggressive=True, confirm_below="medium", rules=rules
        )
        assert "/b/IMG_1.HEIC" in deletes
        assert "/b/IMG_1.MOV" not in deletes

    def test_decision3_video_follows_when_every_still_is_deleted(self):
        """Decision 3: two qualifying stills, both in the delete set, so the
        video follows. Requiring only one still to be deleted would miss this."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows.append(
            _live_row("/b/IMG_1.JPG", "g1", 0.55, action="EXACT", cid="C1")
        )
        deletes, trace = _live_plan(rows, DEFAULT_RULES)
        assert {"/b/IMG_1.HEIC", "/b/IMG_1.JPG", "/b/IMG_1.MOV"} <= deletes
        assert trace["/b/IMG_1.MOV"] == "B6:delete"

    def test_decision2_motion_guard_keeps_last_clip(self):
        """Decision 2: B6 never deletes a capture's last motion clip. With no
        other MOV in the capture, the copy's MOV stays."""
        from core.services.auto_select_rules import DEFAULT_RULES

        deletes, trace = _live_plan(
            _live_scene(keep_motion=False), DEFAULT_RULES
        )
        assert deletes == {"/b/IMG_1.HEIC"}
        assert "B6:delete" not in trace.values()

    def test_decision2_guard_keeps_one_of_two_candidate_clips(self):
        """Decision 2: two candidate MOVs of one capture, neither with a kept
        clip beside it. Exactly one follows and one survives as the clip."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = [
            _live_row("/a/IMG_1.HEIC", "g1", 0.90, action="EXACT", cid="C1"),
            _live_row("/b/IMG_1.HEIC", "g1", 0.60, action="EXACT", cid="C1"),
            _live_row("/b/IMG_1.MOV", "g1", None, cid="C1"),
            _live_row("/b/IMG_1(1).MOV", "g1", None, cid="C1"),
        ]
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        # "(" sorts before ".", so "/b/IMG_1(1).MOV" is dropped first. That
        # leaves "/b/IMG_1.MOV" as the follower, and "/b/IMG_1(1).MOV" survives.
        assert {"/b/IMG_1.MOV", "/b/IMG_1(1).MOV"} & deletes == {"/b/IMG_1.MOV"}
        assert "/b/IMG_1(1).MOV" not in deletes

    def test_b6_overrides_b8_spared_trace(self):
        """Catches: a B6 follower keeping its earlier B8:spared trace entry.
        A scored REVIEW_DUPLICATE video is spared by B8 when B6 is off. With
        B6 on, the same video follows its deleted photo, and the trace must
        say so."""
        from core.services.auto_select import plan_auto_select, rule_trace
        from core.services.auto_select_rules import RuleToggles

        rows = [
            _live_row("/a/IMG_1.HEIC", "g1", 0.90, action="EXACT", cid="C1"),
            _live_row("/b/IMG_1.HEIC", "g1", 0.60, action="EXACT", cid="C1"),
            _live_row("/a/IMG_1.MOV", "g1", None, cid="C1"),
            _live_row("/b/IMG_1(1).MOV", "g1", 0.50, action="REVIEW_DUPLICATE", cid="C1"),
        ]
        off = RuleToggles(b3=True, b4=True, b5=True, b7=True, b8=True, b6=False)
        stamped_off, _ = plan_auto_select(
            rows, aggressive=True, confirm_below="medium", rules=off
        )
        trace_off = rule_trace(
            rows, stamped_off, aggressive=True, confirm_below="medium", rules=off
        )
        assert trace_off["/b/IMG_1(1).MOV"] == "B8:spared"

        from core.services.auto_select_rules import DEFAULT_RULES

        stamped, deletes = plan_auto_select(
            rows, aggressive=True, confirm_below="medium", rules=DEFAULT_RULES
        )
        trace = rule_trace(
            rows, stamped, aggressive=True, confirm_below="medium", rules=DEFAULT_RULES
        )
        assert "/b/IMG_1(1).MOV" in deletes
        assert trace["/b/IMG_1(1).MOV"] == "B6:delete"

    def test_decision3_video_spared_when_one_still_is_kept(self):
        """Decision 3: a video with two qualifying stills follows only when
        EVERY still is in the delete set. A kept JPG beside the deleted HEIC
        keeps the video."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows.append(
            _live_row("/b/IMG_1.JPG", "g1", 0.55, action="REVIEW_DUPLICATE", cid="C1")
        )
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert "/b/IMG_1.HEIC" in deletes
        assert "/b/IMG_1.JPG" not in deletes
        assert "/b/IMG_1.MOV" not in deletes


    @pytest.mark.parametrize("files", [
        pytest.param({  # the score keeps the copy, and the scan's original has another clip
            "/a/p.heic": (0.5, "", "photo", "live"), "/a/p.mov": (None, "", "longer clip", "live"),
            "/b/p.heic": (0.9, "EXACT", "photo", "live"), "/b/p.mov": (None, "", "clip", "live"),
        }, id="the original has another clip"),
        pytest.param({  # neither is like the kept file; the one without a clip proves nothing
            "/a/p.heic": (0.9, "", "photo", "live"),
            "/b/p.heic": (0.6, "EXACT", "darker photo", "live"),
            "/c/p.heic": (0.5, "EXACT", "darker photo", "live"), "/c/p.mov": (None, "", "clip", "live"),
        }, id="of two unproven ones only the second has a clip"),
        pytest.param({  # another picture with the same clip, so its photo is in another group
            "/a/p.heic": (0.9, "", "photo", "live"), "/b/p.heic": (0.5, "EXACT", "photo", "live"),
            "/b/p.mov": (None, "", "clip", "live", None),
        }, id="the clip is in no group"),
    ])
    def test_no_photo_is_parted_from_its_only_clip(self, files):
        """Catches: a photo goes because its picture stays, and its clip has no photo left."""
        from core.services.auto_select import doubt_unproven_copies
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = [
            _File(path, *(group or ["g1"]), score, action=action, source_hash=content, content_identifier=live, match_confidence="high",
                  duplicate_of="/a/p.heic" if action else None)
            for path, (score, action, content, live, *group) in files.items()
        ]
        doubted = doubt_unproven_copies(rows, confirm_below="high", rules=DEFAULT_RULES)
        deletes, _ = _live_plan(rows, DEFAULT_RULES)
        assert not {path for path in deletes if path.endswith("heic")}
        assert doubted, "nobody is asked to look"

    @pytest.mark.parametrize("may_go", [False, True], ids=["default", "similar photos may go"])
    def test_a_clip_stays_with_the_photo_that_stays(self, may_go):
        """Catches: two pairs by name, and the photo of one and the clip of the other go.
        That a similar photo may go says nothing about another film beside it."""
        from core.services.auto_select import doubt_unproven_copies, plan_auto_select
        from core.services.auto_select_rules import DEFAULT_RULES

        def row(path, group, score, action, content):
            return _File(path, group, score, action=action, source_hash=content, match_confidence="high")

        given = {
            "confirm_below": "medium" if may_go else "high",
            "rules": replace(DEFAULT_RULES, b8=not may_go),
        }
        equal = [
            row("/a/p.jpg", "g1", 0.9, "", "photo"), row("/b/p.jpg", "g1", 0.5, "EXACT", "photo"),
            row("/b/p.mov", "g2", 0.4, "", "clip"), row("/a/p.mov", "g2", 0.3, "EXACT", "clip"),
        ]
        doubted = doubt_unproven_copies(equal, **given)
        assert doubted == {"/a/p.mov"}
        assert plan_auto_select(equal, aggressive=True, doubted=doubted, **given)[1] == {"/b/p.jpg"}
        # The same when the scan calls the clip of the kept photo the original.
        equal[2].action, equal[3].action, equal[3].match_confidence = "EXACT", "", None
        doubted = doubt_unproven_copies(equal, **given)
        assert plan_auto_select(equal, aggressive=True, doubted=doubted, **given)[1] == {"/b/p.jpg"}
        film = row("/b/p.mov", None, None, "", "another film")
        for action in ("EXACT", "REVIEW_DUPLICATE") if may_go else ("EXACT",):
            other = [equal[0], row("/b/p.jpg", "g1", 0.5, action, "photo"), film]
            doubted = doubt_unproven_copies(other, **given)
            assert doubted == {"/b/p.jpg"}
            assert plan_auto_select(other, aggressive=True, doubted=doubted, **given)[1] == set()

    def test_a_clip_goes_only_when_the_same_clip_stays(self):
        """Catches: the photo of a copy goes and takes a clip with it that plays
        something else than the clip that stays."""
        from core.services.auto_select_rules import DEFAULT_RULES

        rows = _live_scene()
        rows[2].source_hash = "another clip"
        deletes, trace = _live_plan(rows, DEFAULT_RULES)
        assert deletes == {"/b/IMG_1.HEIC"}
        assert trace.get("/b/IMG_1.MOV") != "B6:delete"
        # Same sound and picture, the time told in UTC: the same clip.
        for row in rows:
            row.picture_digest = Fingerprint(b"clip", frozenset()) if row.source_path.endswith("MOV") else None
        rows[2].shot_date = "2024-01-01T02:00:00"
        assert "/b/IMG_1.MOV" in _live_plan(rows, DEFAULT_RULES)[0]
        # The clip that stays was stripped of the place.
        for row in rows:
            if row.source_path == "/b/IMG_1.MOV":
                row.picture_digest = Fingerprint(b"clip", frozenset({("lat", 25.0), ("lon", 121.5)}))
        assert "/b/IMG_1.MOV" not in _live_plan(rows, DEFAULT_RULES)[0]


@dataclass
class _File(_Row):
    """A row with what the scan knows about the file itself."""

    source_hash: str = ""
    picture_digest: Any = None  # bytes stand for a fingerprint without a date or place
    shot_date: str | None = "2024-01-01T10:00:00"
    file_size_bytes: int | None = 1_000_000
    pixel_width: int | None = None
    pixel_height: int | None = None
    gps_present: int = 0
    exif_tag_count: int | None = 3
    duplicate_of: str | None = None
    reason: str = ""
    hamming_distance: int | None = None
    other_shot: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.picture_digest, bytes):
            self.picture_digest = Fingerprint(self.picture_digest, frozenset())


class TestUnprovenCopies:
    """The scan calls a file an exact copy after comparing small grey pictures. Only
    the same picture data may be marked. Every "stays" case was a file the scan of a
    real library marked, or would have."""

    def _plan(self, *rows: _File, level: str = "medium", **rules: bool) -> tuple[int, set[str], set[str]]:
        from core.services.auto_select import doubt_unproven_copies, groups_needing_look, plan_auto_select
        from core.services.auto_select_rules import DEFAULT_RULES

        given = {"confirm_below": level, "rules": replace(DEFAULT_RULES, **rules)}
        doubted = doubt_unproven_copies(rows, **given)
        self.stamped, deletes = plan_auto_select(rows, aggressive=True, doubted=doubted, **given)
        return len(doubted), deletes, groups_needing_look(rows, level)

    def _pair(self, **copy) -> list[_File]:
        same = {"match_confidence": "high", "picture_digest": b"same"}
        return [
            _File("/kept.jpg", "g1", 0.9, source_hash="k", **same),
            _File("/copy.jpg", "g1", 0.5, **{"action": "EXACT", "source_hash": "c", **same, **copy}),
        ]

    @pytest.mark.parametrize("copy", [
        {},
        {"shot_date": None},
        {"source_hash": "k", "picture_digest": None, "shot_date": "2020-01-01T00:00:00", "exif_tag_count": None},
    ], ids=["only metadata differs", "without a date", "same bytes"])
    def test_a_proven_copy_goes(self, copy):
        assert self._plan(*self._pair(**copy)) == (0, {"/copy.jpg"}, set())

    @pytest.mark.parametrize("copy", [
        {"picture_digest": b"other"},
        {"picture_digest": None},
        {"shot_date": "2024-01-01T18:00:00"},
        {"gps_present": 1},
        {"file_size_bytes": 9_000_000},
        {"exif_tag_count": None},
        {"picture_digest": Fingerprint(b"same", frozenset({("text", "Taipei")}))},
    ], ids=["other colours or quality", "damaged", "another time", "the only place", "holds more", "metadata not read",
            "a fact the kept one lacks"])
    def test_anything_else_stays_and_asks_for_a_look(self, copy):
        """The better file is still suggested: it carries the stamp."""
        assert self._plan(*self._pair(**copy)) == (1, set(), {"g1"})
        assert self.stamped == {"/kept.jpg"}

    def test_no_file_is_suggested_when_a_similar_one_is_uncertain_too(self):
        kept, copy = self._pair(picture_digest=b"other")
        similar = _File("/similar.jpg", "g1", 0.4, action="REVIEW_DUPLICATE", match_confidence="low")
        self._plan(kept, copy, similar)
        assert self.stamped == set()

    def test_what_the_kept_file_holds_more_does_not_matter(self):
        kept, copy = self._pair()
        kept.picture_digest = Fingerprint(b"same", frozenset({("text", "Taipei")}))
        assert self._plan(kept, copy)[1] == {"/copy.jpg"}

    def test_it_goes_only_when_the_user_lets_similar_photos_go(self):
        """B8 off at Medium marks similar photos. At High it does not, so an unproven
        copy must not slip through as an exact one."""
        assert self._plan(*self._pair(picture_digest=b"other"), b8=False)[1] == {"/copy.jpg"}
        assert self._plan(*self._pair(picture_digest=b"other"), b8=False, level="high")[1] == set()

    def test_of_two_equal_copies_that_differ_from_the_kept_file_one_stays(self):
        """Catches: both go, though nothing kept is their picture; or both stay, though
        they are one file twice."""
        first, second = self._pair(picture_digest=b"other")
        third = _File("/third.jpg", "g1", 0.4, action="EXACT", match_confidence="high", picture_digest=b"other")
        assert self._plan(first, second, third) == (1, {"/third.jpg"}, {"g1"})

    def test_a_chain_of_unproven_copies_keeps_the_file_that_proves(self):
        """The better of two equal copies has no date, the other one has: the date stays."""
        first, second = self._pair(picture_digest=b"other", shot_date=None)
        third = _File(
            "/third.jpg", "g1", 0.4, action="EXACT", match_confidence="high", picture_digest=b"other",
        )
        assert third.shot_date and second.score > third.score
        assert self._plan(first, second, third)[1] == {second.source_path}

    @pytest.mark.parametrize(("fingerprint", "look"), [(b"same", set()), (b"other", {"g1"})])
    def test_a_kept_copy_that_differs_from_its_original_asks_for_a_look(self, fingerprint, look):
        """Catches: the group counts as settled, while two different files stay in it."""
        copy, original = self._pair(action="", picture_digest=fingerprint)
        copy.action, copy.duplicate_of = "EXACT", original.source_path
        _, deletes, needs_look = self._plan(copy, original)
        assert needs_look == look
        assert deletes == (set() if look else {original.source_path})

    def test_a_twin_that_stays_but_is_no_keeper_counts(self):
        """The copy belongs to the second picture of the group, which stays too."""
        first, second = self._pair(picture_digest=b"other")
        original = _File("/original.jpg", "g1", 0.6, action="REVIEW_DUPLICATE", match_confidence="high", picture_digest=b"other")
        assert self._plan(first, second, original)[:2] == (0, {"/copy.jpg"})


def _held(*facts: tuple, content: bytes = b"same") -> Fingerprint:
    return Fingerprint(content, frozenset(facts))


STARS, WORDS, LABEL = ("rating", "5"), ("words", "a day out"), ("label", "red")


class TestTheFileWithTheStarsStays:
    """Two files of one picture, and the lower ranked one holds the rating. Both used to
    stay, and the user had to settle a group of two equal files."""

    def _pair(self, first: Any = b"same", second: Any = b"same", **changes) -> list[_File]:
        known = {"match_confidence": "high", "action": "EXACT"}
        return [
            _File("/first.jpg", "g1", 0.9, source_hash="f", picture_digest=first),
            _File("/second.jpg", "g1", 0.5, **{**known, "source_hash": "s", "picture_digest": second, **changes}),
        ]

    def _deleted(self, *rows: _File) -> set[str]:
        """What a scan marks, in the order in which it does things."""
        from core.services.auto_select import (
            doubt_unproven_copies, plan_auto_select, prefer_the_fuller_copy,
        )
        from core.services.auto_select_rules import DEFAULT_RULES

        prefer_the_fuller_copy(rows)
        given = {"confirm_below": "high", "rules": DEFAULT_RULES}
        doubted = doubt_unproven_copies(rows, **given)
        return plan_auto_select(rows, aggressive=True, doubted=doubted, **given)[1]

    @pytest.mark.parametrize("fact", [
        STARS, WORDS, LABEL, ("keyword", "sea"), ("person", "A"), ("face", "A 0.1 0.2"), ("creator", "B"), ("rights", "C"),
    ])
    def test_the_file_without_it_goes(self, fact):
        date = ("date", 1.0)
        assert self._deleted(*self._pair(_held(date), _held(date, fact))) == {"/first.jpg"}

    @pytest.mark.parametrize(("first", "second", "changes"), [
        (_held(WORDS), _held(STARS), {}),
        (_held(("date", 1.0)), _held(STARS), {}),
        (_held(("text", "Taipei")), _held(STARS), {}),
        (_held(), _held(STARS, content=b"other"), {}),
        (_held(), None, {}),
        (_held(), _held(STARS), {"shot_date": None}),
        (_held(), _held(STARS), {"file_size_bytes": 900_000}),
    ], ids=["each holds something", "only the first has the date", "only the first has the place",
            "other pixels", "unreadable", "no capture time", "the first is much larger"])
    def test_when_something_would_be_lost_both_stay(self, first, second, changes):
        rows = self._pair(first, second, **changes)
        assert self._deleted(*rows) == set()
        assert top_score_path_per_group(rows) == {"/first.jpg"}

    @pytest.mark.parametrize("facts", [[("lat", 25.0), ("lon", 121.0)], [("date", 87.0)], [("note", "chapters")]])
    def test_a_date_or_a_place_counts_like_a_text(self, facts):
        """Catches: the original video stays only as a question beside its copy, because a tool
        gave the copy new dates in its header and a higher score."""
        date = ("date", 1.0)
        assert self._deleted(*self._pair(_held(date), _held(date, *facts))) == {"/first.jpg"}

    def test_a_date_or_a_place_that_was_only_rewritten_changes_nothing(self):
        """The score decides between two files that hold the same."""
        rows = self._pair(_held(("date", 1.0), ("lat", 25.0)), _held(("date", 28801.0), ("lat", 25.0003)))
        assert self._deleted(*rows) == {"/second.jpg"}
        assert [row.score for row in rows] == [0.9, 0.5]

    def test_of_several_the_one_that_holds_most_stays(self):
        """The one with the stars is held by the one with the stars and the words."""
        first, stars = self._pair(_held(), _held(STARS))
        both = replace(stars, source_path="/both.jpg", source_hash="b", score=0.4, picture_digest=_held(STARS, WORDS))
        again = replace(both, source_path="/again.jpg", score=0.3)
        assert self._deleted(first, stars, both, again) == {"/first.jpg", "/second.jpg", "/again.jpg"}

    def test_of_two_with_texts_of_their_own_the_better_one_leads(self):
        """Both hold all of the first one, neither all of the other: only the first one goes."""
        first, stars = self._pair(_held(), _held(STARS))
        words = replace(stars, source_path="/words.jpg", source_hash="w", score=0.4, picture_digest=_held(WORDS))
        assert self._deleted(first, stars, words) == {"/first.jpg"}
        assert top_score_path_per_group([first, stars, words]) == {"/second.jpg"}

    def test_another_picture_keeps_its_place(self):
        """Catches: a rating lifts a worse file above another version of the photo, also
        when that one has the very same score as the file whose place is taken."""
        first, second = self._pair(_held(), _held(STARS))
        edited = _File("/edited.jpg", "g1", first.score, picture_digest=b"edited")
        worse = replace(edited, source_path="/worse.jpg", score=0.7, picture_digest=b"worse")
        rows = [first, second, edited, worse]
        self._deleted(*rows)
        assert [row.source_path for row in sorted(rows, key=lambda row: (-row.score, row.source_path))] == [
            "/edited.jpg", "/second.jpg", "/first.jpg", "/worse.jpg",
        ]
        assert max(row.score for row in rows) == pytest.approx(0.9)

    def test_each_picture_of_a_burst_is_judged_alone(self):
        """The rating moves the pick of its own picture, and the other one stays whole."""
        first, second = self._pair(_held(), _held(STARS))
        first.content_group_id = second.content_group_id = "c1"
        frame = _File("/frame.jpg", "g1", 0.95, content_group_id="c2", picture_digest=b"frame")
        assert self._deleted(first, second, frame) == {"/first.jpg"}
        assert top_score_path_per_group([first, second, frame]) == {"/frame.jpg"}

    def test_the_copy_and_the_original_change_places(self):
        """Catches: "Keep best" offers nothing, because the file that goes counts as the
        original; or it offers the kept file."""
        from core.services.auto_select import best_copy_plan

        first, second = self._pair(_held(), _held(STARS), duplicate_of="/first.jpg")
        third = _File("/third.jpg", "g1", 0.4, action="EXACT", picture_digest=b"other", duplicate_of="/first.jpg")
        self._deleted(first, second, third)
        assert (first.action, first.duplicate_of) == ("EXACT", "/second.jpg")
        assert (second.action, second.duplicate_of) == ("", None)
        assert third.duplicate_of == "/second.jpg"
        for row in (first, second):
            row.file_path = row.source_path
        assert best_copy_plan([first, second]) == ({"/second.jpg"}, {"/first.jpg"})

    def test_it_goes_also_from_a_group_that_needs_a_look(self):
        """As every proven copy does. An original would stay for the comparison."""
        similar = _File("/similar.jpg", "g1", 0.3, action="REVIEW_DUPLICATE", match_confidence="low")
        assert self._deleted(*self._pair(_held(), _held(STARS)), similar) == {"/first.jpg"}

    @pytest.mark.parametrize("copy", [{}, {"shot_date": None}], ids=["dated copy", "no date at all"])
    def test_an_original_without_a_date_stays(self, copy):
        """R-SCAN-14: it goes only for the same bytes. The dated file must not be called
        undated in its place."""
        first, second = self._pair(_held(), _held(STARS), **copy)
        first.shot_date, first.action = None, "UNDATED"
        assert self._deleted(first, second) == set()
        assert (first.action, second.action) == ("UNDATED", "EXACT")

    def test_a_similar_photo_does_not_become_the_copy(self):
        """Catches: with exact copies spared and similar photos let go, the scan marks the
        file with the stars, as it took over the word "similar"."""
        from core.services.auto_select import plan_auto_select, prefer_the_fuller_copy
        from core.services.auto_select_rules import DEFAULT_RULES

        first, second = self._pair(_held(), _held(STARS))
        first.action, first.match_confidence = "REVIEW_DUPLICATE", "high"
        rows = [_File("/other.jpg", "g1", 0.95, picture_digest=b"other"), first, second]
        prefer_the_fuller_copy(rows)
        rules = replace(DEFAULT_RULES, b3=False, b8=False)
        assert plan_auto_select(rows, aggressive=True, confirm_below="medium", rules=rules)[1] == {"/first.jpg"}

    def test_many_small_steps_are_no_way_around_the_size(self):
        """Each is at most 4 KB smaller than the one before, the last one 7 KB smaller."""
        first, stars = self._pair(_held(), _held(STARS), file_size_bytes=996_500)
        both = replace(stars, source_path="/both.jpg", score=0.4, picture_digest=_held(STARS, WORDS), file_size_bytes=993_000)
        self._deleted(first, stars, both)
        assert top_score_path_per_group([first, stars, both]) == {"/second.jpg"}

    def test_a_file_named_as_raw_does_not_give_way_to_a_jpeg(self):
        """Its place protects the best JPEG of the group (R-SCAN-8)."""
        first, second = self._pair(_held(), _held(STARS))
        first.source_path = "/first.dng"
        assert self._deleted(first, second) == set()
        assert top_score_path_per_group([first, second]) == {"/first.dng"}

    def test_a_raw_file_and_its_jpeg_both_stay(self):
        raw, copy = self._pair(_held(content=b"raw"), _held(STARS, content=b"raw"))
        raw.source_path, copy.source_path = "/first.dng", "/second.dng"
        jpeg = _File("/first.jpg", "g1", 0.6, picture_digest=b"jpeg")
        assert self._deleted(raw, copy, jpeg) == {"/first.dng"}

    def test_the_clip_of_a_third_photo_counts_too(self):
        """Catches: the photo in the middle goes, and its clip is left alone in its folder. It
        stays, and so do the stars."""
        live = {"content_identifier": "live"}
        first, stars = self._pair(_held(), _held(STARS))
        middle = _File("/o/p.heic", "g1", 0.7, source_hash="o", picture_digest=_held(), **live)
        clip = _File("/o/p.mov", "g1", None, source_hash="c", picture_digest=b"clip", **live)
        first.action, first.match_confidence = "EXACT", "high"
        first.duplicate_of = stars.duplicate_of = middle.source_path
        assert self._deleted(first, stars, middle, clip) == {"/first.jpg"}
        assert top_score_path_per_group([first, stars, middle]) == {"/o/p.heic"}
        assert stars.match_confidence == "low"

    @pytest.mark.parametrize(("clip", "gone"), [
        (b"clip", {"/a/p.heic", "/a/p.mov"}), (b"other", set()), (None, set()),
    ], ids=["same clip beside it", "another clip", "no clip"])
    def test_a_live_photo_goes_only_with_its_clip(self, clip, gone):
        """Catches: the clip is left alone in its folder, its photo gone."""
        known = {"match_confidence": "high", "action": "EXACT", "content_identifier": "live"}
        rows = [
            _File("/a/p.heic", "g1", 0.9, source_hash="1", content_identifier="live", picture_digest=_held()),
            _File("/a/p.mov", "g1", None, source_hash="2", content_identifier="live", picture_digest=b"clip"),
            _File("/b/p.heic", "g1", 0.5, source_hash="3", picture_digest=_held(STARS), **known),
        ]
        if clip:
            rows.append(_File("/b/p.mov", "g1", None, source_hash="4", picture_digest=clip, **known))
        assert self._deleted(*rows) == gone

    def test_the_photo_whose_clip_holds_more_stays(self):
        """Catches: two equal photos, and the clip with a title goes or stays without need
        beside a plain one."""
        live = {"match_confidence": "high", "content_identifier": "live"}
        rows = [
            _File("/a/p.jpg", "g1", 0.9, source_hash="p", picture_digest=_held(), **live),
            _File("/a/p.mov", "g1", None, source_hash="1", picture_digest=_held(content=b"clip"), **live),
            _File("/b/p.jpg", "g1", 0.9, action="EXACT", source_hash="p", picture_digest=_held(), **live),
            _File("/b/p.mov", "g1", None, source_hash="2", picture_digest=_held(WORDS, content=b"clip"), **live),
        ]
        assert self._deleted(*rows) == {"/a/p.jpg", "/a/p.mov"}


class TestReducedCopyCandidates:
    """Which files are worth decoding. Every "not" case is a file whose loss the
    comparison of the two pictures could not see."""

    LARGE = {"pixel_width": 4000, "pixel_height": 3000, "file_size_bytes": 3_000_000, "picture_digest": b"large"}
    SMALL = {"pixel_width": 1280, "pixel_height": 960, "file_size_bytes": 200_000, "picture_digest": b"small"}

    def _pairs(self, copy: dict, kept: dict, *more: _File, names=("/copy.jpg", "/kept.jpg")) -> list[tuple[str, str]]:
        from core.services.auto_select import reduced_copy_candidates

        rows = [
            _File(names[0], "g1", 0.2, **{**self.SMALL, "action": "REVIEW_DUPLICATE", "shot_date": None, **copy}),
            _File(names[1], "g1", 0.9, **{**self.LARGE, "action": "", **kept}),
            *more,
        ]
        return [(a.source_path, b.source_path) for a, b in reduced_copy_candidates(rows[::-1])]

    def test_an_undated_smaller_file_beside_a_dated_larger_one(self):
        assert self._pairs({}, {}) == [("/copy.jpg", "/kept.jpg")]

    def test_a_larger_file_of_another_shot_of_the_burst_proves_nothing(self):
        """Catches: the only file of one shot is marked because the next shot is larger."""
        assert self._pairs({"content_group_id": "p1"}, {"content_group_id": "p2"}) == []
        assert self._pairs({"content_group_id": "p1"}, {"content_group_id": "p1"}) != []

    @pytest.mark.parametrize(("copy", "kept"), [
        ({"shot_date": "2024-01-01T10:00:00"}, {}),
        ({}, {"shot_date": None}),
        ({"pixel_width": 4000, "pixel_height": 3000}, {}),
        ({"file_size_bytes": 3_000_001}, {}),
        ({"pixel_width": None}, {}),
        ({"file_size_bytes": None}, {}),
        ({"action": ""}, {}),
        ({"action": "EXACT"}, {}),
        ({"picture_digest": Fingerprint(b"small", frozenset({("rating", 5.0)}))}, {}),
        ({"picture_digest": None}, {}),
        ({}, {"picture_digest": None}),
    ], ids=["copy dated", "kept undated", "as many pixels", "more bytes", "unknown size", "unknown bytes",
            "an original", "already exact", "a rating of its own", "what it says cannot be read",
            "what the kept file says cannot be read"])
    def test_not_worth_a_look(self, copy, kept):
        assert self._pairs(copy, kept) == []

    @pytest.mark.parametrize("names", [("/copy.mp4", "/kept.jpg"), ("/copy.dng", "/kept.jpg"), ("/copy.jpg", "/kept.dng")])
    def test_videos_and_raw_files_are_left_alone(self, names):
        assert self._pairs({}, {}, names=names) == []

    def test_a_photo_with_its_own_live_video_is_left_alone(self):
        clip = _File("/copy.mov", "g1", None, action="", content_identifier="live")
        assert self._pairs({"content_identifier": "live"}, {}, clip) == []

    def test_only_a_file_that_stays_counts(self):
        """Compared with a file that is deleted too, both would be gone."""
        goes = _File("/large-but-goes.jpg", "g1", 0.5, action="EXACT", **{**self.LARGE, "pixel_width": 5000})
        assert self._pairs({}, {}, goes) == [("/copy.jpg", "/kept.jpg")]
        assert self._pairs({}, {"pixel_width": 1000, "pixel_height": 900}, goes) == []

    def test_in_a_burst_the_copy_is_compared_with_its_own_frame(self):
        other = _File("/a-other-frame.jpg", "g1", 0.95, action="", content_group_id="c2", **self.LARGE)
        assert self._pairs({"content_group_id": "c1"}, {"content_group_id": "c1"}, other) == [("/copy.jpg", "/kept.jpg")]


class TestIdenticalToKeeper:
    """The scan calls one file of a picture its original, the score keeps a
    copy of it. Without this rule both files stay and the user has to settle a
    group of two equal files. Every "stays" case is a photo that would be lost."""

    KEPT = {"match_confidence": "high", "action": "EXACT", "source_hash": "k", "picture_digest": b"same"}

    def _deleted(self, *rows: _File, confirm_below: str = "medium", **rules: bool) -> set[str]:
        from core.services.auto_select import plan_auto_select
        from core.services.auto_select_rules import DEFAULT_RULES

        _, deletes = plan_auto_select(
            rows, aggressive=True, confirm_below=confirm_below, rules=replace(DEFAULT_RULES, **rules)
        )
        return deletes

    def _kept(self, path: str = "/copy.jpg", **changes) -> _File:
        return _File(path, "g1", 0.9, **{**self.KEPT, **changes})

    def _original(self, **changes) -> _File:
        return _File("/original.jpg", "g1", 0.5, **{"source_hash": "o", "picture_digest": b"same", **changes})

    def test_the_original_goes_when_the_kept_copy_is_the_same_picture(self):
        assert self._deleted(self._kept(), self._original()) == {"/original.jpg"}

    @pytest.mark.parametrize("level", ["high", "medium"])
    def test_same_bytes_need_no_date_and_no_fingerprint(self, level):
        """Two copies of one video, or of an undated picture."""
        kept = self._kept("/copy.mp4", picture_digest=None, shot_date=None)
        same = self._original(source_hash="k", picture_digest=None, shot_date=None, action="UNDATED")
        assert self._deleted(kept, same, confirm_below=level) == {"/original.jpg"}

    @pytest.mark.parametrize("changes", [
        {"picture_digest": b"other"},
        {"picture_digest": None},
        {"shot_date": "2024-01-01T10:00:01"},
        {"shot_date": None},
        {"file_size_bytes": 1_000_000 + 4097},
        {"file_size_bytes": None},
    ], ids=["other pixels", "unknown pixels", "other time", "no time", "holds more", "unknown size"])
    def test_any_doubt_keeps_it(self, changes):
        assert self._deleted(self._kept(), self._original(**changes)) == set()

    def test_two_files_without_a_fingerprint_or_date_are_not_equal(self):
        """Unknown compared with unknown is no evidence."""
        blank = {"picture_digest": None, "shot_date": None, "source_hash": ""}
        assert self._deleted(self._kept(**blank), self._original(**blank)) == set()
        dateless = {"shot_date": None}
        assert self._deleted(self._kept(**dateless), self._original(**dateless)) == set()

    def test_it_must_match_the_file_that_stays(self):
        """Matching another copy that is itself deleted would lose the picture."""
        going = _File("/going.jpg", "g1", 0.7, action="EXACT", match_confidence="high", picture_digest=b"other")
        assert self._deleted(self._kept(), going, self._original(picture_digest=b"other")) == {"/going.jpg"}

    def test_a_match_in_another_group_does_not_count(self):
        elsewhere = _File("/elsewhere.jpg", "g2", 0.5, picture_digest=b"same")
        beside = _File("/beside.jpg", "g2", 0.9, picture_digest=b"other")
        assert self._deleted(self._kept(), elsewhere, beside) == set()

    def test_each_picture_of_a_burst_is_matched_with_its_own_keeper(self):
        frames = [
            _File("/f1.jpg", "g1", 0.9, content_group_id="p1", picture_digest=b"1"),
            _File("/f2 copy.jpg", "g1", 0.8, content_group_id="p2", picture_digest=b"2", action="EXACT"),
            _File("/f2.jpg", "g1", 0.6, content_group_id="p2", picture_digest=b"2"),
            _File("/f3.jpg", "g1", 0.7, content_group_id="p3", picture_digest=b"3"),
        ]
        assert self._deleted(*frames) == {"/f2.jpg"}

    def test_a_group_that_needs_a_look_keeps_its_original(self):
        """The review compares every other file with the original."""
        near = _File("/near.jpg", "g1", 0.4, action="REVIEW_DUPLICATE", match_confidence="high")
        assert self._deleted(self._kept(), self._original(), near, confirm_below="high") == set()
        assert self._deleted(self._kept(), self._original(), near) == {"/original.jpg"}

    def test_a_live_video_stays_beside_its_photo(self):
        """Only the Live Photo rule may part them."""
        kept = self._kept("/backup/IMG_1.MOV", content_identifier="C1")
        still = _File("/roll/IMG_1.HEIC", "g1", 0.6, content_identifier="C1")
        video = _File("/roll/IMG_1.MOV", "g1", 0.5, content_identifier="C1", source_hash="k")
        assert self._deleted(kept, still, video) == set()

    def test_the_exact_copies_rule_switches_it_off(self):
        assert self._deleted(self._kept(), self._original(), b3=False) == set()

    def test_the_scan_log_counts_it_as_an_exact_copy(self):
        from core.services.auto_select import rule_trace
        from core.services.auto_select_rules import DEFAULT_RULES

        trace = rule_trace(
            [self._kept(), self._original()], {"/copy.jpg"},
            aggressive=True, confirm_below="medium", rules=DEFAULT_RULES,
        )
        assert trace == {"/copy.jpg": "B1:keep", "/original.jpg": "B3:delete"}


class TestBestCopyPlan:
    def test_the_short_way_gives_the_same_plan(self):
        """Catches: "Keep best" marks another file for delete because a group looked plain."""
        import random
        from types import SimpleNamespace

        from core.services.auto_select import (
            SMALLER_COPY_REASON,
            _full_best_copy_plan,
            _plain_best_copy_plan,
            best_copy_plan,
        )

        rng = random.Random(20261225)
        short = full = 0
        for _ in range(20_000):
            # Few names, scores and hashes, so ties, repeated paths and equal files are common.
            burst = rng.random() < 0.3
            group = [
                SimpleNamespace(
                    file_path=f"/{rng.choice('abcde')}.{rng.choice(['jpg', 'JPG', 'heic', 'dng', 'tif', 'mov'])}",
                    score=rng.choice([None, 0.0, 0.3, 0.3, 0.9, 0.9]),
                    action=rng.choice(["", "KEEP", "UNDATED", "EXACT", "REVIEW_DUPLICATE"]),
                    match_confidence=rng.choice([None, "low", "medium", "high"]),
                    reason=rng.choice(["", SMALLER_COPY_REASON]),
                    content_group_id=rng.choice([None, "p1", "p2"]) if burst else None,
                    source_hash=rng.choice([None, "h1", "h2"]),
                    content_identifier=rng.choice([None, "C1"]),
                    shot_date=rng.choice([None, "2024-01-01T00:00:00"]),
                )
                for _ in range(rng.randint(1, 6))
            ]
            expected = _full_best_copy_plan(group)
            assert best_copy_plan(group) == expected, group
            if _plain_best_copy_plan(group) is None:
                full += 1
            else:
                short += 1
        assert min(short, full) > 5_000  # both ways were really taken
