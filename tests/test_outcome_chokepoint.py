"""A4 — outcome writes through the guarded chokepoint (design section 5, 6, 7).

Step 1 of A4 (BE-15, BE-16) pins behaviour that exists on master today: they
must pass on the base commit and on the A4 head alike. Later steps add the
red tests for the stale-plan, SQL-guard and record_deleted acceptance items.
"""

from __future__ import annotations

import os
from contextlib import closing
import csv
from datetime import datetime
import json
import sqlite3
from pathlib import Path

import pytest

import core.app_service.execute_service as execute_module
import infrastructure.logging as log_module
from core.app_service.execute_service import (
    execute_decisions,
    prune_singletons,
    remove_from_review,
    restore_to_review,
)
from core.app_service.deleted_files import DeletedFiles, record_path
from infrastructure.manifest_repository import (
    DeleteSession,
    ManifestRepository,
    ManifestTxn,
    _open_txn_paths,
    _txn_key,
)
from scanner.manifest import _DDL as _MANIFEST_DDL


def _make_manifest(tmp_path: Path, rows: list[dict]) -> Path:
    manifest = tmp_path / "manifest.sqlite"
    conn = sqlite3.connect(str(manifest))
    try:
        conn.executescript(_MANIFEST_DDL)
        conn.commit()
    finally:
        conn.close()
    ManifestRepository().ensure_schema(str(manifest))
    conn = sqlite3.connect(str(manifest))
    try:
        for r in rows:
            row = {"source_label": "test", "action": "", **r}
            cols = list(row.keys())
            placeholders = ", ".join(f":{c}" for c in cols)
            conn.execute(
                f"INSERT INTO migration_manifest ({', '.join(cols)}) VALUES ({placeholders})",
                row,
            )
        conn.commit()
    finally:
        conn.close()
    return manifest


def _read_row(manifest: Path, file_path: str) -> tuple:
    conn = sqlite3.connect(str(manifest))
    try:
        return conn.execute(
            "SELECT outcome, executed, is_locked, user_decision FROM migration_manifest "
            "WHERE source_path = ?",
            (file_path,),
        ).fetchone()
    finally:
        conn.close()


def _touch(tmp_path: Path, name: str) -> Path:
    files_dir = tmp_path / "files"
    files_dir.mkdir(exist_ok=True)
    path = files_dir / name
    path.write_bytes(b"x" * 64)
    return path


def _csv_reasons(result: dict) -> dict[str, tuple[str, str]]:
    """What the audit CSV of one Execute says: path -> (Success, Reason)."""
    with open(result["log_path"], encoding="utf-8", newline="") as file:
        return {row["FilePath"]: (row["Success"], row["Reason"]) for row in csv.DictReader(file)}


def _ends_in_record() -> dict[str, str | None]:
    """What ``deleted-files.jsonl`` says of the files of this test: "gone", why one stayed,
    or None for a line that was left open."""
    paths, ends = {}, {}
    for line in record_path().read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["event"] == "going":
            paths[entry["id"]] = entry["path"]
            ends[entry["path"]] = None
        else:
            ends[paths[entry["id"]]] = "gone" if entry["event"] == "gone" else entry["reason"]
    return ends


def _delete_csvs() -> list[Path]:
    """Audit CSVs in the (conftest-redirected) delete-log directory."""
    log_dir = Path(log_module.get_delete_log_directory())
    if not log_dir.exists():
        return []
    return sorted(log_dir.glob("delete_*.csv"))


# ---------------------------------------------------------------------------
# BE-15: file deleted, DB write failed -> still a success, listed in
# db_write_failed (execute_service.py per-file branch).
# ---------------------------------------------------------------------------


