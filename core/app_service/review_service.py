"""Headless review service: load, set-decisions, set-locks.

All database access is stateless — each function opens its own
connection via ManifestRepository. SQLite is the only source of truth.

No UI imports — this module must stay headless for the FastAPI process.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from core.app_service.gc_pause import no_garbage_collection
from core.app_service.lock_gate import apply_gated_writes, verdict_from_named
from core.models import PhotoGroup
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository
from infrastructure.settings import load_settings
from app.viewmodels.main_vm import MainVM
from core.app_service.review_view import list_state, serialize_groups
from core.services.auto_select import resolve_confirm_below

# Valid stored user_decision values.
# Cross-reference: core.constants.IGNORE_DECISION == "ignore". Kept as an
# explicit literal here (not imported) for a self-contained frozenset; the
# drift-check tests in tests/test_review_service.py and tests/test_web_qt_free.py
# pin the two in sync.
VALID_DECISIONS: frozenset[str] = frozenset({"", "delete", "ignore"})


def _require_manifest(manifest_path: str) -> None:
    """Reject a manifest path that does not point at an existing file.

    sqlite3.connect() silently CREATES a file if it is absent, so without
    this guard a PATCH with a bogus manifest_path would litter empty sqlite
    files anywhere the server can write. Mirrors GET /api/manifest's check.
    """
    if not Path(manifest_path).is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path!r}")


def _load_groups(
    manifest_path: str, settings: Any, grouping: str | None = None
) -> list[PhotoGroup]:
    vm = MainVM(default_sort=settings.get("sorting.defaults", []))
    vm.load_from_repo(ManifestRepository(), manifest_path, grouping)
    return vm.groups


@no_garbage_collection()
def saved_list_state(manifest_path: str) -> int:
    """The :func:`list_state` a window has when it shows this manifest as it is now."""
    _require_manifest(manifest_path)
    return list_state(_load_groups(manifest_path, load_settings()))


@no_garbage_collection()
def load_review(
    manifest_path: str,
    settings: Any | None = None,
) -> dict[str, Any]:
    """Load a manifest and return its groups serialised for the API.

    The load is STATELESS per-request — SQLite is the single source of truth;
    the client caches the result in its own store. GET is called infrequently
    (after scan, after execute, on initial load — not per-poll), so the
    per-request open overhead is acceptable. An ETag/304 skip is a possible
    future optimization if the payload becomes large.

    Args:
        manifest_path: Absolute path to a .sqlite manifest file.
        settings: Optional JsonSettings instance. If None, one is loaded
            through ``infrastructure.settings.load_settings`` — the single
            resolver every caller shares (#882).

    Returns:
        {
            "manifest_path": str,
            "groups": [...],
            "grouping": the way of grouping, see infrastructure/list_settings.py,
            "total_groups": int,
            "total_files": int, both of the groups in the list
            "roots": [sorted distinct folder_path strings],
            "confirm_below": "high" | "medium" (PR-3 threshold),
        }

    Raises:
        FileNotFoundError: If manifest_path does not exist on disk.
    """
    _require_manifest(manifest_path)
    if settings is None:
        settings = load_settings()

    # Read once, so that the answer names the way it is grouped in.
    grouping = ManifestRepository().grouping(manifest_path)
    loaded = _load_groups(manifest_path, settings, grouping)
    groups = serialize_groups(loaded)
    listed = [group for group in loaded if group.is_listed]

    # Collect distinct folder_path values from ALL items for allowed_roots.
    roots: list[str] = sorted(
        {
            item["folder"]
            for g in groups
            for item in g["items"]
            if item["folder"]
        }
    )

    return {
        "manifest_path": manifest_path,
        "groups": groups,
        "grouping": grouping,
        "total_groups": len(listed),
        "total_files": sum(len(group.items) for group in listed),
        "roots": roots,
        "confirm_below": resolve_confirm_below(
            settings.get("scan.auto_select.confirm_below")
        ),
    }


@no_garbage_collection()
def grouped_in(manifest_path: str, way: str) -> dict[str, Any]:
    """What another way of grouping changes in the list, without going over to it.

    Returns:
        {
            "grouping": the way asked for,
            "groups": the groups that are not the same in every way of grouping, as
                load_review gives them and numbered as in the whole list,
            "replaced": the files of all such groups, also of those that this way does
                not show; the window drops every group that holds one of them,
            "total_groups": int,
            "total_files": int,
        }

    Raises:
        FileNotFoundError: If manifest_path does not exist on disk.
        ValueError: If no way has this name.
    """
    _require_manifest(manifest_path)
    new = ManifestRepository().regrouped(manifest_path, way)
    vm = MainVM(default_sort=load_settings().get("sorting.defaults", []))
    vm.load_records(new.records)
    return {
        "grouping": way,
        "groups": serialize_groups(vm.groups),
        "replaced": new.replaced,
        "total_groups": new.total_groups,
        "total_files": new.total_files,
    }


def group_by(manifest_path: str, way: str) -> dict[str, Any]:
    """Group the list in another way from now on. No mark, lock or answer changes.

    Returns what grouped_in does; raises FileNotFoundError and ValueError as it does.
    """
    _require_manifest(manifest_path)
    ManifestRepository().set_grouping(manifest_path, way)
    return grouped_in(manifest_path, way)


def set_decisions(
    manifest_path: str,
    decisions: dict[str, str],
    *,
    confirmed_locked: Collection[str] = (),
    skip_locked: bool = False,
    lock_after: Mapping[str, bool] | None = None,
    handled: tuple[Collection[str], bool] | None = None,
) -> int:
    """Persist user decisions to the manifest, gated on locked rows.

    Mirrors the Qt desktop's ``set_decision_with_lock_check`` /
    ``LockedRowsConfirmDialog`` gate (#182, #733): a decision write that
    would touch a locked row is refused unless the caller opts into one
    of ``confirmed_locked`` (write the named locked rows, unlocking each in
    the same write) or ``skip_locked`` (drop locked rows from the write set,
    leaving both ``is_locked`` and ``user_decision`` untouched). The gate
    applies to every decision value, including ``""`` (clearing a locked
    row's decision is also gated — Qt does not special-case it).

    A locked row in the write set that is not named in ``confirmed_locked``
    is refused, even when others are named (A6, D7): a row locked after the
    user's dialog opened must be confirmed again. The refusal is raised by
    the write primitive inside the same transaction, so nothing is written.

    The returned count is the number of rows ACTUALLY submitted for write
    (narrowed by ``skip_locked``), not necessarily the number matched in
    the DB (executemany does not report per-row matches).

    Args:
        manifest_path: Absolute path to the manifest.
        decisions: Mapping of file_path → decision value.
        confirmed_locked: Locked paths the user confirmed. Each is written
            and unlocked in the same statement. Empty means no confirmation.
        skip_locked: When True, locked rows are dropped from the write
            set; only the unlocked subset is written.
        lock_after: Optional per-row lock written in the same statement as
            the decision (A7). A path absent from the map keeps today's rule:
            unlocked if confirmed, otherwise its lock as it was. True locks
            the row; False unlocks it (refused unless the row is confirmed
            while locked; a no-op on an unlocked row).
        handled: ``(file paths, value)``: also mark the whole groups of these files
            as decided by the user, or not. Undo of a group decision sends it, with
            no decisions when that one changed none.

    Returns:
        Number of decision entries actually submitted.

    Raises:
        FileNotFoundError: If manifest_path does not exist on disk.
        ValueError: If any decision value is not in VALID_DECISIONS.
        LockFlagsConflictError: If ``confirmed_locked`` and ``skip_locked``
            are both set (422 at the route).
        ValueError("locked_paths", [...], matched_total): The decision
            write targets locked rows that are not confirmed.
    """
    _require_manifest(manifest_path)
    for fp, dec in decisions.items():
        if dec not in VALID_DECISIONS:
            raise ValueError(
                f"Invalid decision {dec!r} for {fp!r}. "
                f"Allowed values: {sorted(VALID_DECISIONS)}"
            )

    # The lock gate runs inside one IMMEDIATE transaction: the locked set is
    # read from the same connection that writes, and the primitive refuses
    # any unconfirmed locked row (hidden rows included, B-5). No load() here.
    verdict, named = verdict_from_named(confirmed_locked, skip_locked)
    locks = lock_after or {}
    writes = [
        DecisionWrite(path=p, decision=v, lock_after=locks.get(p))
        for p, v in decisions.items()
    ]
    with ManifestRepository().write_txn(manifest_path, verb="set_decision") as tx:
        written = len(apply_gated_writes(tx, writes, verdict, named=named))
        if handled is not None:
            paths, value = handled
            tx.set_files_handled(paths, value)
        return written


def set_locks(manifest_path: str, locks: dict[str, bool]) -> int:
    """Persist lock state to the manifest.

    The returned count is the number of rows REQUESTED, not necessarily
    the number matched in the DB (executemany does not report per-row matches).

    Args:
        manifest_path: Absolute path to the manifest.
        locks: Mapping of file_path → is_locked bool.

    Returns:
        Number of lock entries submitted.

    Raises:
        FileNotFoundError: If manifest_path does not exist on disk.
    """
    _require_manifest(manifest_path)
    ManifestRepository().batch_update_lock_state(manifest_path, locks, verb="lock_toggle")
    return len(locks)
