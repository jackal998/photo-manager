"""Web scenario s93 — the groups that free the most come first, and the rest is done in one step.

WEB-ONLY. What only a live run settles: the button in the status strip opens the largest
group whatever the order of the list is, one click decides all groups that are left in the
list file and marks nothing, and the top bar still fits beside the new texts.

Fixture: a list file with six groups, written here, the largest in the middle. One file of
group 5 is marked for delete already.

  1. **Decide one by one** opens group 3, the largest, and says how much it can free. Enter
     saves it and the next largest opens.
  2. In windows of 1440, 1280, 1024 and 960 px nothing of the top bar is cut off, also with
     the wider letters another computer may have.
  3. **Leave the rest as is**: the groups are decided, no mark is added, and the one from
     before stays.
  4. Back in the list and in again: Undo is still there, and opens them all again.
"""
from __future__ import annotations

import os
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
    DECIDE_FREED,
    DECIDE_KEEP_REST,
    DECIDE_LEFT,
    DECIDE_MESSAGE,
    DECIDE_MESSAGE_UNDO,
    DECIDE_SUMMARY,
    DECIDE_VIEW,
    MAIN_STATUS_DECIDE,
)
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

# Group number -> the size of each of its two files in MB. The pictures themselves are small.
_SIZES = {1: 2, 2: 40, 3: 900, 4: 7, 5: 1, 6: 300}
_MARKED = "5b.jpg"
_WIDTHS = (1440, 1280, 1024, 960)
_LONGEST = (
    "Files have left this group, so its best copy is being worked out again. Nothing was marked. "
    "Press Enter again in a moment, or choose the files yourself."
)
# What is cut off at the edge of the top bar or of one of its three parts.
_CUT_OFF = """view => [view.firstElementChild, ...view.firstElementChild.children]
    .filter(part => part.scrollWidth > part.clientWidth + 1)
    .map(part => part.textContent)"""


def _picture(path: Path, group: int, width: int) -> None:
    image = Image.new("RGB", (width, width * 3 // 4), (40 * group, 120, 220 - 30 * group))
    ImageDraw.Draw(image).ellipse([width // 4, width // 8, width * 3 // 4, width * 5 // 8], fill=(250, 240, 200))
    image.save(path, "JPEG")


def _make_list(folder: Path, db_path: str) -> None:
    rows = []
    for group, size in _SIZES.items():
        for place, letter in enumerate("ab"):
            path, width = folder / f"{group}{letter}.jpg", 800 - 200 * place
            _picture(path, group, width)
            rows.append(ManifestRow(
                source_path=str(path), source_label="A", action="REVIEW_DUPLICATE" if place else "",
                source_hash=path.name, phash=None, hamming_distance=2 if place else None, duplicate_of=None,
                reason=SMALLER_COPY_REASON, file_size_bytes=size * 1024 * 1024 - place,
                shot_date=f"2026-03-0{group}T10:00:00", mtime=f"2026-03-0{group}T10:00:00",
                group_id=f"group-{group}", pixel_width=width, pixel_height=width * 3 // 4,
                score=0.9 - place / 10, match_confidence="medium" if place else None,
                similarity=96 if place else 100,
            ))
    write_manifest(rows, Path(db_path))


def _stored(db_path: str) -> tuple[list[str], list[int]]:
    """The names of the marked files, and the numbers of the decided groups."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, user_decision, group_handled FROM migration_manifest ORDER BY 1"
        ).fetchall()
    names = [(Path(path).name, decision, handled) for path, decision, handled in rows]
    marked = [name for name, decision, _ in names if decision == "delete"]
    return marked, sorted({int(name[0]) for name, _, handled in names if handled})


def _wait_for_group(page, group: int, size: str) -> None:
    expect(page.get_by_test_id(DECIDE_VIEW)).to_have_attribute("data-group", str(group))
    expect(page.get_by_test_id(DECIDE_FREED)).to_contain_text(size)
    expect(page.locator(f'[data-testid="{DECIDE_VIEW}"] [data-ready="true"]')).to_be_visible(timeout=15_000)
    page.wait_for_timeout(400)  # Enter waits until the pictures were visible for 0.3 s.


def _nothing_is_cut_off(page, when: str) -> None:
    for letters in ("0px", "0.6px"):
        page.evaluate("letters => document.body.style.letterSpacing = letters", letters)
        for width in _WIDTHS:
            page.set_viewport_size({"width": width, "height": 720})
            page.wait_for_timeout(150)
            cut_off = page.get_by_test_id(DECIDE_VIEW).evaluate(_CUT_OFF)
            print(f"probe_status: s93 {when} at {width}, letters +{letters}: cut off {cut_off}")
            assert cut_off == [], f"{when}, {width} px wide, letters +{letters}: {cut_off}"
    page.evaluate("document.body.style.letterSpacing = ''")
    page.set_viewport_size({"width": 1280, "height": 720})


def run(*, base_url: str) -> None:
    """Decide the largest group, leave the others as they are in one step, and take that back."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s93_")
    db_path = os.path.join(tmpdir, "manifest.db")
    folder = Path(tmpdir) / "pictures"
    folder.mkdir()
    _make_list(folder, db_path)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 720})
            page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": True}})
            answer = page.request.patch("/api/decision", data={
                "manifest_path": db_path,
                "decisions": [{"file_path": str(folder / _MARKED), "decision": "delete"}],
            })
            assert answer.ok, answer.text()
            page.goto("/")
            open_manifest_via_picker(page, db_path, timeout=30_000)
            page.get_by_test_id(MAIN_STATUS_DECIDE).click()
            _wait_for_group(page, 3, "900")
            _nothing_is_cut_off(page, "at the start")
            with page.expect_response(lambda r: "/api/action/decide-group" in r.url):
                page.keyboard.press("Enter")
            _wait_for_group(page, 6, "300")
            _nothing_is_cut_off(page, "after a decision")
            assert _stored(db_path) == (["3b.jpg", _MARKED], [3])

            with page.expect_response(lambda r: "/api/action/decide-groups" in r.url) as answer:
                page.get_by_test_id(DECIDE_KEEP_REST).click()
            assert answer.value.ok, answer.value.text()
            expect(page.get_by_test_id(DECIDE_SUMMARY)).to_be_visible()
            _nothing_is_cut_off(page, "with the rest done")
            stored = _stored(db_path)
            print(f"probe_status: s93 the rest done = {stored}")
            assert stored == (["3b.jpg", _MARKED], [1, 2, 3, 4, 5, 6])

            page.keyboard.press("Escape")
            page.get_by_test_id(MAIN_STATUS_DECIDE).click()
            with page.expect_response(lambda r: "/api/decision" in r.url and r.request.method == "PATCH"):
                page.get_by_test_id(DECIDE_MESSAGE_UNDO).click()
            _wait_for_group(page, 6, "300")
            expect(page.get_by_test_id(DECIDE_LEFT)).to_have_text("5 left to look at")
            expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text("The 5 groups are open again")
            assert _stored(db_path) == (["3b.jpg", _MARKED], [3])
            _nothing_is_cut_off(page, "with all open again")
            # The longest message comes when files have left the group on the screen.
            page.get_by_test_id(DECIDE_MESSAGE).locator("span").first.evaluate(
                "(words, text) => { words.textContent = text; }", _LONGEST
            )
            _nothing_is_cut_off(page, "with the longest message")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
