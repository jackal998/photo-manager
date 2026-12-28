"""Unit tests for core/app_service/execute_service.py.

These tests exercise the service functions directly (no HTTP layer).
All tests use real sqlite manifests and real temp files — no synthetic
coverage padding.
"""

from __future__ import annotations

from contextlib import closing
import os
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from core.app_service.execute_service import (
    classify_singletons,
    execute_decisions,
    prune_singletons,
    remove_from_review,
    restore_to_review,
    save_manifest,
)
from core.app_service.review_service import load_review, set_decisions
from core.services.interfaces import DeleteResult
from infrastructure.delete_service import DeleteService
from infrastructure.manifest_repository import (
    DecisionWrite,
    ManifestRepository,
    ManifestTxn,
)
from scanner.manifest import _DDL as _MANIFEST_DDL


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _locked_paths(manifest: Path) -> list[str]:
    """Every locked source_path in the manifest: the names a confirmation sends.

    The unlock-mechanics tests below confirm all locked rows by name, which is
    what the old boolean force did; the naming contract itself is pinned in
    test_web_action_routes.py and test_web_execute_routes.py (A8).
    """
    conn = sqlite3.connect(str(manifest))
    try:
        rows = conn.execute(
            "SELECT source_path FROM migration_manifest WHERE is_locked = 1"
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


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
            row = {"source_label": "test", **r}
            cols = list(row.keys())
            placeholders = ", ".join(f":{c}" for c in cols)
            col_list = ", ".join(cols)
            conn.execute(
                f"INSERT INTO migration_manifest ({col_list}) VALUES ({placeholders})",
                row,
            )
        conn.commit()
    finally:
        conn.close()
    return manifest


def _read_col(manifest: Path, file_path: str, col: str) -> object:
    conn = sqlite3.connect(str(manifest))
    try:
        row = conn.execute(
            f"SELECT {col} FROM migration_manifest WHERE source_path = ?",
            (file_path,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _make_real_files(tmp_path: Path, n: int = 2) -> list[Path]:
    files_dir = tmp_path / "files"
    files_dir.mkdir(exist_ok=True)
    paths = []
    for i in range(n):
        f = files_dir / f"f{i}.bin"
        f.write_bytes(b"\x55" * 64)
        paths.append(f)
    return paths


# ---------------------------------------------------------------------------
# execute_decisions
# ---------------------------------------------------------------------------


class TestExecuteDecisions:
    def test_delete_decided_removes_file_and_writes_outcome(self, tmp_path):
        """Core D7: outcome='deleted' written per-file right after trash."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False)

        assert set(result["success_paths"]) == {str(f1), str(f2)}
        assert result["failed"] == []
        assert result["missing"] == []
        assert not f1.exists()
        assert not f2.exists()
        assert _read_col(manifest, str(f1), "outcome") == "deleted"
        assert _read_col(manifest, str(f2), "outcome") == "deleted"

    def test_missing_file_in_missing_list_other_succeeds(self, tmp_path):
        """D7 per-file: one missing file in `missing`; the other is still deleted."""
        files = _make_real_files(tmp_path, 2)
        f_ok, f_gone = files
        f_gone.unlink()  # simulate pre-deleted file

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f_ok),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f_gone),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False)

        assert str(f_ok) in result["success_paths"]
        assert str(f_gone) in result["missing"]
        assert str(f_gone) not in result["success_paths"]
        assert _read_col(manifest, str(f_ok), "outcome") == "deleted"

    def test_locked_rows_raise_without_force(self, tmp_path):
        """Locked delete-decided rows raise ValueError('locked_paths', [...])."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        with pytest.raises(ValueError) as exc_info:
            execute_decisions(str(manifest), recycle=False, confirmed_locked=())

        args = exc_info.value.args
        assert args[0] == "locked_paths"
        assert str(f1) in args[1]
        # Nothing deleted.
        assert f1.exists()
        assert f2.exists()

    def test_named_lock_unlocks_and_deletes(self, tmp_path):
        """Naming the locked row clears is_locked and deletes the file."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False, confirmed_locked=_locked_paths(manifest))

        assert str(f1) in result["success_paths"]
        assert str(f2) in result["success_paths"]
        assert not f1.exists()
        assert not f2.exists()
        assert _read_col(manifest, str(f1), "is_locked") == 0

    def test_ignore_decided_not_deleted_from_disk(self, tmp_path):
        """ignore-decided files get outcome='ignored' but files stay on disk."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False)

        assert set(result["ignored"]) == {str(f1), str(f2)}
        assert result["success_paths"] == []
        assert f1.exists()
        assert f2.exists()
        assert _read_col(manifest, str(f1), "outcome") == "ignored"
        assert _read_col(manifest, str(f2), "outcome") == "ignored"

    def test_missing_manifest_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            execute_decisions(str(tmp_path / "nonexistent.sqlite"))

    def test_scope_paths_filters_to_subset(self, tmp_path):
        """scope_paths limits execution to specified files only."""
        files = _make_real_files(tmp_path, 3)
        f1, f2, f3 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f3),
                "action": "",
                "group_id": "g2",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        # Only execute f1, skip f2 and f3.
        result = execute_decisions(
            str(manifest),
            scope_paths=[str(f1)],
            recycle=False,
        )

        assert str(f1) in result["success_paths"]
        assert str(f2) not in result["success_paths"]
        assert str(f3) not in result["success_paths"]
        assert not f1.exists()
        assert f2.exists()   # not in scope
        assert f3.exists()   # not in scope

    def test_unscoped_execute_skips_actioned_singleton_hidden_from_review(self, tmp_path):
        """#941: a partial execute leaves g1's other delete row as a kept
        actioned singleton. The review drops it (orphan-skip), so no tree,
        count or #733 confirm can show it — and an unscoped Execute must not
        delete it ("visible = committed"). It keeps its pending decision."""
        a, b, c, d = _make_real_files(tmp_path, 4)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(a), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "delete", "file_size_bytes": 64},
            {"source_path": str(b), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "", "user_decision": "delete",
             "file_size_bytes": 64},
            {"source_path": str(c), "action": "", "group_id": "g2",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(d), "action": "REVIEW_DUPLICATE", "group_id": "g2",
             "hamming_distance": 2, "outcome": "", "user_decision": "delete",
             "file_size_bytes": 64},
        ])

        # "Execute selected" on b alone; the user keeps the actioned singleton.
        execute_decisions(str(manifest), scope_paths=[str(b)], recycle=False)
        assert classify_singletons(str(manifest))["actioned"] == [str(a)]
        visible = {
            item["file_path"]
            for group in load_review(str(manifest))["groups"]
            for item in group["items"]
        }
        assert visible == {str(c), str(d)}

        # Plain "Execute": the dialog lists only d.
        result = execute_decisions(str(manifest), recycle=False)

        assert result["success_paths"] == [str(d)]
        assert not d.exists()
        assert a.exists(), "hidden singleton a was deleted by an unscoped Execute"
        assert _read_col(manifest, str(a), "outcome") == ""
        assert _read_col(manifest, str(a), "user_decision") == "delete"


