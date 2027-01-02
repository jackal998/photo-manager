"""File-mutating routes: POST /api/execute, /api/execute/question, /api/remove, /api/restore, /api/prune, /api/save, /api/reveal.

Security model
--------------
Every client-supplied path is validated against ``app.state.allowed_roots``
(a list file may also be one that was opened, see ``_path_guard.validate_manifest``)
via ``validate_under_roots`` before any filesystem or SQLite operation.
Path traversal here means arbitrary file DELETION, so the guard applies to
EVERY path in EVERY request body — manifest_path, file_paths, scope_paths,
and target_path.

Concurrency
-----------
POST /api/execute acquires ``app.state.execute_lock`` (an asyncio.Lock
created during lifespan startup).  A second concurrent execute returns 409
``execute_already_running`` immediately — no blocking.  All blocking I/O
(send2trash, sqlite, copy2) runs in ``loop.run_in_executor(None, ...)`` so
the asyncio event loop is never blocked.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from app.web.models import (
    ExecuteQuestionRequest,
    ExecuteRequest,
    ExecuteResult,
    PruneCandidatesRequest,
    PruneCandidatesResult,
    PruneRequest,
    PruneResult,
    RemoveRequest,
    RemoveResult,
    RestoreRequest,
    RestoreResult,
    RevealRequest,
    RevealResult,
    SaveRequest,
    SaveResult,
)
from app.web.routes._path_guard import validate_manifest, validate_under_roots
from core.app_service.library_fill import take_out_deleted
from core.app_service.path_safety import below_by_name

router = APIRouter()


def _allowed_roots(request: Request) -> list[Path]:
    """Return the current allowed_roots list from app state."""
    return getattr(request.app.state, "allowed_roots", [])


def _is_windows() -> bool:
    """Return True when running on Windows (os.name == 'nt').

    Extracted into its own function so tests can monkeypatch this specific
    check without changing the global ``os.name`` (which would break
    ``pathlib.Path`` on Windows when set to 'posix').
    """
    return os.name == "nt"


def _opened_lists(request: Request) -> set[str]:
    """The list files opened since the app started."""
    return getattr(request.app.state, "opened_lists", set())


def _validate_execute_inputs(
    manifest_path: str,
    scope_paths: list[str] | None,
    allowed_roots: list[Path],
    opened_lists: set[str],
) -> None:
    """Validate manifest + scope paths and confirm the manifest exists.

    A scope path only chooses among the files of the list, and the service checks each of them
    before it touches it. So one that is below a root by its name needs no look at the disk here:
    on a NAS that is switched off each of these can take half a minute.

    Every other check here is a blocking ``resolve()``/``is_file()`` stat (a network
    round-trip on NAS paths, and unbounded over ``scope_paths``), so
    ``post_execute`` runs this in the executor rather than on the event loop.
    Raises the same 400/403/404 ``HTTPException``s the inline checks did; they
    propagate through the awaiting coroutine to FastAPI unchanged. See #790.
    """
    validate_manifest(manifest_path, allowed_roots, opened_lists)
    if scope_paths is not None:
        by_name = set(below_by_name(scope_paths, [str(root) for root in allowed_roots]))
        for sp in (path for path in scope_paths if path not in by_name):
            validate_under_roots(sp, allowed_roots)
    if not Path(manifest_path).is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Manifest not found: {manifest_path!r}",
        )


@router.post("/api/execute/question")
def post_execute_question(body: ExecuteQuestionRequest, request: Request) -> dict:
    """What becomes of the files on each drive when they are executed now. Changes nothing.

    Returns:
        200 {"drives": {"D:": {kind, files, bytes, waiting_files, waiting_bytes,
            large_files, large_bytes, is_known}}}:
            ``kind`` as in infrastructure/deleted_places.py, ``waiting_*`` the files that do
            not fit in its Recycle Bin now, ``large_*`` those larger than the whole bin,
            ``is_known`` false when nobody can say how full it is
        400 / 403 / 404 as POST /api/execute
        422 on unexpected error
    """
    from core.app_service.execute_service import look_before_execute
    roots = _allowed_roots(request)
    _validate_execute_inputs(body.manifest_path, body.scope_paths, roots, _opened_lists(request))
    try:
        return look_before_execute(body.manifest_path, body.scope_paths, [str(root) for root in roots])
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Execute failed: {exc}") from exc


@router.post("/api/execute")
async def post_execute(body: ExecuteRequest, request: Request) -> ExecuteResult:
    """Execute all decided rows in the manifest.

    Returns:
        200 ExecuteResult
        400 bad path
        403 path outside allowed roots
        404 manifest not found
        409 locked_paths (a locked row decided delete or skip is in scope and not named in confirmed_locked)
        409 list_changed (the manifest is not the list of shown_state; nothing deleted)
        409 execute_already_running (concurrent execute in progress)
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    loop = asyncio.get_running_loop()

    # Path validation + existence check are blocking stats — run them off the
    # event loop. Any 400/403/404 HTTPException raised in the executor
    # propagates through this await to FastAPI unchanged. This handler stays
    # ``async`` because it holds the asyncio execute_lock below. See #790.
    await loop.run_in_executor(
        None, _validate_execute_inputs, body.manifest_path, body.scope_paths, roots, _opened_lists(request)
    )

    # Concurrency gate — try to acquire without blocking.
    execute_lock: asyncio.Lock = getattr(request.app.state, "execute_lock", None)
    if execute_lock is None:
        # Defensive — lifespan should have set this up; fall through if missing.
        execute_lock = asyncio.Lock()
        request.app.state.execute_lock = execute_lock

    if execute_lock.locked():
        raise HTTPException(
            status_code=409,
            detail={"code": "execute_already_running"},
        )

    async with execute_lock:
        if (maker := getattr(request.app.state, "picture_maker", None)) is not None:
            await loop.run_in_executor(None, maker.let_go)
        try:
            result = await loop.run_in_executor(
                None,
                _run_execute,
                body.manifest_path,
                body.scope_paths,
                body.confirmed_locked,
                [str(r) for r in roots],
                body.shown_state,
                body.for_good,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            args = exc.args
            if args and args[0] == "locked_paths":
                raise HTTPException(
                    status_code=409,
                    detail={"code": "locked_paths", "locked_paths": args[1]},
                ) from exc
            if args and args[0] == "list_changed":
                raise HTTPException(status_code=409, detail={"code": "list_changed"}) from exc
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Execute failed: {exc}") from exc

    # The answer does not wait for it.
    if (library := getattr(request.app.state, "library", None)) is not None:
        loop.run_in_executor(None, take_out_deleted, library, result["success_paths"])
    return ExecuteResult(**result)


def _run_execute(
    manifest_path: str,
    scope_paths: list[str] | None,
    confirmed_locked: list[str],
    allowed_roots: list[str],
    shown_state: int | None,
    for_good: list[str],
) -> dict:
    """Blocking worker — runs in the default thread pool."""
    from core.app_service.execute_service import execute_decisions
    return execute_decisions(
        manifest_path=manifest_path,
        scope_paths=scope_paths,
        confirmed_locked=confirmed_locked,
        allowed_roots=allowed_roots,
        shown_state=shown_state,
        for_good=for_good,
    )


@router.post("/api/remove")
def post_remove(body: RemoveRequest, request: Request) -> RemoveResult:
    """Remove files from the review manifest (outcome='ignored', files untouched on disk).

    Plain ``def`` → FastAPI threadpool: the per-path ``validate_under_roots``
    loop (a ``resolve()`` stat per client path, unbounded ``file_paths``) plus
    the SQLite write all run off the event loop. See #790.

    Returns:
        200 RemoveResult
        400 bad path
        403 path outside allowed roots
        404 manifest not found
        409 locked_paths
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    validate_manifest(body.manifest_path, roots, _opened_lists(request))

    for fp in [*body.file_paths, *body.unmark]:
        validate_under_roots(fp, roots)

    if not Path(body.manifest_path).is_file():
        raise HTTPException(status_code=404, detail=f"Manifest not found: {body.manifest_path!r}")

    try:
        result = _run_remove(
            body.manifest_path,
            body.file_paths,
            body.confirmed_locked,
            [str(r) for r in roots],
            body.unmark,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            raise HTTPException(
                status_code=409,
                detail={"code": "locked_paths", "locked_paths": args[1]},
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Remove failed: {exc}") from exc

    return RemoveResult(**result)


def _run_remove(
    manifest_path: str,
    file_paths: list[str],
    confirmed_locked: list[str],
    allowed_roots: list[str],
    unmark: list[str],
) -> dict:
    from core.app_service.execute_service import remove_from_review
    return remove_from_review(
        manifest_path=manifest_path,
        file_paths=file_paths,
        confirmed_locked=confirmed_locked,
        allowed_roots=allowed_roots,
        unmark=unmark,
    )


@router.post("/api/restore")
def post_restore(body: RestoreRequest, request: Request) -> RestoreResult:
    """Return dismissed rows to review (outcome 'ignored' → '') — #909.

    The Undo behind the toast an immediate Skip raises. Plain ``def`` →
    FastAPI threadpool, like /api/remove. See #790.

    Returns:
        200 RestoreResult
        400 bad path
        403 path outside allowed roots
        404 manifest not found
        409 locked_paths (a locked dismissed row is in scope and not named in confirmed_locked)
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    validate_manifest(body.manifest_path, roots, _opened_lists(request))

    for fp in [*body.file_paths, *body.mark]:
        validate_under_roots(fp, roots)

    if not Path(body.manifest_path).is_file():
        raise HTTPException(status_code=404, detail=f"Manifest not found: {body.manifest_path!r}")

    from core.app_service.execute_service import restore_to_review
    try:
        result = restore_to_review(
            manifest_path=body.manifest_path,
            file_paths=body.file_paths,
            allowed_roots=[str(r) for r in roots],
            confirmed_locked=body.confirmed_locked,
            relock=body.relock,
            unmark=body.unmark,
            mark=body.mark,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            raise HTTPException(
                status_code=409,
                detail={"code": "locked_paths", "locked_paths": args[1]},
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Restore failed: {exc}") from exc

    return RestoreResult(**result)


@router.post("/api/prune")
def post_prune(body: PruneRequest, request: Request) -> PruneResult:
    """Remove singleton groups from the review manifest.

    Plain ``def`` → FastAPI threadpool (path validation + SQLite off-loop). See #790.

    Returns:
        200 PruneResult
        400 bad path
        403 path outside allowed roots
        404 manifest not found
        409 locked_paths (a locked singleton is in scope and not named in confirmed_locked;
            nothing is written)
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    validate_manifest(body.manifest_path, roots, _opened_lists(request))

    if not Path(body.manifest_path).is_file():
        raise HTTPException(status_code=404, detail=f"Manifest not found: {body.manifest_path!r}")

    try:
        result = _run_prune(
            body.manifest_path,
            body.include_actioned,
            body.paths,
            [str(r) for r in roots],
            body.confirmed_locked,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        args = exc.args
        if args and args[0] == "locked_paths":
            raise HTTPException(
                status_code=409,
                detail={"code": "locked_paths", "locked_paths": args[1]},
            ) from exc
        raise HTTPException(status_code=422, detail=f"Prune failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Prune failed: {exc}") from exc

    return PruneResult(**result)


def _run_prune(
    manifest_path: str,
    include_actioned: bool,
    paths: list[str] | None,
    allowed_roots: list[str],
    confirmed_locked: list[str],
) -> dict:
    from core.app_service.execute_service import prune_singletons
    return prune_singletons(
        manifest_path=manifest_path,
        include_actioned=include_actioned,
        paths=paths,
        allowed_roots=allowed_roots,
        confirmed_locked=confirmed_locked,
    )


@router.post("/api/prune/candidates")
def post_prune_candidates(
    body: PruneCandidatesRequest, request: Request
) -> PruneCandidatesResult:
    """Classify the manifest's current singletons into plain/actioned/locked (#686).

    The web review view drops single-member groups, so the frontend cannot see
    singletons in its own groups (unlike the Qt in-memory vm). This read-only
    endpoint hands the frontend the authoritative bucket classification it offers
    the prune dialog / lock gate from.

    Returns:
        200 PruneCandidatesResult
        400/403 bad/out-of-root path
        404 manifest not found
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    validate_manifest(body.manifest_path, roots, _opened_lists(request))

    if not Path(body.manifest_path).is_file():
        raise HTTPException(status_code=404, detail=f"Manifest not found: {body.manifest_path!r}")

    try:
        result = _run_classify_singletons(
            body.manifest_path,
            [str(r) for r in roots],
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Classify failed: {exc}") from exc

    return PruneCandidatesResult(**result)


def _run_classify_singletons(manifest_path: str, allowed_roots: list[str]) -> dict:
    from core.app_service.execute_service import classify_singletons
    return classify_singletons(manifest_path=manifest_path, allowed_roots=allowed_roots)


@router.post("/api/save")
def post_save(body: SaveRequest, request: Request) -> SaveResult:
    """Save manifest decisions in-place or as a copy.

    Plain ``def`` → FastAPI threadpool (path validation + SQLite/copy off-loop). See #790.

    Returns:
        200 SaveResult
        400 bad path
        403 path outside allowed roots
        404 manifest not found
        422 on unexpected error
    """
    roots = _allowed_roots(request)
    validate_manifest(body.manifest_path, roots, _opened_lists(request))

    # target_path MUST also validate against allowed_roots.
    if body.target_path is not None:
        validate_under_roots(body.target_path, roots)

    if not Path(body.manifest_path).is_file():
        raise HTTPException(status_code=404, detail=f"Manifest not found: {body.manifest_path!r}")

    try:
        result = _run_save(
            body.manifest_path,
            body.target_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Save failed: {exc}") from exc

    return SaveResult(**result)


def _run_save(manifest_path: str, target_path: str | None) -> dict:
    from core.app_service.execute_service import save_manifest
    return save_manifest(manifest_path=manifest_path, target_path=target_path)


@router.post("/api/reveal")
def post_reveal(body: RevealRequest, request: Request) -> RevealResult:
    """Open Explorer to reveal a file (Windows-only, localhost-only).

    Plain ``def`` → FastAPI threadpool (path validation ``resolve()`` off-loop). See #790.

    Returns:
        200 RevealResult
        400 bad path
        403 non-localhost client OR path outside allowed roots
        501 non-Windows platform
        500 subprocess error
    """
    _only_from_here(request)
    open_folder_of(validate_under_roots(body.file_path, _allowed_roots(request)), request)
    return RevealResult(status="ok")


def _only_from_here(request: Request) -> None:
    """Localhost guard — reveal must only fire from the local machine."""
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "message": "reveal only allowed from localhost"},
        )


def open_folder_of(resolved: Path, request: Request) -> None:
    """Open Explorer on a file that the caller has found to be allowed."""
    _only_from_here(request)
    # Platform guard.
    if not _is_windows():
        raise HTTPException(
            status_code=501,
            detail={"code": "platform_unsupported", "message": "reveal only supported on Windows"},
        )

    # Fire-and-forget: explorer /select,<path>
    norm_path = os.path.normpath(str(resolved))
    try:
        subprocess.Popen(["explorer", "/select,", norm_path])
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to launch Explorer: {exc}",
        ) from exc
