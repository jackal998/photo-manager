"""One decision for a whole group of similar photos.

The "decide one by one" screen saves a group on every key press, so this reads and
writes that group only and never loads the list. SQLite stays the only source of
truth. No UI imports: this module runs in the FastAPI process.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Any

from core.app_service.lock_gate import apply_gated_writes, verdict_from_named
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository, ManifestTxn


# Weakest first: what counts when a list holds one file in two rows.
_DECISIONS = ("", "ignore", "delete")


def _group_now(tx: ManifestTxn, file_paths: Collection[str]) -> tuple[str, dict[str, dict[str, Any]], set[str]]:
    """``(group, its files as they are now by path, those that are handled)``.

    Raises ValueError("group_changed") unless the files are exactly the ones the review
    shows in one group: a new scan or another window may have changed it since.
    """
    group_ids = tx.groups_of(file_paths, in_review=True)
    if len(group_ids) != 1:
        raise ValueError("group_changed")
    group_id = group_ids.pop()
    rows = tx.group_rows(group_id)
    state: dict[str, dict[str, Any]] = {}
    for path, decision, locked, _ in rows:
        # Old manifests store "keep" for what is "" everywhere else (#425).
        decision = "" if decision == "keep" else decision
        if path in state:  # a mark or a lock on either row holds for the file
            decision = max(decision, state[path]["decision"], key=_DECISIONS.index)
            locked = locked or state[path]["locked"]
        state[path] = {"file_path": path, "decision": decision, "locked": locked}
    if state.keys() != set(file_paths):
        raise ValueError("group_changed")
    open_files = {path for path, _, _, handled in rows if not handled}
    return group_id, state, state.keys() - open_files


def _change(row: dict[str, Any], deletes: Collection[str], locks: Collection[str]) -> DecisionWrite | None:
    """The write that brings one file to the wanted state, None when it is there already.

    A file that is neither deleted nor locked only loses its delete mark: "ignore"
    was the user's own choice and stays.
    """
    path, decision = row["file_path"], row["decision"]
    if path in locks:
        done = decision == "" and row["locked"]
        return None if done else DecisionWrite(path=path, decision="", lock_after=True)
    if path in deletes:
        return None if decision == "delete" else DecisionWrite(path=path, decision="delete")
    return DecisionWrite(path=path, decision="") if decision == "delete" else None


def decide_group(
    manifest_path: str,
    file_paths: Collection[str],
    *,
    delete_paths: Collection[str] = (),
    lock_paths: Collection[str] = (),
    confirmed_locked: Collection[str] = (),
) -> dict[str, Any]:
    """Save the user's decision for one whole group and mark the group handled.

    All in one transaction: when anything is refused, nothing is written. Only files
    whose decision or lock changes are written, so a locked file that is already as
    wanted needs no confirmation.

    Args:
        manifest_path: Absolute path to the manifest .sqlite file.
        file_paths: The files the window shows in this group, all of them.
        delete_paths: Files to mark for delete.
        lock_paths: Files to keep and lock. Every other file is kept: a delete mark
            on it is taken off.
        confirmed_locked: Locked files the user confirmed by name, as in
            :func:`core.app_service.review_service.set_decisions`.

    Returns:
        ``before`` and ``after``: ``{file_path, decision, locked}`` of every file, in
        the order of ``file_paths``; ``handled_before``: whether the group was decided;
        ``opened_by_undo``: the files that were not handled before. In a wide group a part
        can have been answered already, in a stricter way of grouping.

    Raises:
        FileNotFoundError: manifest_path does not exist on disk.
        ValueError("group_changed"): the group holds other files than ``file_paths`` now.
        ValueError("locked_paths", [...], matched_total): a locked file would change
            and is not named in ``confirmed_locked``.
        ValueError: ``delete_paths`` and ``lock_paths`` overlap or name other files, or
            ``file_paths`` names a file twice.
    """
    if not Path(manifest_path).is_file():  # sqlite would create the file
        raise FileNotFoundError(f"Manifest not found: {manifest_path!r}")
    if len(set(file_paths)) != len(file_paths):
        raise ValueError("file_paths names a file twice")
    deletes, locks = set(delete_paths), set(lock_paths)
    if deletes & locks:
        raise ValueError("a file cannot be in both delete_paths and lock_paths")
    if not deletes | locks <= set(file_paths):
        raise ValueError("delete_paths and lock_paths must be files of the group")

    verdict, named = verdict_from_named(confirmed_locked, False)
    with ManifestRepository().write_txn(manifest_path, verb="decide_group") as tx:
        group_id, before, handled = _group_now(tx, file_paths)
        changes = [_change(row, deletes, locks) for row in before.values()]
        apply_gated_writes(tx, [write for write in changes if write], verdict, named=named)
        tx.set_group_handled(group_id)
        _, after, _ = _group_now(tx, file_paths)
    return {
        "before": [before[path] for path in file_paths],
        "after": [after[path] for path in file_paths],
        "handled_before": handled == before.keys(),
        "opened_by_undo": [path for path in file_paths if path not in handled],
    }
