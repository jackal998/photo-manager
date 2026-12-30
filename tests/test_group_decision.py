"""The decision for one whole group: saved by one request, shown again, taken back by Undo."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.web.main import create_app
from core.app_service import action_service
from core.app_service.action_service import bulk_decide
from core.app_service.review_service import load_review
from core.services.auto_select import SMALLER_COPY_REASON
from infrastructure.manifest_repository import ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from tests.keep_best import keep_best

FILES = ("a1", "a2", "a3", "a4", "b1", "b2")


def _row(path, action="", group="g1", score=0.5, reason="", **more):
    return ManifestRow(source_path=str(path), source_label="s", action=action, source_hash=str(path), phash=None,
                       hamming_distance=None, duplicate_of=None, reason=reason, group_id=group, score=score,
                       file_size_bytes=1, **more)


@pytest.fixture()
def lib(tmp_path):
    """Two groups: a1, a2, a3 (and a4, deleted before), and b1, b2."""
    path = tmp_path / "m.sqlite"
    write_manifest([_row(tmp_path / f"{name}.jpg", group="g1" if name[0] == "a" else "g2") for name in FILES], path)
    ManifestRepository().ensure_schema(str(path))
    lib = _Library(path, tmp_path)
    lib.set("a4", outcome="deleted")
    return lib


class _Library:
    def __init__(self, manifest, folder):
        self.manifest, self.folder = str(manifest), folder
        self.client = TestClient(create_app())

    def path(self, name):
        return str(self.folder / f"{name}.jpg")

    def paths(self, names):
        return [self.path(name) for name in names.split()]

    def set(self, name, **values):
        with closing(sqlite3.connect(self.manifest)) as conn, conn:
            for column, value in values.items():
                conn.execute(f"UPDATE migration_manifest SET {column} = ? WHERE source_path = ?",
                             (value, self.path(name)))

    def stored(self):
        """Every row as stored: name -> (decision, locked, handled)."""
        with closing(sqlite3.connect(self.manifest)) as conn:
            rows = conn.execute(
                "SELECT source_path, user_decision, is_locked, group_handled FROM migration_manifest"
            ).fetchall()
        names = {self.path(name): name for name in FILES}
        return {names[path]: tuple(state) for path, *state in rows}

    def decide(self, files="a1 a2 a3", delete="", lock="", confirmed=""):
        return self.client.post("/api/action/decide-group", json={
            "manifest_path": self.manifest, "file_paths": self.paths(files), "delete_paths": self.paths(delete),
            "lock_paths": self.paths(lock), "confirmed_locked": self.paths(confirmed),
        })

    def undo(self, before, opened, **more):
        return self.client.patch("/api/decision", json={
            "manifest_path": self.manifest,
            "decisions": before,
            "handled": {"file_paths": opened, "value": False},
            **more,
        })


# ---------------------------------------------------------------- decide-group


def test_one_decision_marks_clears_locks_and_leaves_a_skipped_file_alone(lib):
    lib.set("a1", user_decision="delete")
    lib.set("a3", user_decision="ignore")
    assert lib.decide(delete="a2").status_code == 200
    stored = lib.stored()
    assert [stored[name][0] for name in ("a1", "a2", "a3")] == ["", "delete", "ignore"]
    # A changed mind: the file marked before stays now, and is locked.
    assert lib.decide(delete="a1", lock="a2 a3").status_code == 200
    stored = lib.stored()
    assert [stored[name][:2] for name in ("a1", "a2", "a3")] == [("delete", 0), ("", 1), ("", 1)]


def test_the_whole_group_is_handled_and_no_other(lib):
    """The deleted a4 too: restored later, it must not find its group half decided."""
    lib.decide(delete="a2")
    assert {name: state[2] for name, state in lib.stored().items()} == {
        "a1": 1, "a2": 1, "a3": 1, "a4": 1, "b1": 0, "b2": 0}


def test_keeping_all_is_a_decision_too(lib):
    before = {name: state[:2] for name, state in lib.stored().items()}
    assert lib.decide().json()["handled_before"] is False
    assert {name: state[:2] for name, state in lib.stored().items()} == before
    assert [group["handled"] for group in load_review(lib.manifest)["groups"]] == [True, False]
    assert lib.decide().json()["handled_before"] is True


def test_the_answer_says_how_the_files_were_and_are(lib):
    lib.set("a1", user_decision="delete")
    answer = lib.decide(files="a3 a1 a2", delete="a2", lock="a1").json()

    def state(name, decision, locked):
        return {"file_path": lib.path(name), "decision": decision, "locked": locked}

    assert answer == {
        "before": [state("a3", "", False), state("a1", "delete", False), state("a2", "", False)],
        "after": [state("a3", "", False), state("a1", "", True), state("a2", "delete", False)],
        "handled_before": False,
        # a4 too, which has left the review: back in it, it must not be half decided.
        "opened_by_undo": lib.paths("a1 a2 a3 a4"),
    }


@pytest.mark.parametrize("files", ["a1 a2", "a1 a2 a3 a4", "a1 a2 a3 b1", "b1 a1", "x1 x2"],
                         ids=["one missing", "a deleted one", "one of another group", "two groups", "unknown files"])
def test_a_group_that_is_not_as_the_window_shows_it_is_not_written(lib, files):
    """Catches: a new scan put another photo into the group, and it is decided unseen."""
    before = lib.stored()
    answer = lib.decide(files=files, delete=files.split()[0])
    assert (answer.status_code, answer.json()["detail"]) == (409, {"code": "group_changed"})
    assert lib.stored() == before


@pytest.mark.parametrize(("delete", "lock"), [("a1", "a1"), ("b1", ""), ("", "b1")],
                         ids=["both ways", "delete another", "lock another"])
def test_a_request_that_contradicts_itself_is_refused(lib, delete, lock):
    before = lib.stored()
    assert lib.decide(delete=delete, lock=lock).status_code == 422
    assert lib.stored() == before


def test_a_file_named_twice_is_not_a_group(lib):
    """Catches: the last file of a group passes as a pair and is decided alone."""
    for name in ("a2", "a3"):
        lib.set(name, outcome="deleted")
    before = lib.stored()
    assert lib.decide(files="a1 a1", delete="a1").status_code == 422
    assert lib.stored() == before


@pytest.mark.parametrize("marked", [1, 3], ids=["first row", "last row"])
def test_keeping_a_file_that_the_list_holds_twice_clears_both_rows(lib, marked):
    """Catches: "keep all" leaves a delete mark on the row it did not look at."""
    with closing(sqlite3.connect(lib.manifest)) as conn, conn:
        conn.execute("UPDATE migration_manifest SET source_path = ? WHERE id = 3", (lib.path("a1"),))
        conn.execute("UPDATE migration_manifest SET user_decision = 'delete' WHERE id = ?", (marked,))
        conn.execute("UPDATE migration_manifest SET is_locked = 1 WHERE id = ?", (4 - marked,))
    assert lib.decide(files="a1 a2").status_code == 409  # locked on one row is locked
    answer = lib.decide(files="a1 a2", confirmed="a1").json()
    assert answer["before"][0] == {"file_path": lib.path("a1"), "decision": "delete", "locked": True}
    assert answer["after"][0] == {"file_path": lib.path("a1"), "decision": "", "locked": False}
    with closing(sqlite3.connect(lib.manifest)) as conn:
        rows = conn.execute("SELECT user_decision, is_locked FROM migration_manifest WHERE id IN (1, 3)").fetchall()
    assert rows == [("", 0), ("", 0)]


@pytest.mark.parametrize("confirmed", ["", "a3"], ids=["none named", "one locked meanwhile"])
def test_a_locked_file_is_not_changed_without_its_name(lib, confirmed):
    lib.set("a2", is_locked=1)
    lib.set("a3", is_locked=1)
    before = lib.stored()
    answer = lib.decide(delete="a1 a2 a3", confirmed=confirmed)
    assert answer.status_code == 409
    assert answer.json()["detail"] == {
        "code": "locked_paths", "matched_total": 3,
        "locked_paths": [path for path in lib.paths("a2 a3") if path not in lib.paths(confirmed)],
    }
    assert lib.stored() == before  # no mark, no "handled"


def test_a_named_locked_file_is_changed_and_unlocked(lib):
    lib.set("a2", is_locked=1)
    assert lib.decide(delete="a2", confirmed="a2").status_code == 200
    assert lib.stored()["a2"] == ("delete", 0, 1)


def test_a_locked_file_that_is_as_wanted_needs_no_confirmation(lib):
    """The keeper a "Keep best" locked, and a locked file marked for delete before."""
    lib.set("a1", is_locked=1)
    lib.set("a2", is_locked=1, user_decision="delete")
    assert lib.decide(delete="a2 a3", lock="a1").status_code == 200
    assert lib.decide(delete="a2 a3").status_code == 200
    stored = lib.stored()
    assert [stored[name] for name in ("a1", "a2", "a3")] == [("", 1, 1), ("delete", 1, 1), ("delete", 0, 1)]


def test_a_missing_list_file_is_not_created(lib, tmp_path):
    lib.manifest = str(tmp_path / "gone.sqlite")
    assert lib.decide().status_code == 404
    assert not (tmp_path / "gone.sqlite").exists()


def test_a_list_from_before_the_mark_can_be_decided(lib):
    """The server was just started and has not loaded this older list file yet."""
    with closing(sqlite3.connect(lib.manifest)) as conn, conn:
        conn.execute("ALTER TABLE migration_manifest DROP COLUMN group_handled")
    assert lib.decide(delete="a2").status_code == 200
    assert lib.stored()["a2"] == ("delete", 0, 1)


def test_the_decision_is_in_the_decision_history(lib):
    lib.decide(delete="a2")
    [entry] = ManifestRepository().decision_log(lib.manifest)
    assert (entry.verb, entry.source_path, entry.new_decision) == ("decide_group", lib.path("a2"), "delete")


# --------------------------------------------------------------- decide-groups


def _page(lib, *groups):
    """``(files, delete, lock)`` for each group, as names."""
    return lib.client.post("/api/action/decide-groups", json={
        "manifest_path": lib.manifest,
        "groups": [
            {"file_paths": lib.paths(files), "delete_paths": lib.paths(delete), "lock_paths": lib.paths(lock)}
            for files, delete, lock in groups
        ],
    })


def test_a_page_saves_each_group_like_a_decision_of_its_own(lib):
    answer = _page(lib, ("a1 a2 a3", "a2", "a1"), ("b1 b2", "b2", "b1"))
    assert answer.status_code == 200
    page = lib.stored()
    for name in FILES:
        lib.set(name, user_decision="", is_locked=0, group_handled=0)
    alone = [lib.decide(delete="a2", lock="a1").json(), lib.decide("b1 b2", delete="b2", lock="b1").json()]
    assert answer.json() == {"groups": alone}
    assert lib.stored() == page


def test_all_groups_that_are_left_are_one_page(lib, tmp_path):
    """"Keep the rest": some hundred groups, and a mark from before stays."""
    names = [(tmp_path / f"{n}a.jpg", tmp_path / f"{n}b.jpg") for n in range(1200)]
    path = tmp_path / "many.sqlite"
    write_manifest([_row(name, group=f"g{n}") for n, pair in enumerate(names) for name in pair], path)
    lib.manifest = str(path)
    lib.set("7b", user_decision="delete")
    answer = lib.client.post("/api/action/decide-groups", json={
        "manifest_path": lib.manifest,
        "as_marked": True,
        "groups": [{"file_paths": [str(a), str(b)]} for a, b in names],
    })
    assert answer.status_code == 200
    with closing(sqlite3.connect(path)) as conn:
        states = conn.execute(
            "SELECT user_decision, group_handled, count(*) FROM migration_manifest GROUP BY 1, 2 ORDER BY 3"
        ).fetchall()
    assert states == [("delete", 1, 1), ("", 1, 2399)]
    opened = [path for group in answer.json()["groups"] for path in group["opened_by_undo"]]
    assert opened == [str(path) for pair in names for path in pair]


def _as_marked(lib, *groups):
    return lib.client.post("/api/action/decide-groups", json={
        "manifest_path": lib.manifest, "as_marked": True, "groups": [{"file_paths": lib.paths(files)} for files in groups],
    })


def test_as_marked_changes_no_mark_whatever_the_window_shows(lib):
    """The window only names the files, for what it shows can be older than the list file."""
    lib.set("a1", user_decision="delete")
    lib.set("a2", user_decision="ignore")
    lib.set("b1", user_decision="delete", is_locked=1)
    before = lib.stored()
    answer = _as_marked(lib, "a1 a2 a3", "b1 b2")
    assert answer.status_code == 200
    states = {name: state[:2] for name, state in before.items()}
    assert {name: state[:2] for name, state in lib.stored().items()} == states
    assert all(group["before"] == group["after"] for group in answer.json()["groups"])
    assert {name for name, state in lib.stored().items() if state[2]} >= {"a1", "a2", "a3", "b1", "b2"}


def test_as_marked_is_no_answer_for_a_group_in_which_nothing_would_stay(lib):
    lib.set("b1", user_decision="delete")
    lib.set("b2", user_decision="delete")
    before = lib.stored()
    assert _as_marked(lib, "a1 a2 a3", "b1 b2").status_code == 409
    assert lib.stored() == before


def test_undo_of_a_page_is_one_request_and_brings_back_all_of_it(lib):
    lib.set("a3", user_decision="ignore")
    before = lib.stored()
    groups = _page(lib, ("a1 a2 a3", "a2", "a1"), ("b1 b2", "b2", "b1")).json()["groups"]
    assert lib.stored() != before
    rows = [row for group in groups for row in group["before"]]
    opened = [path for group in groups for path in group["opened_by_undo"]]
    assert lib.undo(rows, opened, confirmed_locked=lib.paths("a1 b1")).status_code == 200
    assert lib.stored() == before


@pytest.mark.parametrize(
    "second, code",
    [(("b1", "", ""), 422), (("b1 x1", "", ""), 409), (("b1 b2", "b2", "b1"), 409), (("a1 a2 a3", "", ""), 422)],
    ids=["one file", "another group now", "a lock the window did not know", "a group twice"],
)
def test_one_refused_group_keeps_the_whole_page_from_being_saved(lib, second, code):
    """Half a page saved, and the window would show neither the half nor the rest."""
    lib.set("b2", is_locked=1)
    before = lib.stored()
    assert _page(lib, ("a1 a2 a3", "a2", "a1"), second).status_code == code
    assert lib.stored() == before
    assert ManifestRepository().decision_log(lib.manifest) == []


# ----------------------------------------------------------------------- undo


@pytest.mark.parametrize("handled_before", [0, 1])
def test_undo_brings_back_exactly_what_was(lib, handled_before):
    lib.set("a1", user_decision="delete")
    lib.set("a2", user_decision="ignore")
    lib.set("a3", is_locked=1)
    for name in ("a1", "a2", "a3", "a4"):
        lib.set(name, group_handled=handled_before)
    before = lib.stored()
    answer = lib.decide(delete="a3", lock="a1 a2", confirmed="a3").json()
    assert lib.stored() != before
    locked_now = [row["file_path"] for row in answer["after"] if row["locked"]]
    assert lib.undo(answer["before"], answer["opened_by_undo"], confirmed_locked=locked_now).status_code == 200
    assert lib.stored() == before


def test_undo_of_keeping_all_only_takes_the_mark_off(lib):
    opened = lib.decide().json()["opened_by_undo"]
    assert lib.undo([], opened).json() == {"updated": 0}
    assert {state[2] for state in lib.stored().values()} == {0}


def test_a_refused_undo_leaves_the_group_handled(lib):
    answer = lib.decide(delete="a2", lock="a1").json()
    after = lib.stored()
    assert lib.undo(answer["before"], answer["opened_by_undo"]).status_code == 409  # a1 is locked now and not named
    assert lib.stored() == after


def test_a_decision_without_the_mark_leaves_the_group_as_it_was(lib):
    lib.decide()
    body = {"manifest_path": lib.manifest, "decisions": [{"file_path": lib.path("a1"), "decision": "delete"}]}
    assert lib.client.patch("/api/decision", json=body).status_code == 200
    assert lib.stored()["a1"] == ("delete", 0, 1)


# ------------------------------------------------------------- what is shown


def test_the_other_actions_answer_with_the_mark(lib, monkeypatch):
    """Also when another window decides the group while the action runs."""
    lib.decide()
    answer = bulk_decide(lib.manifest, "File Name", "a2", "delete")
    assert [group["handled"] for group in answer["groups"]] == [True, False]
    real = action_service._after_write

    def later(vm, path):
        lib.decide(files="b1 b2")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    answer = bulk_decide(lib.manifest, "File Name", "a2", "")
    assert [group["handled"] for group in answer["groups"]] == [True, True]


# name -> (the rows, what "Keep best" does to each: "keep" also locks, None leaves alone)
GROUPS = {
    "a byte copy and a near one": (
        [_row("a.jpg", score=0.9), _row("b.jpg", "EXACT", score=0.5), _row("c.jpg", "REVIEW_DUPLICATE", score=0.4)],
        ["keep", "delete", None]),
    "a near one that is only smaller": (
        [_row("a.jpg", score=0.9), _row("b.jpg", "REVIEW_DUPLICATE", score=0.5, reason=SMALLER_COPY_REASON)],
        ["keep", "delete"]),
    "shots that look alike": (
        [_row("a.jpg", score=0.9), _row("b.jpg", "REVIEW_DUPLICATE", score=0.5)], ["keep", None]),
    "the copy scores best": ([_row("a.jpg", score=0.5), _row("b.jpg", "EXACT", score=0.9)], [None, "keep"]),
    "an unsure match": (
        [_row("a.jpg", score=0.9), _row("b.jpg", "REVIEW_DUPLICATE", score=0.5, match_confidence="low"),
         _row("c.jpg", "EXACT", score=0.4, match_confidence="high")],
        ["keep", None, "delete"]),
    "a video without a score": (
        [_row("a.heic", score=0.9), _row("a.mov", score=None), _row("b.heic", "EXACT")], ["keep", None, "delete"]),
    "no score at all": ([_row("a.mov", score=None), _row("b.mov", "EXACT", score=None)], [None, None]),
    "a raw keeper": (
        [_row("a.dng", score=0.9), _row("a.jpg", "EXACT", score=0.6), _row("b.jpg", "EXACT", score=0.4)],
        ["keep", None, "delete"]),
    "a burst": (
        [_row("1.jpg", score=0.9, content_group_id="p1"), _row("1b.jpg", "EXACT", score=0.3, content_group_id="p1"),
         _row("2.jpg", "REVIEW_DUPLICATE", score=0.8, content_group_id="p2"),
         _row("2b.jpg", "EXACT", score=0.7, content_group_id="p2")],
        ["keep", "delete", None, "delete"]),
}


@pytest.mark.parametrize(("rows", "expected"), GROUPS.values(), ids=GROUPS)
def test_keep_best_saves_what_the_rows_suggest(tmp_path, rows, expected):
    path = tmp_path / "m.sqlite"
    write_manifest(rows, path)
    [group] = load_review(str(path))["groups"]
    plan = dict(zip((row.source_path for row in rows), expected, strict=True))
    assert {row["file_path"]: row["suggestion"] for row in group["items"]} == plan
    keep_best(path)
    stored = {"keep": ("", True), "delete": ("delete", False), None: ("", False)}
    [after] = load_review(str(path))["groups"]
    assert {row["file_path"]: (row["user_decision"], row["is_locked"]) for row in after["items"]} == {
        name: stored[what] for name, what in plan.items()}


def test_the_files_of_one_live_photo_carry_its_identifier(tmp_path):
    """Whatever their folders. A capture without its still or without its video is none."""
    path = tmp_path / "m.sqlite"
    write_manifest([
        _row("x/1.heic", content_identifier="LIVE"), _row("y/1.mov", content_identifier="LIVE"),
        _row("y/2.heic", content_identifier="STILL ONLY"), _row("y/3.mov", content_identifier="VIDEO ONLY"),
        _row("y/4.jpg"),
        _row("z/5.heic", group="g2", content_identifier="APART"), _row("z/6.heic", group="g2"),
        _row("z/5.mov", group="g3", content_identifier="APART"), _row("z/7.mov", group="g3"),
    ], path)
    shown = {row["file_path"]: row["live_capture"]
             for group in load_review(str(path))["groups"] for row in group["items"]}
    assert len(shown) == 9
    assert {name: capture for name, capture in shown.items() if capture} == {"x/1.heic": "LIVE", "y/1.mov": "LIVE"}


def test_the_clip_of_a_live_photo_shows_its_photo(tmp_path):
    """The small picture of the photo is there at once. That of a clip is read from the video."""
    path = tmp_path / "m.sqlite"
    write_manifest([
        _row("x/1.heic", content_identifier="LIVE"), _row("x/1.mov", content_identifier="LIVE"),
        _row("x/2.mov", content_identifier="VIDEO ONLY"), _row("x/3.mov"),
    ], path)
    [group] = load_review(str(path))["groups"]
    shown = {row["file_path"]: parse_qs(urlsplit(row["thumbnail_url"]).query)["path"] for row in group["items"]}
    # Chrome shows an address it has seen for a day without asking: videos had an icon there.
    assert ["&still=1" in row["thumbnail_url"] for row in group["items"] if row["file_path"][2:] in ("1.mov", "2.mov")] == [False, True]
    assert shown == {"x/1.heic": ["x/1.heic"], "x/1.mov": ["x/1.heic"], "x/2.mov": ["x/2.mov"], "x/3.mov": ["x/3.mov"]}
