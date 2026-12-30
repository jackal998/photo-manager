"""R-REVIEW-7 on the server: the clip of a photo that stays on the disk is not deleted.

A skipped photo leaves the review but stays on the disk. The clip of a Live Photo goes
to the Recycle Bin only with its photo, so its delete mark goes in the same write. A
photo that Execute could not delete stays too, and its clip with it.
"""
from __future__ import annotations

import os
import random
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from core.app_service import action_service
from core.app_service.action_service import bulk_decide
from core.app_service.execute_service import (
    execute_decisions,
    prune_singletons,
    remove_from_review,
    restore_to_review,
)
from core.app_service.live_clips import CLIP_PHOTO_NOT_DELETED
from core.app_service.lock_gate import LockedRowsError
from core.app_service.review_service import load_review
from core.services.interfaces import DeleteResult
from infrastructure.delete_service import DeleteService
from infrastructure.manifest_repository import DecisionWrite, DeleteSession, ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

# Two Live Photos of one scene, and a copy of the second one in another folder.
NAMES = ("best.jpg", "best.mov", "dup.jpg", "dup.mov", "copy/dup.jpg")


class List:
    """A list file with one group, read and written by the names of its files."""

    def __init__(self, folder: Path, names: tuple[str, ...] = NAMES) -> None:
        self.folder = folder
        self.path = str(folder / "m.sqlite")
        rows = [
            ManifestRow(
                source_path=self.full(name), source_label="s",
                action="" if name.startswith("best") else "EXACT",
                source_hash=name, phash=None, hamming_distance=None, duplicate_of=None,
                reason="", group_id="g1", file_size_bytes=1,
                score=None if name.endswith(".mov") else 0.9 if name.startswith("best") else 0.5,
                content_identifier=Path(name).stem,
            )
            for name in names
        ]
        write_manifest(rows, Path(self.path))
        load_review(self.path)  # brings the file to the current schema

    def full(self, name: str) -> str:
        return str(self.folder / name)

    def write(self, decision: str, *names: str) -> None:
        with ManifestRepository().write_txn(self.path, verb="set_decision") as txn:
            txn.write_decisions([DecisionWrite(self.full(name), decision) for name in names], confirmed=())

    def lock(self, *names: str) -> None:
        locks = {self.full(name): True for name in names}
        ManifestRepository().batch_update_lock_state(self.path, locks, verb="bulk_lock")

    def _names(self, where: str) -> list[str]:
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(f"SELECT source_path FROM migration_manifest WHERE {where}").fetchall()
        return [Path(path).relative_to(self.folder).as_posix() for (path,) in rows]

    def to_delete(self) -> list[str]:
        """What Execute would delete."""
        return self._names("outcome = '' AND user_decision = 'delete'")

    def on_disk(self) -> list[str]:
        files = [file for file in self.folder.rglob("*") if file.suffix in (".jpg", ".heic", ".mov")]
        return sorted(file.relative_to(self.folder).as_posix() for file in files)

    def locked(self) -> list[str]:
        return self._names("is_locked = 1")

    def skipped(self) -> list[str]:
        return self._names("outcome = 'ignored'")

    def skip(self, *names: str, unmark: tuple[str, ...] = (), confirmed: tuple[str, ...] = ()) -> dict:
        return remove_from_review(
            self.path, list(map(self.full, names)),
            confirmed_locked=list(map(self.full, confirmed)), unmark=list(map(self.full, unmark)),
        )

    def restore(self, *names: str, **more: tuple[str, ...]) -> dict:
        named = {key: list(map(self.full, paths)) for key, paths in more.items()}
        return restore_to_review(self.path, list(map(self.full, names)), **named)

    def set_action(self, pattern: str, action: str, **more: object) -> list[str]:
        answer = bulk_decide(self.path, "File Name", pattern, action, **more)
        return [Path(path).name for path in answer["freed_clips"]]

    def rows(self) -> dict[str, dict]:
        [group] = load_review(self.path)["groups"]
        return {Path(row["file_path"]).relative_to(self.folder).as_posix(): row for row in group["items"]}


@pytest.fixture()
def live(tmp_path) -> List:
    """The photo and the clip of ``dup`` are marked for delete."""
    made = List(tmp_path)
    made.write("delete", "dup.jpg", "dup.mov")
    return made


