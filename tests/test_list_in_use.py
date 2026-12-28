"""A list file that another connection of the app holds: wait for it, do not fail.

SQLite writes what it has to the disk when the last connection to a list closes, and nobody
else can open the list until the disk has answered. On a network drive that takes seconds
when its disks were asleep or are busy.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import time

import pytest

from core.app_service.review_service import load_review, set_decisions
from infrastructure.copies_facts import read_kept, read_scanned, write_kept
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


def test_a_list_whose_disk_takes_six_seconds_is_read_and_written(tmp_path):
    """SQLite gives up after five by itself, with "database is locked"."""
    path = _list_of_one_pair(tmp_path)
    copy = str(tmp_path / "b.jpg")

    with ThreadPoolExecutor() as app, closing(sqlite3.connect(path)) as closing_one:
        # The state of the last connection while it closes: the whole file is its own.
        closing_one.execute("PRAGMA locking_mode = EXCLUSIVE")
        closing_one.execute("UPDATE migration_manifest SET score = 1")
        closing_one.commit()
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
        closing_one.close()

        assert [len(group["items"]) for group in shown.result()["groups"]] == [2]
        assert marked.result() == 1
        kept.result()
        assert scanned.result()["folders"] == []

    [[_, saved]] = [group["items"] for group in load_review(path)["groups"]]
    assert saved["user_decision"] == "delete"
    assert read_kept(path) == {copy}
