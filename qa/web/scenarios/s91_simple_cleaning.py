"""Web scenario s91 — the simple way, from the first page to the files that are gone.

WEB-ONLY. What only a live run settles: a real scan writes down which file each copy was
compared with, the window shows exactly those, and only those go (R-CLEAN rules).

Fixture: qa/web/_simple_photos.py — 7 copies of two kinds, 3 smaller versions of photos, and two photos
of one place; and two broken files.

  1. The app opens on the simple way. One button searches the ticked folder.
  2. The result names the 7 copies; nothing is deleted. The look-alikes stay, and so do the
     smaller versions: that they are copies is not proven. One line says that 2 files could not
     be read; pressed, it names them with their folder.
  3. "Keep this one too" on one pair: every number says 5, the pair stays in its place.
  4. The question says Recycle Bin; "Not now" has the focus and changes nothing.
     With a full bin (the numbers of the bin are made up in the browser) it cannot be
     answered with yes; back from the emptied bin it can. Copies larger than the bin are named.
  5. After the yes, exactly the 5 shown files are gone, the kept copy is not.
  6. The page loaded again opens on that result. "All tools" shows the same list, and the
     way back leads here again. The line about the broken files is there again too.
  7. The list is put back to how it is when the app is killed in the middle of that clearing
     (the server of the scenarios cannot be killed). The page then opens on "interrupted".
  8. The list is made one of an older version. The page says so, and still what was interrupted.
     Its one button looks in the same place again: while the folder is away it says that,
     afterwards there is a new result, with the kept copy still kept.
  9. A longer list comes in two pieces. While the browser holds the second one back, the page
     has the numbers of the whole list and the first examples, and the question cannot be
     answered. When it is here, no number has changed and every pair can be looked at.
 10. Another program holds the list while the page is loaded. The page says that it cannot be
     read now, and shows the result by itself once it can. The question closes with the same
     words, and on the way back from "All tools" the page says "One moment…" and is not empty.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
import re
import urllib.request

from playwright.sync_api import Page, Route, expect

from infrastructure.copies_facts import read_cleared, read_scanned, write_cleared
from infrastructure.list_settings import write_value
from qa.web._pw import PWContext
from qa.web._simple_photos import COPIES, SMALLER, write_photos
from qa.web.testid_constants import (
    MAIN_STATUS_BAR,
    MENU_SIMPLE,
    SIMPLE_AGAIN,
    SIMPLE_ALL_TOOLS,
    SIMPLE_BACK,
    SIMPLE_CLEAR,
    SIMPLE_HEADING,
    SIMPLE_KEEP,
    SIMPLE_KEPT,
    SIMPLE_KIND,
    SIMPLE_NEXT,
    SIMPLE_NOTE,
    SIMPLE_NO_ROOM,
    SIMPLE_NOT_NOW,
    SIMPLE_OPEN_BIN,
    SIMPLE_OTHER,
    SIMPLE_PAIR,
    SIMPLE_QUESTION,
    SIMPLE_SEE,
    SIMPLE_START,
    SIMPLE_SUM,
    SIMPLE_UNREADABLE,
    SIMPLE_UNREADABLE_CLOSE,
    SIMPLE_UNREADABLE_LIST,
    SIMPLE_VIEW,
    SIMPLE_YES,
)

# "/" opens the full screen in the scenarios (PWContext.new_page); this one wants the other.
_SIMPLE = "/?simple"
# More pairs than the first answer brings.
MORE = 20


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
    """The files that would go, from all pages of examples."""
    paths: set[str] = set()
    while True:
        for card in page.get_by_test_id(SIMPLE_PAIR).all():
            if card.get_attribute("data-kept") == "false":
                paths.add(card.get_attribute("data-path") or "")
        if page.get_by_test_id(SIMPLE_NEXT).is_disabled():
            return paths
        page.get_by_test_id(SIMPLE_NEXT).click()


def _write_broken(folder: Path) -> list[Path]:
    """One photo that is cut off, and a file of zeros that only has the name of one."""
    folder.mkdir()
    cut_off, zeros = folder / "cut off.jpg", folder / "zeros.jpg"
    whole = (folder.parent / "album" / "IMG_0000.jpg").read_bytes()
    cut_off.write_bytes(whole[: len(whole) // 2])
    zeros.write_bytes(bytes(5000))
    return [cut_off, zeros]


def _read_the_broken_ones(page: Page, broken: list[Path]) -> None:
    line = page.get_by_test_id(SIMPLE_UNREADABLE)
    expect(line).to_contain_text(f"{len(broken)} more files could not be read. All of them stay.")
    line.click()
    rows = page.get_by_test_id(SIMPLE_UNREADABLE_LIST).get_by_role("listitem")
    expect(rows).to_have_count(len(broken))
    for row, path in zip(rows.all(), broken, strict=True):
        expect(row).to_contain_text(path.name)
        expect(row).to_contain_text(str(path.parent))
    expect(page.get_by_test_id(SIMPLE_UNREADABLE_CLOSE)).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(SIMPLE_UNREADABLE_LIST)).to_have_count(0)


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


def _ask_with_a_full_bin(ctx: PWContext) -> None:
    """In a page of its own: the clearing itself is about the real bin."""
    page = ctx.new_page()
    room = {"bytes": 0}
    drives: list[str] = []

    def overview(route: Route) -> None:
        answer = route.fetch()
        body = answer.json()
        for drive, found in ((body["found"] or {}).get("drives") or {}).items():
            found.update(kind="bin", size=10**12)
            drives.append(drive)
        if body["found"]:
            body["found"]["too_large"] = 2
        route.fulfill(response=answer, json=body)

    page.route(re.compile(r"/api/cleaning(\?|$)"), overview)
    page.route(re.compile(r"/api/cleaning/room"), lambda route: route.fulfill(json=dict.fromkeys(drives, room["bytes"])))
    page.goto(_SIMPLE)
    expect(page.get_by_text("2 copies that are too large")).to_be_visible()
    page.get_by_test_id(SIMPLE_CLEAR).click()
    expect(page.get_by_test_id(SIMPLE_NO_ROOM)).to_contain_text(f"{COPIES - 1} files")
    expect(page.get_by_test_id(SIMPLE_YES)).to_be_disabled()
    room["bytes"] = 10**12
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.get_by_test_id(SIMPLE_YES)).to_be_enabled()
    expect(page.get_by_test_id(SIMPLE_NO_ROOM)).to_have_count(0)
    page.close()


def _own_list(base_url: str) -> str:
    with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/cleaning/places", timeout=15) as answer:  # noqa: S310
        return json.load(answer)["list_path"]


def _as_if_killed(base_url: str, going: set[str]) -> None:
    """Leave only what a clearing of these files writes down before the first one goes."""
    list_path = _own_list(base_url)
    last = read_cleared(list_path)
    assert last is not None
    left = {"stopped": len(going)}
    write_cleared(list_path, last | {"files": 0, "bytes": 0, "left": left, "going": dict.fromkeys(going, 1000)})


def _a_list_in_two_pieces(page: Page, photos: Path) -> None:
    source = sorted(photos.rglob("*.jpg"))[0]
    (photos / "more").mkdir()
    for number in range(MORE):
        shutil.copy2(source, photos / "more" / f"again {number}.jpg")
    held: list[Route] = []
    is_open = False

    def hold(route: Route) -> None:
        if is_open:
            route.continue_()
        else:
            held.append(route)

    page.get_by_test_id(SIMPLE_OTHER).click()
    page.route(re.compile(r"/api/cleaning\?part=(all|question)"), hold)
    page.get_by_test_id(SIMPLE_START).click()
    _expect_step(page, "found", timeout=60_000)
    clear = page.get_by_test_id(SIMPLE_CLEAR)
    expect(clear).to_contain_text(f"{MORE} files")
    first_screen = page.get_by_test_id(SIMPLE_VIEW).inner_text()

    clear.click()
    page.wait_for_timeout(300)
    expect(page.get_by_test_id(SIMPLE_YES)).to_be_disabled()
    page.keyboard.press("Escape")
    page.get_by_test_id(SIMPLE_SEE).click()
    expect(page.get_by_test_id(SIMPLE_PAIR)).to_have_count(6)
    expect(page.get_by_test_id(SIMPLE_SUM)).to_contain_text(f"{MORE} files")
    page.get_by_test_id(SIMPLE_BACK).click()

    print(f"probe_status: s91 held back {[route.request.url.split('?')[1][:13] for route in held]}")
    assert held, "the rest of the list was never asked for"
    is_open = True
    for route in held:
        route.continue_()
    clear.click()
    expect(page.get_by_test_id(SIMPLE_YES)).to_be_enabled()
    expect(page.get_by_test_id(SIMPLE_QUESTION)).to_contain_text(f"{MORE} files")
    page.keyboard.press("Escape")
    assert page.get_by_test_id(SIMPLE_VIEW).inner_text() == first_screen, "a number changed"
    page.get_by_test_id(SIMPLE_SEE).click()
    assert len(_going(page)) == MORE


def _look_again_after_an_update(page: Page, base_url: str, photos: Path) -> None:
    list_path = _own_list(base_url)
    with closing(sqlite3.connect(list_path)) as conn, conn:
        # As the first version wrote it, which had no number.
        write_value(conn, "scanned", json.dumps(read_scanned(list_path) | {"proof": None}))
    page.reload()
    _expect_step(page, "older")
    expect(page.get_by_test_id(SIMPLE_HEADING)).to_contain_text("older version of the app")
    expect(page.get_by_text("The clearing was interrupted before these were done")).to_be_visible()

    away = photos.with_name("away")
    photos.rename(away)
    page.get_by_test_id(SIMPLE_AGAIN).click()
    _expect_step(page, "start", timeout=60_000)
    expect(page.get_by_test_id(SIMPLE_NOTE)).to_contain_text("This place is not there now")
    away.rename(photos)
    page.get_by_test_id(SIMPLE_BACK).click()
    _expect_step(page, "older")

    page.get_by_test_id(SIMPLE_AGAIN).click()
    _expect_step(page, "nothing", timeout=60_000)
    expect(page.get_by_test_id(SIMPLE_KEPT)).to_be_visible()


@contextmanager
def _held(base_url: str) -> Iterator[None]:
    """Another program holds the list."""
    with closing(sqlite3.connect(_own_list(base_url), isolation_level=None)) as other:
        other.execute("PRAGMA locking_mode = EXCLUSIVE")
        other.execute("BEGIN EXCLUSIVE")
        yield


def _a_list_in_use(page: Page, base_url: str) -> None:
    with _held(base_url):
        page.reload()
        _expect_step(page, "start", timeout=60_000)
        expect(page.get_by_test_id(SIMPLE_NOTE)).to_contain_text("cannot be read right now")
    _expect_step(page, "found", timeout=60_000)
    expect(page.get_by_test_id(SIMPLE_NOTE)).to_have_count(0)

    with _held(base_url):
        page.get_by_test_id(SIMPLE_CLEAR).click()
        expect(page.get_by_test_id(SIMPLE_NOTE)).to_contain_text("cannot be read right now", timeout=60_000)
        expect(page.get_by_test_id(SIMPLE_QUESTION)).to_have_count(0)
    expect(page.get_by_test_id(SIMPLE_NOTE)).to_have_count(0, timeout=60_000)

    page.get_by_test_id(SIMPLE_ALL_TOOLS).click()
    expect(page.get_by_test_id(MAIN_STATUS_BAR)).to_contain_text("group")
    with _held(base_url):
        page.get_by_test_id(MENU_SIMPLE).click()
        expect(page.get_by_text("One moment…")).to_be_visible()
    expect(page.get_by_text("One moment…")).to_have_count(0, timeout=60_000)
    _expect_step(page, "found", timeout=60_000)
    expect(page.get_by_test_id(SIMPLE_NOTE)).to_have_count(0)
    expect(page.get_by_test_id(SIMPLE_CLEAR)).to_contain_text(f"{MORE} files")


def run(*, base_url: str) -> None:
    """Search, look, keep one, agree, and compare what is left on the disk."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s91_"))
    photos = tmpdir / "photos"
    write_photos(photos)
    broken = _write_broken(photos / "broken")
    before = {str(path) for path in photos.rglob("*.jpg")}
    _choose(base_url, photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto(_SIMPLE)
            page.get_by_test_id(SIMPLE_START).click()
            _expect_step(page, "found", timeout=60_000)
            expect(page.get_by_test_id(SIMPLE_KIND)).to_have_count(2)
            expect(page.get_by_test_id(SIMPLE_CLEAR)).to_contain_text(f"{COPIES} files")
            expect(page.get_by_text("2 photos that look alike")).to_be_visible()
            expect(page.get_by_text(f"{SMALLER} photos that seem to be copies")).to_be_visible()
            _read_the_broken_ones(page, broken)

            going = _look(page)
            _ask_with_a_full_bin(ctx)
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
            assert all(path.exists() for path in broken), "a file that could not be read is gone"
            assert gone == going, f"other files are gone than shown: {gone ^ going}"
            assert not any(Path(path).name.startswith("sent_") for path in gone), "a smaller version is gone"
            expect(page.get_by_test_id(SIMPLE_OPEN_BIN)).to_be_visible()

            page.reload()
            _expect_step(page, "done")
            expect(page.get_by_test_id(SIMPLE_HEADING)).to_contain_text(f"{COPIES - 1} files")
            _read_the_broken_ones(page, broken)
            page.get_by_test_id(SIMPLE_ALL_TOOLS).click()
            expect(page.get_by_test_id(MAIN_STATUS_BAR)).to_contain_text("group")
            page.get_by_test_id(MENU_SIMPLE).click()
            _expect_step(page, "done")

            _as_if_killed(base_url, gone | {str(photos / "one that is still there.jpg")})
            page.reload()
            _expect_step(page, "done")
            expect(page.get_by_test_id(SIMPLE_HEADING)).to_contain_text(f"interrupted. {COPIES - 1} files")
            expect(page.get_by_text("The clearing was interrupted before these were done")).to_be_visible()
            _look_again_after_an_update(page, base_url, photos)

            _a_list_in_two_pieces(page, photos)
            _a_list_in_use(page, base_url)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