class TestExecuteLockedSkipRows:
    """#972: a locked row decided Skip ('ignore') follows the same lock gate as Delete."""

    def _locked_skip_and_free_skip(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
        ])
        return manifest, f1, f2

    @pytest.mark.parametrize("scope", [None, "both"], ids=["all_scope", "selected_scope"])
    def test_locked_skip_row_raises_without_force(self, tmp_path, scope):
        """Locked Skip row → 409-equivalent ValueError; DB untouched (no finalise)."""
        manifest, f1, f2 = self._locked_skip_and_free_skip(tmp_path)
        scope_paths = None if scope is None else [str(f1), str(f2)]

        with pytest.raises(ValueError) as exc_info:
            execute_decisions(str(manifest), scope_paths=scope_paths, recycle=False)

        args = exc_info.value.args
        assert args[0] == "locked_paths"
        assert args[1] == [str(f1)]
        assert _read_col(manifest, str(f1), "outcome") == ""
        assert _read_col(manifest, str(f1), "is_locked") == 1
        assert _read_col(manifest, str(f2), "outcome") == ""
        assert f1.exists()
        assert f2.exists()

    def test_locked_skip_row_left_out_of_scope_is_not_finalised(self, tmp_path):
        """skip_locked equivalent: the client narrows scope to unlocked rows.

        The locked Skip row stays in review, still locked; the unlocked one is
        finalised. No lock gate fires because the locked row is out of scope.
        """
        manifest, f1, f2 = self._locked_skip_and_free_skip(tmp_path)

        result = execute_decisions(
            str(manifest), scope_paths=[str(f2)], recycle=False
        )

        assert result["ignored"] == [str(f2)]
        assert _read_col(manifest, str(f2), "outcome") == "ignored"
        assert _read_col(manifest, str(f1), "outcome") == ""
        assert _read_col(manifest, str(f1), "is_locked") == 1

    @pytest.mark.parametrize("scope", [None, "both"], ids=["all_scope", "selected_scope"])
    def test_named_lock_skip_row_unlocks_and_finalises_ignored(self, tmp_path, scope):
        """A named locked Skip row is unlocked and finalised ignored."""
        manifest, f1, f2 = self._locked_skip_and_free_skip(tmp_path)
        scope_paths = None if scope is None else [str(f1), str(f2)]

        result = execute_decisions(
            str(manifest), scope_paths=scope_paths, recycle=False, confirmed_locked=_locked_paths(manifest)
        )

        assert set(result["ignored"]) == {str(f1), str(f2)}
        assert _read_col(manifest, str(f1), "outcome") == "ignored"
        assert _read_col(manifest, str(f1), "is_locked") == 0
        assert _read_col(manifest, str(f2), "outcome") == "ignored"
        assert f1.exists()
        assert f2.exists()


# ---------------------------------------------------------------------------
# execute_decisions — #985: a locked row's lock clears only when its action applies
# ---------------------------------------------------------------------------


class TestLockedRowUnlockOnlyWhenApplied:
    """#985: "Unlock & Apply" must do what it says.

    A locked row's lock is cleared in the same write as its outcome. A locked
    row whose action does not apply (out of root, failed delete, missing file)
    keeps its lock and stays in review.
    """

    @pytest.mark.parametrize("confirm", [False, True], ids=["no_confirm", "confirmed"])
    def test_locked_delete_outside_roots_is_not_gated_and_keeps_lock(self, tmp_path, confirm):
        manifest_dir = tmp_path / "allowed"
        manifest_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        outside_file = outside_dir / "sensitive.bin"
        outside_file.write_bytes(b"\xBB" * 64)
        inside_file = manifest_dir / "inside.bin"
        inside_file.write_bytes(b"\xAA" * 64)

        manifest = _make_manifest(manifest_dir, [
            {
                "source_path": str(outside_file),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(inside_file),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        # No 409 for the out-of-root locked row, with or without a confirmation
        # (the in-root row is unlocked, so the gate has nothing to block).
        result = execute_decisions(
            str(manifest), recycle=False,
            confirmed_locked=_locked_paths(manifest) if confirm else (),
            allowed_roots=[str(manifest_dir)],
        )

        failed = {p: r for p, r in result["failed"]}
        assert failed.get(str(outside_file)) == "outside_allowed_roots"
        assert outside_file.exists()
        assert _read_col(manifest, str(outside_file), "is_locked") == 1
        assert _read_col(manifest, str(outside_file), "outcome") == ""
        assert str(inside_file) in result["success_paths"]

    def test_locked_skip_outside_roots_is_not_gated_and_keeps_lock(self, tmp_path):
        manifest_dir = tmp_path / "allowed"
        manifest_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        outside_file = outside_dir / "kept.bin"
        outside_file.write_bytes(b"\xBB" * 64)
        inside_file = manifest_dir / "inside.bin"
        inside_file.write_bytes(b"\xAA" * 64)

        manifest = _make_manifest(manifest_dir, [
            {
                "source_path": str(outside_file),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(inside_file),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(
            str(manifest), recycle=False, confirmed_locked=_locked_paths(manifest),
            allowed_roots=[str(manifest_dir)],
        )

        assert result["ignored"] == [str(inside_file)]
        assert _read_col(manifest, str(outside_file), "is_locked") == 1
        assert _read_col(manifest, str(outside_file), "outcome") == ""
        assert _read_col(manifest, str(inside_file), "outcome") == "ignored"

    def test_locked_delete_whose_delete_fails_keeps_lock(self, tmp_path):
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        def _trash(path):
            if str(path).endswith("f0.bin"):
                raise OSError("file in use")

        with patch("infrastructure.delete_service.send2trash", side_effect=_trash):
            result = execute_decisions(
                str(manifest), recycle=True, confirmed_locked=_locked_paths(manifest),
            )

        failed = {p: r for p, r in result["failed"]}
        assert str(f1) in failed
        assert f1.exists()
        assert _read_col(manifest, str(f1), "is_locked") == 1
        assert _read_col(manifest, str(f1), "outcome") == ""
        assert str(f2) in result["success_paths"]
        assert _read_col(manifest, str(f2), "outcome") == "deleted"

    def test_locked_skip_whose_outcome_write_fails_keeps_lock(self, tmp_path):
        f_skip, f_other = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f_skip),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f_other),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
        ])

        with patch.object(
            ManifestTxn,
            "transition",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            result = execute_decisions(str(manifest), recycle=False, confirmed_locked=_locked_paths(manifest))

        failed = {p for p, _ in result["failed"]}
        assert {str(f_skip), str(f_other)} <= failed
        assert result["ignored"] == []
        assert _read_col(manifest, str(f_skip), "is_locked") == 1
        assert _read_col(manifest, str(f_skip), "outcome") == ""

    def test_locked_delete_of_missing_file_keeps_lock(self, tmp_path):
        f_ok, f_gone = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f_gone),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f_ok),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])
        f_gone.unlink()

        result = execute_decisions(str(manifest), recycle=False, confirmed_locked=_locked_paths(manifest))

        assert str(f_gone) in result["missing"]
        assert _read_col(manifest, str(f_gone), "is_locked") == 1
        assert _read_col(manifest, str(f_gone), "outcome") == ""
        assert _read_col(manifest, str(f_ok), "outcome") == "deleted"