class TestSkipNow:
    def test_frees_the_clip_and_does_not_skip_it(self, live):
        answer = live.skip("dup.jpg", unmark=("dup.mov",))
        assert answer["removed"] == 1
        assert live.to_delete() == []
        assert live.skipped() == ["dup.jpg"]

    def test_changes_no_other_mark_of_a_clip(self, live):
        live.write("ignore", "dup.mov")
        live.skip("dup.jpg", unmark=("dup.mov",))
        assert live.rows()["dup.mov"]["user_decision"] == "ignore"

    def test_a_locked_clip_is_refused_with_the_photo_and_nothing_is_written(self, live):
        live.lock("dup.jpg", "dup.mov")
        with pytest.raises(LockedRowsError) as refusal:
            live.skip("dup.jpg", unmark=("dup.mov",))
        assert sorted(refusal.value.locked_paths) == [live.full("dup.jpg"), live.full("dup.mov")]
        assert live.to_delete() == ["dup.jpg", "dup.mov"]
        live.skip("dup.jpg", unmark=("dup.mov",), confirmed=("dup.jpg", "dup.mov"))
        assert (live.to_delete(), live.locked()) == ([], [])

    def test_the_undo_marks_the_clip_that_stayed_in_the_review_again(self, live):
        live.skip("dup.jpg", unmark=("dup.mov",))
        answer = live.restore("dup.jpg", mark=("dup.mov",), relock=("dup.mov",))
        assert answer["restored"] == 2
        assert live.to_delete() == ["dup.jpg", "dup.mov"]
        assert live.locked() == ["dup.mov"]

    def test_the_undo_marks_a_clip_again_that_a_prune_took_out(self, tmp_path):
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov"))
        live.write("delete", "dup.jpg", "dup.mov")
        live.skip("best.jpg", "dup.jpg", unmark=("dup.mov",))
        prune_singletons(live.path, paths=[live.full("dup.mov")])
        assert len(live.skipped()) == 3
        live.restore("best.jpg", "dup.jpg", "dup.mov", mark=("dup.mov",))
        assert live.to_delete() == ["dup.jpg", "dup.mov"]

    def test_the_undo_leaves_a_clip_with_another_mark_alone(self, live):
        """Another window has put it on Skip since."""
        live.skip("dup.jpg", unmark=("dup.mov",))
        live.write("ignore", "dup.mov")
        live.restore("dup.jpg", mark=("dup.mov",))
        assert live.to_delete() == ["dup.jpg"]


class Bin:
    """In place of the Recycle Bin: files go one by one, and ``on`` may stop one."""

    def __init__(self, live: List) -> None:
        self.live = live
        self.taken: list[str] = []
        self.on: dict[str, Callable[[], object]] = {}

    def take(self, paths: list[str]) -> DeleteResult:
        [path] = paths
        name = Path(path).relative_to(self.live.folder).as_posix()
        if (reason := self.on.get(name, lambda: None)()) is not None:
            return DeleteResult(success_paths=[], failed=[(path, reason)])
        os.remove(path)
        self.taken.append(name)
        return DeleteResult(success_paths=[path], failed=[])


