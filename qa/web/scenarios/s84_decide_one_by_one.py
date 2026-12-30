"""Web scenario s84 — "Decide one by one": six groups decided with the keyboard only.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
live run settles is that real key events (with the browser's own key repeat), real
pictures and the list file agree: the marks are read from the SQLite file after every
decision, not from the page.

Fixture: a list file with six groups, written here. It is not scanned, because the
files of a Live Photo are joined by an identifier that only a camera writes. The others are
smaller copies, as only a copy is suggested for delete (R-REVIEW-9).

  1. The arrow keys and Enter open the view from the list. The keys panel is there, the
     first time; Enter closes it and saves nothing.
  2. Enter saves the suggestion and opens the next group. Holding it down goes no further.
  3. A number changes the choice. U takes the decision back, on the page and in the file.
     P shows the decided group again, and Enter there leaves it as it is.
  4. Live Photos: a clip goes with its photo, but the only clip of a kept photo stays.
  5. A locked file that would be marked: the question comes first. Esc writes nothing;
     "Unlocked only" leaves the locked file as it was.
  6. Keeping none needs Enter twice.
  7. No group is left: Enter does nothing more, and Esc goes back to the list.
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
    DECIDE_ENTER,
    DECIDE_KEYS_PANEL,
    DECIDE_LEFT,
    DECIDE_MESSAGE,
    DECIDE_SUMMARY,
    DECIDE_VIEW,
    LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
    LOCK_CONFIRM_DIALOG,
    MAIN_RESULT_TREE,
    MAIN_STATUS_HANDLED,
    MAIN_STATUS_NEEDS_LOOK,
    decide_band_testid,
)
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

_KEEP = ("", 1, 1)  # (decision, locked, handled): the kept photo of a decision is locked
_LEFT_ALONE = ("", 0, 1)
_DELETE = ("delete", 0, 1)
_OPEN = ("", 0, 0)

# Group number -> its files; the first one is the best. A clip has the name of its photo.
_GROUPS = {
    1: ("a0.jpg", "a1.jpg"),
    2: ("b0.jpg", "b1.jpg", "b2.jpg"),
    3: ("c0.jpg", "c0.mov", "c1.jpg", "c1.mov"),
    4: ("d0.jpg", "d1.jpg", "d1.mov"),
    5: ("e0.jpg", "e1.jpg", "e2.jpg"),
    6: ("f0.jpg", "f1.jpg"),
}
# c0 and c1 are two shots; d0 and d1 are two copies of one shot, and one lost its clip.
_CAPTURES = {"c0": "SHOT-C0", "c1": "SHOT-C1", "d0": "SHOT-D", "d1": "SHOT-D"}


def _save_picture(path: Path, seed: int, width: int) -> None:
    rng = random.Random(seed)
    image = Image.new("RGB", (width, width * 3 // 4))
    draw = ImageDraw.Draw(image)
    for y in range(0, image.height, 60):
        for x in range(0, width, 60):
            draw.rectangle([x, y, x + 59, y + 59], fill=tuple(rng.randrange(256) for _ in range(3)))
    image.save(path, "JPEG", quality=88)


def _make_list(folder: Path, db_path: str) -> None:
    rows = []
    for group, names in _GROUPS.items():
        for place, name in enumerate(names):
            path = folder / name
            is_clip = path.suffix == ".mov"
            width = 960 - 120 * place
            if is_clip:
                path.write_bytes(b"\0" * 2048)  # The view never plays a clip.
            else:
                _save_picture(path, group, width)
            rows.append(
                ManifestRow(
                    source_path=str(path),
                    source_label="A",
                    action="" if place == 0 else "REVIEW_DUPLICATE",
                    source_hash=name,
                    phash=None,
                    hamming_distance=None if place == 0 else 2,
                    duplicate_of=None,
                    reason=SMALLER_COPY_REASON,
                    file_size_bytes=10 ** (9 - group),  # What frees the most opens first: 1, 2, 3 ...
                    shot_date=f"2026-03-0{group}T10:00:00",
                    mtime=f"2026-03-0{group}T10:00:00",
                    group_id=f"group-{group}",
                    pixel_width=None if is_clip else width,
                    pixel_height=None if is_clip else width * 3 // 4,
                    score=0.9 - place / 10,
                    match_confidence=None if place == 0 else "medium",
                    content_identifier=_CAPTURES.get(path.stem),
                    similarity=100 if place == 0 else 96,
                )
            )
    write_manifest(rows, Path(db_path))


def _stored(db_path: str, group: int) -> dict[str, tuple[str, int, int]]:
    """{file name: (decision, locked, handled)} of one group, as the list file holds it."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, user_decision, is_locked, group_handled FROM migration_manifest"
        ).fetchall()
    stored = {Path(path).name: tuple(state) for path, *state in rows}
    return {name: stored[name] for name in _GROUPS[group]}


