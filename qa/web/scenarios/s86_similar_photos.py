"""Web scenario s86 — photos of different moments have a list of their own.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
live run settles is that the state the server works out reaches the switches, the header
and "Decide one by one", and that nothing in this list writes a delete mark (R-REVIEW-10).

Fixture: a list file with four groups, written here, each of two photos the scan was not
sure about.

  1. Group 1 has a photo without a date: it needs a look. Groups 2 to 4 hold photos of
     different moments: "Similar photos" counts them, "Needs your look" does not.
  2. "Similar photos" shows them with the line that nothing has to be done. Their headers
     offer "Keep all" and no "Keep best".
  3. A photo marked by hand stays where it is; "Keep all, unmark 1" takes the mark back
     and the group is handled. Undo brings both back.
  4. "Decide one by one" from here goes through these groups only, and marks nothing.
  5. With the switch off it opens the one group that needs a look.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect

from qa.web._invariants import open_manifest_via_picker, set_row_decision
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    DECIDE_GROUP,
    DECIDE_LEFT,
    DECIDE_MESSAGE,
    DECIDE_SUMMARY,
    DECIDE_VIEW,
    MAIN_SIMILAR_NOTE,
    MAIN_STATUS_DECIDE,
    MAIN_STATUS_NEEDS_LOOK,
    MAIN_STATUS_SIMILAR,
    MAIN_TOAST_UNDO,
    group_done_testid,
    group_keep_best_testid,
    group_similar_testid,
    group_unmark_testid,
    row_decision_testid,
    row_group_testid,
)
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

# The second photo of each group; None: nobody knows when it was taken.
_TAKEN = {1: None, 2: "2026-04-02T10:00:07", 3: "2026-04-03T10:00:09", 4: "2026-05-04T10:00:01"}


def _make_list(folder: Path, db_path: str) -> None:
    rows = []
    for group, second in _TAKEN.items():
        for number, taken in enumerate((f"2026-04-0{group}T10:00:00", second)):
            path = folder / f"g{group}_{number}.jpg"
            Image.new("RGB", (640, 480), (50 * group, 90 * number, 120)).save(path, "JPEG")
            rows.append(
                ManifestRow(
                    source_path=str(path),
                    source_label="A",
                    action="REVIEW_DUPLICATE" if number else "",
                    source_hash=path.name,
                    phash=None,
                    hamming_distance=2 if number else None,
                    duplicate_of=None,
                    reason="near-duplicate (hamming=2)" if number else "",
                    file_size_bytes=path.stat().st_size,
                    shot_date=taken,
                    mtime=f"2026-04-0{group}T10:00:00",
                    group_id=f"group-{group}",
                    pixel_width=640,
                    pixel_height=480,
                    score=0.9 - number / 10,
                    match_confidence="medium" if number else None,
                    similarity=96 if number else 100,
                )
            )
    write_manifest(rows, Path(db_path))


def _saved(db_path: str) -> tuple[list[str], list[str]]:
    """The files marked for delete, and the groups that are handled."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, group_id, user_decision, group_handled FROM migration_manifest"
        ).fetchall()
    marked = sorted(Path(path).name for path, _, mark, _ in rows if mark == "delete")
    return marked, sorted({group for _, group, _, handled in rows if handled})


def _decided(page):
    return page.expect_response(lambda r: "/api/action/decide-group" in r.url)


def _the_list(page, db_path: str) -> None:
    """Steps 1 to 3."""
    expect(page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)).to_contain_text("1")
    similar = page.get_by_test_id(MAIN_STATUS_SIMILAR)
    expect(similar).to_contain_text("3")
    print(f"probe_status: s86 switches = {similar.inner_text()!r}")
    similar.click()
    expect(page.get_by_test_id(MAIN_SIMILAR_NOTE)).to_contain_text("Nothing to do here")
    expect(page.get_by_test_id(row_group_testid("1"))).to_have_count(0)
    for group in ("2", "3", "4"):
        expect(page.get_by_test_id(group_similar_testid(group))).to_be_visible()
        expect(page.get_by_test_id(group_keep_best_testid(group))).to_have_count(0)
        expect(page.get_by_test_id(group_done_testid(group))).to_have_text("Keep all")
    expect(page.get_by_test_id(row_group_testid("2"))).to_contain_text("10:00:00 to 10:00:07")

    set_row_decision(page, row_decision_testid("2", "g2_1.jpg"), "Delete")
    expect(similar).to_contain_text("3")
    with _decided(page):
        page.get_by_test_id(group_unmark_testid("2")).click()
    print(f"probe_status: s86 after 'Keep all, unmark 1' = {_saved(db_path)}")
    assert _saved(db_path) == ([], ["group-2"])
    expect(similar).to_contain_text("2")
    with page.expect_response(lambda r: "/api/decision" in r.url):
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    assert _saved(db_path) == (["g2_1.jpg"], []), "Undo must bring back the mark"
    set_row_decision(page, row_decision_testid("2", "g2_1.jpg"), "Keep")


def _one_by_one(page, db_path: str) -> None:
    """Steps 4 and 5."""
    page.get_by_test_id(MAIN_STATUS_DECIDE).click()
    view = page.get_by_test_id(DECIDE_VIEW)
    expect(view).to_be_visible()
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text("Nothing has to be done here")
    seen = []
    for left in (3, 2, 1):
        expect(page.get_by_test_id(DECIDE_LEFT)).to_contain_text(str(left))
        expect(view.locator("[data-ready=true]")).to_be_visible()
        page.wait_for_timeout(400)  # Enter waits until the pictures were visible for 0.3 s.
        seen.append(page.get_by_test_id(DECIDE_GROUP).inner_text())
        with _decided(page):
            page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_SUMMARY)).to_contain_text("No group of similar photos is left")
    print(f"probe_status: s86 round of similar photos = {seen}, saved = {_saved(db_path)}")
    assert sorted(seen) == ["Group 2", "Group 3", "Group 4"]
    assert _saved(db_path) == ([], ["group-2", "group-3", "group-4"])

    page.keyboard.press("Escape")
    page.get_by_test_id(MAIN_STATUS_SIMILAR).click()
    page.get_by_test_id(MAIN_STATUS_DECIDE).click()
    expect(page.get_by_test_id(DECIDE_GROUP)).to_have_text("Group 1")


def run(*, base_url: str) -> None:
    """Look at the similar photos, keep them, and go on with the real question."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s86_")
    db_path = os.path.join(tmpdir, "manifest.db")
    _make_list(Path(tmpdir), db_path)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            # The panel with the keys opens by itself once; s84 covers it.
            page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": True}})
            page.goto("/")
            open_manifest_via_picker(page, db_path, timeout=30_000)
            _the_list(page, db_path)
            _one_by_one(page, db_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
