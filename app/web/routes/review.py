"""GET /api/manifest, GET and POST /api/grouping, PATCH /api/decision, PATCH /api/lock."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.web.models import DecisionUpdate, GroupingUpdate, LockUpdate
from app.web.routes._path_guard import list_key
from core.app_service.lock_gate import LockFlagsConflictError
from core.app_service.review_service import (
    group_by,
    grouped_in,
    load_review,
    set_decisions,
    set_locks,
)

router = APIRouter()

# Module-level lock to guard concurrent allowed_roots merges.
_roots_lock = threading.Lock()


@router.get("/api/manifest")
def get_manifest(path: str = "", request: Request = None) -> dict:  # type: ignore[assignment]
    """Load a manifest and return its groups.

    The manifest's folder roots are registered server-side into
    ``app.state.allowed_roots`` (so the image route will serve thumbnails)
    but are NOT returned in the response — they are internal authorization
    state, not a client contract.

    Declared as a plain ``def`` so FastAPI runs the load in its worker
    threadpool: ``load_review`` opens SQLite and serialises the whole
    manifest, which for a large library is hundreds of ms to seconds of
    blocking I/O. On ``async def`` that ran on the event loop and stalled
    every other request (incl. the live SSE scan-progress stream) for the
    whole load. A plain ``def`` needs no manual executor — so the shared
    default-executor lifecycle concern that blocked the earlier fix does
    not apply. See #790.

    Returns:
        200 {manifest_path, groups, total_groups, total_files, confirm_below}
        400 if path is empty
        404 if the file does not exist on disk
        422 if the sqlite/load raises an unexpected error
    """
    if not path or not path.strip():
        raise HTTPException(status_code=400, detail="path must not be empty")

    if not Path(path).exists():
        raise HTTPException(
            status_code=404,
            detail=f"Manifest not found: {path!r}",
        )

    try:
        result = load_review(path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Manifest not found: {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Failed to load manifest: {exc}",
        ) from exc

    # Register the manifest's folder roots into allowed_roots so the image
    # route will serve thumbnails for files in this manifest.
    if request is not None:
        _merge_roots(request, result.get("roots", []))
        request.app.state.opened_lists.add(list_key(path))

    return {
        "manifest_path": result["manifest_path"],
        "groups": result["groups"],
        "grouping": result["grouping"],
        "total_groups": result["total_groups"],
        "total_files": result["total_files"],
        "confirm_below": result["confirm_below"],
    }


def _merge_roots(request: Request, roots: list[str]) -> None:
    """Merge new root paths into app.state.allowed_roots (append-only, idempotent)."""
    new_paths = [Path(r) for r in roots if r]
    with _roots_lock:
        # Read allowed INSIDE the lock so read-modify-write is atomic.
        allowed: list[Path] = getattr(request.app.state, "allowed_roots", [])
        existing = {str(p) for p in allowed}
        for p in new_paths:
            if str(p) not in existing:
                allowed.append(p)
                existing.add(str(p))
        request.app.state.allowed_roots = allowed


@router.get("/api/grouping")
def get_grouping(path: str, grouping: str) -> JSONResponse:
    """What another way of grouping changes in the list; the list stays as it is.

    Returns:
        200 the answer of review_service.grouped_in
        404 if path does not exist on disk
        422 if no way has this name, or on db error
    """
    return _regrouped(grouped_in, path, grouping)


@router.post("/api/grouping")
def post_grouping(body: GroupingUpdate) -> JSONResponse:
    """Read the list in another way of grouping from now on; no mark, lock or answer
    changes. Same answer and same errors as the GET."""
    return _regrouped(group_by, body.manifest_path, body.grouping)


def _regrouped(call: Callable[[str, str], dict], path: str, way: str) -> JSONResponse:
    """The user waits for this one, so the megabytes of rows go out as they are:
    returned as a dict, FastAPI would copy each value first."""
    try:
        return JSONResponse(call(path, way))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Manifest not found: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to group the list: {exc}") from exc


@router.patch("/api/decision")
def patch_decision(body: DecisionUpdate) -> dict:
    """Persist user decisions for a batch of files, gated on locked rows, and with
    ``handled`` whether their whole groups are decided.

    Plain ``def`` → FastAPI threadpool: ``set_decisions`` re-reads the
    manifest and runs an ``executemany`` UPDATE, both blocking SQLite. See #790.

    The returned count is the number of rows ACTUALLY submitted for write
    (narrowed by ``skip_locked``), not necessarily the number matched in
    the DB (executemany does not report per-row matches).

    Returns:
        200 {updated: int}
        400 if a decision value is invalid
        404 if manifest_path does not exist on disk
        409 locked_paths (a locked row is targeted and not named in
            confirmed_locked, and skip_locked=False) — mirrors POST
            /api/action/bulk-decide's 409 detail shape:
            {code, locked_paths, matched_total}. The 409 names only the
            unconfirmed rows; nothing is written (A6, D7).
        422 if confirmed_locked and skip_locked are both set, or on db error
    """
    decisions = {item.file_path: item.decision for item in body.decisions}
    # A7: per-row lock_after, only for rows that name one (None = today's rule).
    lock_after = {
        item.file_path: item.locked
        for item in body.decisions
        if item.locked is not None
    }
    try:
        updated = set_decisions(
            body.manifest_path,
            decisions,
            confirmed_locked=body.confirmed_locked,
            skip_locked=body.skip_locked,
            lock_after=lock_after,
            handled=(body.handled.file_paths, body.handled.value) if body.handled else None,
        )
    except LockFlagsConflictError as exc:
        # Both lock flags: refused for every verb (B-6), 422 as the action routes.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            detail: dict = {"code": "locked_paths", "locked_paths": args[1]}
            if len(args) > 2:
                detail["matched_total"] = args[2]
            raise HTTPException(status_code=409, detail=detail) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Manifest not found: {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Failed to update decisions: {exc}",
        ) from exc
    return {"updated": updated}


@router.patch("/api/lock")
def patch_lock(body: LockUpdate) -> dict:
    """Persist lock state for a batch of files.

    Plain ``def`` → FastAPI threadpool: ``set_locks`` runs a blocking
    ``executemany`` UPDATE against SQLite. See #790.

    The returned count is the number of rows REQUESTED, not necessarily
    the number matched in the DB (executemany does not report per-row matches).

    Returns:
        200 {updated: int}
        404 if manifest_path does not exist on disk
        422 on db error
    """
    locks = {item.file_path: item.locked for item in body.locks}
    try:
        updated = set_locks(body.manifest_path, locks)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Manifest not found: {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Failed to update lock state: {exc}",
        ) from exc
    return {"updated": updated}
