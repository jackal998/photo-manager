"""Web scenario s90 — a scan finds out that two photos are two presses of the shutter.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a live
run settles is that the last step of a real scan reaches the switches of the window, and
that a second scan reads the kept answers from the app's own folder (R-REVIEW-14).

Fixture: two pairs of made-up photos (qa/web/_two_shots.py); of each pair, only the first
photo has a date.

  1. Between the first pair the camera moved, so what is in front lies elsewhere: the group
     is under "Similar photos" and asks nothing.
  2. The second pair is one photo and a brighter edit of it: that group needs a look.
  3. No file is marked, although the scan marks copies for delete.
  4. The same folder scanned again gives the same two groups.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageEnhance
from playwright.sync_api import expect

from qa.web._invariants import (
    add_scan_source,
    open_scan_dialog,
    set_output_path,
    start_scan,
    wait_manifest_loaded,
)
from qa.web._pw import PWContext
from qa.web._two_shots import scene
from qa.web.testid_constants import (
    MAIN_SIMILAR_NOTE,
    MAIN_STATUS_NEEDS_LOOK,
    MAIN_STATUS_SIMILAR,
    SCAN_ADVANCED,
    SCAN_AGGRESSIVE_DELETE,
    SCAN_AUTO_SELECT,
)


def _write_photos(folder: Path) -> None:
    dated = Image.Exif()
    dated[0x8769] = {0x9003: "2026:04:01 10:00:00"}
    scene(seed=1).save(folder / "walk_1.jpg", quality=92, exif=dated)
    scene(seed=1, hand=4).save(folder / "walk_2.jpg", quality=90)
    scene(seed=2).save(folder / "room_1.jpg", quality=92, exif=dated)
    ImageEnhance.Brightness(scene(seed=2)).enhance(1.15).save(folder / "room_2.jpg", quality=85)


def _marks(db_path: Path) -> set[str]:
    with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
        return {mark for (mark,) in conn.execute("SELECT user_decision FROM migration_manifest")}


def _scan(page, photos: Path, db_path: Path) -> None:
    open_scan_dialog(page)
    add_scan_source(page, str(photos), idx=0)
    page.get_by_test_id(SCAN_ADVANCED).click()
    for box in (SCAN_AUTO_SELECT, SCAN_AGGRESSIVE_DELETE):
        page.get_by_test_id(box).set_checked(True)
    set_output_path(page, str(db_path))
    start_scan(page)
    print(f"probe_status: s90 {wait_manifest_loaded(page, timeout=60_000)!r}")


def _check(page, db_path: Path) -> None:
    similar = page.get_by_test_id(MAIN_STATUS_SIMILAR)
    expect(similar).to_contain_text("1")
    similar.click()
    expect(page.get_by_test_id(MAIN_SIMILAR_NOTE)).to_contain_text("Nothing to do here")
    expect(page.get_by_text("walk_2.jpg", exact=True).first).to_be_visible()
    expect(page.get_by_text("room_2.jpg", exact=True)).to_have_count(0)

    needs_look = page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)
    expect(needs_look).to_contain_text("1")
    needs_look.click()
    expect(page.get_by_text("room_2.jpg", exact=True).first).to_be_visible()
    expect(page.get_by_text("walk_2.jpg", exact=True)).to_have_count(0)
    print(f"probe_status: s90 marks = {_marks(db_path)}")
    assert _marks(db_path) == {""}, "Two shots, and an edit, are never marked by a scan"


def run(*, base_url: str) -> None:
    """Scan two pairs, look at both switches, and do it again."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s90_"))
    photos = tmpdir / "photos"
    photos.mkdir()
    _write_photos(photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            for number in (1, 2):
                page.goto("/")
                _scan(page, photos, tmpdir / f"list_{number}.db")
                _check(page, tmpdir / f"list_{number}.db")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
