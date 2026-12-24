"""What a bulk action answers: the list as a full load would give it, without one."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app_service import action_service
from core.app_service.action_service import apply_best_copy, bulk_decide
from core.app_service.review_service import load_review
from core.app_service.review_view import list_state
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
    """The list the window shows after the answer: a partial one replaces only its own groups."""
    if not answer["groups_partial"]:
        return answer["groups"]
    sent = {group["group_number"]: group for group in answer["groups"]}
    return [sent.get(group["group_number"], group) for group in before]


def _state(groups):
    """The number a window sends for the list it shows."""
    return list_state([
        SimpleNamespace(group_number=group["group_number"], items=[SimpleNamespace(**row) for row in group["items"]])
        for group in groups
    ])


ACTIONS = {
    "delete": lambda m, shown: bulk_decide(m, "File Name", "a2", "delete", shown_state=_state(shown)),
    "lock": lambda m, shown: bulk_decide(m, "File Name", "a2", "__lock__", shown_state=_state(shown)),
    "keep best": lambda m, shown: apply_best_copy(m, 1, shown_state=_state(shown)),
}


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_the_answer_is_what_a_full_load_shows(manifest, act):
    before = load_review(manifest)["groups"]
    answer = act(manifest, before)
    assert _shown(before, answer) == load_review(manifest)["groups"] != before


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_only_the_touched_group_is_sent(manifest, act):
    """Catches: one press of "Keep best" sends 23 MB back for a list of 25,000 files."""
    answer = act(manifest, load_review(manifest)["groups"])
    assert [group["group_number"] for group in answer["groups"]] == [1]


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


def test_a_caller_that_does_not_say_what_it_shows_gets_the_whole_list(manifest):
    assert len(apply_best_copy(manifest, 1)["groups"]) == 2


def test_keep_best_never_writes_to_another_group(manifest):
    """Another window removed a group and the numbers moved. Catches: the files of a
    group the user did not press are marked for deletion."""
    pressed = load_review(manifest)["groups"][0]
    _change(manifest, "UPDATE migration_manifest SET outcome = 'ignored' WHERE group_id = 'g1'")
    now = load_review(manifest)["groups"]
    assert now[0]["group_number"] == pressed["group_number"]
    with pytest.raises(ValueError, match="group_changed"):
        apply_best_copy(manifest, 1, file_paths=[row["file_path"] for row in pressed["items"]])
    assert load_review(manifest)["groups"] == now


def test_the_number_of_a_list_is_the_one_the_window_computes():
    """The same list and number stand in frontend/src/lib/listState.test.ts."""
    def row(path, decision, locked):
        return SimpleNamespace(file_path=path, user_decision=decision, is_locked=locked)

    assert list_state([
        SimpleNamespace(group_number=1, items=[row("C:\\照片\\a.jpg", "delete", True), row("C:\\b.jpg", "", False)]),
        SimpleNamespace(group_number=2, items=[row("C:\\c.jpg", "ignore", False)]),
    ]) == 1422755840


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
def test_a_new_scan_that_ended_meanwhile_shows_its_groups(manifest, act, monkeypatch):
    """The same files, put together in another way. "Keep best" names a group by its
    number, so an old list would send the user to other files."""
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
    monkeypatch.setattr(action_service, "_load_vm", lambda path: loads.append(path) or real(path))
    apply_best_copy(manifest, 1)
    assert len(loads) == 1
