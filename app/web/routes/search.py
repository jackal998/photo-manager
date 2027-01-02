"""The search by words: /api/search/..."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, BeforeValidator, Field

from app.web.routes.library import only_this_computer
from core.app_service.library_traces import COLOURS
from core.app_service.search import NotReady, Search
from core.app_service.search_find import Asked
from core.app_service.search_rank import KINDS

router = APIRouter(dependencies=[Depends(only_this_computer)])


def _whole_signs(text: Any) -> Any:
    """A field that is full can cut a small picture such as 🎂 in half, and half of it is no text."""
    return text.encode(errors="ignore").decode() if isinstance(text, str) else text


Line = Annotated[str, BeforeValidator(_whole_signs), Field(max_length=300)]
Group = Annotated[list[int], Field(min_length=1, max_length=5000)]


class Question(BaseModel):
    """See :class:`Asked`."""

    said: list[Line] = Field([], max_length=11)
    right: list[Group] = Field([], max_length=1000)
    wrong: list[Group] = Field([], max_length=1000)
    let_go: list[int] = Field([], max_length=5000)
    colour: str = Field("", pattern=f"^({'|'.join(COLOURS)})?$")
    kind: str = Field("", pattern=f"^({'|'.join(KINDS)})?$")
    places: dict[str, bool] = Field({}, max_length=20)
    year: int = Field(0, ge=0, le=9999)
    days: list[int] = Field([], max_length=1000)
    is_loose: bool = False
    start: int = Field(0, ge=0)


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


@router.post("/api/search/prepare")
def post_prepare(request: Request) -> dict[str, Any]:
    """Somebody opened the search: what takes a moment to read is read now, and not when they have typed."""
    _search(request).prepare()
    return _search(request).status()


@router.post("/api/search/find")
def post_find(question: Question, request: Request) -> dict[str, Any]:
    """The photos that fit, in groups of those that look nearly the same, the best first."""
    try:
        return _search(request).find(Asked(**question.model_dump()))
    except NotReady:
        raise HTTPException(status_code=409, detail={"code": "search_not_ready"}) from None
