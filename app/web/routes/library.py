"""The library, for the screen that shows all photos: /api/library/...

A photo is asked for by its number, and the server knows its files. So no path comes from the page, and
nothing outside of what the user has scanned can be read here. All handlers are plain ``def``: they read
files, on a network drive too, and run in the worker threads of FastAPI.
"""
from __future__ import annotations

from itertools import groupby
import json
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from loguru import logger

from app.web.routes.execute import open_folder_of
from app.web.routes.image import _is_waited_for
from app.web.routes.media import serve_video
from app.web.security import rejection_reason
from core.app_service.library_pictures import PictureMaker, is_as_scanned
from infrastructure.image_service import NoLongerWanted
from infrastructure.library import Library, NewerLibrary, SeenFile
from infrastructure.made_pictures import MadePictures


async def _only_this_computer(request: Request) -> None:  # async: no thread for each small picture
    """Also for reading: the numbers are easy to guess, and a page of somebody else that gives its own name to this
    computer (DNS rebinding) could look at every photo."""
    reason = rejection_reason(request.headers.get("host"), None, None, dev_mode=False)
    if reason is not None:
        raise HTTPException(status_code=403, detail=reason)


router = APIRouter(dependencies=[Depends(_only_this_computer)])

# About so many files of each drive are looked for before it counts as away.
_FILES_ASKED = 20
_LARGEST = 2560
# The address of a picture holds its version. When the file was changed since the scan, the answer is another picture
# than that, and a browser that kept it would show it long after the next scan.
_NOT_KEPT = {"Cache-Control": "no-store"}


def _library(request: Request) -> Library:
    return request.app.state.library


def _maker(request: Request) -> PictureMaker:
    return request.app.state.picture_maker


class PhotosAnswer:
    """All photos by day, the newest first: ``[number, width / height in hundredths, version, 1 for a video]``.

    The whole library in one answer, about 30 bytes a photo: so the page knows the height of everything, and a
    jump to any year is there at once. It is kept until something changes, and made when the app starts: the page
    asks for it first. The version changes with the picture, so the page may keep the small one.
    """

    def __init__(self, library: Library, pictures: MadePictures) -> None:
        self._library = library
        self._pictures = pictures
        self._lock = threading.Lock()
        self._made: tuple[tuple[int, int], bytes] | None = None
        self._contents: dict[int, str] = {}

    def content(self, number: int, version: str) -> str | None:
        """Of a photo in the answer that the page has: without asking the library for each small picture."""
        sha256 = self._contents.get(number)
        return sha256 if version and sha256 is not None and sha256[:8] == version else None

    def get(self) -> bytes:
        if not self._library.is_there:
            return b'{"changes":0,"days":[],"undated":[]}'
        with self._lock:
            now = self._library.changes(), self._pictures.count()
            if self._made is None or self._made[0] != now:
                self._made = now, self._make()
            return self._made[1]

    def prepare(self) -> None:
        """Before anybody asks."""
        try:
            self.get()
        except (sqlite3.Error, OSError, NewerLibrary) as exc:
            logger.warning("The photos of the library cannot be read: {!r}", exc)

    def _make(self) -> bytes:
        changes, photos = self._library.timeline()
        sizes = self._pictures.sizes()
        self._contents = {row[0]: row[1] for row in photos}

        def line(row: tuple) -> list[Any]:
            number, sha256, kind, _, width, height = row
            width, height = sizes.get(sha256) or (width or 4, height or 3)
            return [number, round(100 * width / height), sha256[:8], *([1] if kind == "video" else [])]

        by_day = {day: [line(row) for row in rows] for day, rows in groupby(photos, lambda row: (row[3] or "")[:10])}
        undated = by_day.pop("", [])
        return json.dumps({"changes": changes, "days": list(by_day.items()), "undated": undated}, separators=(",", ":")).encode()


@router.get("/api/library/photos")
def get_photos(request: Request) -> Response:
    """All photos: see :class:`PhotosAnswer`."""
    try:
        return Response(request.app.state.photos_answer.get(), media_type="application/json")
    except NewerLibrary:
        raise HTTPException(status_code=409, detail={"code": "newer_library"}) from None


@router.get("/api/library/state")
def get_state(request: Request) -> dict[str, Any]:
    """Whether there is something new to show, and how far the small pictures are."""
    library = _library(request)
    if not library.is_there:
        return {"changes": 0, "photos": 0, "small": {"state": "ready", "done": 0, "all": 0}}
    try:
        return {"changes": library.changes(), "photos": library.count(), "small": _maker(request).status()}
    except NewerLibrary:
        raise HTTPException(status_code=409, detail={"code": "newer_library"}) from None


