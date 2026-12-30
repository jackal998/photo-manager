"""A list file that another connection of the app holds: wait for it, do not fail.

SQLite writes what it has to the disk when the last connection to a list closes, and nobody
else can open the list until the disk has answered. On a network drive that takes seconds
when its disks were asleep or are busy.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import time

import pytest

from core.app_service.execute_service import execute_decisions, save_manifest
from core.app_service.review_service import load_review, set_decisions
from core.services.interfaces import DeleteResult
from infrastructure import list_file
from infrastructure.copies_facts import read_kept, read_scanned, write_kept
from infrastructure.delete_service import DeleteService
from infrastructure.manifest_repository import ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest


def _list_of_one_pair(folder) -> str:
    def row(name: str, action: str) -> ManifestRow:
        return ManifestRow(
            source_path=str(folder / name), source_label="", action=action, source_hash="same",
            phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id="g",
        )

    path = folder / "list.sqlite"
    write_manifest([row("a.jpg", ""), row("b.jpg", "EXACT")], path)
    ManifestRepository().ensure_schema(str(path))
    return str(path)


@contextmanager
def _held(path: str):
    """The state of the last connection while it closes: the whole file is its own."""
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("PRAGMA locking_mode = EXCLUSIVE")
        conn.execute("UPDATE migration_manifest SET score = 1")
        yield


def test_a_list_whose_disk_takes_six_seconds_is_read_and_written(tmp_path):
    """SQLite gives up after five by itself, with "database is locked"."""
    path = _list_of_one_pair(tmp_path)
    copy = str(tmp_path / "b.jpg")

    with ThreadPoolExecutor() as app:
        with _held(path):
            with (
                pytest.raises(sqlite3.OperationalError, match="database is locked"),
                closing(sqlite3.connect(path, timeout=0)) as at_once,
            ):
                at_once.execute("SELECT 1 FROM migration_manifest")
            shown = app.submit(load_review, path)
            marked = app.submit(set_decisions, path, {copy: "delete"})
            kept = app.submit(write_kept, path, [copy], True)
            scanned = app.submit(read_scanned, path)
            time.sleep(6)

        assert [len(group["items"]) for group in shown.result()["groups"]] == [2]
        assert marked.result() == 1
        kept.result()
        assert scanned.result()["folders"] == []

    [[_, saved]] = [group["items"] for group in load_review(path)["groups"]]
    assert saved["user_decision"] == "delete"
    assert read_kept(path) == {copy}


@pytest.mark.parametrize("held", ["the list", "the target"])
def test_a_copy_waits_for_a_held_list_only_so_long(tmp_path, monkeypatch, held):
    """Python's own copy tries again without end."""
    monkeypatch.setattr(list_file, "WAIT_SECONDS", 0.5)
    path, target = _list_of_one_pair(tmp_path), tmp_path / "copy.sqlite"
    if held == "the target":
        save_manifest(path, str(target))
    before = {file.name for file in tmp_path.iterdir()}

    with (
        _held(path if held == "the list" else str(target)),
        pytest.raises(sqlite3.OperationalError, match="database is locked"),
    ):
        save_manifest(path, str(target))

    # Nor is there half a copy, which would look like a list.
    assert {file.name for file in tmp_path.iterdir()} == before


def test_a_new_copy_is_not_mixed_with_what_an_older_list_of_that_name_left(tmp_path):
    """Catches: the save says that it worked, and the copy opens with the old content."""
    path, target = _list_of_one_pair(tmp_path), tmp_path / "copy.sqlite"
    with closing(sqlite3.connect(target)) as old:
        old.execute("PRAGMA journal_mode = WAL")
        old.execute("CREATE TABLE something (x)")
        old.commit()
        left = Path(f"{target}-wal").read_bytes()
    target.unlink()
    Path(f"{target}-wal").write_bytes(left)

    save_manifest(path, str(target))

    assert len(load_review(str(target))["groups"]) == 1


def test_an_execute_waits_once_for_a_list_that_stays_held(tmp_path, monkeypatch):
    # Long enough to tell one wait from two on a busy machine, where the rest took a second.
    monkeypatch.setattr(list_file, "WAIT_SECONDS", 3)
    monkeypatch.setattr(list_file, "_WAIT_AGAIN_SECONDS", 0, raising=False)
    path = _list_of_one_pair(tmp_path)
    photo, copy = (tmp_path / name for name in ("a.jpg", "b.jpg"))
    for file in (photo, copy):
        file.write_bytes(b"same")
    set_decisions(path, {str(copy): "delete", str(photo): "ignore"})

    with closing(sqlite3.connect(path, isolation_level=None)) as other:

        def delete(_, paths):
            other.execute("BEGIN IMMEDIATE")  # held from here on
            Path(paths[0]).unlink()
            return DeleteResult(success_paths=paths, failed=[])

        monkeypatch.setattr(DeleteService, "delete_to_recycle", delete)
        started = time.monotonic()
        result = execute_decisions(path)
        took = time.monotonic() - started

    assert (result["success_paths"], result["db_write_failed"], result["stopped"]) == ([str(copy)], [str(copy)], True)
    assert photo.exists()
    assert took < 5.9
