"""The way of grouping is a value in the list file: changing it moves no mark, and no file
that Execute would delete can go missing from what the window counts and names."""
from __future__ import annotations

import random
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web.main import create_app
from core.app_service import action_service
from core.app_service.action_service import bulk_decide
from core.app_service.execute_service import execute_decisions
from core.app_service.group_decision import decide_group
from core.app_service.review_service import (
    group_by,
    grouped_in,
    load_review,
    saved_list_state,
    set_decisions,
)
from infrastructure.list_settings import LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS
from infrastructure.manifest_repository import ManifestRepository, migrate_manifest_schema
from infrastructure.two_shots_facts import pair_of, write_two_shots
from scanner.dedup import ManifestRow
from scanner.look_alikes import Member, look_alike_groups
from scanner.manifest import write_manifest

# One burst of three shots: two copies of the first, two of the second, one alone.
# And a pair that no burst has joined.
FILES = {
    "p1.jpg": ("burst", "p1", 1), "p1b.jpg": ("burst", "p1", 1),
    "p2.jpg": ("burst", "p2", 2), "p2b.jpg": ("burst", "p2", 2),
    "p3.jpg": ("burst", "p3", 3),
    "q1.jpg": ("pair", None, 9), "q2.jpg": ("pair", None, 9),
}
COPIES = {"p1b.jpg", "p2b.jpg", "q2.jpg"}


class _List:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = str(folder / "m.sqlite")
        rows = [
            ManifestRow(
                source_path=str(folder / name), source_label="s", source_hash=name, phash=None,
                action="REVIEW_DUPLICATE" if name in COPIES else "", hamming_distance=None,
                duplicate_of=None, reason="", group_id=group, content_group_id=picture,
                score=0.4 if name in COPIES else 0.9, file_size_bytes=1, match_confidence="low" if name in COPIES else None,
                shot_date=datetime(2024, 5, 1, 12, 0, second),
            )
            for name, (group, picture, second) in FILES.items()
        ]
        for name in FILES:
            (folder / name).write_bytes(b"x")
        write_manifest(rows, Path(self.path))
        load_review(self.path)  # brings the file to the current schema

    def files(self, names: str) -> list[str]:
        return [str(self.folder / f"{name}.jpg") for name in names.split()]

    def group_by(self, way: str) -> None:
        ManifestRepository().set_grouping(self.path, way)

    def mark(self, names: str, decision: str = "delete") -> None:
        set_decisions(self.path, dict.fromkeys(self.files(names), decision))

    def groups(self) -> list[dict]:
        return load_review(self.path)["groups"]

    def names(self, *, listed: bool = True) -> list[str]:
        """The files of each group, in one text per group."""
        return [
            " ".join(sorted(Path(row["file_path"]).stem for row in group["items"]))
            for group in self.groups()
            if (group["group_number"] >= 0) is listed
        ]

    def stored(self) -> list[tuple]:
        with closing(sqlite3.connect(self.path)) as conn:
            return conn.execute("SELECT * FROM migration_manifest ORDER BY id").fetchall()

    def marks(self) -> set[str]:
        with closing(sqlite3.connect(self.path)) as conn:
            sql = "SELECT source_path FROM migration_manifest WHERE user_decision = 'delete'"
            return {Path(path).stem for (path,) in conn.execute(sql)}


@pytest.fixture()
def lib(tmp_path):
    return _List(tmp_path)


def test_a_stricter_way_splits_the_burst_and_the_wider_one_brings_it_back(lib):
    lib.mark("p1b")
    before, rows = load_review(lib.path), lib.stored()
    assert lib.names() == ["p1 p1b p2 p2b p3", "q1 q2"]
    lib.group_by(LOOK_ALIKES)
    strict = load_review(lib.path)
    assert lib.names() == ["p1 p1b", "p2 p2b", "q1 q2"]
    assert (strict["grouping"], strict["total_groups"], strict["total_files"]) == (LOOK_ALIKES, 3, 6)
    lib.group_by(LOOK_ALIKES_AND_BURSTS)
    assert load_review(lib.path) == before
    assert lib.stored() == rows


@pytest.mark.parametrize("change", [
    "DROP TABLE list_settings",
    "INSERT INTO list_settings VALUES ('grouping', 'one that a later version knows')",
], ids=["an old list", "a list of a newer version"])
def test_a_list_without_a_way_that_is_known_shows_as_before(lib, change):
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        conn.execute(change)
    assert load_review(lib.path)["grouping"] == LOOK_ALIKES_AND_BURSTS
    assert len(lib.names()) == 2