class TestExecute:
    """A photo that could not be deleted keeps its clip."""

    @pytest.fixture(autouse=True)
    def _own_profile(self, tmp_path_factory, monkeypatch):
        profile = str(tmp_path_factory.mktemp("profile"))
        for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA"):
            monkeypatch.setenv(name, profile)

    @pytest.fixture()
    def make(self, tmp_path, monkeypatch):
        """A list with real files, all marked but those that start with ``best``."""

        def made(*names: str) -> tuple[List, Bin]:
            live = List(tmp_path, names)
            for name in names:
                Path(live.full(name)).parent.mkdir(exist_ok=True)
                Path(live.full(name)).write_bytes(b"x")
            live.write("delete", *(name for name in names if not name.startswith("best")))
            trash = Bin(live)
            monkeypatch.setattr(DeleteService, "delete_to_recycle", trash.take)
            return live, trash

        return made

    @pytest.mark.skipif(sys.platform != "win32", reason="an open file can be deleted elsewhere")
    def test_a_photo_that_another_program_holds_open_keeps_its_clip(self, make):
        """The real failure: nothing stands in for the delete here."""
        live, _ = make("best.jpg", "best.mov", "dup.mov", "dup.jpg")
        with open(live.full("dup.jpg"), "rb"):
            answer = execute_decisions(live.path, recycle=False)
            assert live.on_disk() == ["best.jpg", "best.mov", "dup.jpg", "dup.mov"]
        reasons = {Path(path).name: reason for path, reason in answer["failed"]}
        assert reasons["dup.mov"] == CLIP_PHOTO_NOT_DELETED
        assert "WinError 32" in reasons["dup.jpg"]
        assert sorted(live.to_delete()) == ["dup.jpg", "dup.mov"]

        assert execute_decisions(live.path, recycle=False)["failed"] == []
        assert live.on_disk() == ["best.jpg", "best.mov"]

    def test_a_clip_goes_straight_after_its_photos(self, make):
        live, trash = make("best.jpg", "a.mov", "b.mov", "a.jpg", "a.heic", "b.jpg", "c.jpg")
        execute_decisions(live.path)
        assert trash.taken == ["a.jpg", "a.heic", "a.mov", "b.jpg", "b.mov", "c.jpg"]

    def test_one_of_two_photos_beside_it_is_enough_to_keep_it(self, make):
        live, trash = make("best.jpg", "dup.mov", "dup.jpg", "dup.heic")
        trash.on["dup.jpg"] = lambda: "file is in use by another process"
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg", "dup.jpg", "dup.mov"]

    @pytest.mark.parametrize("change", [lambda live: live.lock("dup.jpg"), lambda live: live.write("", "dup.jpg")])
    def test_a_photo_that_was_locked_or_kept_meanwhile_keeps_its_clip(self, make, change):
        live, trash = make("best.jpg", "a.jpg", "dup.jpg", "dup.mov")
        trash.on["a.jpg"] = lambda: change(live)
        answer = execute_decisions(live.path)
        assert trash.taken == ["a.jpg"]
        assert answer["failed"][-1] == [live.full("dup.mov"), CLIP_PHOTO_NOT_DELETED]

    def test_the_last_clip_stays_for_a_copy_that_could_not_be_deleted(self, make):
        """Here because the copy lies outside the folders the app may touch."""
        live, _ = make("best.jpg", "in/dup.jpg", "in/dup.mov", "out/dup.jpg")
        answer = execute_decisions(live.path, allowed_roots=[live.full("in")])
        assert live.on_disk() == ["best.jpg", "in/dup.mov", "out/dup.jpg"]
        assert answer["failed"][-1] == [live.full("in/dup.mov"), CLIP_PHOTO_NOT_DELETED]

    @pytest.mark.parametrize("own", ["copy/dup.mov", "best/dup.mov"])
    def test_a_copy_that_stays_with_a_clip_needs_no_other(self, make, own):
        """Its own clip, or one that is not marked."""
        live, trash = make("best.jpg", "dup.jpg", "dup.mov", "copy/dup.jpg", own)
        trash.on["copy/dup.jpg"] = lambda: "in use"
        execute_decisions(live.path)
        assert live.on_disk() == sorted(["best.jpg", "copy/dup.jpg", own])

    def test_only_one_clip_stays_for_that_copy(self, make):
        live, trash = make("best.jpg", "a/dup.jpg", "a/dup.mov", "b/dup.jpg", "b/dup.mov", "copy/dup.jpg")
        trash.on["copy/dup.jpg"] = lambda: "in use"
        execute_decisions(live.path)
        assert live.on_disk() == ["a/dup.mov", "best.jpg", "copy/dup.jpg"]

    def test_a_clip_that_was_chosen_alone_goes(self, make):
        live, trash = make("best.jpg", "dup.jpg", "dup.mov")
        execute_decisions(live.path, scope_paths=[live.full("dup.mov")])
        assert trash.taken == ["dup.mov"]

    def test_a_photo_that_was_gone_already_keeps_no_clip(self, make):
        live, trash = make("best.jpg", "dup.jpg", "dup.mov")
        os.remove(live.full("dup.jpg"))
        assert execute_decisions(live.path)["missing"] == [live.full("dup.jpg")]
        assert trash.taken == ["dup.mov"]

    def test_a_photo_that_the_disk_did_not_show_for_a_moment_keeps_its_clip(self, make, monkeypatch):
        """The connection to a network drive was gone while the photo had its turn."""
        live, trash = make("best.jpg", "dup.jpg", "dup.mov")
        exists, away = os.path.exists, [live.full("dup.jpg")] * 2  # it is looked for twice

        def seen(path: str) -> bool:
            if path in away:
                away.remove(path)
                return False
            return exists(path)

        monkeypatch.setattr(os.path, "exists", seen)
        answer = execute_decisions(live.path)
        assert answer["missing"] == [live.full("dup.jpg")]
        assert answer["failed"] == [[live.full("dup.mov"), CLIP_PHOTO_NOT_DELETED]]
        assert trash.taken == []

    def test_a_photo_whose_folder_was_away_and_is_back_keeps_its_clip(self, make):
        """Also when another clip stays: this one is about the photo beside it."""
        live, trash = make("best.jpg", "a/dup.jpg", "b/dup.jpg", "a/dup.mov", "best/dup.mov")
        os.rename(live.full("a"), live.full("away"))
        trash.on["b/dup.jpg"] = lambda: os.rename(live.full("away"), live.full("a"))
        answer = execute_decisions(live.path)
        assert answer["missing"] == [live.full("a/dup.jpg")]
        assert answer["failed"] == [[live.full("a/dup.mov"), CLIP_PHOTO_NOT_DELETED]]
        assert trash.taken == ["b/dup.jpg"]
        assert live.on_disk() == ["a/dup.jpg", "a/dup.mov", "best.jpg", "best/dup.mov"]

    def test_a_photo_that_the_list_still_shows_keeps_its_clip_until_the_next_execute(
        self, make, monkeypatch
    ):
        """The photo is deleted, but the list file could not be written."""
        live, trash = make("best.jpg", "dup.jpg", "dup.mov")
        with monkeypatch.context() as patch:
            patch.setattr(DeleteSession, "record_deleted", Mock(side_effect=sqlite3.OperationalError("full")))
            answer = execute_decisions(live.path)
        assert (answer["db_write_failed"], answer["failed"]) == ([live.full("dup.jpg")], [])
        assert live.on_disk() == ["best.jpg", "dup.mov"]
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg"]

    def test_when_the_app_stops_between_the_two_the_clip_is_left_with_its_mark(self, make):
        live, trash = make("best.jpg", "best.mov", "dup.jpg", "dup.mov")
        trash.on["dup.mov"] = Mock(side_effect=KeyboardInterrupt)
        with pytest.raises(KeyboardInterrupt):
            execute_decisions(live.path)
        assert (live.on_disk(), live.to_delete()) == (["best.jpg", "best.mov", "dup.mov"], ["dup.mov"])
        trash.on.clear()
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg", "best.mov"]

    def test_a_clip_that_was_left_once_is_not_taken_by_the_next_execute(self, make):
        """Its own photo is deleted by now, and the copy is in use once more."""
        live, trash = make("best.jpg", "a/dup.jpg", "a/dup.mov", "b/dup.jpg")
        trash.on["b/dup.jpg"] = lambda: "in use"
        for _ in range(2):
            answer = execute_decisions(live.path)
            assert answer["failed"][-1] == [live.full("a/dup.mov"), CLIP_PHOTO_NOT_DELETED]
        assert live.on_disk() == ["a/dup.mov", "b/dup.jpg", "best.jpg"]
        trash.on.clear()
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg"]

    def test_the_last_clip_stays_for_a_copy_whose_folder_is_away(self, make):
        live, trash = make("best.jpg", "a/dup.jpg", "a/dup.mov", "b/dup.jpg")
        os.rename(live.full("b"), live.full("away"))
        answer = execute_decisions(live.path)
        assert answer["missing"] == [live.full("b/dup.jpg")]
        assert live.to_delete() == ["a/dup.mov", "b/dup.jpg"]
        os.rename(live.full("away"), live.full("b"))
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg"]

    def test_but_not_for_a_copy_that_is_gone_from_its_folder(self, make):
        """Else no Execute would ever take the clip."""
        live, _ = make("best.jpg", "a/dup.jpg", "a/dup.mov", "b/dup.jpg", "b/other.jpg")
        os.remove(live.full("b/dup.jpg"))
        execute_decisions(live.path)
        assert live.on_disk() == ["best.jpg"]

    @pytest.mark.parametrize("stay", [lambda live: live.skip("b/dup.jpg"), lambda live: live.write("", "b/dup.jpg")])
    def test_the_last_clip_stays_for_a_copy_that_was_skipped_or_kept(self, make, stay):
        live, _ = make("best.jpg", "a/dup.jpg", "a/dup.mov", "b/dup.jpg")
        stay(live)
        for _ in range(2):
            assert execute_decisions(live.path)["failed"] == [[live.full("a/dup.mov"), CLIP_PHOTO_NOT_DELETED]]
        assert live.on_disk() == ["a/dup.mov", "b/dup.jpg", "best.jpg"]
        # The way out: Keep on the clip itself.
        live.write("", "a/dup.mov")
        assert execute_decisions(live.path)["failed"] == []

    def test_a_clip_that_is_in_the_list_only_does_not_count_as_one_that_stays(self, make):
        live, _ = make("best.jpg", "a/dup.jpg", "a/dup.mov", "best/dup.jpg", "best/dup.mov")
        os.remove(live.full("best/dup.mov"))
        execute_decisions(live.path)
        assert live.on_disk() == ["a/dup.mov", "best.jpg", "best/dup.jpg"]

    def test_a_clip_next_to_a_photo_that_is_kept_was_chosen_by_itself(self, make):
        live, trash = make("best.jpg", "dup.jpg", "dup.mov", "dup.heic", "copy/dup.jpg")
        live.write("", "dup.jpg", "copy/dup.jpg")
        execute_decisions(live.path)
        assert trash.taken == ["dup.heic", "dup.mov"]

    @pytest.mark.parametrize("in_use", ["dup.jpg", "dup.heic"])
    def test_a_clip_in_two_groups_waits_for_its_photos_in_both(self, make, in_use):
        live, trash = make("best.jpg", "dup.jpg", "dup.mov", "dup.heic")
        with closing(sqlite3.connect(live.path)) as conn, conn:
            conn.execute("UPDATE migration_manifest SET group_id = 'g2' WHERE source_path = ?", (live.full("dup.heic"),))
            columns = [row[1] for row in conn.execute("PRAGMA table_info(migration_manifest)") if row[1] != "id"]
            names = ", ".join(columns)
            values = ", ".join("'g2'" if name == "group_id" else name for name in columns)
            conn.execute(
                f"INSERT INTO migration_manifest ({names}) SELECT {values} FROM migration_manifest"
                " WHERE source_path = ?", (live.full("dup.mov"),),
            )
        trash.on[in_use] = lambda: "in use"
        execute_decisions(live.path)
        assert live.on_disk() == sorted(["best.jpg", in_use, "dup.mov"])

    @pytest.mark.parametrize("seed", range(120))
    def test_any_failures_leave_no_photo_without_its_clip(self, make, seed):
        """Several Executes in a row. Each time some files are in use, and some folders away."""
        chance = random.Random(seed)
        folders = ["", "a/", "b/"][: chance.randint(1, 3)]
        names = [f"{folder}dup{kind}" for folder in folders for kind in (".jpg", ".heic", ".mov")]
        names = [name for name in names if chance.random() < 0.8]
        live, trash = make("best.jpg", "best2.jpg", *chance.sample(names, len(names)))
        some = lambda p: [name for name in names if chance.random() < p]  # noqa: E731
        live.write("", *some(0.2))
        if skipped := some(0.1):
            live.skip(*skipped)
        for name in some(0.05):
            os.remove(live.full(name))
        deleted: set[str] = set()
        for _ in range(3):
            planned = live.to_delete()
            trash.on = {name: lambda: "in use" for name in planned if chance.random() < 0.35}
            away = [folder for folder in folders if folder and chance.random() < 0.15]
            for folder in away:
                if Path(live.full(folder)).is_dir():
                    os.rename(live.full(folder), live.full("away-" + folder))
            answer = execute_decisions(live.path)
            self._check(live, names, planned, deleted, answer)
            deleted |= {name for name in planned if name in trash.taken}
            for folder in away:
                if Path(live.full("away-" + folder)).is_dir():
                    os.rename(live.full("away-" + folder), live.full(folder))

    @staticmethod
    def _check(live: List, names: list[str], planned: list[str], deleted: set[str], answer: dict) -> None:
        """The rule once more, from what is on the disk after an Execute."""
        disk = [name for name in names if Path(live.full(name)).exists()]
        taken = [name for name in planned if live.full(name) in answer["success_paths"]]
        clips = {name for name in names if name.endswith(".mov")}
        photos = [name for name in names if name not in clips and name not in deleted and name not in taken]
        staying = [name for name in photos if name in disk or not Path(live.full(name)).parent.is_dir()]
        reasons = {Path(path).relative_to(live.folder).as_posix(): reason for path, reason in answer["failed"]}
        # The user is told of every file that it left behind, and of no other one.
        assert sorted(reasons) == sorted(name for name in planned if name in disk)
        gone = [name for name in planned if name not in disk and name not in taken]
        assert sorted(answer["missing"]) == sorted(map(live.full, gone))
        for clip in clips.intersection(planned):
            beside = [clip.replace(".mov", kind) for kind in (".jpg", ".heic")]
            beside = [name for name in beside if name in names]
            is_alone = not any(name in planned or name in deleted for name in beside) or any(
                name not in planned and name not in deleted for name in beside
            )
            failed_beside = [name for name in beside if name in planned and name in disk]
            if clip in taken:
                assert failed_beside == [], f"{clip} went without its photo"
                assert is_alone or not staying or clips.intersection(disk), "the last clip went"
            elif reasons.get(clip) == CLIP_PHOTO_NOT_DELETED:
                assert failed_beside or (staying and not is_alone), f"{clip} stays for nothing"


