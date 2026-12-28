"""Web scenario s88 — many groups decided at once, page by page.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
browser settles is the page itself: it never scrolls, every picture on it is really drawn
and large enough to compare, and Enter counts only after the page was in view.

Fixture: a list file written here. Fourteen pairs and one group of three whose suggestion
is certain for every file, one pair that is less alike, one whose copy has another shape,
and one pair that has to be decided by hand.

  1. "Needs your look" shows the line above the list, with the number of groups.
  2. The first page: the odd pairs come first and carry their sign. Everything fits in
     1440x900 and in 1280x720, and the short side of no picture is lost.
  3. Enter does nothing at once. After a second it accepts the page: the file holds the
     marks, the kept files are locked, and the pair that was taken out is untouched.
  4. U takes the page back: the file is as it was, and the same pair is still out.
  5. Look closer, both pictures large, and back; nothing is saved by looking.
  6. Page by page to the summary, with its numbers. "Go on one by one" opens the pair that
     was taken out, with nothing decided about it.
"""
from __future__ import annotations

import os
import random
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import expect

from core.services.auto_select import SMALLER_COPY_REASON
from qa.web._invariants import open_manifest_via_picker
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    DECIDE_MESSAGE,
    DECIDE_MESSAGE_UNDO,
    DECIDE_VIEW,
    MAIN_MANY_NOTE,
    MAIN_MANY_OPEN,
    MAIN_STATUS_NEEDS_LOOK,
    MANY_ACCEPT,
    MANY_CLOSER,
    MANY_SUMMARY,
    MANY_SUMMARY_GO_ON,
    MANY_TAKEN_OUT,
    MANY_VIEW,
    MENU_VIEW,
    MENU_VIEW_DECIDE_MANY,
    many_group_testid,
)
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

_PAIRS = 14
_LESS_ALIKE, _OTHER_SHAPE, _THREE, _BY_HAND = "less", "shape", "three", "hand"
_OPEN = ("", 0, 0)
_KEPT = ("", 1, 1)  # (decision, locked, handled): the kept photo of a decision is locked
_MARKED = ("delete", 0, 1)


def _save_picture(path: Path, seed: int, width: int, height: int) -> None:
    rng = random.Random(seed)
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    step = width // 12
    for y in range(0, height, step):
        for x in range(0, width, step):
            draw.rectangle(
                [x, y, x + step, y + step], fill=tuple(rng.randrange(256) for _ in range(3))
            )
    image.save(path, "JPEG", quality=88)


def _groups() -> dict[str, int]:
    """Group name -> how many files it has."""
    pairs = {f"pair{n:02d}": 2 for n in range(1, _PAIRS + 1)}
    return {**pairs, _LESS_ALIKE: 2, _OTHER_SHAPE: 2, _THREE: 3, _BY_HAND: 2}


def make_list(folder: Path, db_path: str) -> None:
    rows = []
    for number, (name, count) in enumerate(_groups().items(), start=1):
        for place in range(count):
            is_best = place == 0
            path = folder / f"{name}_{place}.jpg"
            width = 960 // (place + 1)
            is_square = name == _OTHER_SHAPE and not is_best
            height = width if is_square else width * 3 // 4
            _save_picture(path, number, width, height)
            taken = f"2026-03-{number:02d}T10:00:00"
            rows.append(
                ManifestRow(
                    source_path=str(path),
                    source_label="A",
                    action="" if is_best else "REVIEW_DUPLICATE",
                    source_hash=path.name,
                    phash=None,
                    hamming_distance=None if is_best else 2,
                    duplicate_of=None,
                    # Without this reason a copy waits for the user.
                    reason="" if name == _BY_HAND else SMALLER_COPY_REASON,
                    file_size_bytes=path.stat().st_size,
                    shot_date=taken if is_best or name == _BY_HAND else None,
                    mtime=taken,
                    group_id=f"group-{number:02d}",
                    pixel_width=width,
                    pixel_height=height,
                    score=0.9 - place / 10,
                    match_confidence=None if is_best else "medium",
                    similarity=100 if is_best else 93 if name == _LESS_ALIKE else 99,
                )
            )
    write_manifest(rows, Path(db_path))


