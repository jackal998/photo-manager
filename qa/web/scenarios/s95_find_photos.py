"""Web scenario s95 — finding photos by words: the field, the rounds, and the way back.

WEB-ONLY. The model of the search is 1.2 GB and is not fetched here. So what the server answers about it, and which photos
fit, is made up in this file from the photos it really has; how well photos fit is tested with the model elsewhere
(``tests/test_search_*.py`` and docs/library/search.md). What only a live run settles is the page.

Fixture: 30 made-up photos of one day in 1996, one of them twice. The server may know the photos of other scenarios too.

  1. As it is installed: the page offers the search with its size, has no field, and fetches nothing. The server finds nothing.
  2. With the model there is a field. The photos that were found come with their pictures, and the bar for the next round
     stays in view.
  3. Two photos are picked and one is refused. The next question has all three. One step back they are where they were, still picked.
  4. Who scrolls comes to the last photo, each once.
  5. A photo opens large. Escape leads back to it, with the focus, and then the page leads back to all photos.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import Any

from playwright.sync_api import Page, Route, expect

from qa.web._pw import PWContext
from qa.web.scenarios.s91_simple_cleaning import _choose, _expect_step
from qa.web.scenarios.s94_all_photos import _expect_large, _tick_only, _write
from qa.web.testid_constants import (
    LIBRARY_PHOTO,
    LIBRARY_ROWS,
    LIBRARY_VIEW,
    SEARCH_AGAIN,
    SEARCH_BACK,
    SEARCH_CARD,
    SEARCH_CLOSE,
    SEARCH_FIELD,
    SEARCH_KEPT,
    SEARCH_LARGER,
    SEARCH_NOT,
    SEARCH_PROGRESS,
    SEARCH_START,
    SEARCH_VIEW,
    SIMPLE_OTHER,
    SIMPLE_START,
)

_COUNT, _SHOWN = 30, 12


def _nothing_is_fetched_before_the_user_wants_it(page: Page) -> None:
    asked: list[str] = []
    page.on("request", lambda request: asked.append(f"{request.method} {request.url}"))
    page.reload()
    expect(page.get_by_test_id(SEARCH_PROGRESS)).to_contain_text("1.1 GB")
    expect(page.get_by_test_id(SEARCH_START)).to_be_visible()
    expect(page.get_by_test_id(SEARCH_FIELD)).to_have_count(0)
    assert not [one for one in asked if one.startswith("POST") and "/api/search/" in one], asked
    state = page.request.get("/api/search/state").json()
    assert (state["on"], state["model"]["done"]) == (False, 0), state
    assert page.request.post("/api/search/find", data={"said": ["beach"]}).status == 409


def _answer_for(page: Page, numbers: list[int]) -> list[dict[str, Any]]:
    """From now on the page is told that the model is there, and finds all ``numbers``. Returns what it asks."""
    questions: list[dict[str, Any]] = []
    ready = {
        "on": True, "paused": False, "model": {"state": "ready", "done": 1, "all": 1},
        "photos": {"state": "ready", "all": len(numbers), "whole": len(numbers), "parts": len(numbers)},
    }

    def find(route: Route) -> None:
        question = route.request.post_data_json
        questions.append(question)
        hidden = {photo for group in question["right"] + question["wrong"] for photo in group}
        then = question["start"] + _SHOWN
        route.fulfill(json={
            "groups": [[one] for one in numbers[question["start"]:then] if one not in hidden], "next": min(then, len(numbers)),
            "left": len(numbers), "all": len(numbers), "around": [], "minutes": [], "places": [], "unknown_place": [],
            "is_timed": False, "is_newest": False, "undated_out": 0, "undated_last": 0, "days": [], "on_days": 0})

    page.route("**/api/search/*", lambda route: route.fulfill(json=ready))
    page.route("**/api/search/find", find)
    page.reload()
    return questions


def _search_in_rounds(page: Page, questions: list[dict[str, Any]], numbers: list[int]) -> None:
    page.get_by_test_id(SEARCH_FIELD).fill("something blue")
    page.keyboard.press("Enter")
    cards, again = page.get_by_test_id(SEARCH_CARD), page.get_by_test_id(SEARCH_AGAIN)
    expect(cards.first.locator("img")).to_be_visible()
    page.wait_for_function("""() => document.querySelector('[data-testid="search-card"] img').naturalWidth > 0""")
    assert questions[0]["said"] == ["something blue"]
    expect(again).to_be_disabled()
    expect(again).to_be_in_viewport()

    for at in (0, 2):
        cards.nth(at).locator("button").first.click()
    cards.nth(1).get_by_test_id(SEARCH_NOT).click()
    again.click()
    expect(page.get_by_test_id(SEARCH_KEPT)).to_contain_text("You picked 2, and 1 you do not want")
    last = [one for one in questions if one["start"] == 0][-1]
    assert (last["right"], last["wrong"]) == ([[numbers[0]], [numbers[2]]], [[numbers[1]]]), last
    page.get_by_test_id(SEARCH_BACK).click()
    expect(page.get_by_test_id(SEARCH_KEPT)).to_have_count(0)
    assert [cards.nth(at).get_attribute("data-choice") for at in range(3)] == ["right", "wrong", "right"]


def _scroll_to_the_last(page: Page, numbers: list[int]) -> None:
    """Only the cards near the view are built, so they are noted on the way."""
    seen: list[int] = []
    page.mouse.move(640, 500)
    for _ in range(60):
        now = page.get_by_test_id(SEARCH_CARD).evaluate_all("cards => cards.map(card => Number(card.dataset.number))")
        start = numbers.index(now[0])
        assert now == numbers[start:start + len(now)], now
        seen += [one for one in now if one not in seen]
        if now[-1] == numbers[-1]:
            break
        page.mouse.wheel(0, 300)
        page.wait_for_timeout(100)
    assert seen == numbers, seen


def _look_at_one_and_leave(page: Page) -> None:
    card = page.get_by_test_id(SEARCH_CARD).last
    card.get_by_test_id(SEARCH_LARGER).click()
    _expect_large(page)
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(LIBRARY_PHOTO)).to_have_count(0)
    expect(card.locator("button").first).to_be_focused()
    page.get_by_test_id(SEARCH_CLOSE).click()
    expect(page.get_by_test_id(SEARCH_VIEW)).to_have_count(0)
    expect(page.get_by_test_id(LIBRARY_ROWS)).to_be_visible()


def run(*, base_url: str) -> None:
    """Scan, then look for photos in rounds."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s95_"))
    photos = tmpdir / "photos"
    for number in range(_COUNT):
        _write(photos / f"{number:02}.jpg", 400 + number, f"1996:03:20 10:{number:02}:00")
    shutil.copy(photos / "00.jpg", photos / "sent.jpg")  # so that the search for copies has a result
    _choose(base_url, photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto("/?simple")
            start, other = page.get_by_test_id(SIMPLE_START), page.get_by_test_id(SIMPLE_OTHER)
            expect(start.or_(other)).to_be_visible()
            if other.is_visible():
                other.click()
                _tick_only(page, photos)
            start.click()
            _expect_step(page, "found", timeout=60_000)
            page.goto(f"{base_url.rstrip('/')}/")
            expect(page.get_by_test_id(LIBRARY_VIEW)).to_be_visible()

            _nothing_is_fetched_before_the_user_wants_it(page)
            listed = page.request.get("/api/library/photos").json()
            numbers = [line[0] for day, lines in listed["days"] if day == "1996-03-20" for line in lines]
            assert len(numbers) == _COUNT, len(numbers)
            questions = _answer_for(page, numbers)
            _search_in_rounds(page, questions, numbers)
            _scroll_to_the_last(page, numbers)
            _look_at_one_and_leave(page)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