# ------------------------------------------- a marked file that is in no group now


@pytest.mark.parametrize("decision", ["delete", "ignore"])
def test_a_marked_file_that_is_left_alone_is_still_counted(lib, decision):
    """Catches: Execute deletes a file that no number, no list and no question has named."""
    lib.mark("p3", decision)
    lib.group_by(LOOK_ALIKES)
    assert lib.names(listed=False) == ["p3"]
    assert load_review(lib.path)["total_files"] == 6


def test_a_file_without_a_mark_that_is_left_alone_is_not_there(lib):
    lib.group_by(LOOK_ALIKES)
    assert lib.names(listed=False) == []


def test_a_mark_that_nobody_saw_stops_execute(lib):
    """The window grouped strictly. Then another one marks the file it does not show."""
    lib.group_by(LOOK_ALIKES)
    agreed = saved_list_state(lib.path)
    lib.mark("p3")
    with pytest.raises(ValueError, match="list_changed"):
        execute_decisions(lib.path, allowed_roots=[str(lib.folder)], shown_state=agreed)
    assert all((lib.folder / name).exists() for name in FILES)


def test_a_pattern_does_not_choose_what_the_list_does_not_show(lib):
    lib.mark("p3")
    lib.group_by(LOOK_ALIKES)
    assert bulk_decide(lib.path, "File Name", "p3", "")["matched"] == 0
    assert lib.marks() == {"p3"}


def test_the_file_that_was_the_last_of_its_group_does_not_come_back(lib):
    """Alone in the wide way too: Execute leaves such a mark alone, so nothing names it."""
    lib.mark("q2")
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        conn.execute("UPDATE migration_manifest SET outcome = 'deleted' WHERE source_path LIKE '%q1.jpg'")
    lib.group_by(LOOK_ALIKES)
    assert lib.names(listed=False) == []


# -------------------------------------------------- a press made for the other way


def test_the_best_of_each_group_is_refused_when_the_groups_are_others_now(lib):
    """Catches: "all but the best 1" of the burst, run on its parts, or the other way round."""
    lib.group_by(LOOK_ALIKES)
    before = lib.stored()
    with pytest.raises(ValueError, match="list_changed"):
        bulk_decide(lib.path, "Score", "__top_n__:1:desc", "delete", grouping=LOOK_ALIKES_AND_BURSTS)
    assert lib.stored() == before
    bulk_decide(lib.path, "Score", "__top_n__:1:asc", "delete", grouping=LOOK_ALIKES)
    assert lib.marks() == {"p1b", "p2b", "q2"}


def test_a_decision_about_the_whole_burst_is_refused_when_it_is_split(lib):
    lib.group_by(LOOK_ALIKES)
    with pytest.raises(ValueError, match="group_changed"):
        decide_group(lib.path, lib.files("p1 p1b p2 p2b p3"), delete_paths=lib.files("p1b"))
    assert lib.marks() == set()


# --------------------------------------------------------------- what was answered


def _burst(lib):
    return next(group for group in lib.groups() if group["member_count"] == 5)


def test_two_shots_of_one_second_ask_nothing_once_the_list_file_tells_them_apart(lib):
    """q1 and q2 are of the same second. Catches: the digits below it stay in the file."""
    def pair():
        return next(g for g in lib.groups() if g["items"][0]["file_path"] in lib.files("q1 q2"))

    assert (pair()["question"], pair()["other_moments"]) == ("low", False)
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        conn.execute("UPDATE migration_manifest SET subsec_time_original = '120' WHERE source_path LIKE '%q1.jpg'")
        conn.execute("UPDATE migration_manifest SET subsec_time_original = '480' WHERE source_path LIKE '%q2.jpg'")
    assert (pair()["question"], pair()["other_moments"]) == (None, True)


def test_what_was_answered_in_a_part_is_not_asked_again_in_the_whole(lib):
    assert _burst(lib)["question"] == "low"
    lib.group_by(LOOK_ALIKES)
    decide_group(lib.path, lib.files("p1 p1b"))
    assert [group["handled"] for group in lib.groups()] == [True, False, False]
    lib.group_by(LOOK_ALIKES_AND_BURSTS)
    # The other part is still open: the burst must not count as handled.
    assert (_burst(lib)["handled"], _burst(lib)["question"]) == (False, "low")
    lib.group_by(LOOK_ALIKES)
    decide_group(lib.path, lib.files("p2 p2b"))
    lib.group_by(LOOK_ALIKES_AND_BURSTS)
    burst = _burst(lib)
    assert (burst["handled"], burst["question"], burst["other_moments"]) == (False, None, True)


