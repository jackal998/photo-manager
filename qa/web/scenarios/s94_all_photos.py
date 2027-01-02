"""Web scenario s94 — all photos: by day, large, and not one file changed.

WEB-ONLY. What only a live run settles: a search for copies fills the library by itself, the page then opens
on it, and every photo, a video too, can be looked at with the keyboard alone.

Fixture: 30 made-up photos of two days in 1998, one of them in two folders, one of 1997, one without a date,
and the short film of s69. The server may know the photos of other scenarios too, so these have years of their own.

  1. A search from the simple way. Afterwards its first page has the button "All photos", and the address without
     anything behind it opens on them.
  2. The days stand in order with their numbers, the photo in two folders counts once. A click on a year goes there.
  3. A photo opens large, with its time and its folder and "in other places: 1". The arrows go on to the next day, and
     Escape leads back to the photo looked at last, which has the focus.
  4. "Same day" leads to that day. The film plays.
  5. The folder is away: the small picture is still there, and the page says why it is small. Back again, it is large.
  6. "Clean up copies" leads to the result of the search. Loaded again, the page stays there, and the way back works.
  7. While small pictures are still missing, the line that says so has a bar that can be seen.
  8. All files have the bytes they had before.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil
import tempfile

from PIL import Image
from playwright.sync_api import Locator, Page, Route, expect

from qa.web._pw import PWContext
from qa.web._two_shots import scene
from qa.web.scenarios.s91_simple_cleaning import _choose, _expect_step
from qa.web.testid_constants import (
    LIBRARY_CLEAN,
    LIBRARY_DAY,
    LIBRARY_LARGE,
    LIBRARY_PHOTO,
    LIBRARY_READING,
    LIBRARY_ROWS,
    LIBRARY_SAME_DAY,
    LIBRARY_TILE,
    LIBRARY_VIEW,
    LIBRARY_YEAR,
    SIMPLE_OTHER,
    SIMPLE_PHOTOS,
    SIMPLE_START,
    SIMPLE_VIEW,
)

_CLIP = Path(__file__).resolve().parents[3] / "qa" / "sandbox" / "video-playback" / "clip.mp4"
_A_DAY = 15


def _write(path: Path, seed: int, taken: str | None) -> None:
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Maker", "Model"
    if taken is not None:
        exif[0x8769] = {0x9003: taken}
    path.parent.mkdir(parents=True, exist_ok=True)
    scene(seed=seed).resize((640, 480)).save(path, quality=90, exif=exif)


def _write_photos(folder: Path) -> None:
    for number in range(2 * _A_DAY):
        day, minute = 20 + number // _A_DAY, number % _A_DAY
        _write(folder / "trip" / f"trip_{number:02}.jpg", 200 + number, f"1998:03:{day} 10:{minute:02}:00")
    shutil.copy(folder / "trip" / "trip_29.jpg", folder / "sent.jpg")
    _write(folder / "old.jpg", 300, "1997:07:01 08:00:00")
    _write(folder / "no date.jpg", 301, None)
    shutil.copy(_CLIP, folder / "film.mp4")


def _hashes(folder: Path) -> dict[str, str]:
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.rglob("*") if path.is_file()}


def _tick_only(page: Page, folder: Path) -> None:
    expect(page.get_by_test_id(SIMPLE_START)).to_be_visible()
    for box in page.get_by_test_id(SIMPLE_VIEW).get_by_role("checkbox").all():
        box.set_checked(str(folder) in box.locator("xpath=..").inner_text())


def _go_to_year(page: Page, year: str) -> None:
    page.locator(f'[data-testid="{LIBRARY_YEAR}"][data-year="{year}"]').click()


def _day(page: Page, day: str) -> Locator:
    return page.locator(f'[data-testid="{LIBRARY_DAY}"][data-day="{day}"]')


def _first_of(page: Page, day: str) -> Locator:
    return _day(page, day).locator("xpath=following-sibling::div[1]").get_by_test_id(LIBRARY_TILE).first


def _expect_large(page: Page) -> None:
    expect(page.get_by_test_id(LIBRARY_LARGE)).to_have_attribute("data-state", "there", timeout=15_000)


def _go_on_to(page: Page, folder: Path, name: str) -> None:
    """From photo to photo, until it is this one."""
    photo = page.get_by_test_id(LIBRARY_PHOTO)
    for _ in range(200):
        where = photo.locator("dd").nth(1)
        # The film may be in the folders of other scenarios too, and then the tip names them all.
        others = where.locator("[title]")
        tip = others.get_attribute("title") if others.count() else ""
        if f"{folder}\n{name}" in f"{where.inner_text()}\n{tip}":
            return
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(50)
    raise AssertionError(f"{name} did not come")


def _look_at_the_trip(page: Page) -> None:
    _go_to_year(page, "1998")
    expect(_day(page, "1998-03-21")).to_contain_text(f"{_A_DAY} items")
    _first_of(page, "1998-03-21").click()
    photo = page.get_by_test_id(LIBRARY_PHOTO)
    expect(photo).to_contain_text("sent.jpg")
    expect(photo).to_contain_text("in other places: 1")
    expect(photo).to_contain_text(re.compile(r"March 21, 1998.*10:14"))
    _expect_large(page)
    for _ in range(_A_DAY):
        page.keyboard.press("ArrowRight")
    expect(photo).to_contain_text("trip_14.jpg")
    expect(photo).to_contain_text("March 20, 1998")
    number = photo.get_attribute("data-number")
    page.keyboard.press("Escape")
    expect(photo).to_have_count(0)
    expect(page.locator(f'[data-testid="{LIBRARY_TILE}"][data-number="{number}"]')).to_be_focused()
    page.keyboard.press("Enter")
    page.get_by_test_id(LIBRARY_SAME_DAY).click()
    expect(_day(page, "1998-03-20")).to_be_in_viewport()


def _look_at_those_without_a_date(page: Page, folder: Path) -> None:
    _go_to_year(page, "")
    for name in ("no date.jpg", "film.mp4"):
        _first_of(page, "").click()
        _go_on_to(page, folder, name)
        _expect_large(page)
        page.keyboard.press("Escape")


def _look_while_the_folder_is_away(page: Page, folder: Path) -> None:
    away = folder.with_name("unplugged")
    _go_to_year(page, "1997")
    tile = _first_of(page, "1997-07-01")
    expect(tile.locator("img")).to_be_visible()
    folder.rename(away)
    try:
        tile.click()
        photo = page.get_by_test_id(LIBRARY_PHOTO)
        expect(photo).to_contain_text("Only the small picture can be shown now")
        assert photo.locator(".whole img").evaluate("image => image.naturalWidth") > 0
        page.keyboard.press("Escape")
    finally:
        away.rename(folder)
    tile.click()
    _expect_large(page)
    page.keyboard.press("Escape")


def _look_while_small_pictures_are_missing(page: Page) -> None:
    """They come too fast here, so the answer says that only some are there."""
    def half(route: Route) -> None:
        response = route.fetch()
        small = {"state": "working", "done": 40, "all": 100}
        route.fulfill(response=response, json={**response.json(), "small": small})

    page.route("**/api/library/state", half)
    page.reload()
    bar = page.get_by_test_id(LIBRARY_READING).get_by_role("progressbar")
    expect(bar).to_have_attribute("aria-valuenow", "40")
    box = bar.bounding_box()
    assert box and box["height"] >= 4 and box["width"] >= 100, box
    page.unroute("**/api/library/state")


def run(*, base_url: str) -> None:
    """Search, then look at everything."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s94_"))
    photos = tmpdir / "photos"
    _write_photos(photos)
    before = _hashes(photos)
    _choose(base_url, photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto("/?simple")
            start, other = page.get_by_test_id(SIMPLE_START), page.get_by_test_id(SIMPLE_OTHER)
            expect(start.or_(other)).to_be_visible()
            if other.is_visible():  # the result of another scenario, whose folders are ticked again
                other.click()
                _tick_only(page, photos)
            start.click()
            _expect_step(page, "found", timeout=60_000)
            expect(page.get_by_test_id(SIMPLE_PHOTOS)).to_be_visible()

            page.goto(f"{base_url.rstrip('/')}/")
            expect(page.get_by_test_id(LIBRARY_VIEW)).to_be_visible()
            expect(page.get_by_test_id(LIBRARY_ROWS)).to_be_visible()
            _look_at_the_trip(page)
            _look_at_those_without_a_date(page, photos)
            _look_while_the_folder_is_away(page, photos)

            page.get_by_test_id(LIBRARY_CLEAN).click()
            _expect_step(page, "found")
            page.reload()
            _expect_step(page, "found")
            page.get_by_test_id(SIMPLE_PHOTOS).click()
            expect(page.get_by_test_id(LIBRARY_VIEW)).to_be_visible()
            expect(page.get_by_test_id(SIMPLE_VIEW)).to_be_hidden()
            _look_while_small_pictures_are_missing(page)
        assert _hashes(photos) == before
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