# ---------------------------------------------------------------------------
# execute_decisions — audit CSV stays out of the user's profile (#948)
# ---------------------------------------------------------------------------


class TestExecuteAuditCsvIsolation:
    """Guard for ``tests/conftest.py::_isolate_delete_log_dir`` (#948).

    ``execute_decisions`` calls ``write_delete_log`` with no ``log_dir``, so the
    CSV goes to ``%LOCALAPPDATA%\\PhotoManager\\delete_logs`` — the audit trail a
    user reads to recover what a real Execute deleted. Before #948 every local
    suite run buried that trail under thousands of pytest CSVs.

    ``LOCALAPPDATA`` is pointed at a temp dir here, so if the conftest redirect
    ever goes inert the stray CSV lands in that temp dir and fails this test —
    never in the real profile.
    """

    def test_audit_csv_lands_in_pytest_temp_not_localappdata(
        self, tmp_path, tmp_path_factory, monkeypatch
    ):
        fake_localappdata = tmp_path / "LOCALAPPDATA"
        fake_localappdata.mkdir()
        monkeypatch.setenv("LOCALAPPDATA", str(fake_localappdata))

        victim, keeper = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(victim),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(keeper),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False)

        log_path = result["log_path"]
        assert keeper.exists(), "keeper in a two-member group must not be deleted"
        assert log_path is not None, "execute wrote no audit CSV at all"
        assert not (fake_localappdata / "PhotoManager").exists(), (
            f"audit CSV escaped into %LOCALAPPDATA%\\PhotoManager: {log_path}"
        )
        assert tmp_path_factory.getbasetemp() in Path(log_path).parents, (
            f"audit CSV is not under pytest's temp root: {log_path}"
        )
        assert str(victim) in Path(log_path).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# remove_from_review
# ---------------------------------------------------------------------------


class TestRemoveFromReview:
    def test_removes_sets_ignored_outcome(self, tmp_path):
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(str(manifest), [str(f1), str(f2)])

        assert result["removed"] == 2
        assert f1.exists()   # files untouched
        assert f2.exists()
        assert _read_col(manifest, str(f1), "outcome") == "ignored"
        assert _read_col(manifest, str(f2), "outcome") == "ignored"

    def test_locked_row_raises_without_force(self, tmp_path):
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])

        with pytest.raises(ValueError) as exc_info:
            remove_from_review(str(manifest), [str(f1), str(f2)], confirmed_locked=())

        assert exc_info.value.args[0] == "locked_paths"

    def test_missing_manifest_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            remove_from_review(str(tmp_path / "no.sqlite"), ["x"])

    def test_deleted_row_is_left_as_it_is(self, tmp_path):
        # A 'deleted' row's file is gone to the Recycle Bin. Skip now must not
        # rewrite it to 'ignored', or a later Undo would offer it back in review.
        (f,) = _make_real_files(tmp_path, 1)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f),
                "action": "",
                "group_id": "g1",
                "outcome": "deleted",
                "executed": 1,
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(str(manifest), [str(f)])

        assert result["removed"] == 0
        assert _read_col(manifest, str(f), "outcome") == "deleted"
        assert _read_col(manifest, str(f), "executed") == 1

    def test_locked_dismissed_row_keeps_its_lock_under_force(self, tmp_path):
        # Already dismissed and locked: no 409 (it is not in review), and the
        # forced Skip now must not unlock it or touch its outcome.
        (f,) = _make_real_files(tmp_path, 1)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f),
                "action": "",
                "group_id": "g1",
                "outcome": "ignored",
                "executed": 0,
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(
            str(manifest), [str(f)], confirmed_locked=_locked_paths(manifest), allowed_roots=[str(tmp_path)],
        )

        assert result["removed"] == 0
        assert _read_col(manifest, str(f), "outcome") == "ignored"
        assert _read_col(manifest, str(f), "executed") == 0
        assert _read_col(manifest, str(f), "is_locked") == 1

    def test_mixed_batch_writes_only_the_in_review_row(self, tmp_path):
        f_review, f_deleted = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f_review),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f_deleted),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "deleted",
                "executed": 1,
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(str(manifest), [str(f_review), str(f_deleted)])

        assert result["removed"] == 1
        assert _read_col(manifest, str(f_review), "outcome") == "ignored"
        assert _read_col(manifest, str(f_deleted), "outcome") == "deleted"
        assert _read_col(manifest, str(f_deleted), "executed") == 1


# ---------------------------------------------------------------------------
# restore_to_review — the Undo of an immediate Skip (#909)
# ---------------------------------------------------------------------------


