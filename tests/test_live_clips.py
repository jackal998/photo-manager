"""R-REVIEW-7 on the server: the clip of a photo that is skipped or kept is not deleted.

A skipped photo leaves the review but stays on the disk. The clip of a Live Photo goes
to the Recycle Bin only with its photo, so its delete mark goes in the same write.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core.app_service.action_service import bulk_decide
from core.app_service.execute_service import (
    prune_singletons,
    remove_from_review,
    restore_to_review,
)
from core.app_service.lock_gate import LockedRowsError
from core.app_service.review_service import load_review
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository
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

    def test_the_copy_in_another_folder_gets_the_last_clip(self, live):
        """The copy has no clip of its own: the only one is spared when the copy stays."""
        live.write("delete", "copy/dup.jpg")
        answer = bulk_decide(live.path, "Folder", r"[\\/]copy[\\/]?$", "")
        assert answer["freed_clips"] == [live.full("dup.mov")]
        assert live.to_delete() == ["dup.jpg"]
