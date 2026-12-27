"""Web scenario s91 — the simple way, from the first page to the files that are gone.

WEB-ONLY. What only a live run settles: a real scan writes down which file each copy was
compared with, the window shows exactly those, and only those go (R-CLEAN rules).

Fixture: qa/web/_simple_photos.py — 9 copies of three kinds, and two photos of one place.

  1. The app opens on the simple way. One button searches the ticked folder.
  2. The result names 9 files; nothing is deleted, and the look-alikes stay.
  3. "Keep this one too" on one pair: every number says 8, the pair stays in its place.
  4. The question says Recycle Bin; "Not now" has the focus and changes nothing.
  5. After the yes, exactly the 8 shown files are gone, the kept copy is not.
  6. The page loaded again opens on that result. "All tools" shows the same list, and the
     way back leads here again.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
import urllib.request

from playwright.sync_api import Page, expect

from qa.web._pw import PWContext
from qa.web._simple_photos import COPIES, write_photos
from qa.web.testid_constants import (
    MAIN_STATUS_BAR,
    MENU_SIMPLE,
    SIMPLE_ALL_TOOLS,
    SIMPLE_CLEAR,
    SIMPLE_HEADING,
    SIMPLE_KEEP,
    SIMPLE_KIND,
    SIMPLE_NEXT,
    SIMPLE_NOT_NOW,
    SIMPLE_OPEN_BIN,
    SIMPLE_PAIR,
    SIMPLE_QUESTION,
    SIMPLE_SEE,
    SIMPLE_START,
    SIMPLE_SUM,
    SIMPLE_VIEW,
    SIMPLE_YES,
)

# "/" opens the full screen in the scenarios (PWContext.new_page); this one wants the other.
_SIMPLE = "/?simple"


def _choose(base_url: str, folder: Path) -> None:
    """Tick only this folder, as the page keeps it after the user has added it."""
    places = {"chosen": [str(folder)], "added": [str(folder)]}
    request = urllib.request.Request(  # noqa: S310 (loopback)
        f"{base_url.rstrip('/')}/api/settings",
        data=json.dumps({"updates": {"simple.places": places}}).encode(),
        headers={"Content-Type": "application/json"},
        method="PATCH",
    )
    with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310 (loopback)
        assert answer.status == 200


def _expect_step(page: Page, step: str, timeout: float = 10_000) -> None:
    expect(page.get_by_test_id(SIMPLE_VIEW)).to_have_attribute("data-step", step, timeout=timeout)


def _going(page: Page) -> set[str]:
    """The files that would go, from both pages of examples."""
    paths: set[str] = set()
    while True:
        for card in page.get_by_test_id(SIMPLE_PAIR).all():
            if card.get_attribute("data-kept") == "false":
                paths.add(card.get_attribute("data-path") or "")
        if page.get_by_test_id(SIMPLE_NEXT).is_disabled():
            return paths
        page.get_by_test_id(SIMPLE_NEXT).click()


def _look(page: Page) -> set[str]:
    page.get_by_test_id(SIMPLE_SEE).click()
    _expect_step(page, "look")
    expect(page.get_by_test_id(SIMPLE_SUM)).to_contain_text(f"{COPIES} files")
    first = page.get_by_test_id(SIMPLE_PAIR).first
    kept = first.get_attribute("data-path") or ""
    page.get_by_test_id(SIMPLE_KEEP).first.click()
    expect(first).to_have_attribute("data-kept", "true")
    expect(first).to_have_attribute("data-path", kept)
    expect(page.get_by_test_id(SIMPLE_SUM)).to_contain_text(f"{COPIES - 1} files")
    going = _going(page)
    assert len(going) == COPIES - 1 and kept not in going
    return going


def run(*, base_url: str) -> None:
    """Search, look, keep one, agree, and compare what is left on the disk."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s91_"))
    photos = tmpdir / "photos"
    write_photos(photos)
    before = {str(path) for path in photos.rglob("*.jpg")}
    _choose(base_url, photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto(_SIMPLE)
            page.get_by_test_id(SIMPLE_START).click()
            _expect_step(page, "found", timeout=60_000)
            expect(page.get_by_test_id(SIMPLE_KIND)).to_have_count(3)
            expect(page.get_by_test_id(SIMPLE_CLEAR)).to_contain_text(f"{COPIES} files")
            expect(page.get_by_text("2 photos that look alike")).to_be_visible()

            going = _look(page)
            page.get_by_test_id(SIMPLE_CLEAR).click()
            expect(page.get_by_test_id(SIMPLE_QUESTION)).to_contain_text("Recycle Bin")
            expect(page.get_by_test_id(SIMPLE_NOT_NOW)).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.get_by_test_id(SIMPLE_QUESTION)).to_have_count(0)
            assert {str(path) for path in photos.rglob("*.jpg")} == before

            page.get_by_test_id(SIMPLE_CLEAR).click()
            page.get_by_test_id(SIMPLE_YES).click()
            _expect_step(page, "done", timeout=60_000)
            gone = before - {str(path) for path in photos.rglob("*.jpg")}
            print(f"probe_status: s91 {len(gone)} files gone, {len(going)} were shown")
            assert gone == going, f"other files are gone than shown: {gone ^ going}"
            expect(page.get_by_test_id(SIMPLE_OPEN_BIN)).to_be_visible()

            page.reload()
            _expect_step(page, "done")
            expect(page.get_by_test_id(SIMPLE_HEADING)).to_contain_text(f"{COPIES - 1} files")
            page.get_by_test_id(SIMPLE_ALL_TOOLS).click()
            expect(page.get_by_test_id(MAIN_STATUS_BAR)).to_contain_text("group")
            page.get_by_test_id(MENU_SIMPLE).click()
            _expect_step(page, "done")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