def test_a_copy_that_was_kept_in_a_part_is_not_offered_for_delete_in_the_whole(lib):
    """The user pressed Keep all on two proven copies. Catches: the burst offers one of
    them for delete again, and Enter there marks it."""
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        conn.execute("UPDATE migration_manifest SET action = 'EXACT', match_confidence = 'high' "
                     "WHERE source_path LIKE '%b.jpg'")

    def offered():
        rows = [row for group in lib.groups() for row in group["items"]]
        return [Path(row["file_path"]).name for row in rows if row["suggestion"] == "delete"]

    before = offered()
    lib.group_by(LOOK_ALIKES)
    decide_group(lib.path, lib.files("p1 p1b"))
    lib.group_by(LOOK_ALIKES_AND_BURSTS)
    kept = Path(lib.files("p1b")[0]).name
    assert kept in before
    assert offered() == [name for name in before if name != kept]
    # Once the whole is decided, Keep best can be asked for again.
    decide_group(lib.path, lib.files("p1 p1b p2 p2b p3"))
    assert offered() == before


def test_undo_of_the_whole_leaves_the_answer_about_a_part(lib):
    lib.group_by(LOOK_ALIKES)
    decide_group(lib.path, lib.files("p1 p1b"))
    lib.group_by(LOOK_ALIKES_AND_BURSTS)
    answer = decide_group(lib.path, lib.files("p1 p1b p2 p2b p3"))
    assert answer["handled_before"] is False
    set_decisions(lib.path, {}, handled=(answer["opened_by_undo"], False))
    lib.group_by(LOOK_ALIKES)
    assert [group["handled"] for group in lib.groups()] == [True, False, False]


def test_a_clip_keeps_its_skipped_photo_in_every_way(tmp_path):
    """The photo was skipped and stays on the disk. Catches: in the stricter way its clip
    is suggested for delete as one more copy of the other clips."""
    lib = _List(tmp_path)
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        # A photo that got its own picture number, beside its clip among the clips.
        conn.execute("UPDATE migration_manifest SET content_identifier = 'live', outcome = 'ignored' "
                     "WHERE source_path LIKE '%p3.jpg'")
        conn.execute("UPDATE migration_manifest SET content_identifier = 'live', source_path = ? "
                     "WHERE source_path LIKE '%p2b.jpg'", (str(tmp_path / "p3.mov"),))
    lib.group_by(LOOK_ALIKES)
    clip = next(row for group in lib.groups() for row in group["items"] if row["file_path"].endswith("p3.mov"))
    assert clip["photo_skipped"] is True


# --------------------------------------------------------- the short answer of a change


def _merged(shown: list[dict], new: dict) -> list[dict]:
    """What the window makes of it (frontend/src/lib/regroup.ts)."""
    gone = set(new["replaced"])
    rest = iter([group for group in shown if group["group_number"] >= 0
                 and not any(row["file_path"] in gone for row in group["items"])])
    listed = {group["group_number"]: group for group in new["groups"] if group["group_number"] >= 0}
    groups = [listed.get(n) or {**next(rest), "group_number": n} for n in range(1, new["total_groups"] + 1)]
    assert next(rest, None) is None
    return groups + [group for group in new["groups"] if group["group_number"] < 0]


@pytest.mark.parametrize("seed", range(12))
def test_the_short_answer_gives_the_same_list_as_a_new_read(tmp_path, seed):
    """Catches: a group that is missing, doubled, in another place or under another number
    after a change of the way, against what the file holds."""
    chance = random.Random(seed)
    lib = _List(tmp_path)
    rows = []
    for i in range(60):
        group, picture = chance.randrange(12), chance.randrange(4)
        name = f"{i}.{chance.choice(['heic', 'mov', 'jpg'])}"
        rows.append(ManifestRow(
            source_path=str(tmp_path / name), source_label="s", source_hash=name, phash=None,
            action=chance.choice(["", "REVIEW_DUPLICATE"]), hamming_distance=None, duplicate_of=None, reason="",
            group_id=f"g{group}", content_group_id=f"g{group}-{picture}" if group % 3 else None,
            content_identifier=chance.choice([None, None, f"live{i % 7}"]), file_size_bytes=i,
        ))
    write_manifest(rows, Path(lib.path))
    set_decisions(lib.path, {
        row.source_path: chance.choice(["delete", "ignore"]) for row in rows if chance.random() < 0.4
    })
    for way in (LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS):
        shown = load_review(lib.path)
        before = grouped_in(lib.path, way)
        assert load_review(lib.path) == shown  # only asked
        assert group_by(lib.path, way) == before
        now = load_review(lib.path)
        assert _merged(shown["groups"], before) == now["groups"]
        assert (before["total_groups"], before["total_files"]) == (now["total_groups"], now["total_files"])