class TestRestoreToReview:
    def _three_row_group(self, tmp_path: Path) -> tuple[Path, list[Path]]:
        files = _make_real_files(tmp_path, 3)
        rows = [
            {
                "source_path": str(f),
                "action": "" if i == 0 else "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": None if i == 0 else 2,
                "outcome": "",
                # A staged decision the skip must not cost the user.
                "user_decision": "delete" if i == 1 else "",
                "file_size_bytes": 64,
            }
            for i, f in enumerate(files)
        ]
        return _make_manifest(tmp_path, rows), files

    def test_undoes_a_skip_and_the_rows_come_back_as_they_were(self, tmp_path):
        manifest, (f0, f1, f2) = self._three_row_group(tmp_path)
        remove_from_review(str(manifest), [str(f0), str(f1)])

        result = restore_to_review(str(manifest), [str(f0), str(f1)])

        assert result["restored"] == 2
        for f in (f0, f1):
            assert _read_col(manifest, str(f), "outcome") == ""
            assert _read_col(manifest, str(f), "executed") == 0
        # The staged decision survives the skip + undo round-trip.
        assert _read_col(manifest, str(f1), "user_decision") == "delete"
        # And the response the frontend renders has the whole group again.
        [group] = result["groups"]
        assert {item["file_path"] for item in group["items"]} == {
            str(f0), str(f1), str(f2)
        }

    def test_undo_of_a_forced_skip_brings_the_lock_back(self, tmp_path):
        """#1007: the skip cleared f0's lock, so the undo that names it locks it
        again; f1 was never locked and stays unlocked."""
        manifest, (f0, f1, _f2) = self._three_row_group(tmp_path)
        ManifestRepository().batch_update_lock_state(
            str(manifest), {str(f0): True}, verb="bulk_lock"
        )
        remove_from_review(
            str(manifest), [str(f0), str(f1)], confirmed_locked=[str(f0)]
        )
        assert _read_col(manifest, str(f0), "is_locked") == 0

        result = restore_to_review(
            str(manifest), [str(f0), str(f1)], relock=[str(f0)]
        )

        assert result["restored"] == 2
        assert _read_col(manifest, str(f0), "is_locked") == 1
        assert _read_col(manifest, str(f1), "is_locked") == 0

    def test_relock_never_touches_a_row_it_does_not_restore(self, tmp_path):
        """A row still in review keeps its own lock state, whatever is named."""
        manifest, (f0, f1, _f2) = self._three_row_group(tmp_path)
        remove_from_review(str(manifest), [str(f0)])

        restore_to_review(str(manifest), [str(f0), str(f1)], relock=[str(f1)])

        assert _read_col(manifest, str(f1), "is_locked") == 0

    def test_unmark_clears_the_delete_mark_of_the_row_it_names_only(self, tmp_path):
        """R-REVIEW-7: the clip of a photo that stays comes back unmarked, and one that
        is still in the review loses its mark in the same write."""
        manifest, (f0, f1, f2) = self._three_row_group(tmp_path)
        repo = ManifestRepository()
        with repo.write_txn(str(manifest), verb="set_decision") as txn:
            txn.write_decisions(
                [DecisionWrite(str(f), "delete") for f in (f0, f1, f2)], confirmed=()
            )
        remove_from_review(str(manifest), [str(f0), str(f1)])

        restore_to_review(
            str(manifest), [str(f0), str(f1)], unmark=[str(f1), str(f2)]
        )

        marks = {f: _read_col(manifest, str(f), "user_decision") for f in (f0, f1, f2)}
        assert marks == {f0: "delete", f1: "", f2: ""}
        assert _read_col(manifest, str(f1), "outcome") == ""

    def test_never_returns_a_deleted_row_to_review(self, tmp_path):
        # A 'deleted' row's file is in the Recycle Bin; putting it back in
        # review would offer to delete a file that is no longer there.
        manifest, (f0, _f1, _f2) = self._three_row_group(tmp_path)
        with ManifestRepository().write_txn(str(manifest), verb="set_decision") as txn:
            txn.record_deleted(str(f0))

        result = restore_to_review(str(manifest), [str(f0)])

        assert result["restored"] == 0
        assert _read_col(manifest, str(f0), "outcome") == "deleted"
        assert _read_col(manifest, str(f0), "executed") == 1

    def test_out_of_root_path_is_not_restored(self, tmp_path):
        manifest, (f0, _f1, _f2) = self._three_row_group(tmp_path)
        remove_from_review(str(manifest), [str(f0)])

        result = restore_to_review(
            str(manifest), [str(f0)], allowed_roots=[str(tmp_path / "elsewhere")]
        )

        assert result["restored"] == 0
        assert _read_col(manifest, str(f0), "outcome") == "ignored"

    def _locked_skipped_manifest(self, tmp_path: Path) -> tuple[Path, list[Path]]:
        """Two rows that are both dismissed ('ignored') AND locked (#981)."""
        files = _make_real_files(tmp_path, 2)
        rows = [
            {
                "source_path": str(f),
                "action": "" if i == 0 else "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": None if i == 0 else 2,
                "outcome": "ignored",
                "user_decision": "",
                "is_locked": 1,
                "file_size_bytes": 64,
            }
            for i, f in enumerate(files)
        ]
        return _make_manifest(tmp_path, rows), files

    def test_locked_ignored_row_is_refused_and_nothing_is_written(self, tmp_path):
        manifest, (f0, f1) = self._locked_skipped_manifest(tmp_path)

        with pytest.raises(ValueError) as exc:
            restore_to_review(str(manifest), [str(f0), str(f1)])

        assert exc.value.args[0] == "locked_paths"
        assert set(exc.value.args[1]) == {str(f0), str(f1)}
        for f in (f0, f1):
            assert _read_col(manifest, str(f), "outcome") == "ignored"
            assert _read_col(manifest, str(f), "is_locked") == 1

    def test_refusal_is_all_or_nothing_when_only_one_row_is_locked(self, tmp_path):
        manifest, (f0, f1) = self._locked_skipped_manifest(tmp_path)
        with sqlite3.connect(str(manifest)) as conn:
            conn.execute(
                "UPDATE migration_manifest SET is_locked = 0 WHERE source_path = ?",
                (str(f1),),
            )

        with pytest.raises(ValueError):
            restore_to_review(str(manifest), [str(f0), str(f1)])

        assert _read_col(manifest, str(f0), "outcome") == "ignored"
        assert _read_col(manifest, str(f1), "outcome") == "ignored"

    def test_named_lock_unlocks_and_restores_in_one_write(self, tmp_path):
        manifest, (f0, f1) = self._locked_skipped_manifest(tmp_path)

        result = restore_to_review(
            str(manifest), [str(f0), str(f1)], confirmed_locked=_locked_paths(manifest)
        )

        assert result["restored"] == 2
        for f in (f0, f1):
            assert _read_col(manifest, str(f), "outcome") == ""
            assert _read_col(manifest, str(f), "executed") == 0
            assert _read_col(manifest, str(f), "is_locked") == 0

    def test_missing_manifest_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            restore_to_review(str(tmp_path / "no.sqlite"), ["x"])


