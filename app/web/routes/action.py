"""Action routes: POST /api/action/bulk-decide, POST /api/action/decide-group.

bulk-decide applies a pattern-matched decision or lock mutation to all rows in
a manifest that match the given field + pattern. decide-group saves the user's own
decision for one whole group (core.app_service.group_decision); "Keep best" is one of
them, with the choice each row of the list carries as its ``suggestion``.

Security model
--------------
The manifest ``.db`` itself is NOT roots-gated — it is an output file the user
may store anywhere, exactly as ``GET /api/manifest`` loads it (a live
ActionDialog run surfaced that gating it 403'd a perfectly valid db stored
outside the scanned photo roots). The real boundary is the affected PHOTO
paths: the service layer filters every resolved ``source_path`` through
``is_under_roots`` (the 2C1 ship-blocker fix — an in-root manifest carrying
out-of-root rows cannot mutate those files).

Error map
---------
- ``re.error`` (bad pattern) → 400 ``{"code":"invalid_pattern","detail":...}``
- ``ValueError(("locked_paths",[...]))`` → 409 ``{"code":"locked_paths",...}``
- ``ValueError`` (unknown action or other validation) → 422
- ``FileNotFoundError`` → 404
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.web.models import (
    BulkDecideRequest,
    BulkDecideResult,
    DecideGroupRequest,
    DecideGroupResult,
    DecideGroupsRequest,
    DecideGroupsResult,
)

router = APIRouter()


def _allowed_roots(request: Request) -> list[Path]:
    """Return the current allowed_roots list from app state."""
    return getattr(request.app.state, "allowed_roots", [])


@router.post("/api/action/bulk-decide")
async def post_bulk_decide(body: BulkDecideRequest, request: Request) -> BulkDecideResult:
    """Apply a bulk decision or lock mutation to pattern-matched rows.

    Returns:
        200 BulkDecideResult
        400 invalid_pattern (bad regex)
        404 manifest not found
        409 locked_paths (a locked row is in scope and not named in confirmed_locked)
        422 unknown action or other validation error
    """
    roots = _allowed_roots(request)
    loop = asyncio.get_running_loop()

    # #790 — this is a bare stat, and on a NAS-backed library the manifest
    # lives on the NAS, so it is exactly the blocking call the issue is about.
    # This handler stays ``async`` (the real work is already awaited on the
    # executor below), so the pre-check joins it there.
    if not await loop.run_in_executor(None, Path(body.manifest_path).is_file):
        raise HTTPException(
            status_code=404, detail=f"Manifest not found: {body.manifest_path!r}"
        )

    try:
        result = await loop.run_in_executor(
            None,
            _run_bulk_decide,
            body.manifest_path,
            body.field,
            body.pattern,
            body.action,
            body.confirmed_locked,
            body.skip_locked,
            body.preview,
            [str(r) for r in roots],
            body.shown_state,
            body.grouping,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except re.error as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_pattern", "detail": str(exc)},
        ) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            detail: dict = {"code": "locked_paths", "locked_paths": args[1]}
            # bulk_decide raises a 3-tuple ("locked_paths", locked, matched_total);
            # forward the full matched count so the FE can size the unlocked
            # subset without a separate preview round-trip (#674).
            if len(args) > 2:
                detail["matched_total"] = args[2]
            raise HTTPException(status_code=409, detail=detail) from exc
        if args and args[0] == "list_changed":
            raise HTTPException(status_code=409, detail={"code": "list_changed"}) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Bulk decide failed: {exc}") from exc

    return BulkDecideResult(**result)


def _run_bulk_decide(
    manifest_path: str,
    field: str,
    pattern: str,
    action: str,
    confirmed_locked: list[str],
    skip_locked: bool,
    preview: bool,
    allowed_roots: list[str],
    shown_state: int | None,
    grouping: str | None,
) -> dict:
    """Blocking worker — runs in the default thread pool.

    ``skip_locked`` sits between ``confirmed_locked`` and ``preview`` in BOTH this
    signature and the positional ``run_in_executor`` call above; keep the two in
    lock-step (a positional mismatch would silently default-False skip_locked —
    the route test asserts it actually reaches the service).
    """
    from core.app_service.action_service import bulk_decide

    return bulk_decide(
        manifest_path=manifest_path,
        field=field,
        pattern=pattern,
        action=action,
        allowed_roots=allowed_roots,
        confirmed_locked=confirmed_locked,
        skip_locked=skip_locked,
        preview=preview,
        shown_state=shown_state,
        grouping=grouping,
    )


# ---------------------------------------------------------------------------
# POST /api/action/decide-group
# ---------------------------------------------------------------------------


@router.post("/api/action/decide-group")
async def post_decide_group(body: DecideGroupRequest) -> DecideGroupResult:
    """Save the user's decision for one whole group and mark the group handled.

    Files in delete_paths are marked for delete, files in lock_paths are kept and
    locked, and a delete mark on any other file of the group is taken off.

    Returns:
        200 DecideGroupResult (the group's files before and after)
        404 manifest not found
        409 locked_paths (a locked file would change and is not named in
            confirmed_locked) — same detail shape as bulk-decide's 409
        409 group_changed (the group holds other files now than file_paths)
        422 delete_paths and lock_paths overlap or name other files, file_paths
            names a file twice, or other error
        Nothing is written unless the answer is 200.
    """
    return DecideGroupResult(**await _answer_of(_run_decide_group, body))


@router.post("/api/action/decide-groups")
async def post_decide_groups(body: DecideGroupsRequest) -> DecideGroupsResult:
    """Save the decisions for one page of groups, and mark these groups handled.

    Each group as in POST /api/action/decide-group, with the same refusals. All or
    nothing: when one group is refused, none is saved. With as_marked no mark and no lock
    changes, and 409 group_changed also stands for a group in which every file is marked.
    """
    return DecideGroupsResult(groups=await _answer_of(_run_decide_groups, body))


async def _answer_of(run: Callable[[Any], Any], body: BaseModel) -> Any:
    """What ``run`` returns for a decision about groups, or the refusal as an HTTP error."""
    try:
        return await asyncio.get_running_loop().run_in_executor(None, run, body)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            detail: dict = {"code": "locked_paths", "locked_paths": args[1]}
            if len(args) > 2:
                detail["matched_total"] = args[2]
            raise HTTPException(status_code=409, detail=detail) from exc
        if args and args[0] == "group_changed":
            raise HTTPException(status_code=409, detail={"code": "group_changed"}) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Decide group failed: {exc}") from exc


def _run_decide_group(body: DecideGroupRequest) -> dict:
    """Blocking worker — runs in the default thread pool."""
    from core.app_service.group_decision import decide_group

    return decide_group(
        body.manifest_path,
        body.file_paths,
        delete_paths=body.delete_paths,
        lock_paths=body.lock_paths,
        confirmed_locked=body.confirmed_locked,
    )


def _run_decide_groups(body: DecideGroupsRequest) -> list[dict]:
    """Blocking worker — runs in the default thread pool."""
    from core.app_service.group_decision import GroupChoice, decide_groups

    choices = [GroupChoice(**group.model_dump()) for group in body.groups]
    return decide_groups(body.manifest_path, choices, as_marked=body.as_marked)