def test_the_way_through_the_api(lib):
    with TestClient(create_app()) as client:
        asked = client.get("/api/grouping", params={"path": lib.path, "grouping": LOOK_ALIKES})
        assert (asked.status_code, asked.json()["total_groups"]) == (200, 3)
        assert client.get("/api/manifest", params={"path": lib.path}).json()["grouping"] == LOOK_ALIKES_AND_BURSTS
        body = {"manifest_path": lib.path, "grouping": LOOK_ALIKES}
        assert client.post("/api/grouping", json=body).json() == asked.json()
        assert client.get("/api/manifest", params={"path": lib.path}).json()["grouping"] == LOOK_ALIKES
        assert client.post("/api/grouping", json={**body, "grouping": "by colour"}).status_code == 422
        assert client.post("/api/grouping", json={**body, "manifest_path": lib.path + "x"}).status_code == 404


# ------------------------------------------- a Live Photo that a burst has joined

# As the scan stores a burst of Live Photos: a photo without a copy and its clip have
# each their own content group. The first photo has a copy, with a clip of its own.
LIVE = {
    "s1.heic": ("s1.heic", "one"), "s1.mov": ("s1.mov", "one"),
    "s1b.heic": ("s1.heic", "one"), "s1b.mov": ("s1.mov", "one"),
    "s2.heic": ("s2.heic", "two"), "s2.mov": ("s2.mov", "two"),
    "s3.heic": ("s3.heic", "three"), "s3.mov": ("s3.mov", "three"),
}


def _live_list(folder: Path) -> _List:
    lib = _List(folder)
    write_manifest([
        ManifestRow(
            source_path=str(folder / name), source_label="s", source_hash=name, phash=None, action="",
            hamming_distance=None, duplicate_of=None, reason="", group_id="burst",
            content_group_id=picture, content_identifier=capture, file_size_bytes=1,
        )
        for name, (picture, capture) in LIVE.items()
    ], Path(lib.path))
    return lib


def _shown(lib: _List) -> list[tuple[bool, list[str], bool]]:
    """Of each group: is it listed, its files, and does every file know its Live Photo."""
    return [
        (group["group_number"] >= 0, sorted(Path(row["file_path"]).name for row in group["items"]),
         all(row["live_capture"] for row in group["items"]))
        for group in lib.groups()
    ]


FIRST = ["s1.heic", "s1.mov", "s1b.heic", "s1b.mov"]


def test_a_photo_and_its_clip_are_never_apart(tmp_path):
    """Catches: the photo and its clip in two groups. Then no rule links them, and a clip
    stays marked for delete when its photo is kept, skipped or left because of its lock."""
    lib = _live_list(tmp_path)
    set_decisions(lib.path, {str(tmp_path / name): "delete" for name in ("s2.heic", "s2.mov", "s3.mov")})
    lib.group_by(LOOK_ALIKES)
    # Of the third only the clip is marked. Its photo comes along: Keep has to find both.
    listed, *others = _shown(lib)
    assert listed == (True, FIRST, True)
    assert sorted(others) == [(False, ["s2.heic", "s2.mov"], True), (False, ["s3.heic", "s3.mov"], True)]


def test_one_live_photo_is_no_group(tmp_path):
    lib = _live_list(tmp_path)
    lib.group_by(LOOK_ALIKES)
    assert _shown(lib) == [(True, FIRST, True)]


def test_a_list_of_an_older_version_learns_which_files_are_one_live_photo(tmp_path):
    lib = _live_list(tmp_path)
    set_decisions(lib.path, {str(tmp_path / "s2.mov"): "delete"})
    lib.group_by(LOOK_ALIKES)
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        conn.execute("ALTER TABLE migration_manifest DROP COLUMN look_alike_group_id")
    assert _shown(lib) == [(True, FIRST, True), (False, ["s2.heic", "s2.mov"], True)]