# ---------------------------------------------------------------------------
# prune_singletons
# ---------------------------------------------------------------------------


class TestPruneSingletons:
    def _singleton_manifest(self, tmp_path: Path) -> tuple[Path, Path]:
        """One singleton (partner deleted) and returns (manifest, f1)."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "deleted",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])
        return manifest, f1

    def test_plain_singleton_pruned(self, tmp_path):
        manifest, f1 = self._singleton_manifest(tmp_path)
        result = prune_singletons(str(manifest))
        assert str(f1) in result["pruned"]
        assert result["locked_skipped"] == []
        assert _read_col(manifest, str(f1), "outcome") == "ignored"

    def test_locked_singleton_in_scope_refused(self, tmp_path):
        """#983: a locked singleton in category scope is refused (409 upstream),
        not silently skipped, and nothing is written."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "deleted",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        with pytest.raises(ValueError) as exc:
            prune_singletons(str(manifest))
        assert exc.value.args == ("locked_paths", [str(f1)])
        assert _read_col(manifest, str(f1), "outcome") == ""  # untouched
        assert _read_col(manifest, str(f1), "is_locked") == 1

    def test_actioned_singleton_excluded_without_include_actioned(self, tmp_path):
        """Singleton with decision='delete' is NOT pruned when include_actioned=False."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",  # actioned singleton
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "deleted",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = prune_singletons(str(manifest), include_actioned=False)
        assert result["pruned"] == []

    def test_actioned_singleton_included_with_include_actioned(self, tmp_path):
        """Singleton with decision='delete' IS pruned when include_actioned=True."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",  # actioned singleton
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "deleted",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = prune_singletons(str(manifest), include_actioned=True)
        assert str(f1) in result["pruned"]

    # -- explicit-paths mode (#686) ------------------------------------------

    def _two_singletons_manifest(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        """Two singleton groups: g1 has a PLAIN survivor f1, g2 an ACTIONED
        survivor f3 (decision='delete'). Returns (manifest, f1_plain, f3_actioned).
        """
        f1, f2, f3, f4 = _make_real_files(tmp_path, 4)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
            {"source_path": str(f3), "action": "", "group_id": "g2",
             "outcome": "", "user_decision": "delete", "file_size_bytes": 64},
            {"source_path": str(f4), "action": "REVIEW_DUPLICATE", "group_id": "g2",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])
        return manifest, f1, f3

    def test_explicit_paths_prunes_only_named_singleton(self, tmp_path):
        """paths=[f3] prunes ONLY f3 — the plain f1 is left even though
        category mode (paths=None) would have pruned it. This is the whole
        point of explicit mode: the caller picks the exact set."""
        manifest, f1, f3 = self._two_singletons_manifest(tmp_path)
        result = prune_singletons(str(manifest), paths=[str(f3)])
        assert result["pruned"] == [str(f3)]
        assert _read_col(manifest, str(f3), "outcome") == "ignored"
        assert _read_col(manifest, str(f1), "outcome") == ""  # untouched

    def test_explicit_paths_ignores_include_actioned_flag(self, tmp_path):
        """Explicit mode prunes a named actioned singleton even with
        include_actioned=False — the caller already resolved the bucket."""
        manifest, f1, f3 = self._two_singletons_manifest(tmp_path)
        result = prune_singletons(
            str(manifest), include_actioned=False, paths=[str(f1), str(f3)]
        )
        assert set(result["pruned"]) == {str(f1), str(f3)}

    def test_explicit_paths_refuses_locked(self, tmp_path):
        """#983: a named path that is still locked is refused (409 upstream),
        never silently skipped or pruned, and nothing is written."""
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "is_locked": 1, "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])
        with pytest.raises(ValueError) as exc:
            prune_singletons(str(manifest), paths=[str(f1)])
        assert exc.value.args == ("locked_paths", [str(f1)])
        assert _read_col(manifest, str(f1), "outcome") == ""  # untouched

    def test_explicit_paths_drops_non_singleton(self, tmp_path):
        """A named path that is no longer a singleton (still has live partners)
        is silently dropped — never pruned."""
        # Two live (outcome='') rows in g1 → NOT a singleton.
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "", "user_decision": "",
             "file_size_bytes": 64},
        ])
        result = prune_singletons(str(manifest), paths=[str(f1)])
        assert result["pruned"] == []
        assert _read_col(manifest, str(f1), "outcome") == ""  # untouched

    def test_missing_manifest_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            prune_singletons(str(tmp_path / "no.sqlite"))