@router.post("/api/library/pause/{is_paused}")
def post_pause(is_paused: bool, request: Request) -> dict[str, Any]:
    """The user wants the computer for something else, or the small pictures to go on."""
    _maker(request).pause(is_paused)
    return {"small": _maker(request).status()}


def _answers(drive: str, paths: list[str]) -> bool:
    """A drive that is there can still hold an empty place for another one. So some files are looked for too, from
    all over it: the user may have moved a folder."""
    some = paths[:: max(1, len(paths) // _FILES_ASKED)]
    return (not drive or os.path.exists(drive)) and any(os.path.exists(path) for path in some)


@router.get("/api/library/away")
def get_away(request: Request) -> dict[str, list[str]]:
    """The drives with photos that cannot be reached now. It can take some seconds to answer."""
    library = _library(request)
    drives: dict[str, list[str]] = {}
    for path in library.paths() if library.is_there else []:
        drives.setdefault(os.path.splitdrive(path)[0], []).append(path)
    away = [drive for drive, paths in drives.items() if not _answers(Path(drive).anchor if drive else "", paths)]
    _maker(request).drives_are_away(away)
    return {"away": away}


@router.get("/api/library/photo/{number}")
def get_photo(number: int, request: Request) -> dict[str, Any]:
    """What is known of one photo."""
    _, files = _library(request).files_of(number)
    if not files:
        raise HTTPException(status_code=404)
    if len(files) > 1:  # one that was moved since the scan does not come first
        files.sort(key=lambda one: not _maker(request).is_there(one.path))
    return {
        "taken": _library(request).taken(number),
        "files": [{"folder": os.path.dirname(one.path), "name": os.path.basename(one.path), "size": one.size} for one in files],
    }


@router.get("/api/library/photo/{number}/small")
def get_small(number: int, request: Request, v: str = "") -> Response:
    """The small picture, also while the drive is away. 404: nobody here can make one; 503: not now."""
    try:
        jpeg = kept = _small_of(request, number, v)
        if kept is None:
            if not _is_waited_for(request):  # scrolled past while it stood in the queue
                return Response(status_code=503)
            jpeg = _maker(request).picture_of(number, lambda: _is_waited_for(request))
            kept = _small_of(request, number, v) if jpeg else None
    except NoLongerWanted:
        return Response(status_code=503)
    if not jpeg:
        raise HTTPException(status_code=503 if jpeg is None else 404)
    headers = {"Cache-Control": "private, max-age=604800, immutable"} if kept else _NOT_KEPT
    return Response(kept or jpeg, media_type="image/jpeg", headers=headers)


def _small_of(request: Request, number: int, version: str) -> bytes | None:
    """The one that is kept for just this version."""
    sha256 = request.app.state.photos_answer.content(number, version)
    return request.app.state.small_pictures.get(sha256) if sha256 else None


@router.get("/api/library/photo/{number}/large")
def get_large(number: int, request: Request, side: int = 1600, v: str = "") -> Response:
    """The picture for the whole window, made from the original."""
    sha256, file, stat = _reachable(request, number)
    try:
        jpeg = request.app.state.image_service.get_image_bytes(
            file.path, min(max(side, 1), _LARGEST), source_mtime_ns=stat.st_mtime_ns, is_wanted=lambda: _is_waited_for(request))
    except NoLongerWanted:
        return Response(status_code=503)
    if not jpeg:
        raise HTTPException(status_code=404)
    # Asked after it was read: it may have been exchanged meanwhile.
    is_this_version = request.app.state.photos_answer.content(number, v) == sha256 and is_as_scanned(file)
    headers = {"Cache-Control": "private, max-age=86400"} if is_this_version else _NOT_KEPT
    return Response(jpeg, media_type="image/jpeg", headers=headers)


@router.get("/api/library/photo/{number}/video")
def get_video(number: int, request: Request, transcode: str = "") -> Response:
    """A video to play, as it is, or as H.264 for a browser that cannot play it."""
    return serve_video(Path(_reachable(request, number)[1].path), transcode, request)


@router.post("/api/library/photo/{number}/folder")
def post_folder(number: int, request: Request) -> dict[str, str]:
    """Show the file in the window of Windows that shows folders."""
    open_folder_of(Path(_reachable(request, number)[1].path), request)
    return {"status": "ok"}


def _reachable(request: Request, number: int) -> tuple[str | None, SeenFile, os.stat_result]:
    """The content of the photo, and a file of it that is there now. One with just this content comes first."""
    sha256, files = _library(request).files_of(number)
    if not files:
        raise HTTPException(status_code=404)

    def other(one: SeenFile) -> bool:
        return one.sha256 != sha256

    for file in sorted(files, key=other):
        try:
            return sha256, file, os.stat(file.path)
        except OSError as error:
            logger.debug("Not there now: photo {}: {}", number, error)
    raise HTTPException(status_code=503, detail={"code": "away"})
