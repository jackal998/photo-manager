"""/api/cleaning: the simple way through the app (core/app_service/cleaning.py).

A clearing takes minutes, so POST /api/cleaning/clear only starts it; the window asks
GET /api/cleaning/progress. It holds the same lock as POST /api/execute: two runs never
delete at once.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel

from app.web.routes._path_guard import list_key, validate_manifest
from app.web.routes.review import _merge_roots
from core.app_service import cleaning
from core.app_service.library_fill import take_out_deleted
from infrastructure import deleted_places, user_places

router = APIRouter()

_PASSES = {
    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_PROTOCOL, sqlite3.SQLITE_CANTOPEN,
    sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_NOMEM,
}


class KeepRequest(BaseModel):
    list_path: str
    path: str
    keep: bool


class ClearRequest(BaseModel):
    """What the user agreed to."""

    list_path: str
    # The copies, without the clips of Live Photos; and how many files that is with them.
    paths: list[str]
    files: int
    # The drives without a bin that the user ticked.
    for_good: list[str] = []
    # Those that did not answer when the user was asked: only to say why their files stay.
    away: list[str] = []


@router.get("/api/cleaning/places")
def get_places() -> dict[str, Any]:
    """The places to choose from, and where the list of a scan goes."""
    return {
        "list_path": cleaning.own_list(),
        "folders": user_places.own_folders(),
        "drives": user_places.drives(),
    }


@router.get("/api/cleaning")
def get_overview(request: Request, list_path: str = "", part: cleaning.Part = "question") -> JSONResponse:
    """What can be cleared in this list, by default the app's own; ``part`` says how much of it.

    ``{"found": null}`` when there is no such list, or its scan did not look for copies. A list
    of an older version of the app has ``is_older``, and nothing to clear. 503 when the list
    cannot be read now, 422 when it is damaged, or no list."""
    path = list_path or cleaning.own_list()
    if not Path(path).is_file():
        return JSONResponse({"found": None})
    try:
        found = cleaning.overview(path, part)
        if found is None:
            return JSONResponse({"found": cleaning.older_list(path)})
    except Exception as error:
        raise _cannot_read(error) from error
    _merge_roots(request, found.pop("folders"))
    request.app.state.opened_lists.add(list_key(path))
    # Not the dictionary: FastAPI would look at each value of it, which takes longer than all else.
    return JSONResponse({"found": found})


@router.get("/api/cleaning/unreadable")
def get_unreadable(request: Request, list_path: str) -> dict[str, list[dict[str, str]]]:
    """The files that the scan of this list could not read, in the order of their paths, with ``why``:
    "damaged" (or of a kind the app does not know) or "not_read". Errors as for GET /api/cleaning."""
    _validate(list_path, request)
    try:
        return {"files": cleaning.unreadable_files(list_path)}
    except Exception as error:
        raise _cannot_read(error) from error


def _cannot_read(error: Exception) -> HTTPException:
    logger.warning("The list cannot be read: {}", error)
    if _may_pass(error):
        return HTTPException(status_code=503, detail={"code": "list_unreadable"})
    return HTTPException(status_code=422, detail={"code": "list_damaged"})


def _may_pass(error: Exception) -> bool:
    """Whether to try again is of use: the list is in use, or its disk does not answer."""
    code = getattr(error, "sqlite_errorcode", sqlite3.SQLITE_ERROR) & 0xFF  # without its details
    return isinstance(error, OSError) or code in _PASSES


@router.get("/api/cleaning/room")
def get_room(drives: list[str] = Query(default=[])) -> dict[str, int | None]:  # noqa: B008
    """How many bytes still fit in the Recycle Bin of each of these disks ("D:", or the folder of a
    disk without a letter), now; null when nobody can say. A disk without a bin is not in the answer."""
    # Only on this computer: a name of a network place would make Windows sign in there.
    is_here = re.compile(r"[A-Z]:(\\(?!\.\.?(\\|$))[^\\/]+)*")
    return deleted_places.bin_rooms([drive for drive in drives if is_here.fullmatch(drive)])


@router.post("/api/cleaning/keep")
def post_keep(body: KeepRequest, request: Request) -> dict[str, bool]:
    """Keep a copy too, or take that back. 404 when it is none of the copies."""
    _validate(body.list_path, request)
    try:
        cleaning.keep_too(body.list_path, body.path, body.keep)
    except KeyError as error:
        raise HTTPException(status_code=404, detail={"code": "not_a_copy"}) from error
    return {"kept": body.keep}


@router.post("/api/cleaning/clear", status_code=202)
async def post_clear(body: ClearRequest, request: Request) -> dict[str, Any]:
    """Start the clearing. 409 while another one, or an Execute, is running."""
    state = request.app.state
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _validate, body.list_path, request)
    if state.execute_lock.locked():
        raise HTTPException(status_code=409, detail={"code": "execute_already_running"})
    await state.execute_lock.acquire()
    progress = cleaning.Progress(body.list_path, body.files)
    state.cleaning = progress

    async def run() -> None:
        try:
            await loop.run_in_executor(None, state.picture_maker.let_go)
            await loop.run_in_executor(
                None, cleaning.clear, body.list_path, [str(root) for root in state.allowed_roots],
                progress, body.paths, body.for_good, body.away,
            )
        except Exception as error:  # noqa: BLE001  (the window reads it from the progress)
            logger.exception("The clearing ended early: {}", error)
        finally:
            state.execute_lock.release()
        await loop.run_in_executor(None, take_out_deleted, state.library, progress.deleted)

    state.cleaning_task = asyncio.create_task(run())
    return progress.as_dict()


@router.get("/api/cleaning/progress")
def get_progress(request: Request) -> dict[str, Any]:
    """How far the last clearing since the start of the app is; ``running`` false without one."""
    progress = getattr(request.app.state, "cleaning", None)
    return progress.as_dict() if progress else {"running": False}


@router.post("/api/cleaning/stop")
def post_stop(request: Request) -> dict[str, bool]:
    """Stop after the current file."""
    progress = getattr(request.app.state, "cleaning", None)
    if progress is not None:
        progress.stop.set()
    return {"stopping": progress is not None and progress.is_running}


@router.post("/api/cleaning/open-bin")
def post_open_bin() -> dict[str, bool]:
    return {"opened": user_places.open_recycle_bin()}


def _validate(list_path: str, request: Request) -> None:
    validate_manifest(list_path, request.app.state.allowed_roots, request.app.state.opened_lists)
    if not Path(list_path).is_file():
        raise HTTPException(status_code=404, detail={"code": "no_list"})
