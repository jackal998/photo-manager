"""Headless action service: bulk_decide — pattern-matched decision/lock mutations.

All database access is stateless — each function opens its own connection
via ManifestRepository.  SQLite is the only source of truth.

No UI imports — this module must stay headless for the FastAPI process.

Security note: every ``source_path`` resolved by ``resolve_matched_paths`` is
re-validated against ``allowed_roots`` via ``files_under_roots`` before any DB
write.  This mirrors the 2C1 ship-blocker fix in ``execute_service``: an
in-root manifest carrying an out-of-root ``source_path`` row cannot be used to
mutate records outside the trusted root set.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path
from typing import Any

from core.app_service.action_resolve import resolve_matched_paths
from core.app_service.gc_pause import no_garbage_collection
from core.app_service.live_clips import clips_left_with_photos, clips_to_free
from core.app_service.lock_gate import apply_gated_writes, verdict_from_named
from core.app_service.path_safety import files_under_roots
from core.app_service.review_view import file_state, list_state, serialize_groups
from core.models import PhotoGroup
from infrastructure.manifest_repository import DecisionWrite, ManifestRepository
from infrastructure.settings import load_settings


# ---------------------------------------------------------------------------
# Valid action sentinels — wire constants
# ---------------------------------------------------------------------------

_LOCK_ACTIONS: frozenset[str] = frozenset({"__lock__", "__unlock__"})
_DECISION_MAP: dict[str, str] = {
    "":           "",        # undecided
    "delete":     "delete",
    "__ignore__": "ignore",
}


def _require_manifest(manifest_path: str) -> None:
    """Raise FileNotFoundError when manifest_path does not exist on disk."""
    if not Path(manifest_path).is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path!r}")



def _load_vm(manifest_path: str, grouping: str | None = None):
    """Load a MainVM from the manifest and return it.

    Mirrors the internal load logic in review_service.load_review so
    action_service can obtain the raw PhotoGroup / PhotoRecord objects
    (not the already-serialised dicts) needed by resolve_matched_paths.
    """
    from app.viewmodels.main_vm import MainVM

    settings = load_settings()
    default_sort = settings.get("sorting.defaults", [])
    vm = MainVM(default_sort=default_sort)
    vm.load_from_repo(ManifestRepository(), manifest_path, grouping)
    return vm


def _after_write(vm, manifest_path: str) -> tuple[list[PhotoGroup], bool]:
    """The groups of ``vm`` as they are after a decision or lock write, and whether
    they are still the same groups of the same files.

    Loading a list of 25,000 files takes most of a second, and such a write
    changes two columns. So only these are read again, and the "handled" mark,
    which another window may have set meanwhile. When anything else is
    not as it was (a row left the review or came back, or a new scan put the
    files together in another way), the list is loaded.

    A load first dismisses files in a recycle bin, except beside a locked one. An
    unlock ends that exception, so it is done here too: a file in the bin must
    never be shown as the copy that stays.
    """
    repo = ManifestRepository()
    repo.reconcile_skip_directory_rows(manifest_path)
    rows = repo.review_state(manifest_path)
    sizes = Counter(row[1] for row in rows)
    fresh = {row[0]: row for row in rows}

    def still_together(group: PhotoGroup) -> bool:
        if not all(record.file_path in fresh for record in group.items):
            return False
        ids = {fresh[record.file_path][1] for record in group.items}
        return len(ids) == 1 and sizes[ids.pop()] == len(group.items)

    if not (
        len(fresh) == len(rows) == sum(len(group.items) for group in vm.groups)
        and all(still_together(group) for group in vm.groups)
    ):
        return _load_vm(manifest_path).groups, False

    def updated(record):
        _, _, decision, locked, handled = fresh[record.file_path]
        if (record.user_decision, record.is_locked, record.group_handled) == (decision, locked, handled):
            return record
        return replace(record, user_decision=decision, is_locked=locked, group_handled=handled)

    return [replace(group, items=[updated(record) for record in group.items]) for group in vm.groups], True


def _answer(vm, manifest_path: str, shown_state: int | None) -> dict[str, Any]:
    """The part of the answer that says how the list looks after a write.

    Only the mark and lock of the files that changed, when the window shows the list
    as it was before (``shown_state``): nothing else in a row depends on them, and the
    whole list is 23 MB for 25,000 files. A window that shows an older list gets the
    whole one, or it would go on showing what another window changed.
    """
    groups, same = _after_write(vm, manifest_path)
    changed = [
        (old, new)
        for before, after in zip(vm.groups, groups)
        for old, new in zip(before.items, after.items)
        if new is not old
    ]
    if (
        not same
        or shown_state != list_state(vm.groups)
        # Another window decided a group while this ran.
        or any(old.group_handled != new.group_handled for old, new in changed)
    ):
        return {"groups": serialize_groups(groups), "changed": None}
    return {"groups": [], "changed": [file_state(new) for _, new in changed]}


@no_garbage_collection()
def bulk_decide(
    manifest_path: str,
    field: str,
    pattern: str,
    action: str,
    *,
    allowed_roots: list[str] | None = None,
    confirmed_locked: Collection[str] = (),
    skip_locked: bool = False,
    preview: bool = False,
    shown_state: int | None = None,
    grouping: str | None = None,
) -> dict[str, Any]:
    """Apply a decision or lock mutation to all rows matching ``pattern`` on ``field``.

    Parameters
    ----------
    manifest_path:
        Absolute path to the manifest .sqlite file.
    field:
        Column label string (e.g. ``"Score"``, ``"File Name"``).
    pattern:
        Pattern string accepted by ``resolve_matched_paths``:
        ``""`` → empty (no-op), ``__cmp__:op:value``,
        ``__top_n__:n:order``, or a plain case-insensitive regex.
    action:
        One of: ``"__lock__"``, ``"__unlock__"``, ``""`` (undecided),
        ``"delete"``, ``"__ignore__"`` (→ ``"ignore"``).
        Any other value raises ``ValueError``.
    allowed_roots:
        When truthy, every resolved path is re-validated against this list
        before any mutation.  Paths outside all roots are silently excluded
        from the affected set (same semantics as execute_service's filter).
    confirmed_locked:
        The locked paths the user confirmed by name (A8). A decision action
        on a locked row that is not named raises
        ``ValueError("locked_paths", locked, matched_total)`` (three
        positional args; the route matches ``args[0] == "locked_paths"`` → HTTP
        409 and forwards ``matched_total`` so the FE can derive the unlocked
        count without a separate preview round-trip). Named rows are mutated
        and unlocked in the same write. There is no boolean force.
    skip_locked:
        When True, a decision action applies only to the UNLOCKED subset of the
        matched rows; locked rows are left fully untouched (``is_locked`` and
        ``user_decision`` unchanged) — the "Apply to Unlocked Only" verdict
        (#674, mirrors Qt ``LockedRowsConfirmDialog.APPLY_UNLOCKED_ONLY``). The
        returned ``matched`` / ``affected_paths`` report the actually-applied
        unlocked subset. Mutually exclusive with ``confirmed_locked`` — both
        set raises a plain ``ValueError`` (route → HTTP 422).
    preview:
        When True, compute ``affected_paths`` but do not write any DB changes.
        Returns the same shape dict with an unchanged manifest.
    shown_state:
        :func:`list_state` of the list the caller shows. The answer holds only the
        changed files when it fits, else the whole list.
    grouping:
        The way of grouping of the list the caller shows. "The best 1 of each group" is
        something else in another way, so the call is refused when the list uses another
        one by now.

    Returns
    -------
    dict with keys:
        - ``matched``: int — number of paths in the affected set.
        - ``affected_paths``: list[str] — the path strings. Without the clips of Live
          Photos that stay with a photo the pattern found as well (R-REVIEW-7); a
          preview has them all.
        - ``freed_clips``: list[str] — clips that lost their delete mark, because the
          action keeps or skips their photo (R-REVIEW-7); absent on preview.
        - ``action_applied``: ``"decision"`` | ``"lock"`` | ``"unlock"``.
        - ``changed``: ``{file_path, decision, locked}`` of every file the write
          changed, when nothing else differs from what the caller shows; else None.
        - ``groups``: the serialised groups after the write; empty when ``changed``
          says it all, and on preview, which changes nothing.

    Raises
    ------
    FileNotFoundError:
        Manifest does not exist on disk.
    re.error:
        ``pattern`` is an invalid regex (plain-regex branch only).
    ValueError:
        ``("list_changed",)``: the list is grouped in another way than ``grouping``.
    ValueError:
        ``action`` is not a recognized sentinel.
    ValueError("locked_paths", [...], matched_total):
        Decision action would affect a locked row that is not named in
        ``confirmed_locked`` and ``skip_locked`` is not set.
    ValueError (plain):
        ``confirmed_locked`` and ``skip_locked`` are both set (incoherent request).
    """
    _require_manifest(manifest_path)

    # Mutually-exclusive lock verdicts: "apply to all (confirmed)" and "apply to
    # unlocked only" are contradictory write intents. POST /api/action/bulk-decide
    # is a public HTTP boundary, so an incoherent body is refused here (route → 422).
    verdict, named = verdict_from_named(confirmed_locked, skip_locked)

    way = ManifestRepository().grouping(manifest_path)
    if grouping is not None and grouping != way:
        raise ValueError("list_changed")
    vm = _load_vm(manifest_path, way)
    # What the list does not show is not chosen by a pattern either.
    groups_objs = [group for group in vm.groups if group.is_listed]

    # Resolve matching paths — re.error propagates (route → 400).
    resolved: list[str] = resolve_matched_paths(groups_objs, field, pattern)

    # Root-safety filter — mirrors execute_service's per-row check.
    if allowed_roots:
        safe: list[str] = files_under_roots(resolved, allowed_roots)
    else:
        safe = resolved

    # Classify action.
    if action == "__lock__":
        kind = "lock"
        lock_value = True
    elif action == "__unlock__":
        kind = "unlock"
        lock_value = False
    elif action in _DECISION_MAP:
        kind = "decision"
        decision_value = _DECISION_MAP[action]
        lock_value = None  # not used for decision actions
    else:
        raise ValueError(
            f"Unknown action {action!r}. "
            "Accepted: '__lock__', '__unlock__', '', 'delete', '__ignore__'."
        )

    action_applied = "lock" if kind == "lock" else ("unlock" if kind == "unlock" else "decision")

    # Preview — dry-run: compute the affected set, write NOTHING, and DO NOT
    # apply the locked-rows gate. A preview must always return the full resolved
    # set (even when it includes locked rows) so the FE can show the user
    # exactly what a real apply would touch; the gate fires on real writes only.
    if preview:
        return {
            "matched": len(safe),
            "affected_paths": safe,
            "action_applied": action_applied,
            "groups": [],
            "changed": [],
        }

    # Apply. Lock verbs stay unguarded (BE-10). A decision write runs the lock
    # gate inside one IMMEDIATE transaction: the locked set is read on the
    # write's own connection, so it covers hidden rows and a lock set after the
    # VM was loaded. The three modes: a non-empty confirmed_locked unlocks the
    # named rows, skip_locked narrows to the unlocked subset, and neither
    # refuses with 409 (the primitive counts matched_total = len(safe)).
    # The clip of a photo that this keeps or skips is written in the same transaction,
    # and a locked one is gated like the files the pattern found.
    repo = ManifestRepository()
    freed: list[str] = []
    if kind in ("lock", "unlock"):
        with repo.write_txn(manifest_path, verb="bulk_lock") as tx:
            if tx.grouping != way:
                raise ValueError("list_changed")
            tx.set_locks({p: lock_value for p in safe})
    else:
        with repo.write_txn(manifest_path, verb="bulk_decide") as tx:
            if tx.grouping != way:
                raise ValueError("list_changed")
            left = tx.locked_paths() if skip_locked else set()
            if decision_value == "delete":
                staying = clips_left_with_photos(groups_objs, set(safe), left)
                safe = [p for p in safe if p not in staying]
            else:
                freed = clips_to_free(groups_objs, {p for p in safe if p not in left})
                if allowed_roots:
                    freed = files_under_roots(freed, allowed_roots)
            writes = [DecisionWrite(path=p, decision=decision_value) for p in safe]
            writes += [DecisionWrite(path=p, decision="") for p in freed]
            written = set(apply_gated_writes(tx, writes, verdict, named=named))
        safe = [p for p in safe if p in written]
        freed = [p for p in freed if p in written]

    return {
        "matched": len(safe),
        "affected_paths": safe,
        "freed_clips": freed,
        "action_applied": action_applied,
        **_answer(vm, manifest_path, shown_state),
    }