class TestBE15FileDeletedButOutcomeWriteFails:
    def test_deleted_file_with_failed_outcome_write_is_success_and_db_write_failed(
        self, tmp_path, monkeypatch
    ):
        victim = _touch(tmp_path, "victim.jpg")
        keeper = _touch(tmp_path, "keeper.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(victim), "group_id": "g1", "outcome": "",
             "user_decision": "delete", "file_size_bytes": 64},
            {"source_path": str(keeper), "group_id": "g1", "outcome": "",
             "user_decision": "", "file_size_bytes": 64},
        ])

        def _disk_full(*_args, **_kwargs):
            raise OSError("disk full")

        # The per-file outcome write is ManifestTxn.record_deleted (A4).
        monkeypatch.setattr(ManifestTxn, "record_deleted", _disk_full, raising=False)

        result = execute_decisions(str(manifest), recycle=False)

        assert not victim.exists(), "the file is gone from disk"
        assert str(victim) in result["success_paths"]
        assert result["db_write_failed"] == [str(victim)]
        assert str(keeper) not in result["success_paths"]


# ---------------------------------------------------------------------------
# BE-16: Skip now, prune and restore write no audit CSV, on purpose.
# Positive control: an Execute delete DOES write one, so the glob can see it.
# ---------------------------------------------------------------------------


class TestBE16OutcomeVerbsWriteNoAuditCsv:
    def test_execute_delete_writes_an_audit_csv_positive_control(self, tmp_path):
        victim = _touch(tmp_path, "victim.jpg")
        keeper = _touch(tmp_path, "keeper.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(victim), "group_id": "g1", "outcome": "",
             "user_decision": "delete", "file_size_bytes": 64},
            {"source_path": str(keeper), "group_id": "g1", "outcome": "",
             "user_decision": "", "file_size_bytes": 64},
        ])

        execute_decisions(str(manifest), recycle=False)

        assert len(_delete_csvs()) == 1

    def test_skip_now_writes_no_delete_csv(self, tmp_path):
        f1 = _touch(tmp_path, "a.jpg")
        f2 = _touch(tmp_path, "b.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": ""},
            {"source_path": str(f2), "group_id": "g1", "outcome": ""},
        ])

        remove_from_review(str(manifest), [str(f1)])

        assert _read_row(manifest, str(f1))[0] == "ignored"
        assert _delete_csvs() == []

    def test_restore_writes_no_delete_csv(self, tmp_path):
        f1 = _touch(tmp_path, "a.jpg")
        f2 = _touch(tmp_path, "b.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": "ignored", "executed": 0},
            {"source_path": str(f2), "group_id": "g1", "outcome": ""},
        ])

        restore_to_review(str(manifest), [str(f1)])

        assert _read_row(manifest, str(f1))[0] == ""
        assert _delete_csvs() == []

    def test_prune_writes_no_delete_csv(self, tmp_path):
        lone = _touch(tmp_path, "lone.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(lone), "group_id": "g9", "outcome": ""},
        ])

        result = prune_singletons(str(manifest))

        assert result["pruned"] == [str(lone)]
        assert _read_row(manifest, str(lone))[0] == "ignored"
        assert _delete_csvs() == []


# ---------------------------------------------------------------------------
# A4 red tests. Each one fails on master: the stale plan is the lock that
# lands AFTER the verb's plan read and BEFORE its write. The hook below sets
# that lock just before the write runs, on master's write method and on the
# A4 ManifestTxn.transition alike (only the ones that exist are wrapped).
# ---------------------------------------------------------------------------

_LOCK_SQL = "UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?"


def _set_locked(manifest: Path, path: str) -> None:
    conn = sqlite3.connect(str(manifest))
    try:
        conn.execute(_LOCK_SQL, (path,))
        conn.commit()
    finally:
        conn.close()


def _lock_before_write(monkeypatch, manifest: Path, path: str) -> None:
    """Lock ``path`` just before a write method runs (the stale-plan window)."""

    def _hooked(owner, name):
        real = getattr(owner, name, None)
        if real is None:
            return  # master has no ManifestTxn.transition, A4 has no ManifestRepository.X

        def _wrapper(self, *args, **kwargs):
            if isinstance(self, ManifestTxn):
                self._conn.execute(_LOCK_SQL, (path,))  # same connection, open txn
            else:
                _set_locked(manifest, path)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(owner, name, _wrapper)

    for owner, name in _WRITE_METHODS:
        _hooked(owner, name)


_WRITE_METHODS = (
    (ManifestTxn, "transition"),
)


