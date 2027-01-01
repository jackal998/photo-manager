"""The library, for the screen that shows all photos: /api/library/...

A photo is asked for by its number, and the server knows its files. So no path comes from the page, and
nothing outside of what the user has scanned can be read here. All handlers are plain ``def``: they read
files, on a network drive too, and run in the worker threads of FastAPI.
"""
from __future__ import annotations

from itertools import groupby
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from loguru import logger

from app.web.routes.execute import open_folder_of
from app.web.routes.image import _is_waited_for
from app.web.routes.media import serve_video
from app.web.security import rejection_reason
from core.app_service.library_pictures import PictureMaker
from infrastructure.image_service import NoLongerWanted
from infrastructure.library import Library, NewerLibrary, SeenFile


def _only_this_computer(request: Request) -> None:
    """Also for reading: the numbers are easy to guess, and a page of somebody else that gives its own name to this
    computer (DNS rebinding) could look at every photo."""
    reason = rejection_reason(request.headers.get("host"), None, None, dev_mode=False)
    if reason is not None:
        raise HTTPException(status_code=403, detail=reason)


router = APIRouter(dependencies=[Depends(_only_this_computer)])

# So many files of each drive are asked for before the drive counts as away.
_FILES_ASKED = 3
_LARGEST = 2560


def _library(request: Request) -> Library:
    return request.app.state.library


def _maker(request: Request) -> PictureMaker:
    return request.app.state.picture_maker


@router.get("/api/library/photos")
def get_photos(request: Request) -> Response:
    """All photos by day, the newest first: ``[number, width / height in hundredths, version, 1 for a video]``.

    The whole library in one answer, about 30 bytes a photo: so the page knows the height of everything, and a
    jump to any year is there at once. The version changes with the picture, so the page may keep the small one.
    """
    library = _library(request)
    if not library.is_there:
        return JSONResponse({"changes": 0, "days": [], "undated": []})
    try:
        changes, photos = library.timeline()
    except NewerLibrary:
        raise HTTPException(status_code=409, detail={"code": "newer_library"}) from None
    sizes = request.app.state.small_pictures.sizes()

    def line(row: tuple) -> list[Any]:
        number, sha256, kind, _, width, height = row
        width, height = sizes.get(sha256) or (width or 4, height or 3)
        return [number, round(100 * width / height), sha256[:8], *([1] if kind == "video" else [])]

    by_day = {day: [line(row) for row in rows] for day, rows in groupby(photos, lambda row: (row[3] or "")[:10])}
    undated = by_day.pop("", [])
    return JSONResponse({"changes": changes, "days": list(by_day.items()), "undated": undated})


@router.get("/api/library/state")
def get_state(request: Request) -> dict[str, Any]:
    """Whether there is something new to show, and how far the small pictures are."""
    library = _library(request)
    if not library.is_there:
        return {"changes": 0, "small": {"state": "ready", "done": 0, "all": 0}}
    try:
        return {"changes": library.changes(), "small": _maker(request).status()}
    except NewerLibrary:
        raise HTTPException(status_code=409, detail={"code": "newer_library"}) from None


@router.post("/api/library/pause/{is_paused}")
def post_pause(is_paused: bool, request: Request) -> dict[str, Any]:
    """The user wants the computer for something else, or the small pictures to go on."""
    _maker(request).pause(is_paused)
    return {"small": _maker(request).status()}


@router.get("/api/library/away")
def get_away(request: Request) -> dict[str, bool]:
    """Whether a drive with photos cannot be reached now. It can take some seconds to answer."""
    library = _library(request)
    asked: dict[str, list[str]] = {}
    for path in library.paths() if library.is_there else []:
        some = asked.setdefault(os.path.splitdrive(path)[0], [])
        if len(some) < _FILES_ASKED:
            some.append(path)
    is_away = any(not any(os.path.exists(path) for path in some) for some in asked.values())
    if not is_away:
        _maker(request).look_again()
    return {"away": is_away}


@router.get("/api/library/photo/{number}")
def get_photo(number: int, request: Request) -> dict[str, Any]:
    """What is known of one photo."""
    _, files = _library(request).files_of(number)
    if not files:
        raise HTTPException(status_code=404)
    return {
        "taken": _library(request).taken(number),
        "files": [{"folder": os.path.dirname(one.path), "name": os.path.basename(one.path), "size": one.size} for one in files],
    }


@router.get("/api/library/photo/{number}/small")
def get_small(number: int, request: Request) -> Response:
    """The small picture, also while the drive is away. 404: nobody here can make one; 503: not now."""
    try:
        jpeg = _maker(request).picture_of(number, lambda: _is_waited_for(request))
    except NoLongerWanted:
        return Response(status_code=503)
    if not jpeg:
        raise HTTPException(status_code=503 if jpeg is None else 404)
    # The address holds the version of the picture, so the browser need not ask again.
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800, immutable"})


@router.get("/api/library/photo/{number}/large")
def get_large(number: int, request: Request, side: int = 1600) -> Response:
    """The picture for the whole window, made from the original."""
    path, stat = _reachable(request, number)
    try:
        jpeg = request.app.state.image_service.get_image_bytes(
            str(path), min(max(side, 1), _LARGEST), source_mtime_ns=stat.st_mtime_ns, is_wanted=lambda: _is_waited_for(request))
    except NoLongerWanted:
        return Response(status_code=503)
    if not jpeg:
        raise HTTPException(status_code=404)
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/api/library/photo/{number}/video")
def get_video(number: int, request: Request, transcode: str = "") -> Response:
    """A video to play, as it is, or as H.264 for a browser that cannot play it."""
    return serve_video(_reachable(request, number)[0], transcode, request)


@router.post("/api/library/photo/{number}/folder")
def post_folder(number: int, request: Request) -> dict[str, str]:
    """Show the file in the window of Windows that shows folders."""
    open_folder_of(_reachable(request, number)[0], request)
    return {"status": "ok"}


def _reachable(request: Request, number: int) -> tuple[Path, os.stat_result]:
    """A file of the photo that is there now. One that shows what the library shows comes first."""
    sha256, files = _library(request).files_of(number)
    if not files:
        raise HTTPException(status_code=404)

    def other(one: SeenFile) -> bool:
        return one.sha256 != sha256

    for file in sorted(files, key=other):
        try:
            return Path(file.path), os.stat(file.path)
        except OSError as error:
            logger.debug("Not there now: photo {}: {}", number, error)
    raise HTTPException(status_code=503, detail={"code": "away"})
