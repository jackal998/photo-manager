"""What a bulk action answers: the list as a full load would give it, without one."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app_service import action_service
from core.app_service.action_service import bulk_decide
from core.app_service.group_decision import decide_group
from core.app_service.review_service import load_review
from core.app_service.review_view import list_state
from core.models import PhotoGroup
from infrastructure.manifest_repository import ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest


@pytest.fixture()
def manifest(tmp_path):
    """Two groups: a kept file with two copies, and a pair."""
    rows = [
        ManifestRow(source_path=str(tmp_path / name), source_label="s", action=action, source_hash=name,
                    phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id=group,
                    score=score, file_size_bytes=1)
        for name, action, group, score in (
            ("a1.jpg", "", "g1", 0.9), ("a2.jpg", "EXACT", "g1", 0.5), ("a3.jpg", "EXACT", "g1", 0.4),
            ("b1.jpg", "", "g2", 0.9), ("b2.jpg", "EXACT", "g2", 0.5),
        )
    ]
    path = tmp_path / "m.sqlite"
    write_manifest(rows, path)
    return str(path)


def _change(manifest, sql, *values):
    with closing(sqlite3.connect(manifest)) as conn, conn:
        conn.execute(sql, values)


def _shown(before, answer):
    """The list the window shows after the answer: the changed files alone, or all of it."""
    if answer["changed"] is None:
        return answer["groups"]
    sent = {row["file_path"]: {"user_decision": row["decision"], "is_locked": row["locked"]} for row in answer["changed"]}
    return [
        {**group, "items": [{**row, **sent.get(row["file_path"], {})} for row in group["items"]]}
        for group in before
    ]


def _state(groups):
    """The number a window sends for the list it shows."""
    return list_state([
        PhotoGroup(
            group_number=group["group_number"],
            items=[SimpleNamespace(**row, group_handled=group["handled"]) for row in group["items"]],
        )
        for group in groups
    ])


ACTIONS = {
    "delete": lambda m, shown: bulk_decide(m, "File Name", "a2", "delete", shown_state=_state(shown)),
    "lock": lambda m, shown: bulk_decide(m, "File Name", "a2", "__lock__", shown_state=_state(shown)),
}


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_the_answer_is_what_a_full_load_shows(manifest, act):
    before = load_review(manifest)["groups"]
    answer = act(manifest, before)
    assert _shown(before, answer) == load_review(manifest)["groups"] != before


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_only_the_changed_file_is_sent(manifest, act):
    """Catches: one marked file sends 23 MB back for a list of 25,000 files."""
    answer = act(manifest, load_review(manifest)["groups"])
    assert answer["groups"] == []
    assert [Path(row["file_path"]).name for row in answer["changed"]] == ["a2.jpg"]


def test_a_confirmed_locked_file_is_sent_as_open(manifest):
    """Catches: the window goes on showing the lock that the user just gave up."""
    load_review(manifest)  # brings the file to the current schema
    _change(manifest, "UPDATE migration_manifest SET is_locked = 1 WHERE source_path LIKE '%a2.jpg'")
    before = load_review(manifest)["groups"]
    locked = [row["file_path"] for row in before[0]["items"] if row["is_locked"]]
    answer = bulk_decide(manifest, "File Name", "a", "delete", confirmed_locked=locked, shown_state=_state(before))
    assert len(answer["changed"]) == 3
    assert _shown(before, answer) == load_review(manifest)["groups"]


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_a_group_decided_while_the_action_runs_is_shown_as_handled(manifest, act, monkeypatch):
    """The answer about single files cannot say that a group is decided."""
    real = action_service._after_write

    def later(vm, path):
        _change(path, "UPDATE migration_manifest SET group_handled = 1 WHERE group_id = 'g2'")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    before = load_review(manifest)["groups"]
    shown = _shown(before, act(manifest, before))
    assert shown == load_review(manifest)["groups"]
    assert [group["handled"] for group in shown] == [False, True]


ELSEWHERE = {
    "marked a file": "UPDATE migration_manifest SET user_decision = 'delete' WHERE source_path LIKE '%b2.jpg'",
    "locked a file": "UPDATE migration_manifest SET is_locked = 1 WHERE source_path LIKE '%b2.jpg'",
    "removed a group": "UPDATE migration_manifest SET outcome = 'ignored' WHERE source_path LIKE '%b2.jpg'",
}


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
@pytest.mark.parametrize("sql", ELSEWHERE.values(), ids=ELSEWHERE)
def test_a_window_with_an_older_list_gets_the_whole_one(manifest, act, sql):
    """Catches: this window goes on showing what another one changed before."""
    before = load_review(manifest)["groups"]
    _change(manifest, sql)
    assert _shown(before, act(manifest, before)) == load_review(manifest)["groups"]


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_a_group_another_window_decided_is_shown_as_handled(manifest, act):
    """"Keep all" changes no file. Catches: this window goes on counting the group as
    one to look at, and shows it again and again."""
    before = load_review(manifest)["groups"]
    decide_group(manifest, [row["file_path"] for row in before[1]["items"]])
    shown = _shown(before, act(manifest, before))
    assert [group["handled"] for group in shown] == [False, True]


def test_a_caller_that_does_not_say_what_it_shows_gets_the_whole_list(manifest):
    assert len(bulk_decide(manifest, "File Name", "a2", "delete")["groups"]) == 2


def test_the_number_of_a_list_is_the_one_the_window_computes():
    """The same list and number stand in frontend/src/lib/listState.test.ts."""
    def row(path, decision, locked, handled=False):
        return SimpleNamespace(file_path=path, user_decision=decision, is_locked=locked, group_handled=handled)

    assert list_state([
        PhotoGroup(group_number=1, items=[row("C:\\照片\\a.jpg", "delete", True), row("C:\\b.jpg", "", False)]),
        PhotoGroup(group_number=2, items=[row("C:\\c.jpg", "ignore", False, handled=True)]),
    ]) == 2814402409


@pytest.mark.parametrize("action", ["delete", "__lock__"])
def test_a_group_that_was_so_already_is_sent_too(manifest, action):
    """Another window made the same choice. This one still shows the old state of the
    rows it named, so it must hear how they are."""
    before = load_review(manifest)["groups"]
    bulk_decide(manifest, "File Name", "a2", action)
    answer = bulk_decide(manifest, "File Name", "a2", action, shown_state=_state(before))
    assert _shown(before, answer) == load_review(manifest)["groups"] != before


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
@pytest.mark.parametrize(("name", "groups"), [("a3.jpg", 2), ("b2.jpg", 1)], ids=["one of three", "one of a pair"])
def test_a_file_that_left_the_review_meanwhile_is_not_shown(manifest, act, name, groups, monkeypatch):
    """Another window deletes a file while this action runs. The list of before the
    action must not come back with it; a pair with one file left is no group."""
    real = action_service._after_write

    def later(vm, path):
        _change(path, "UPDATE migration_manifest SET outcome = 'deleted' WHERE source_path LIKE ?", f"%{name}")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    answer = act(manifest, load_review(manifest)["groups"])
    assert answer["groups"] == load_review(manifest)["groups"]
    assert len(answer["groups"]) == groups


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_a_file_that_took_the_place_of_another_meanwhile_is_shown(manifest, act, monkeypatch):
    """A new scan finds one file under a new name while this action runs, so all counts
    stay. Catches: the window is told that the action failed, although it was saved."""
    real = action_service._after_write

    def later(vm, path):
        _change(path, "UPDATE migration_manifest SET source_path = replace(source_path, 'a3.jpg', 'a4.jpg')")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    answer = act(manifest, load_review(manifest)["groups"])
    assert answer["groups"] == load_review(manifest)["groups"]
    assert [row["basename"] for row in answer["groups"][0]["items"]] == ["a1.jpg", "a2.jpg", "a4.jpg"]


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_a_group_that_came_back_meanwhile_is_shown(manifest, act, monkeypatch):
    """Another window takes back its "Skip now" while this action runs."""
    load_review(manifest)  # brings the file to the current schema
    _change(manifest, "UPDATE migration_manifest SET outcome = 'ignored' WHERE group_id = 'g2'")
    real = action_service._after_write

    def later(vm, path):
        _change(path, "UPDATE migration_manifest SET outcome = '' WHERE group_id = 'g2'")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    before = load_review(manifest)["groups"]
    shown = _shown(before, act(manifest, before))
    assert shown == load_review(manifest)["groups"]
    assert (len(before), len(shown)) == (1, 2)


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_a_new_scan_that_ended_meanwhile_shows_its_groups(manifest, act, monkeypatch):
    """The same files, put together in another way. An old list would send the user to
    other files."""
    real = action_service._after_write

    def later(vm, path):
        _change(path, "UPDATE migration_manifest SET group_id = 'g2' WHERE source_path LIKE '%a3.jpg'")
        return real(vm, path)

    monkeypatch.setattr(action_service, "_after_write", later)
    answer = act(manifest, load_review(manifest)["groups"])
    assert answer["groups"] == load_review(manifest)["groups"]
    assert sorted(len(group["items"]) for group in answer["groups"]) == [2, 3]


@pytest.mark.parametrize("action", ["delete", "__unlock__"])
def test_after_an_unlock_a_file_in_the_recycle_bin_is_no_copy_that_stays(tmp_path, action):
    """Catches: the user deletes the photo because the list still shows a second copy,
    and that copy lies in the bin."""
    photo, binned = tmp_path / "a.jpg", tmp_path / "$RECYCLE.BIN" / "r.jpg"
    path = str(tmp_path / "m.sqlite")
    write_manifest([
        ManifestRow(source_path=str(name), source_label="s", action=kind, source_hash="x", phash=None,
                    hamming_distance=None, duplicate_of=None, reason="", group_id="g1", score=score, file_size_bytes=1)
        for name, kind, score in ((photo, "", 0.9), (binned, "EXACT", 0.5))
    ], Path(path))
    ManifestRepository().ensure_schema(path)
    _change(path, "UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?", str(photo))
    assert len(load_review(path)["groups"]) == 1  # beside a locked file it stays
    answer = bulk_decide(path, "File Name", "a.jpg", action, confirmed_locked=[str(photo)])
    assert answer["groups"] == load_review(path)["groups"] == []


def test_a_preview_sends_the_matches_and_no_list(manifest):
    """Catches: every pause while typing a condition sends the whole list back,
    23 MB for 25,000 files, which the window never reads."""
    answer = bulk_decide(manifest, "File Name", "a", "delete", preview=True)
    assert (answer["matched"], answer["groups"]) == (3, [])


def test_the_list_is_built_once_per_action(manifest, monkeypatch):
    """Also when the list holds a file whose partner is gone, as most lists do."""
    load_review(manifest)  # brings the file to the current schema
    _change(manifest, "UPDATE migration_manifest SET outcome = 'deleted' WHERE source_path LIKE '%b2.jpg'")
    loads = []
    real = action_service._load_vm
    monkeypatch.setattr(action_service, "_load_vm", lambda *args: loads.append(args) or real(*args))
    bulk_decide(manifest, "File Name", "a2", "delete")
    assert len(loads) == 1