class TestStalePlanCannotWriteLockedRow:
    """A lock set after the service's plan and before its write: refused (409)."""

    def test_skip_now_refuses_a_row_locked_after_the_plan(self, tmp_path, monkeypatch):
        f1, f2 = _touch(tmp_path, "a.jpg"), _touch(tmp_path, "b.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": ""},
            {"source_path": str(f2), "group_id": "g1", "outcome": ""},
        ])
        _lock_before_write(monkeypatch, manifest, str(f1))

        with pytest.raises(ValueError) as exc:
            remove_from_review(str(manifest), [str(f1)])

        assert exc.value.args[0] == "locked_paths"
        assert exc.value.args[1] == [str(f1)]
        assert _read_row(manifest, str(f1))[:2] == ("", 0)  # the write never ran

    def test_restore_refuses_a_dismissed_row_locked_after_the_plan(
        self, tmp_path, monkeypatch
    ):
        f1, f2 = _touch(tmp_path, "a.jpg"), _touch(tmp_path, "b.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": "ignored", "executed": 0},
            {"source_path": str(f2), "group_id": "g1", "outcome": ""},
        ])
        _lock_before_write(monkeypatch, manifest, str(f1))

        with pytest.raises(ValueError) as exc:
            restore_to_review(str(manifest), [str(f1)])

        assert exc.value.args[0] == "locked_paths"
        assert _read_row(manifest, str(f1))[0] == "ignored"  # the write never ran

    def test_prune_refuses_a_singleton_locked_after_the_plan(self, tmp_path, monkeypatch):
        lone = _touch(tmp_path, "lone.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(lone), "group_id": "g9", "outcome": ""},
        ])
        _lock_before_write(monkeypatch, manifest, str(lone))

        with pytest.raises(ValueError) as exc:
            prune_singletons(str(manifest))

        assert exc.value.args[0] == "locked_paths"
        assert _read_row(manifest, str(lone))[:2] == ("", 0)  # the write never ran

    def test_execute_gate_refuses_a_delete_row_the_plan_saw_as_unlocked(
        self, tmp_path, monkeypatch
    ):
        victim, keeper = _touch(tmp_path, "v.jpg"), _touch(tmp_path, "k.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(victim), "group_id": "g1", "outcome": "",
             "user_decision": "delete", "is_locked": 1},
            {"source_path": str(keeper), "group_id": "g1", "outcome": ""},
        ])
        real_load = execute_module._load_decided_rows

        def _stale_plan(*asked):
            deletes, ignores, locked_d, locked_i = real_load(*asked)
            return deletes + locked_d, ignores + locked_i, [], []  # plan saw no locks

        monkeypatch.setattr(execute_module, "_load_decided_rows", _stale_plan)

        with pytest.raises(ValueError) as exc:
            execute_decisions(str(manifest), recycle=False)

        assert exc.value.args[0] == "locked_paths"
        assert victim.exists(), "a refused Execute deletes nothing"
        assert _read_row(manifest, str(victim))[:3] == ("", 0, 1)

    def test_execute_skip_batch_leaves_a_row_locked_after_the_gate(
        self, tmp_path, monkeypatch
    ):
        ignored_row, keeper = _touch(tmp_path, "i.jpg"), _touch(tmp_path, "k.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(ignored_row), "group_id": "g1", "outcome": "",
             "user_decision": "ignore"},
            {"source_path": str(keeper), "group_id": "g1", "outcome": ""},
        ])
        # The lock is committed on a SEPARATE connection, after the gate and
        # before the skip batch's transaction. Locking on the batch's own
        # connection would be rolled back with the refusal, which proves nothing.
        real_transition = getattr(execute_module, "_transition_outcome", None)
        if real_transition is not None:
            def _lock_then_transition(*args, **kwargs):
                _set_locked(manifest, str(ignored_row))
                return real_transition(*args, **kwargs)

            monkeypatch.setattr(
                execute_module, "_transition_outcome", _lock_then_transition
            )

        result = execute_decisions(str(manifest), recycle=False)

        assert str(ignored_row) not in result["ignored"]
        assert result["failed"] == [[str(ignored_row), "skip_locked"]]
        assert _csv_reasons(result)[str(ignored_row)][1].startswith("outcome write failed: ")
        assert _read_row(manifest, str(ignored_row))[:3] == ("", 0, 1)