def _wait_for_group(page, group: int) -> None:
    """The group is open, its pictures are on the screen, and Enter is taken."""
    expect(page.get_by_test_id(DECIDE_VIEW)).to_have_attribute("data-group", str(group))
    expect(page.locator(f'[data-testid="{DECIDE_VIEW}"] [data-ready="true"]')).to_be_visible(timeout=15_000)
    page.wait_for_timeout(400)  # Enter waits until the pictures were visible for 0.3 s.


def _press(page, key: str, url: str = "/api/action/decide-group") -> None:
    """Press a key and wait for the answer of the write it causes."""
    with page.expect_response(
        lambda r: url in r.url and r.request.method != "GET", timeout=15_000
    ) as answer:
        page.keyboard.press(key)
    assert answer.value.ok, f"{key}: {url} answered {answer.value.status}: {answer.value.text()}"


def _open_from_list(page) -> None:
    lock = page.locator('[data-testid^="row-lock-"][data-testid$="e1.jpg"]')
    lock.focus()
    _press(page, "Space", "/api/lock")
    page.get_by_test_id(MAIN_RESULT_TREE).focus()
    for _ in range(30):  # To the top: the cursor went to the file that was locked.
        page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")


def _decide_by_suggestion(page, db_path: str) -> None:
    """Steps 1 and 2: open the view, Enter, and Enter held down."""
    _open_from_list(page)
    expect(page.get_by_test_id(DECIDE_KEYS_PANEL)).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_KEYS_PANEL)).to_have_count(0)
    _wait_for_group(page, 1)
    assert _stored(db_path, 1) == {"a0.jpg": _OPEN, "a1.jpg": _OPEN}, "the panel's Enter must save nothing"
    expect(page.get_by_test_id(DECIDE_LEFT)).to_have_text("6 left to look at")

    with page.expect_response(lambda r: "/api/action/decide-group" in r.url):
        page.keyboard.down("Enter")
    for _ in range(12):  # The browser marks these as repeats, as for a held key.
        page.wait_for_timeout(60)
        page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    _wait_for_group(page, 2)
    assert _stored(db_path, 1) == {"a0.jpg": _KEEP, "a1.jpg": _DELETE}
    assert set(_stored(db_path, 2).values()) == {_OPEN}, "a held Enter decided a second group"
    expect(page.get_by_test_id(DECIDE_LEFT)).to_have_text("5 left to look at")


def _change_undo_reopen(page, db_path: str) -> None:
    """Step 3, on group 2."""
    page.keyboard.press("2")
    expect(page.get_by_test_id(DECIDE_ENTER)).to_contain_text("Keep 2 files, mark 1 for delete")
    _press(page, "Enter")
    decided = _stored(db_path, 2)
    assert [state[0] for state in decided.values()] == ["", "", "delete"], decided
    _wait_for_group(page, 3)

    _press(page, "u", "/api/")
    _wait_for_group(page, 2)
    expect(page.get_by_test_id(decide_band_testid(2))).to_have_attribute("data-mark", "keep")
    assert set(_stored(db_path, 2).values()) == {_OPEN}, "U must take everything back"
    expect(page.get_by_test_id(DECIDE_LEFT)).to_have_text("5 left to look at")

    _press(page, "Enter")
    _wait_for_group(page, 3)
    page.keyboard.press("p")
    _wait_for_group(page, 2)
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text("You decided this group before.")
    expect(page.get_by_test_id(DECIDE_ENTER)).to_contain_text("Leave as it is")
    page.keyboard.press("Enter")
    _wait_for_group(page, 3)
    assert _stored(db_path, 2) == decided