class TestThePhotoWasSkippedBefore:
    def test_the_clip_says_so_and_keep_best_leaves_it(self, live):
        assert live.rows()["dup.mov"]["photo_skipped"] is False
        live.skip("dup.jpg", unmark=("dup.mov",))
        rows = live.rows()
        assert [name for name, row in rows.items() if row["photo_skipped"]] == ["dup.mov"]
        assert rows["dup.mov"]["suggestion"] != "delete"

    def test_a_photo_in_another_folder_is_not_its_photo(self, live):
        live.skip("copy/dup.jpg")
        assert not any(row["photo_skipped"] for row in live.rows().values())


class TestSetAction:
    @pytest.mark.parametrize("action", ["", "__ignore__"])
    def test_keep_and_skip_free_the_clip_of_the_photo_it_finds(self, live, action):
        assert live.set_action(r"^dup\.jpg$", action) == ["dup.mov"]
        assert live.to_delete() == []

    def test_a_clip_that_the_pattern_finds_is_not_named_twice(self, live):
        assert live.set_action("dup", "") == []
        assert live.to_delete() == []

    def test_delete_marks_only_the_files_that_the_pattern_finds(self, live):
        live.write("", "dup.jpg", "dup.mov")
        assert live.set_action("best.mov", "delete") == []
        assert live.to_delete() == ["best.mov"]

    def test_a_locked_clip_is_refused_by_name_or_left(self, live):
        live.lock("dup.mov")
        with pytest.raises(LockedRowsError) as refusal:
            live.set_action(r"^best|^dup\.jpg$", "")
        assert refusal.value.locked_paths == [live.full("dup.mov")]
        assert live.to_delete() == ["dup.jpg", "dup.mov"]
        assert live.set_action(r"^dup\.jpg$", "", skip_locked=True) == []
        assert live.to_delete() == ["dup.mov"]

    def test_a_photo_that_is_left_for_its_lock_frees_no_clip(self, tmp_path):
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov"))
        live.write("delete", "dup.jpg", "dup.mov")
        live.lock("dup.jpg")
        assert live.set_action(r"^dup\.jpg$", "", skip_locked=True) == []
        assert live.to_delete() == ["dup.jpg", "dup.mov"]

    @pytest.mark.parametrize("is_clip_marked", [False, True])
    @pytest.mark.parametrize("is_photo_marked", [False, True])
    @pytest.mark.parametrize("is_locked", [False, True])
    @pytest.mark.parametrize("action", ["delete", "", "__ignore__"])
    def test_a_clip_that_it_finds_with_its_photo_is_always_kept_but_deleted_only_with_it(
        self, tmp_path, action, is_locked, is_photo_marked, is_clip_marked
    ):
        """Delete leaves the clip of a photo that is left for its lock. Keep and Skip do not."""
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov"))
        before = [name for name, is_marked in
                  (("dup.jpg", is_photo_marked), ("dup.mov", is_clip_marked)) if is_marked]
        live.write("delete", *before)
        if is_locked:
            live.lock("dup.jpg")
        answer = bulk_decide(live.path, "File Name", "^dup", action, skip_locked=True)
        changed = [Path(path).name for path in answer["affected_paths"]]
        assert (answer["matched"], answer["freed_clips"]) == (len(changed), [])
        if action == "delete":
            assert changed == ([] if is_locked else ["dup.jpg", "dup.mov"])
            assert live.to_delete() == (before if is_locked else ["dup.jpg", "dup.mov"])
        else:
            assert changed == (["dup.mov"] if is_locked else ["dup.jpg", "dup.mov"])
            assert live.to_delete() == (["dup.jpg"] if is_locked and is_photo_marked else [])

    @pytest.mark.parametrize("is_locked", [False, True])
    @pytest.mark.parametrize("marked", [(), ("c/dup.jpg",), ("c/dup.mov",), ("c/dup.jpg", "c/dup.mov")])
    def test_delete_never_marks_the_last_clip_while_a_copy_stays(self, tmp_path, marked, is_locked):
        """A clip that is left with its locked photo does not stay when it is marked already."""
        live = List(tmp_path, ("best.jpg", "a/dup.jpg", "a/dup.mov", "c/dup.jpg", "c/dup.mov"))
        live.write("delete", *marked)
        if is_locked:
            live.lock("c/dup.jpg")
        live.set_action("^dup", "delete", skip_locked=True)
        is_copy_staying = is_locked and "c/dup.jpg" not in marked
        is_last = is_copy_staying and "c/dup.mov" in marked
        assert ("a/dup.mov" in live.to_delete()) is not is_last
        assert ("c/dup.jpg" in live.to_delete()) is not is_copy_staying

    def test_a_clip_that_it_finds_without_its_photo_was_chosen_by_itself(self, tmp_path):
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov"))
        live.lock("dup.jpg")
        live.set_action(r"^dup\.mov$", "delete", skip_locked=True)
        assert live.to_delete() == ["dup.mov"]

    @pytest.mark.parametrize("staying", ["dup.heic", "copy/dup.jpg"])
    def test_a_clip_that_it_finds_with_its_photo_is_not_marked_while_another_one_needs_it(
        self, tmp_path, staying
    ):
        """An edited picture beside it, or a copy without a clip."""
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov", staying))
        live.lock(staying)
        live.set_action(r"^dup\.(jpg|mov)$", "delete", skip_locked=True)
        assert live.to_delete() == ["dup.jpg"]

    def test_nor_while_another_one_beside_it_was_skipped(self, tmp_path):
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov", "dup.heic"))
        live.skip("dup.heic")
        live.set_action(r"^dup\.(jpg|mov)$", "delete")
        assert live.to_delete() == ["dup.jpg"]

    def test_and_goes_when_the_copy_has_a_clip_of_its_own(self, tmp_path):
        live = List(tmp_path, ("best.jpg", "dup.jpg", "dup.mov", "copy/dup.jpg", "copy/dup.mov"))
        live.lock("copy/dup.jpg", "copy/dup.mov")
        live.set_action("^dup", "delete", skip_locked=True)
        assert live.to_delete() == ["dup.jpg", "dup.mov"]

    def test_a_clip_outside_the_folders_of_the_list_is_not_freed(self, live, monkeypatch):
        """The write may touch the photo, but not its clip: a link leads out of the roots."""
        asked = []

        def under(paths: list[str], roots: list[str]) -> list[str]:
            asked.append(roots)
            return [path for path in paths if not path.endswith(".mov")]

        monkeypatch.setattr(action_service, "files_under_roots", under)
        assert live.set_action(r"^dup\.jpg$", "", allowed_roots=[str(live.folder)]) == []
        assert live.to_delete() == ["dup.mov"]
        assert asked == [[str(live.folder)]] * 2

    def test_keep_on_the_copy_frees_a_clip_that_was_left_for_it(self, make_left):
        """Execute has deleted its photo. Without this it would try the clip each time."""
        answer = bulk_decide(make_left.path, "Folder", r"[\\/]copy[\\/]?$", "")
        assert answer["freed_clips"] == [make_left.full("dup.mov")]

    @pytest.fixture()
    def make_left(self, live) -> List:
        with ManifestRepository().delete_session(live.path, verb="execute_delete") as session:
            session.record_deleted(live.full("dup.jpg"))
        live.write("delete", "copy/dup.jpg")
        return live

    def test_the_copy_in_another_folder_gets_the_last_clip(self, live):
        """The copy has no clip of its own: the only one is spared when the copy stays."""
        live.write("delete", "copy/dup.jpg")
        answer = bulk_decide(live.path, "Folder", r"[\\/]copy[\\/]?$", "")
        assert answer["freed_clips"] == [live.full("dup.mov")]
        assert live.to_delete() == ["dup.jpg"]