class TestGuardedOutcomeSql:
    """Gap (i): the guarded UPDATE on its own, with the refusal switched off."""

    def test_guarded_update_leaves_a_locked_row_untouched_when_not_confirmed(
        self, tmp_path, monkeypatch
    ):
        f1 = _touch(tmp_path, "a.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": "", "is_locked": 1},
        ])
        monkeypatch.setattr(ManifestTxn, "refuse_unconfirmed", lambda *a, **k: None)

        with ManifestRepository().write_txn(str(manifest), verb="skip_now") as tx:
            changed = tx.transition(
                [str(f1)], from_outcome="", to_outcome="ignored",
                confirmed=set(),
            )

        assert changed == 0
        assert _read_row(manifest, str(f1))[:3] == ("", 0, 1)


class TestTxnMarkerAndTransition:
    """Gap (ii) and the BE-7 refusal scope for transition."""

    def test_open_txn_marker_is_cleared_after_an_exception(self, tmp_path):
        manifest = _make_manifest(tmp_path, [])
        repo = ManifestRepository()

        with pytest.raises(RuntimeError, match="boom"):
            with repo.write_txn(str(manifest), verb="skip_now"):
                raise RuntimeError("boom")

        assert _txn_key(str(manifest)) not in _open_txn_paths()
        assert list(repo.load(str(manifest))) == []  # no RuntimeError: marker cleared

    def test_transition_from_ignored_does_not_refuse_a_locked_row_in_review(
        self, tmp_path
    ):
        f1, f2 = _touch(tmp_path, "a.jpg"), _touch(tmp_path, "b.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": "", "is_locked": 1},
            {"source_path": str(f2), "group_id": "g1", "outcome": "ignored", "executed": 0},
        ])

        with ManifestRepository().write_txn(str(manifest), verb="skip_now") as tx:
            changed = tx.transition(
                [str(f1)], from_outcome="ignored", to_outcome="",
                confirmed=set(),
            )

        assert changed == 0
        assert _read_row(manifest, str(f1))[:3] == ("", 0, 1)


class TestRecordDeleted:
    def test_record_deleted_marks_the_row_deleted_and_clears_its_lock(self, tmp_path):
        f1 = _touch(tmp_path, "a.jpg")
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "group_id": "g1", "outcome": "", "is_locked": 1},
        ])

        with ManifestRepository().write_txn(str(manifest), verb="skip_now") as tx:
            tx.record_deleted(str(f1))

        assert _read_row(manifest, str(f1))[:3] == ("deleted", 1, 0)


# ---------------------------------------------------------------------------
# A9: Execute re-checks each delete row right before its file call (D6).
# The change lands on a SEPARATE connection, from inside the file-call step
# (the fake recycle below), so it happens after the gate and before the call.
# ---------------------------------------------------------------------------