def _live_photos(page, db_path: str) -> None:
    """Step 4, on groups 3 and 4."""
    page.keyboard.press("Shift+Digit2")
    _press(page, "Enter")
    stored = _stored(db_path, 3)
    print(f"probe_status: s84 two Live Photos, the second kept = {stored}")
    assert [stored[name][0] for name in _GROUPS[3]] == ["delete", "delete", "", ""], stored
    _wait_for_group(page, 4)

    _press(page, "Enter")
    stored = _stored(db_path, 4)
    print(f"probe_status: s84 the clip of a kept photo is with the other copy = {stored}")
    assert [stored[name][0] for name in _GROUPS[4]] == ["", "delete", ""], stored
    _wait_for_group(page, 5)


def _locked_file(page, db_path: str) -> None:
    """Step 5, on group 5."""
    before = _stored(db_path, 5)
    assert before["e1.jpg"] == ("", 1, 0)
    page.keyboard.press("Shift+Digit1")
    for answer in ("Escape", "Enter"):
        page.keyboard.press("Enter")
        expect(page.get_by_test_id(LOCK_CONFIRM_DIALOG)).to_be_visible()
        assert _stored(db_path, 5) == before, "written before the answer"
        if answer == "Escape":
            page.keyboard.press("Escape")
            expect(page.get_by_test_id(LOCK_CONFIRM_DIALOG)).to_have_count(0)
            _wait_for_group(page, 5)
            assert _stored(db_path, 5) == before, "Esc must write nothing"
        else:
            page.get_by_test_id(LOCK_CONFIRM_BTN_UNLOCKED_ONLY).focus()
            _press(page, "Enter")
    assert _stored(db_path, 5) == {"e0.jpg": _KEEP, "e1.jpg": _KEEP, "e2.jpg": _DELETE}
    _wait_for_group(page, 6)


def _keep_none(page, db_path: str) -> None:
    """Steps 6 and 7, on group 6."""
    page.keyboard.press("1")
    page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_ENTER)).to_contain_text("Press Enter again: keep none, mark all 2")
    page.wait_for_timeout(400)
    assert set(_stored(db_path, 6).values()) == {_OPEN}, "one Enter must not mark the whole group"
    _press(page, "Enter")
    assert set(_stored(db_path, 6).values()) == {_DELETE}

    expect(page.get_by_test_id(DECIDE_SUMMARY)).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_SUMMARY)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(DECIDE_VIEW)).to_have_count(0)
    expect(page.get_by_test_id(MAIN_RESULT_TREE)).to_be_focused()
    expect(page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)).to_have_text("⚑ Needs your look · 0")
    expect(page.get_by_test_id(MAIN_STATUS_HANDLED)).to_have_text("✓ Handled · 6")


def run(*, base_url: str) -> None:
    """Decide six groups by keys and read the list file after each."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s84_")
    db_path = os.path.join(tmpdir, "manifest.db")
    folder = Path(tmpdir) / "pictures"
    folder.mkdir()
    _make_list(folder, db_path)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 720})
            # Another run may have seen the panel; this one starts as a new user.
            page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": False}})
            page.goto("/")
            open_manifest_via_picker(page, db_path, timeout=30_000)
            _decide_by_suggestion(page, db_path)
            _change_undo_reopen(page, db_path)
            _live_photos(page, db_path)
            _locked_file(page, db_path)
            _keep_none(page, db_path)
            settings = page.request.get("/api/settings").json()
            assert settings["ui.decide_view.keys_seen"] is True, "the panel would open again"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
