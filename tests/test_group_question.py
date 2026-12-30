"""What is open in a group, and when it holds only photos of different moments (R-REVIEW-10).

A wrong "nothing to do" hides a real question from the user, so most cases here are
groups that must go on asking.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from core.app_service.review_view import serialize_groups
from core.models import PhotoGroup, PhotoRecord
from core.services.auto_select import SMALLER_COPY_REASON
from core.services.group_question import (
    has_other_moments,
    least_sure,
    open_files,
    pairs_in_question,
)

NOON = datetime(2026, 4, 1, 12, 0, 0)
LATER = NOON + timedelta(seconds=7)


def _file(name: str, taken: datetime | None = NOON, action: str = "", **over) -> PhotoRecord:
    values = {
        "group_number": 1, "is_mark": False, "is_locked": False, "folder_path": "/p",
        "file_path": f"/p/{name}", "capture_date": None, "modified_date": None,
        "file_size_bytes": 10, "score": 0.5, "shot_date": taken, "action": action,
        "match_confidence": "medium" if action else None,
    }
    return PhotoRecord(**{**values, **over})


def _similar(name: str, taken: datetime | None, **over) -> PhotoRecord:
    return _file(name, taken, "REVIEW_DUPLICATE", **over)


def _said(*records: PhotoRecord) -> tuple[str | None, bool]:
    [group] = serialize_groups([PhotoGroup(group_number=1, items=list(records))])
    return group["question"], group["other_moments"]


BEST = _file("a.jpg", score=0.9)


def test_similar_photos_of_different_moments_ask_nothing():
    assert _said(BEST, _similar("b.jpg", LATER), _similar("c.jpg", NOON + timedelta(days=400))) == (None, True)


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(None, id="no date"),
        pytest.param(NOON, id="the same second"),
        pytest.param(NOON.replace(microsecond=480_000), id="the same second, with a fraction"),
        pytest.param(NOON + timedelta(hours=8), id="moved to another time zone"),
        pytest.param(NOON - timedelta(hours=5, minutes=45), id="a zone of 45 minutes"),
        pytest.param(NOON + timedelta(days=1), id="a whole day"),
    ],
)
def test_a_date_that_does_not_name_another_moment_keeps_the_question(other):
    assert _said(BEST, _similar("b.jpg", other)) == ("medium", False)


@pytest.mark.parametrize("taken", [NOON, NOON + timedelta(hours=8)], ids=["same second", "other zone"])
def test_two_shots_of_one_second_ask_nothing(taken):
    """The camera wrote different digits below the second: it was pressed twice."""
    best = _file("a.jpg", score=0.9, shot_subsec="120")
    assert _said(best, _similar("b.jpg", taken, shot_subsec="480")) == (None, True)


@pytest.mark.parametrize("digits", [None, "", "12", "120", "121", "000", "1x"])
def test_digits_that_prove_no_second_shot_keep_the_question(digits):
    """Lost, cut, rounded or damaged digits: it may be a copy of the kept file."""
    best = _file("a.jpg", score=0.9, shot_subsec="1205")
    assert _said(best, _similar("b.jpg", NOON, shot_subsec=digits)) == ("medium", False)


def test_one_undated_file_keeps_the_question_of_the_whole_group():
    assert _said(BEST, _similar("b.jpg", LATER), _similar("c.jpg", None)) == ("medium", True)


def test_an_unproven_copy_is_a_question_whatever_its_date_says():
    copy = _file("b.jpg", LATER, "EXACT", match_confidence="low")
    assert _said(BEST, copy) == ("low", True)


def test_a_copy_that_keep_best_would_mark_is_a_question():
    small = _similar("b.jpg", None, reason=SMALLER_COPY_REASON)
    assert _said(BEST, _similar("c.jpg", LATER), small)[0] == "medium"


def test_a_proven_copy_is_no_question_and_no_other_moment():
    copy = _file("b.jpg", LATER, "EXACT", match_confidence="high")
    assert _said(BEST, copy) == (None, False)


def test_a_picture_that_only_a_burst_brought_in_raises_no_question():
    """The two pictures look different; only the time of the shot joined them."""
    best = replace(BEST, content_group_id="a", shot_date=None)
    near = _similar("b.jpg", LATER, content_group_id="b")
    first = _file("c.jpg", NOON, content_group_id="b")
    assert open_files([best, near, first], set()) == {}
    # Beside its own near twin without a date it is one again.
    assert least_sure(open_files([best, near, replace(first, shot_date=None)], set())) == "medium"


def test_the_clip_of_a_live_photo_is_no_second_moment():
    """Its clock runs in another time zone than the one of its photo."""
    still = replace(BEST, content_identifier="L1")
    clip = _file("a.mov", NOON - timedelta(hours=8, seconds=2), content_identifier="L1")
    assert _said(still, clip) == (None, False)


@pytest.mark.parametrize("marked", ["a.jpg", "b.jpg", "c.jpg"])
def test_a_mark_never_moves_the_group(marked):
    files = [BEST, _similar("b.jpg", LATER), _similar("c.jpg", None)]
    with_mark = [replace(f, user_decision="delete") if f.file_path.endswith(marked) else f for f in files]
    assert _said(*with_mark) == _said(*files)


def test_the_least_sure_file_names_the_level():
    low = _similar("c.jpg", None, match_confidence="low")
    assert least_sure(open_files([BEST, _similar("b.jpg", None), low], set())) == "low"


def test_every_pair_counts_not_only_the_first_file():
    files = [_file("a.jpg"), _file("b.jpg", NOON + timedelta(hours=26)), _file("c.jpg", NOON - timedelta(hours=2))]
    assert has_other_moments(files, set()) is True


def test_photos_that_leave_do_not_count_as_moments():
    assert has_other_moments([BEST, _similar("b.jpg", LATER)], {"/p/b.jpg"}) is False


# ------------------------------------------- does taking the suggestion settle it?

SMALL = _similar("small.jpg", None, reason=SMALLER_COPY_REASON, score=0.1)


def _settles(*records: PhotoRecord) -> bool:
    [group] = serialize_groups([PhotoGroup(group_number=1, items=list(records))])
    return group["suggestion_settles"]


def test_a_group_whose_only_open_file_goes_is_settled_by_the_suggestion():
    assert _settles(BEST, SMALL) is True
    assert _settles(BEST, _similar("later.jpg", LATER), SMALL) is True


@pytest.mark.parametrize("taken", [None, NOON], ids=["no date", "the same moment"])
def test_a_file_that_stays_with_its_question_is_never_taken_unseen(taken):
    """A decided group asks no more, so the question about this file would be lost."""
    assert _settles(BEST, _similar("other.jpg", taken), SMALL) is False


def test_a_group_without_a_question_has_nothing_to_settle():
    assert _settles(BEST, _file("b.jpg", LATER, "EXACT", match_confidence="high")) is False
    assert _settles(BEST, _similar("b.jpg", LATER)) is False


def _two(name: str, *others: str, action: str = "REVIEW_DUPLICATE", **over) -> PhotoRecord:
    """A file without a date that a comparison found to be another shot than ``others``."""
    return _file(name, None, action, source_hash=name, other_shots=frozenset(others), **over)


KEPT = replace(BEST, source_hash="a.jpg")


def test_two_shots_ask_nothing_only_when_every_file_beside_them_is_another_one():
    third = _file("c.jpg", LATER, source_hash="c.jpg")
    assert _said(KEPT, third, _two("b.jpg", "a.jpg", "c.jpg")) == (None, True)
    assert _said(KEPT, third, _two("b.jpg", "a.jpg")) == ("medium", True)
    assert _said(KEPT, _two("b.jpg", "c.jpg")) == ("medium", False)


def test_a_file_that_the_scan_calls_a_copy_is_asked_about_whatever_moved():
    copy = _two("b.jpg", "a.jpg", action="EXACT", match_confidence="low")
    assert _said(KEPT, copy)[0] == "low"
    assert pairs_in_question([KEPT, copy], ()) == []


def test_two_shots_do_not_change_what_keep_best_marks():
    """A third file, a copy of the second shot, goes or stays as it would without them."""
    copy = _file("c.jpg", None, "EXACT", source_hash="c.jpg", match_confidence="high")
    for second in (_two("b.jpg", "a.jpg"), _two("b.jpg")):
        [group] = serialize_groups([PhotoGroup(group_number=1, items=[KEPT, second, copy])])
        assert [row["suggestion"] for row in group["items"]] == ["keep", None, "delete"]


def test_a_group_with_a_copy_to_mark_is_left_to_the_user():
    """Its question stays whatever moved. Without this, a comparison would only put the
    group on the screen where one Enter marks the copies of a page."""
    copy = _similar("s.jpg", None, reason=SMALLER_COPY_REASON, match_confidence="medium")
    unsure = _similar("b.jpg", None)
    [group] = serialize_groups([PhotoGroup(group_number=1, items=[BEST, unsure, copy])])
    assert [row["suggestion"] for row in group["items"]] == ["keep", None, "delete"]
    assert pairs_in_question([BEST, unsure, copy], {copy.file_path}) == []


def test_only_pairs_that_the_dates_leave_open_are_compared():
    dated, undated = _similar("b.jpg", LATER), _similar("c.jpg", None)
    pairs = pairs_in_question([BEST, dated, undated], ())
    assert {frozenset((one.file_path[3], other.file_path[3])) for one, other in pairs} == {
        frozenset("ac"), frozenset("bc"),
    }


# ------------------------------------------- videos of one recording (GROUPING 26)


def _film(name: str, taken: datetime | None, content: str, **over) -> PhotoRecord:
    return _file(name, taken, content_group_id=content, source_hash=content, **over)


FILM = _film("film.mov", NOON, "a", score=0.9)


@pytest.mark.parametrize(
    "taken",
    [NOON, None, NOON - timedelta(hours=8), NOON + timedelta(days=40, seconds=77)],
    ids=["same date", "no date", "other zone", "the day it was converted"],
)
def test_a_converted_video_is_a_question_and_no_other_moment(taken):
    """Two files of one recording: one is enough, and only the user can say which. Taken for
    another moment, the group would say "keep both" and nobody would ever see the copy."""
    group = PhotoGroup(group_number=1, items=[FILM, _film("film.mp4", taken, "b")])
    [shown] = serialize_groups([group])
    assert (shown["question"], shown["other_moments"], shown["suggestion_settles"]) == ("medium", False, False)
    # The window asks the rows too (frontend/src/lib/needsLook.ts), and never about the Ref.
    assert [row["confidence_level"] for row in shown["items"]] == [None, "medium"]


def test_byte_copies_of_one_video_ask_nothing():
    copy = _file("film2.mov", NOON, "EXACT", match_confidence="high", source_hash="a")
    assert _said(replace(FILM, content_group_id=None), copy) == (None, False)


def test_the_question_of_a_converted_video_ends_with_the_decision():
    small = _film("film.mp4", NOON, "b")
    assert open_files([replace(FILM, group_handled=True), small], ()) != {}
    assert open_files([FILM, small], {small.file_path}) == {}, "nothing is left beside it"


    parts = [FILM, small, replace(small, file_path="/p/old.mp4", content_group_id="c", group_handled=True)]
    assert set(open_files(parts, ())) == {FILM.file_path, small.file_path}, "asked again about an answered one"


def test_the_question_stays_when_the_best_file_has_gone():
    """The user deleted it and kept its byte copy. The converted file is the best one now, and
    the copy was never in question: no row asked, so the group was under no switch."""
    copy = _file("film2.mov", NOON, "EXACT", match_confidence="high", source_hash="a",
                 content_group_id="a", score=0.1)
    [shown] = serialize_groups([PhotoGroup(group_number=1, items=[_film("film.mp4", NOON, "b"), copy])])
    assert shown["question"] == "medium"
    assert [row["confidence_level"] for row in shown["items"]] == [None, "medium"]


def test_a_video_beside_a_photo_is_not_near_to_it():
    """A clip whose identifier was not read, in a burst with other photos."""
    clip = _film("a.mov", NOON, "clip", score=0.1)
    [shown] = serialize_groups([PhotoGroup(group_number=1, items=[replace(BEST, content_group_id="a"), clip])])
    assert (shown["question"], shown["items"][1]["similarity"]["kind"]) == (None, "none")


def test_no_comparison_of_photos_answers_for_a_video():
    assert pairs_in_question([FILM, _film("film.mp4", NOON, "b")], ()) == []


def test_clips_of_two_live_photos_are_no_question():
    """The burst brought them here with their photos."""
    clips = [_film(f"{n}.mov", NOON, n, content_identifier=n) for n in "ab"]
    assert open_files(clips, ()) == {}