def test_one_capture_brings_its_two_pictures_together():
    """An original and its edited version, with the same clip beside each of them."""
    assert _groups_of([
        ("o.heic", "g", "o", "live"), ("e.heic", "g", "e", "live"),
        ("o.mov", "g", "clip", "live"), ("e.mov", "g", "clip", "live"),
        ("x.jpg", "g", "x", None),
        # The same photo once more, in another burst: that stays another group.
        ("far.heic", "h", "far", "live"), ("far2.jpg", "h", "far2", None),
    ]) == {0: "clip", 1: "clip"}


def _groups_of(rows: list[tuple]) -> dict[int, str]:
    return look_alike_groups(Member(i, *row) for i, row in enumerate(rows))


def test_the_files_of_one_recording_stay_together():
    """They show the same thing, which no burst and no moved camera has to say. In a group of
    its own the converted file would be in no list at all."""
    rows = [
        ("film.mov", "g", "a", None), ("film2.mov", "g", "a", None), ("film.mp4", "g", "b", None),
        # Clips that a burst brought together with their photos are no such files.
        ("s1.heic", "h", "s1", "live 1"), ("s1.mov", "h", "c1", "live 1"),
        ("s2.heic", "h", "s2", "live 2"), ("s2.mov", "h", "c2", "live 2"),
    ]
    found = _groups_of(rows)
    groups = [found.get(i, content) for i, (_, _, content, _) in enumerate(rows)]
    assert [groups.index(group) for group in groups] == [0, 0, 0, 3, 3, 5, 5]


def test_a_file_in_two_groups_stays_with_its_clip_in_both():
    """Catches: what is found for the second group, written on the row in the first."""
    rows = [
        ("s.heic", "g", "s", "live"), ("s.mov", "g", "clip", "live"), ("g.jpg", "g", "a", None),
        ("s.heic", "h", "t", "live"), ("s.mov", "h", "clip2", "live"), ("h.jpg", "h", "b", None),
    ]
    found = _groups_of(rows)
    assert found[0] == found[1] != found[3] == found[4]
    assert set(found) == {0, 1, 3, 4}


def test_a_large_old_list_opens_at_once(tmp_path):
    """Catches: one read of the whole table for each Live Photo (11 s for 4,000 of them).
    A second window then gave up waiting."""
    lib = _List(tmp_path)
    kinds = ("heic", "mov")
    write_manifest([
        ManifestRow(
            source_path=f"{i}.{kind}", source_label="s", source_hash=str(i), phash=None, action="",
            hamming_distance=None, duplicate_of=None, reason="", group_id=f"burst{i // 5}",
            content_group_id=f"{i}.{kind}", content_identifier=f"live{i}",
        )
        for i in range(4000) for kind in kinds
    ], Path(lib.path))
    with closing(sqlite3.connect(lib.path)) as conn:
        with conn:
            conn.execute("ALTER TABLE migration_manifest DROP COLUMN look_alike_group_id")
        steps = 0

        def count() -> None:
            nonlocal steps
            steps += 1

        conn.set_progress_handler(count, 1000)
        migrate_manifest_schema(conn)
        sql = "SELECT COUNT(*) FROM migration_manifest WHERE look_alike_group_id LIKE 'alone:%'"
        assert conn.execute(sql).fetchone() == (8000,)
    assert steps < 5_000  # in thousands of database steps, so no clock is needed


@pytest.mark.parametrize("action", ["__lock__", "__unlock__", "delete"])
def test_nothing_is_written_when_the_way_changes_during_a_press(lib, monkeypatch, action):
    """Catches: "the best 1 of each group" of the burst, locked or marked after another
    window has split it."""
    read = action_service._load_vm

    def and_then_another_window(path, way):
        vm = read(path, way)
        lib.group_by(LOOK_ALIKES)
        return vm

    monkeypatch.setattr(action_service, "_load_vm", and_then_another_window)
    before = lib.stored()
    with pytest.raises(ValueError, match="list_changed"):
        bulk_decide(lib.path, "Score", "__top_n__:1:desc", action)
    assert lib.stored() == before


def test_two_shots_ask_nothing_in_a_way_that_is_chosen_later(lib):
    """The window gets only the groups that differ then, from another query."""
    with closing(sqlite3.connect(lib.path)) as conn, conn:
        write_two_shots(conn, {pair_of("p1b.jpg", "p1.jpg")})
    changed = {
        " ".join(sorted(Path(row["file_path"]).stem for row in group["items"])): group["question"]
        for group in grouped_in(lib.path, LOOK_ALIKES)["groups"]
    }
    assert changed == {"p1 p1b": None, "p2 p2b": "low"}
