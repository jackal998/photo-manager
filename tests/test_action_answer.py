"""What a bulk action answers: the list as a full load would give it, without one."""
from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from core.app_service import action_service
from core.app_service.action_service import apply_best_copy, bulk_decide
from core.app_service.review_service import load_review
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


ACTIONS = {
    "delete": lambda m: bulk_decide(m, "File Name", "a2", "delete"),
    "lock": lambda m: bulk_decide(m, "File Name", "a2", "__lock__"),
    "keep best": lambda m: apply_best_copy(m, 1),
}


@pytest.mark.parametrize("act", ACTIONS.values(), ids=ACTIONS)
def test_the_answer_is_what_a_full_load_shows(manifest, act):
    before = load_review(manifest)["groups"]
    answer = act(manifest)
    assert answer["groups"] == load_review(manifest)["groups"] != before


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
    answer = act(manifest)
    assert answer["groups"] == load_review(manifest)["groups"]
    assert len(answer["groups"]) == groups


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
    ACTIONS["keep best"](manifest)
    assert len(loads) == 1