class _RecycleStep:
    """Stands in for DeleteService.delete_to_recycle; runs ``before`` per file."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.before = lambda _path: None


@pytest.fixture
def recycle_step(monkeypatch):
    from core.services.interfaces import DeleteResult
    from infrastructure.delete_service import DeleteService

    step = _RecycleStep()

    def _fake_recycle(_self, paths):
        for path in paths:
            step.calls.append(path)
            step.before(path)
            os.remove(path)
        return DeleteResult(success_paths=list(paths), failed=[])

    monkeypatch.setattr(DeleteService, "delete_to_recycle", _fake_recycle)
    return step


def _set_decision(manifest: Path, path: str, decision: str) -> None:
    with closing(sqlite3.connect(manifest)) as conn, conn:
        conn.execute(
            "UPDATE migration_manifest SET user_decision = ? WHERE source_path = ?",
            (decision, path),
        )


def _read_decision(manifest: Path, path: str) -> str:
    with closing(sqlite3.connect(manifest)) as conn:
        return conn.execute(
            "SELECT user_decision FROM migration_manifest WHERE source_path = ?", (path,)
        ).fetchone()[0]


def _set_outcome(manifest: Path, path: str, outcome: str) -> None:
    conn = sqlite3.connect(str(manifest))
    try:
        conn.execute(
            "UPDATE migration_manifest SET outcome = ? WHERE source_path = ?",
            (outcome, path),
        )
        conn.commit()
    finally:
        conn.close()


def _facts(path: Path) -> dict:
    found = path.stat()
    return {"file_size_bytes": found.st_size, "mtime": datetime.fromtimestamp(found.st_mtime).isoformat()}


def _two_deletes(tmp_path: Path):
    """Two unlocked delete rows and a keeper; returns (manifest, a, b). The list has their
    true size and time, as after a scan: they are written down together before the first goes."""
    row_a, row_b = _touch(tmp_path, "a.jpg"), _touch(tmp_path, "b.jpg")
    keeper = _touch(tmp_path, "k.jpg")
    manifest = _make_manifest(tmp_path, [
        {"source_path": str(row_a), "group_id": "g1", "outcome": "",
         "user_decision": "delete", **_facts(row_a)},
        {"source_path": str(row_b), "group_id": "g1", "outcome": "",
         "user_decision": "delete", **_facts(row_b)},
        {"source_path": str(keeper), "group_id": "g1", "outcome": "",
         "user_decision": "", "file_size_bytes": 64},
    ])
    return manifest, row_a, row_b


def _lock_the_others_before_first_call(recycle_step, manifest: Path, rows: list[Path]):
    """Land a change on every other delete row before the first file call returns.

    The first file call is the one that runs after the gate; every other row
    is still unexecuted at that point, so the change is always after the gate
    and before that row's own re-check. Which row goes first is left to the
    query order, and the test asserts it from ``recycle_step.calls``.
    """
    def _before(path: str) -> None:
        if len(recycle_step.calls) == 1:
            for other in rows:
                if str(other) != path:
                    _set_locked(manifest, str(other))
    recycle_step.before = _before


class TestExecuteRowRecheck:
    def test_row_locked_after_the_gate_is_not_deleted_and_keeps_its_lock(
        self, tmp_path, recycle_step
    ):
        manifest, row_a, row_b = _two_deletes(tmp_path)
        _lock_the_others_before_first_call(recycle_step, manifest, [row_a, row_b])

        result = execute_decisions(str(manifest), recycle=True)

        assert len(recycle_step.calls) == 1, "the locked row never reaches its file call"
        first = recycle_step.calls[0]
        locked = str(row_b) if first == str(row_a) else str(row_a)
        assert os.path.exists(locked), "a row locked after the gate is not deleted"
        assert _read_row(manifest, locked)[:3] == ("", 0, 1), "outcome and lock unchanged"
        assert locked in [p for p, _reason in result["failed"]]
        assert locked not in result["success_paths"]
        assert _read_row(manifest, first)[:3] == ("deleted", 1, 0), (
            "the unaffected row is still deleted and recorded"
        )

    def test_row_dismissed_after_the_gate_is_not_deleted(self, tmp_path, recycle_step):
        manifest, row_a, row_b = _two_deletes(tmp_path)

        def _dismiss_others(path: str) -> None:
            if len(recycle_step.calls) == 1:
                for other in (row_a, row_b):
                    if str(other) != path:
                        _set_outcome(manifest, str(other), "ignored")

        recycle_step.before = _dismiss_others

        result = execute_decisions(str(manifest), recycle=True)

        assert len(recycle_step.calls) == 1
        dismissed = str(row_b) if recycle_step.calls[0] == str(row_a) else str(row_a)
        assert os.path.exists(dismissed), "a row dismissed after the gate is not deleted"
        assert _read_row(manifest, dismissed)[:3] == ("ignored", 0, 0)
        assert dismissed in [p for p, _reason in result["failed"]]

    def test_row_handled_elsewhere_after_the_gate_is_not_deleted(
        self, tmp_path, recycle_step
    ):
        manifest, row_a, row_b = _two_deletes(tmp_path)

        def _handle_others(path: str) -> None:
            if len(recycle_step.calls) == 1:
                for other in (row_a, row_b):
                    if str(other) != path:
                        _set_outcome(manifest, str(other), "deleted")

        recycle_step.before = _handle_others

        result = execute_decisions(str(manifest), recycle=True)

        assert len(recycle_step.calls) == 1
        handled = str(row_b) if recycle_step.calls[0] == str(row_a) else str(row_a)
        assert os.path.exists(handled), "a row already handled is not re-deleted"
        assert _read_row(manifest, handled)[:3] == ("deleted", 0, 0)
        assert handled in [p for p, _reason in result["failed"]]

    @pytest.mark.parametrize("decision", ["keep", "", "ignore"])
    def test_row_no_longer_marked_delete_is_not_deleted(self, tmp_path, recycle_step, decision):
        """#1028: the user took the delete back while the run was going."""
        manifest, row_a, row_b = _two_deletes(tmp_path)

        def _withdraw_others(path: str) -> None:
            if len(recycle_step.calls) == 1:
                for other in (row_a, row_b):
                    if str(other) != path:
                        _set_decision(manifest, str(other), decision)

        recycle_step.before = _withdraw_others

        result = execute_decisions(str(manifest), recycle=True)

        assert len(recycle_step.calls) == 1
        kept = str(row_b) if recycle_step.calls[0] == str(row_a) else str(row_a)
        assert os.path.exists(kept), "a file whose delete was taken back is not deleted"
        assert _read_row(manifest, kept)[:3] == ("", 0, 0), "it stays in review"
        assert _read_decision(manifest, kept) == decision
        assert kept in [p for p, _reason in result["failed"]]

    @pytest.mark.parametrize(
        ("change", "code", "in_csv"),
        [
            (_set_locked, "locked_meanwhile", "locked after the gate: not deleted, lock kept"),
            (
                lambda manifest, path: _set_outcome(manifest, path, "ignored"),
                "handled_meanwhile",
                "dismissed or handled after the gate: not deleted",
            ),
            (
                lambda manifest, path: _set_decision(manifest, path, ""),
                "unmarked_meanwhile",
                "no longer marked delete: not deleted",
            ),
        ],
    )
    def test_the_page_gets_a_code_and_the_csv_keeps_its_sentence(
        self, tmp_path, recycle_step, change, code, in_csv
    ):
        """#1025: the page has its own words for a file kept on purpose, in the user's
        language. People read the CSV and the record of deleted files: both keep theirs."""
        manifest, row_a, row_b = _two_deletes(tmp_path)
        paths = {str(row_a), str(row_b)}

        def _change_the_other(path: str) -> None:
            change(manifest, (paths - {path}).pop())

        recycle_step.before = _change_the_other

        result = execute_decisions(str(manifest), recycle=True)

        deleted = recycle_step.calls[0]
        kept = (paths - {deleted}).pop()
        assert result["failed"] == [[kept, code]]
        assert _csv_reasons(result) == {deleted: ("1", ""), kept: ("0", in_csv)}
        ends = _ends_in_record()
        assert (ends[deleted], ends[kept]) == ("gone", in_csv)

    def test_row_named_but_unlocked_at_the_gate_then_locked_is_not_deleted(
        self, tmp_path, recycle_step
    ):
        """#1026: naming a row confirms the lock it had, not one set later."""
        manifest, row_a, row_b = _two_deletes(tmp_path)
        _lock_the_others_before_first_call(recycle_step, manifest, [row_a, row_b])

        result = execute_decisions(
            str(manifest), recycle=True, confirmed_locked=[str(row_a), str(row_b)]
        )

        assert len(recycle_step.calls) == 1
        locked = str(row_b) if recycle_step.calls[0] == str(row_a) else str(row_a)
        assert os.path.exists(locked)
        assert _read_row(manifest, locked)[:3] == ("", 0, 1), "the new lock stays"
        assert locked in [p for p, _reason in result["failed"]]

    def test_row_locked_while_it_is_written_down_is_not_deleted(
        self, tmp_path, recycle_step, monkeypatch
    ):
        """That can read a whole video on a NAS, which leaves the user minutes for a lock."""
        manifest, row_a, row_b = _two_deletes(tmp_path)
        real = DeletedFiles.is_written

        def _slow(record, path):
            is_written = real(record, path)
            if path == str(row_b):
                _set_locked(manifest, path)
            return is_written

        monkeypatch.setattr(DeletedFiles, "is_written", _slow)

        result = execute_decisions(str(manifest), recycle=True)

        assert recycle_step.calls == [str(row_a)]
        assert result["failed"] == [[str(row_b), "locked_meanwhile"]]
        assert _read_row(manifest, str(row_b))[:3] == ("", 0, 1)

    def test_row_locked_before_and_named_is_still_deleted(self, tmp_path, recycle_step):
        manifest, row_a, row_b = _two_deletes(tmp_path)
        _set_locked(manifest, str(row_a))

        result = execute_decisions(
            str(manifest), recycle=True, confirmed_locked=[str(row_a)]
        )

        assert str(row_a) in result["success_paths"]
        assert not row_a.exists()
        assert _read_row(manifest, str(row_a))[:3] == ("deleted", 1, 0)