class TestPruneSingletonsLockGate:
    """#983: prune joins the lock flow. A locked singleton in scope not named in
    confirmed_locked refuses the whole call (nothing written); when named, each
    such singleton is ignored AND unlocked in the same write."""

    def _two_singletons(self, tmp_path: Path, lock_f1: bool, lock_f3: bool):
        f1, f2, f3, f4 = _make_real_files(tmp_path, 4)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "is_locked": int(lock_f1),
             "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
            {"source_path": str(f3), "action": "", "group_id": "g2",
             "outcome": "", "user_decision": "", "is_locked": int(lock_f3),
             "file_size_bytes": 64},
            {"source_path": str(f4), "action": "REVIEW_DUPLICATE", "group_id": "g2",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])
        return manifest, f1, f3

    def test_locked_singleton_refused_without_force_nothing_written(self, tmp_path):
        manifest, f1, f3 = self._two_singletons(tmp_path, lock_f1=True, lock_f3=False)
        with pytest.raises(ValueError) as exc:
            prune_singletons(str(manifest))
        assert exc.value.args == ("locked_paths", [str(f1)])
        assert _read_col(manifest, str(f1), "outcome") == ""
        assert _read_col(manifest, str(f1), "is_locked") == 1
        assert _read_col(manifest, str(f3), "outcome") == ""

    def test_mixed_scope_is_all_or_nothing(self, tmp_path):
        manifest, f1, f3 = self._two_singletons(tmp_path, lock_f1=False, lock_f3=True)
        with pytest.raises(ValueError) as exc:
            prune_singletons(str(manifest), paths=[str(f1), str(f3)])
        assert exc.value.args == ("locked_paths", [str(f3)])
        assert _read_col(manifest, str(f1), "outcome") == ""  # unlocked one NOT pruned
        assert _read_col(manifest, str(f3), "is_locked") == 1

    def test_named_lock_prunes_and_unlocks_in_same_write(self, tmp_path):
        manifest, f1, _ = self._two_singletons(tmp_path, lock_f1=True, lock_f3=False)
        result = prune_singletons(str(manifest), paths=[str(f1)], confirmed_locked=_locked_paths(manifest))
        assert result["pruned"] == [str(f1)]
        assert _read_col(manifest, str(f1), "outcome") == "ignored"
        assert _read_col(manifest, str(f1), "is_locked") == 0

    def test_named_lock_mixed_scope_prunes_both(self, tmp_path):
        manifest, f1, f3 = self._two_singletons(tmp_path, lock_f1=False, lock_f3=True)
        result = prune_singletons(
            str(manifest), paths=[str(f1), str(f3)], confirmed_locked=_locked_paths(manifest)
        )
        assert sorted(result["pruned"]) == sorted([str(f1), str(f3)])
        assert _read_col(manifest, str(f3), "outcome") == "ignored"
        assert _read_col(manifest, str(f3), "is_locked") == 0

    def test_locked_singleton_outside_scope_not_gated(self, tmp_path):
        manifest, f1, f3 = self._two_singletons(tmp_path, lock_f1=False, lock_f3=True)
        result = prune_singletons(str(manifest), paths=[str(f1)])
        assert result["pruned"] == [str(f1)]
        assert _read_col(manifest, str(f3), "is_locked") == 1

    def test_failed_write_keeps_lock(self, tmp_path):
        manifest, f1, _ = self._two_singletons(tmp_path, lock_f1=True, lock_f3=False)
        with patch.object(
            ManifestTxn, "transition", side_effect=OSError("disk")
        ):
            with pytest.raises(OSError):
                prune_singletons(str(manifest), paths=[str(f1)], confirmed_locked=_locked_paths(manifest))
        assert _read_col(manifest, str(f1), "is_locked") == 1
        assert _read_col(manifest, str(f1), "outcome") == ""

    def test_out_of_root_locked_singleton_not_gated(self, tmp_path):
        manifest, f1, _ = self._two_singletons(tmp_path, lock_f1=True, lock_f3=False)
        result = prune_singletons(
            str(manifest), paths=[str(f1)],
            allowed_roots=[str(tmp_path / "elsewhere")],
        )
        assert result["pruned"] == []
        assert _read_col(manifest, str(f1), "is_locked") == 1


# ---------------------------------------------------------------------------
# classify_singletons (#686 — the prune-offer classifier the web flow reads,
# because the review view drops single-member groups)
# ---------------------------------------------------------------------------


class TestClassifySingletons:
    def test_buckets_plain_actioned_locked(self, tmp_path):
        """Three singleton groups → plain / actioned / locked; locked wins over
        decision (a locked row with a decision lands in `locked`)."""
        from core.app_service.execute_service import classify_singletons

        f1, f2, f3, f4, f5, f6 = _make_real_files(tmp_path, 6)
        manifest = _make_manifest(tmp_path, [
            # g1: plain survivor f1 (partner f2 deleted)
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
            # g2: actioned survivor f3 (un-executed delete)
            {"source_path": str(f3), "action": "", "group_id": "g2",
             "outcome": "", "user_decision": "delete", "file_size_bytes": 64},
            {"source_path": str(f4), "action": "REVIEW_DUPLICATE", "group_id": "g2",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
            # g3: locked survivor f5 — locked wins even though it has a decision
            {"source_path": str(f5), "action": "", "group_id": "g3",
             "outcome": "", "user_decision": "delete", "is_locked": 1, "file_size_bytes": 64},
            {"source_path": str(f6), "action": "REVIEW_DUPLICATE", "group_id": "g3",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])

        result = classify_singletons(str(manifest))
        assert result["plain"] == [str(f1)]
        assert result["actioned"] == [str(f3)]
        assert result["locked"] == [str(f5)]

    def test_ignore_decision_is_actioned(self, tmp_path):
        from core.app_service.execute_service import classify_singletons

        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "ignore", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])
        result = classify_singletons(str(manifest))
        assert result["actioned"] == [str(f1)]
        assert result["plain"] == []

    def test_non_singleton_excluded(self, tmp_path):
        """A group with two live (outcome='') rows is NOT a singleton."""
        from core.app_service.execute_service import classify_singletons

        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "", "user_decision": "",
             "file_size_bytes": 64},
        ])
        result = classify_singletons(str(manifest))
        assert result == {"plain": [], "actioned": [], "locked": []}

    def test_out_of_root_excluded(self, tmp_path):
        """An out-of-root singleton is not offered (can't be pruned)."""
        from core.app_service.execute_service import classify_singletons

        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {"source_path": str(f1), "action": "", "group_id": "g1",
             "outcome": "", "user_decision": "", "file_size_bytes": 64},
            {"source_path": str(f2), "action": "REVIEW_DUPLICATE", "group_id": "g1",
             "hamming_distance": 2, "outcome": "deleted", "user_decision": "delete",
             "file_size_bytes": 64},
        ])
        # Roots that do NOT contain f1 → f1 excluded.
        result = classify_singletons(str(manifest), allowed_roots=[str(tmp_path / "elsewhere")])
        assert result == {"plain": [], "actioned": [], "locked": []}


# ---------------------------------------------------------------------------
# save_manifest
# ---------------------------------------------------------------------------