def _stored(db_path: str) -> dict[str, list[tuple[str, int, int]]]:
    """Group name -> (decision, locked, handled) of its files, as the list file holds them."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, user_decision, is_locked, group_handled FROM migration_manifest"
        ).fetchall()
    stored = {Path(path).stem: tuple(state) for path, *state in rows}
    return {
        name: [stored[f"{name}_{place}"] for place in range(count)]
        for name, count in _groups().items()
    }


def _decided(count: int) -> list[tuple[str, int, int]]:
    return [_KEPT, *[_MARKED] * (count - 1)]


def _names_on_page(page) -> list[str]:
    paths = page.locator(f'[data-testid="{MANY_VIEW}"] [data-path]')
    names = [Path(path).stem.rsplit("_", 1)[0] for path in paths.evaluate_all(
        "(all) => all.map((one) => one.dataset.path)"
    )]
    return list(dict.fromkeys(names))


def _expect_fits(page, width: int, height: int, groups: int) -> None:
    """Step 2: no part of the page is outside the window, and every picture is drawn."""
    page.set_viewport_size({"width": width, "height": height})
    # The page still shows the old layout, ready to accept, until it has measured the new window.
    shown = page.locator(f'[data-testid="{MANY_VIEW}"] [data-path]')
    expect(shown).to_have_count(2 * groups)
    expect(page.get_by_test_id(MANY_VIEW)).to_have_attribute("data-accepts", "true")
    seen = page.get_by_test_id(MANY_VIEW).evaluate(
        """(root) => ({
          pictures: [...root.querySelectorAll('[data-path]')].map((place) => {
            const image = place.querySelector('img');
            const { naturalWidth: width = 0, naturalHeight: height = 0 } = image ?? {};
            const box = place.getBoundingClientRect();
            // The picture is drawn whole in its box, with bars where the shape differs.
            const scale = width ? Math.min(box.width / width, box.height / height) : 0;
            return {
              side: Math.round(Math.max(width, height) * scale),
              isWhole: !!image && getComputedStyle(image).objectFit === 'contain',
              isInside: box.bottom <= innerHeight && box.right <= innerWidth,
            };
          }),
          tooTall: root.scrollHeight - root.clientHeight,
          tooWide: root.scrollWidth - root.clientWidth,
        })"""
    )
    assert len(_names_on_page(page)) == groups
    least = min(one["side"] for one in seen["pictures"])
    print(f"probe_status: s88 at {width}x{height}: {len(seen['pictures'])} pictures, least side {least}")
    assert all(one["isInside"] and one["isWhole"] for one in seen["pictures"]), seen
    assert seen["tooTall"] <= 0 and seen["tooWide"] <= 0, seen
    assert least >= 150, f"a picture is too small to compare: {seen}"


def _enter(page) -> None:
    """Accept the page, and wait until it is saved."""
    expect(page.get_by_test_id(MANY_VIEW)).to_have_attribute("data-accepts", "true")
    with page.expect_response(lambda r: "/api/action/decide-groups" in r.url) as answer:
        page.keyboard.press("Enter")
    assert answer.value.ok, answer.value.text()


def _first_page(page, db_path: str) -> list[str]:
    """Steps 1 to 3."""
    page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK).click()
    offered = len(_groups()) - 1
    expect(page.get_by_test_id(MAIN_MANY_NOTE)).to_contain_text(
        f"{offered} of these {offered + 1} groups have a suggestion for every file."
    )
    page.get_by_test_id(MAIN_MANY_OPEN).click()
    view = page.get_by_test_id(MANY_VIEW)
    expect(view).to_have_attribute("data-page", "1")
    expect(page.get_by_test_id(many_group_testid(1))).to_contain_text("Less alike")
    expect(page.get_by_test_id(many_group_testid(2))).to_contain_text("Other shape")
    _expect_fits(page, 1440, 900, groups=12)
    _expect_fits(page, 1280, 720, groups=8)
    page.set_viewport_size({"width": 1440, "height": 900})

    # A page that has only just come up does not count as looked at.
    expect(view).to_have_attribute("data-accepts", "false")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert all(state == [_OPEN] * len(state) for state in _stored(db_path).values())

    page.keyboard.press("Space")
    expect(page.get_by_test_id(MANY_TAKEN_OUT)).to_have_text("1 taken out")
    names = _names_on_page(page)
    assert names[:2] == [_LESS_ALIKE, _OTHER_SHAPE], names
    _enter(page)
    _expect_accepted(page, db_path, names)
    return names


def _expect_accepted(page, db_path: str, names: list[str]) -> None:
    """All groups of the first page but the one that is less alike."""
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text(f"{len(names) - 1} groups accepted")
    stored = _stored(db_path)
    for name, count in _groups().items():
        is_accepted = name in names and name != _LESS_ALIKE
        wanted = _decided(count) if is_accepted else [_OPEN] * count
        assert stored[name] == wanted, (name, stored[name])


def _there_and_back(page, db_path: str, names: list[str]) -> None:
    """Steps 4 and 5."""
    with page.expect_response(lambda r: "/api/decision" in r.url and r.request.method == "PATCH"):
        page.keyboard.press("u")
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text("Undone.")
    expect(page.get_by_test_id(MANY_TAKEN_OUT)).to_have_text("1 taken out")
    assert _names_on_page(page) == names
    assert all(state == [_OPEN] * len(state) for state in _stored(db_path).values())

    page.keyboard.press("ArrowRight")
    page.keyboard.press("c")
    closer = page.get_by_test_id(MANY_CLOSER)
    expect(closer).to_contain_text(f"{_OTHER_SHAPE}_1.jpg")
    expect(closer).to_contain_text("Smaller, and without a date.")
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    expect(closer).to_have_count(0)
    assert all(state == [_OPEN] * len(state) for state in _stored(db_path).values())
    _enter(page)
    _expect_accepted(page, db_path, names)


def _to_the_end(page, db_path: str) -> None:
    """Step 6."""
    for _ in range(10):
        if page.get_by_test_id(MANY_VIEW).get_attribute("data-page") == "none":
            break
        expect(page.get_by_test_id(MANY_ACCEPT)).to_contain_text("Accept")
        _enter(page)
    summary = page.get_by_test_id(MANY_SUMMARY)
    accepted = _PAIRS + 2
    for text in (f"{accepted}", f"{accepted + 1} · ", f"Delete {accepted + 1} files", "2 groups still need"):
        expect(summary).to_contain_text(text)
    stored = _stored(db_path)
    by_hand = {_LESS_ALIKE, _BY_HAND}
    assert {name for name, state in stored.items() if state[0] == _OPEN} == by_hand, stored
    print(f"probe_status: s88 accepted {accepted} groups, left {sorted(by_hand)}")

    # Back in the list, the menu still leads to the Undo of the last page.
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(MANY_VIEW)).to_have_count(0)
    page.get_by_test_id(MENU_VIEW).click()
    page.get_by_test_id(MENU_VIEW_DECIDE_MANY).click()
    expect(summary).to_be_visible()
    expect(page.get_by_test_id(DECIDE_MESSAGE_UNDO)).to_be_enabled()

    page.get_by_test_id(MANY_SUMMARY_GO_ON).click()
    expect(page.get_by_test_id(DECIDE_VIEW)).to_contain_text(f"{_LESS_ALIKE}_1.jpg")
    assert _stored(db_path) == stored


def open_list(ctx, db_path: str):
    page = ctx.new_page()
    page.set_viewport_size({"width": 1440, "height": 900})
    page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": True}})
    page.goto("/")
    open_manifest_via_picker(page, db_path, timeout=30_000)
    return page


def run(*, base_url: str) -> None:
    """Accept page after page, take one group out, go back once, and read the file each time."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s88_")
    db_path = os.path.join(tmpdir, "manifest.db")
    make_list(Path(tmpdir), db_path)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = open_list(ctx, db_path)
            names = _first_page(page, db_path)
            _there_and_back(page, db_path, names)
            _to_the_end(page, db_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