# ---------------------------------------------------------------------------
# #1027: an error in the middle of the deletes. Nothing more goes, and what went is
# still written down.
# ---------------------------------------------------------------------------


class TestExecuteErrorInTheMiddle:
    @pytest.mark.parametrize("fails", ["the re-check read", "the file call"])
    def test_the_rest_stays_and_the_csv_names_what_went(
        self, tmp_path, recycle_step, monkeypatch, fails
    ):
        names = ["a.jpg", "b.jpg", "c.jpg", "skip.jpg", "keep.jpg"]
        a, b, c, skip, keep = (str(_touch(tmp_path, name)) for name in names)
        marks = {a: "delete", b: "delete", c: "delete", skip: "ignore", keep: ""}
        manifest = _make_manifest(tmp_path, [
            {"source_path": path, "group_id": "g1", "outcome": "",
             "user_decision": mark, "file_size_bytes": 64}
            for path, mark in marks.items()
        ])
        real_states = DeleteSession.row_states

        def _states(session, path):
            if path == b and fails == "the re-check read":
                raise sqlite3.OperationalError("disk I/O error")
            return real_states(session, path)

        def _before(path):
            if path == b:
                raise RuntimeError("disk I/O error")

        monkeypatch.setattr(DeleteSession, "row_states", _states)
        recycle_step.before = _before

        result = execute_decisions(str(manifest), recycle=True)

        assert result["success_paths"] == [a]
        assert os.path.exists(b) and os.path.exists(c), "in doubt nothing more is deleted"
        assert result["failed"] == [[b, "stopped_in_doubt"]]
        assert _csv_reasons(result) == {a: ("1", ""), b: ("0", "stopped: disk I/O error")}
        assert result["ignored"] == [skip], "a Skip deletes nothing and is still done"
        outcomes = {path: _read_row(manifest, path)[0] for path in marks}
        assert outcomes == {a: "deleted", b: "", c: "", skip: "ignored", keep: ""}

    def test_a_failed_commit_does_not_hold_up_the_writes_after_it(self, tmp_path):
        manifest, row_a, row_b = _two_deletes(tmp_path)

        class _FullDiskOnce(sqlite3.Connection):
            is_full = True

            def commit(self):
                if self.is_full:
                    self.is_full = False
                    raise sqlite3.OperationalError("database or disk is full")
                super().commit()

        with closing(sqlite3.connect(manifest, factory=_FullDiskOnce, isolation_level=None)) as conn:
            session = DeleteSession(conn, "execute_delete")
            with pytest.raises(sqlite3.OperationalError):
                session.record_deleted(str(row_a))

            with closing(sqlite3.connect(manifest, timeout=0)) as window, window:
                window.execute(  # A lock that the user sets while Execute runs.
                    "UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?", (str(row_a),)
                )
            session.record_deleted(str(row_b))

        assert _read_row(manifest, str(row_a))[:3] == ("", 0, 1)
        assert _read_row(manifest, str(row_b))[:3] == ("deleted", 1, 0)

    @pytest.mark.parametrize("opens", ["delete_session", "record"])
    def test_what_cannot_begin_deletes_nothing_and_blames_no_file(
        self, tmp_path, recycle_step, monkeypatch, opens
    ):
        manifest, row_a, row_b = _two_deletes(tmp_path)

        def _fails(*_args, **_kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        if opens == "record":
            monkeypatch.setattr(execute_module, "DeletedFiles", _fails)
        else:
            monkeypatch.setattr(ManifestRepository, "delete_session", _fails)

        with pytest.raises(sqlite3.OperationalError):
            execute_decisions(str(manifest), recycle=True)

        assert recycle_step.calls == [] and row_a.exists() and row_b.exists()

    def test_it_stops_at_the_first_file_that_the_list_does_not_take(
        self, tmp_path, recycle_step, monkeypatch
    ):
        """The disk is full. Each further file would be gone and still marked in the list."""
        manifest, row_a, row_b = _two_deletes(tmp_path)
        real = DeleteSession.record_deleted

        def _full(session, path):
            raise sqlite3.OperationalError("database or disk is full")

        monkeypatch.setattr(DeleteSession, "record_deleted", _full)

        result = execute_decisions(str(manifest), recycle=True)

        assert recycle_step.calls == [str(row_a)] and row_b.exists()
        assert result["success_paths"] == result["db_write_failed"] == [str(row_a)]
        assert result["failed"] == []
        with open(result["log_path"], encoding="utf-8", newline="") as file:
            rows = [(row["FilePath"], row["Success"], row["Reason"]) for row in csv.DictReader(file)]
        assert rows == [(str(row_a), "1", ""), (str(row_a), "1", "outcome write failed")]
        ends = _ends_in_record()
        assert (ends[str(row_a)], ends[str(row_b)]) == ("gone", "stopped")

        monkeypatch.setattr(DeleteSession, "record_deleted", real)
        again = execute_decisions(str(manifest), recycle=True)
        assert (again["success_paths"], again["missing"]) == ([str(row_b)], [str(row_a)])

    @pytest.mark.parametrize("error", [OSError("in use"), LookupError("no such interface")])
    def test_a_file_that_went_although_the_call_failed_is_not_called_kept(
        self, tmp_path, monkeypatch, error
    ):
        """The first error is one that Windows gives for a file: the next one can go. After
        the second one nobody knows what the next call would do."""
        from infrastructure import delete_service

        manifest, row_a, row_b = _two_deletes(tmp_path)
        calls = []

        def _goes_and_raises(path):
            calls.append(path)
            if os.path.exists(path):
                os.remove(path)
            if path == str(row_a):
                raise error

        monkeypatch.setattr(delete_service, "send2trash", _goes_and_raises)

        result = execute_decisions(str(manifest), recycle=True)

        is_known = isinstance(error, OSError)
        went = [str(row_a), str(row_b)] if is_known else [str(row_a)]
        assert result["success_paths"] == went
        assert (result["failed"], result["gone_with_error"]) == ([], [str(row_a)])
        assert _read_row(manifest, str(row_a))[0] == "deleted"
        success, reason = _csv_reasons(result)[str(row_a)]
        assert success == "1" and str(error).strip("'") in reason
        ends = _ends_in_record()
        assert (ends[str(row_a)], ends[str(row_b)]) == ("gone", "gone" if is_known else "stopped")

    def test_a_list_that_cannot_be_read_again_is_not_an_empty_list(
        self, tmp_path, recycle_step, monkeypatch
    ):
        """An empty one says "No duplicate groups found"."""
        from core.app_service import review_service

        manifest, row_a, row_b = _two_deletes(tmp_path)

        def _fails(*_args, **_kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(review_service, "load_review", _fails)

        result = execute_decisions(str(manifest), recycle=True)

        assert result["groups"] is None
        assert result["success_paths"] == [str(row_a), str(row_b)]

    def test_a_file_whose_drive_went_away_in_the_call_is_not_called_gone(
        self, tmp_path, monkeypatch
    ):
        from infrastructure import delete_service

        manifest, row_a, row_b = _two_deletes(tmp_path)
        away = row_a.parent.with_name("away")

        def _drive_goes(path):
            if row_a.parent.exists():
                row_a.parent.rename(away)
            raise OSError("the network path was not found")

        monkeypatch.setattr(delete_service, "send2trash", _drive_goes)

        result = execute_decisions(str(manifest), recycle=True)

        assert result["success_paths"] == result["gone_with_error"] == []
        assert [path for path, _ in result["failed"]] == [str(row_a)]
        assert _read_row(manifest, str(row_a))[0] == ""