class TestSaveManifest:
    def test_in_place_save_writes_decisions(self, tmp_path):
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])

        result = save_manifest(str(manifest))
        assert result["saved_to"] == str(manifest)
        # FIX 4: updated is now the count of in-review (outcome='') rows.
        assert isinstance(result["updated"], int)
        assert result["updated"] >= 1

        # Verify the decision is still persisted (it was written per-PATCH).
        assert _read_col(manifest, str(f1), "user_decision") == "delete"

    def test_save_as_creates_copy_with_schema(self, tmp_path):
        """save-as copies the manifest; the copy carries the same decisions."""
        files = _make_real_files(tmp_path, 2)
        f1, f2 = files

        # Write a decision directly so we can verify the copy carries it.
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])
        target = tmp_path / "copy.sqlite"

        result = save_manifest(str(manifest), str(target))
        assert result["saved_to"] == str(target)
        assert target.exists()

        # Verify the copy carries the decision row by opening it fresh.
        copy_repo = ManifestRepository()
        conn = sqlite3.connect(str(target))
        try:
            count_row = conn.execute(
                "SELECT COUNT(*) FROM migration_manifest"
            ).fetchone()
            decision_row = conn.execute(
                "SELECT user_decision FROM migration_manifest WHERE source_path = ?",
                (str(f1),),
            ).fetchone()
        finally:
            conn.close()
        assert count_row[0] >= 2
        # FIX 4: copy2 carries the decisions because WAL was checkpointed first.
        assert decision_row is not None
        assert decision_row[0] == "delete"

    def test_a_copy_has_the_marks_of_a_moment_ago(self, tmp_path):
        """While somebody reads the list, a new mark cannot move from the ``-wal`` file next
        to it into the list file itself."""
        photo = str(_make_real_files(tmp_path, 1)[0])
        manifest = _make_manifest(tmp_path, [
            {"source_path": photo, "action": "", "group_id": "g1", "outcome": "", "user_decision": ""},
        ])
        ManifestRepository().ensure_schema(str(manifest))
        copy = tmp_path / "copy.sqlite"

        with closing(sqlite3.connect(manifest)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM migration_manifest").fetchall()
            set_decisions(str(manifest), {photo: "delete"})
            save_manifest(str(manifest), str(copy))

        with closing(sqlite3.connect(copy)) as conn:
            assert conn.execute("SELECT user_decision FROM migration_manifest").fetchall() == [("delete",)]

    @pytest.mark.parametrize("what", ["empty", "text", "database"])
    def test_a_copy_overwrites_no_file_that_is_not_a_list(self, tmp_path, what):
        manifest = _make_manifest(tmp_path, [])
        target = tmp_path / "somebody's.sqlite"
        if what == "database":
            with closing(sqlite3.connect(target)) as conn:
                conn.execute("CREATE TABLE notes (text)")
        else:
            target.write_text("" if what == "empty" else "a letter " * 100)
        before = target.read_bytes()

        with pytest.raises(ValueError, match="target_is_no_list"):
            save_manifest(str(manifest), str(target))

        assert target.read_bytes() == before

    def test_missing_manifest_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            save_manifest(str(tmp_path / "no.sqlite"))


# ---------------------------------------------------------------------------
# FIX 1 — out-of-root source_path rows are refused
# ---------------------------------------------------------------------------


class TestExecuteDecisionsOutOfRoot:
    """FIX 1 REGRESSION TEST: out-of-root source_path rows must be refused."""

    def test_out_of_root_delete_row_is_refused_file_survives(self, tmp_path):
        """SHIP-BLOCKER test: a source_path outside allowed_roots must NOT be deleted.

        Build a manifest under tmp_path/manifest_dir (which is an allowed root).
        That manifest contains a source_path pointing to tmp_path/outside_dir
        (which is NOT in allowed_roots).  Create the out-of-root file on disk.
        Run execute_decisions with allowed_roots=[manifest_dir].
        Assert:
        - The out-of-root file still exists on disk.
        - Its DB outcome is still '' (not 'deleted').
        - It appears in the returned 'failed' list with reason 'outside_allowed_roots'.
        """
        # Two separate directories: one allowed, one not.
        manifest_dir = tmp_path / "allowed"
        manifest_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()

        # A real file inside the allowed root (will be deleted normally).
        inside_file = manifest_dir / "inside.bin"
        inside_file.write_bytes(b"\xAA" * 64)

        # A real file OUTSIDE the allowed root (must survive).
        outside_file = outside_dir / "sensitive.bin"
        outside_file.write_bytes(b"\xBB" * 64)

        manifest = _make_manifest(manifest_dir, [
            {
                "source_path": str(inside_file),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(outside_file),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(
            str(manifest),
            recycle=False,
            allowed_roots=[str(manifest_dir)],
        )

        # The inside file is gone (normal delete).
        assert not inside_file.exists()
        assert str(inside_file) in result["success_paths"]

        # The outside file MUST still exist.
        assert outside_file.exists(), (
            "out-of-root file was deleted — FIX 1 not applied"
        )

        # DB outcome for the out-of-root path must still be '' (untouched).
        assert _read_col(manifest, str(outside_file), "outcome") == "", (
            "out-of-root file's DB outcome was written — FIX 1 not applied"
        )

        # The out-of-root path must appear in failed with the correct reason.
        failed_paths = {entry[0]: entry[1] for entry in result["failed"]}
        assert str(outside_file) in failed_paths, (
            "out-of-root path not in failed list"
        )
        assert failed_paths[str(outside_file)] == "outside_allowed_roots", (
            f"unexpected reason: {failed_paths[str(outside_file)]!r}"
        )

    def test_out_of_root_ignore_row_is_skipped(self, tmp_path):
        """Out-of-root ignore-decided rows are silently skipped (not finalized)."""
        manifest_dir = tmp_path / "allowed"
        manifest_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()

        inside_file = manifest_dir / "inside.bin"
        inside_file.write_bytes(b"\xAA" * 64)
        outside_file = outside_dir / "outside.bin"
        outside_file.write_bytes(b"\xBB" * 64)

        manifest = _make_manifest(manifest_dir, [
            {
                "source_path": str(inside_file),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(outside_file),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "ignore",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(
            str(manifest),
            recycle=False,
            allowed_roots=[str(manifest_dir)],
        )

        # Inside file is correctly ignored.
        assert str(inside_file) in result["ignored"]
        assert _read_col(manifest, str(inside_file), "outcome") == "ignored"

        # Outside file is NOT in ignored and its DB outcome is still ''.
        assert str(outside_file) not in result["ignored"]
        assert _read_col(manifest, str(outside_file), "outcome") == ""

    def test_no_allowed_roots_skips_safety_check(self, tmp_path):
        """When allowed_roots is None, the safety check is skipped (legacy behavior)."""
        files = _make_real_files(tmp_path, 2)
        f, partner = files

        # The undecided partner keeps g1 a group the review shows — a lone row
        # would be a hidden singleton, which execute never acts on (#941).
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(partner),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "",
                "file_size_bytes": 64,
            },
        ])

        result = execute_decisions(str(manifest), recycle=False, allowed_roots=None)
        assert str(f) in result["success_paths"]
        assert not f.exists()


class TestExecuteRecycleLockedRow:
    """#985: the recycle-success path also clears the lock in the outcome write."""

    def test_recycle_success_clears_lock_with_deleted_outcome(self, tmp_path):
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        def _trash(path):
            # Stand in for the Recycle Bin: the file leaves its place on disk.
            os.unlink(path)

        with patch("infrastructure.delete_service.send2trash", side_effect=_trash):
            result = execute_decisions(str(manifest), recycle=True, confirmed_locked=_locked_paths(manifest))

        assert str(f1) in result["success_paths"]
        assert not f1.exists()
        assert _read_col(manifest, str(f1), "outcome") == "deleted"
        assert _read_col(manifest, str(f1), "is_locked") == 0


class TestExecuteRecycleDefault:
    """R-DELETE-1: a delete with no `recycle` argument goes to the Recycle Bin."""

    def test_default_sends_delete_to_recycle_not_unlink(self, tmp_path):
        f1, f2 = _make_real_files(tmp_path, 2)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f1),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
            {
                "source_path": str(f2),
                "action": "REVIEW_DUPLICATE",
                "group_id": "g1",
                "hamming_distance": 2,
                "outcome": "",
                "user_decision": "delete",
                "file_size_bytes": 64,
            },
        ])

        with patch.object(
            DeleteService,
            "delete_to_recycle",
            side_effect=lambda paths: DeleteResult(success_paths=list(paths), failed=[]),
        ) as recycle_mock, patch("os.unlink") as unlink_mock:
            result = execute_decisions(str(manifest))

        recycled = sorted(c.args[0][0] for c in recycle_mock.call_args_list)
        assert recycled == sorted([str(f1), str(f2)])
        assert recycle_mock.call_count == 2
        # Only the deleted files matter here; the audit-log rotation also unlinks.
        unlinked = {str(c.args[0]) for c in unlink_mock.call_args_list}
        assert not unlinked & {str(f1), str(f2)}
        assert set(result["success_paths"]) == {str(f1), str(f2)}
        assert _read_col(manifest, str(f1), "outcome") == "deleted"
        assert _read_col(manifest, str(f2), "outcome") == "deleted"


class TestRemoveFromReviewLockedRows:
    """#985: Skip now clears a locked row's lock only in the write that sets it ignored."""

    def test_locked_out_of_root_row_keeps_lock_under_force(self, tmp_path):
        manifest_dir = tmp_path / "allowed"
        manifest_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        outside_file = outside_dir / "kept.bin"
        outside_file.write_bytes(b"\xBB" * 64)
        manifest = _make_manifest(manifest_dir, [
            {
                "source_path": str(outside_file),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(
            str(manifest), [str(outside_file)],
            confirmed_locked=_locked_paths(manifest), allowed_roots=[str(manifest_dir)],
        )

        assert result["removed"] == 0
        assert _read_col(manifest, str(outside_file), "is_locked") == 1
        assert _read_col(manifest, str(outside_file), "outcome") == ""
        assert outside_file.exists()

    def test_locked_in_root_row_is_ignored_and_unlocked_under_force(self, tmp_path):
        (f,) = _make_real_files(tmp_path, 1)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
        ])

        result = remove_from_review(
            str(manifest), [str(f)], confirmed_locked=_locked_paths(manifest), allowed_roots=[str(tmp_path)],
        )

        assert result["removed"] == 1
        assert _read_col(manifest, str(f), "outcome") == "ignored"
        assert _read_col(manifest, str(f), "is_locked") == 0
        assert f.exists()

    def test_failed_ignore_write_keeps_locked_row_locked(self, tmp_path):
        (f,) = _make_real_files(tmp_path, 1)
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": str(f),
                "action": "",
                "group_id": "g1",
                "outcome": "",
                "user_decision": "ignore",
                "is_locked": 1,
                "file_size_bytes": 64,
            },
        ])

        with patch.object(
            ManifestTxn,
            "transition",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with pytest.raises(sqlite3.OperationalError):
                remove_from_review(
                    str(manifest), [str(f)],
                    confirmed_locked=_locked_paths(manifest), allowed_roots=[str(tmp_path)],
                )

        assert _read_col(manifest, str(f), "is_locked") == 1
        assert _read_col(manifest, str(f), "outcome") == ""


@pytest.mark.parametrize(
    ("act", "done"),
    [
        pytest.param(
            lambda path, files: execute_decisions(path, recycle=False),
            {"success_paths": [1], "failed": [], "db_write_failed": []},
            id="execute",
        ),
        pytest.param(lambda path, files: remove_from_review(path, [files[0]]), {"removed": 1}, id="skip"),
        pytest.param(lambda path, files: restore_to_review(path, [files[2]]), {"restored": 1}, id="undo-skip"),
        pytest.param(lambda path, files: prune_singletons(path), {"pruned": [3]}, id="prune"),
    ],
)
def test_a_list_that_cannot_be_read_afterwards_is_not_told_as_empty(tmp_path, act, done):
    """An empty list on the screen looks as if every group had gone."""
    paths = [str(f) for f in _make_real_files(tmp_path, 4)]
    manifest = _make_manifest(tmp_path, [
        {"source_path": path, "action": "", "group_id": group, "outcome": outcome, "user_decision": mark}
        for path, group, outcome, mark in zip(
            paths, ("g1", "g1", "g2", "g2"), ("", "", "ignored", ""), ("", "delete", "", ""), strict=True
        )
    ])

    with patch(
        "core.app_service.review_service.load_review",
        side_effect=sqlite3.OperationalError("database is locked"),
    ):
        answer = act(str(manifest), paths)

    assert answer["groups"] is None
    named = {
        key: [paths.index(path) for path in value] if isinstance(value, list) else value
        for key, value in answer.items()
        if key in done
    }
    assert named == done
