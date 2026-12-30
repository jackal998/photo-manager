"""One decision for a whole group of similar photos, or for a page of such groups.

The "decide one by one" screen saves a group on every key press, so this reads and
writes the decided groups only and never loads the list. SQLite stays the only source of
truth. No UI imports: this module runs in the FastAPI process.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.app_service.lock_gate import apply_gated_writes, verdict_from_named
from infrastructure.manifest_repository import DecisionWrite, GroupRow, ManifestRepository, ManifestTxn


@dataclass(frozen=True)
class GroupChoice:
    """What the user wants for one group. The fields are those of :func:`decide_group`."""

    file_paths: Collection[str]
    delete_paths: Collection[str] = ()
    lock_paths: Collection[str] = ()


# Weakest first: what counts when a list holds one file in two rows.
_DECISIONS = ("", "ignore", "delete")


def _groups_of(tx: ManifestTxn, choices: Sequence[GroupChoice]) -> list[str]:
    """The group each choice is about. Raises ValueError("group_changed") when the files of
    one are in no group, or in several: a new scan or another window may have changed it."""
    by_file = tx.groups_by_file(path for choice in choices for path in choice.file_paths)
    group_ids = []
    for choice in choices:
        named = set().union(*(by_file.get(path, ()) for path in choice.file_paths))
        if len(named) != 1:
            raise ValueError("group_changed")
        group_ids += named
    return group_ids


def _files_of(rows: Collection[GroupRow], file_paths: Collection[str]) -> dict[str, dict[str, Any]]:
    """The files of the group as they are now, by path. Raises ValueError("group_changed")
    unless they are exactly these."""
    state: dict[str, dict[str, Any]] = {}
    for path, decision, locked, _, in_review in rows:
        if not in_review:
            continue
        # Old manifests store "keep" for what is "" everywhere else (#425).
        decision = "" if decision == "keep" else decision
        if path in state:  # a mark or a lock on either row holds for the file
            decision = max(decision, state[path]["decision"], key=_DECISIONS.index)
            locked = locked or state[path]["locked"]
        state[path] = {"file_path": path, "decision": decision, "locked": locked}
    if state.keys() != set(file_paths):
        raise ValueError("group_changed")
    return state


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
        ``opened_by_undo``: the files that were not handled before, also those that have
        left the review. In a wide group a part can have been answered already, in a
        stricter way of grouping.

    Raises:
        FileNotFoundError: manifest_path does not exist on disk.
        ValueError("group_changed"): the group holds other files than ``file_paths`` now.
        ValueError("locked_paths", [...], matched_total): a locked file would change
            and is not named in ``confirmed_locked``.
        ValueError: ``delete_paths`` and ``lock_paths`` overlap or name other files, or
            ``file_paths`` names a file twice.
    """
    choice = GroupChoice(file_paths, delete_paths, lock_paths)
    return decide_groups(manifest_path, [choice], confirmed_locked=confirmed_locked)[0]


def decide_groups(
    manifest_path: str,
    choices: Sequence[GroupChoice],
    *,
    confirmed_locked: Collection[str] = (),
    as_marked: bool = False,
) -> list[dict[str, Any]]:
    """:func:`decide_group` for several groups at once, with one answer for each.

    One transaction for all of them: when one group is refused, none is saved.

    With ``as_marked`` every file stays as it is marked and locked in the list file, which
    can be newer than what the window shows. The choices only say which files a group has.
    ValueError("group_changed") then also when every file of a group is marked: nobody has
    said that none of it stays.
    """
    if not Path(manifest_path).is_file():  # sqlite would create the file
        raise FileNotFoundError(f"Manifest not found: {manifest_path!r}")
    named_files = [path for choice in choices for path in choice.file_paths]
    if len(set(named_files)) != len(named_files):
        raise ValueError("file_paths names a file twice")
    for choice in choices:
        deletes, locks = set(choice.delete_paths), set(choice.lock_paths)
        if as_marked and deletes | locks:
            raise ValueError("as_marked changes no file")
        if deletes & locks:
            raise ValueError("a file cannot be in both delete_paths and lock_paths")
        if not deletes | locks <= set(choice.file_paths):
            raise ValueError("delete_paths and lock_paths must be files of the group")

    verdict, named = verdict_from_named(confirmed_locked, False)
    with ManifestRepository().write_txn(manifest_path, verb="decide_group") as tx:
        group_ids = _groups_of(tx, choices)
        rows = tx.rows_by_group(group_ids)
        found = [_files_of(rows[group], choice.file_paths) for group, choice in zip(group_ids, choices, strict=True)]
        if as_marked and any(all(row["decision"] == "delete" for row in before.values()) for before in found):
            raise ValueError("group_changed")
        changes = [] if as_marked else [
            _change(row, set(choice.delete_paths), set(choice.lock_paths))
            for choice, before in zip(choices, found, strict=True)
            for row in before.values()
        ]
        apply_gated_writes(tx, [write for write in changes if write], verdict, named=named)
        tx.set_groups_handled(group_ids)
        rows_now = tx.rows_by_group(group_ids)
        now = [_files_of(rows_now[group], choice.file_paths) for group, choice in zip(group_ids, choices, strict=True)]
    return [
        {
            "before": [before[path] for path in choice.file_paths],
            "after": [after[path] for path in choice.file_paths],
            "handled_before": all(row.handled for row in rows[group] if row.in_review),
            "opened_by_undo": [row.path for row in rows[group] if not row.handled],
        }
        for choice, group, before, after in zip(choices, group_ids, found, now, strict=True)
    ]
