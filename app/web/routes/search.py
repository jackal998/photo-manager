"""The search by words: /api/search/..."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from app.web.routes.library import only_this_computer
from core.app_service.search import Search

router = APIRouter(dependencies=[Depends(only_this_computer)])


def _search(request: Request) -> Search:
    return request.app.state.search


@router.get("/api/search/state")
def get_state(request: Request) -> dict[str, Any]:
    """Whether the user wants it, how much of the model is here, and how many photos were looked at."""
    return _search(request).status()


@router.post("/api/search/start")
def post_start(request: Request) -> dict[str, Any]:
    """The user wants to search, and knows that the model is fetched for it. From now on it goes on by itself."""
    _search(request).start()
    return _search(request).status()


@router.post("/api/search/pause/{is_paused}")
def post_pause(is_paused: bool, request: Request) -> dict[str, Any]:
    """The user wants the computer or the line for something else, or wants it to go on."""
    _search(request).pause(is_paused)
    return _search(request).status()
