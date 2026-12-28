"""Web scenario s87 — the list in another way of grouping, without a scan.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
live run settles is that the list stands still under the user's eyes while its groups
change, that the way is kept in the list file, and that the strip has room for the button.

Fixture: a list file written here. Eight bursts of five photos (two pairs of look-alikes
and one photo like no other), then thirty pairs.

  1. The button names the way in use; the panel says how many groups each way leaves.
  2. "Look-alikes" splits the bursts at once. The photo the user stood at is still under
     the cursor, at the same height, and no mark has changed in the file.
  3. A marked photo that is in no group now is named in the message and counted in the strip.
  4. Undo brings the groups of before back, again at the same height.
  5. After a reload the list opens in the way that was chosen last.
  6. The strip has room for everything it shows in windows of 1280, 1024 and 800 pixels.
  7. A list of one burst: its two pairs are decided one by one in the stricter way. The page
     without a group says that this is enough, and offers to compare the whole burst. Undo
     leads back to the page, which says the last decision again. Enter in the burst keeps the
     mark of the first round.
  8. A decision for the whole burst, in the list and in the view, and then the stricter way:
     the message names no group, and Undo brings back every mark, lock and answer in the file,
     also of the photo that is in no group now. The message can be read in windows of 560 and
     420 pixels.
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

from infrastructure.list_settings import LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS, read_grouping
from qa.web._invariants import open_manifest_via_picker, set_row_decision
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    DECIDE_ENTER,
    DECIDE_MESSAGE,
    DECIDE_SUMMARY,
    DECIDE_SUMMARY_GO_ON,
    DECIDE_UNDO,
    DECIDE_VIEW,
    MAIN_BULK_VERB_KEEP,
    MAIN_GO_ON,
    MAIN_GROUPING_BUTTON,
    MAIN_GROUPING_LOOK_ALIKES,
    MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS,
    MAIN_GROUPING_PANEL,
    MAIN_RESULT_TREE,
    MAIN_STATUS_DELETE_COUNT,
    MAIN_STATUS_NEEDS_LOOK,
    MAIN_STATUS_STRIP,
    MAIN_TOAST,
    MAIN_TOAST_GROUPING_UNDO,
    MAIN_TOAST_UNDO,
    group_keep_best_testid,
    row_decision_testid,
    row_file_testid,
    row_group_testid,
)
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

_BURSTS, _PAIRS = 8, 30
_CURSOR = "[data-cursor]"
_GO_ON = "Go on with look-alikes and bursts: 1 new group of similar photos"


def _row(path: Path, group: str, picture: str | None, is_copy: bool, taken: str) -> ManifestRow:
    return ManifestRow(
        source_path=str(path),
        source_label="A",
        action="REVIEW_DUPLICATE" if is_copy else "",
        source_hash=path.name,
        phash=None,
        hamming_distance=2 if is_copy else None,
        duplicate_of=None,
        reason="near-duplicate (hamming=2)" if is_copy else "",
        file_size_bytes=path.stat().st_size,
        shot_date=taken,
        mtime=taken,
        group_id=group,
        content_group_id=picture,
        pixel_width=320,
        pixel_height=240,
        score=0.4 if is_copy else 0.9,
        match_confidence="medium" if is_copy else None,
        similarity=96 if is_copy else 100,
    )


def _make_list(folder: Path, db_path: str, bursts: int = _BURSTS, pairs: int = _PAIRS) -> None:
    files: list[tuple[str, str, str | None, str]] = []
    for burst in range(1, bursts + 1):
        group = f"a{burst:02d}"
        for name in ("p1", "p1b", "p2", "p2b", "p3"):
            files.append((f"{group}_{name}.jpg", group, f"{group}_{name[:2]}", f"2026-04-{burst:02d}T10:00:0{name[1]}"))
    for pair in range(1, pairs + 1):
        group = f"b{pair:02d}"
        files += [(f"{group}_{name}.jpg", group, None, f"2026-05-{pair:02d}T10:00:00") for name in ("p1", "p1b")]
    rows = []
    for number, (name, group, picture, taken) in enumerate(files):
        path = folder / name
        Image.new("RGB", (320, 240), (number * 2, 255 - number * 2, 120)).save(path, "JPEG")
        rows.append(_row(path, group, picture, name.endswith("b.jpg"), taken))
    write_manifest(rows, Path(db_path))


def _saved(db_path: str) -> tuple[str, list[str]]:
    """The way of grouping in the file, and the files marked for delete."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        marked = conn.execute(
            "SELECT source_path FROM migration_manifest WHERE user_decision = 'delete'"
        ).fetchall()
        return read_grouping(conn), sorted(Path(path).name for (path,) in marked)


def _place(page, name: str) -> float:
    """How far from the top of the window the cursor's row is; it must be the row of `name`."""
    cursor = page.locator(_CURSOR)
    expect(cursor).to_contain_text(name)
    box = cursor.bounding_box()
    assert box is not None
    return box["y"]


def _choose(page, way_testid: str) -> None:
    page.get_by_test_id(MAIN_GROUPING_BUTTON).click()
    panel = page.get_by_test_id(MAIN_GROUPING_PANEL)
    expect(panel).to_be_visible()
    with page.expect_response(lambda r: "/api/grouping" in r.url and r.request.method == "POST"):
        page.get_by_test_id(way_testid).click()
    expect(panel).to_have_count(0)


def _there_and_back(page, db_path: str) -> None:
    """Steps 1 to 4."""
    button = page.get_by_test_id(MAIN_GROUPING_BUTTON)
    expect(button).to_contain_text("Grouping: look-alikes and bursts")
    set_row_decision(page, row_decision_testid("1", "a01_p3.jpg"), "Delete")

    # A photo in the middle of the list, below all the bursts.
    page.get_by_test_id(row_file_testid("1", "a01_p3.jpg")).click(position={"x": 200, "y": 20})
    wanted = page.get_by_test_id(row_file_testid("14", "b06_p1b.jpg"))
    page.mouse.move(400, 400)
    for _ in range(80):
        if wanted.count():
            break
        page.mouse.wheel(0, 300)
        page.wait_for_timeout(30)
    wanted.click(position={"x": 200, "y": 20})
    page.wait_for_timeout(200)
    before = _place(page, "b06_p1b.jpg")

    button.click()
    left = {
        way: page.get_by_test_id(way)
        for way in (MAIN_GROUPING_LOOK_ALIKES, MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS)
    }
    total = {MAIN_GROUPING_LOOK_ALIKES: 2 * _BURSTS + _PAIRS, MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS: _BURSTS + _PAIRS}
    for way, row in left.items():
        expect(row).to_have_attribute("data-left", str(total[way]))
    page.keyboard.press("Escape")

    _choose(page, MAIN_GROUPING_LOOK_ALIKES)
    expect(page.get_by_test_id(MAIN_TOAST)).to_contain_text(
        "Now grouping look-alikes. No mark changed: still 1 file to delete, 1 not in this list."
    )
    expect(page.get_by_test_id(MAIN_STATUS_DELETE_COUNT)).to_contain_text("not in this list")
    after = _place(page, "b06_p1b.jpg")
    expect(page.get_by_test_id(row_file_testid(str(2 * _BURSTS + 6), "b06_p1b.jpg"))).to_be_visible()
    print(f"probe_status: s87 cursor row at {before} -> {after}, saved = {_saved(db_path)}")
    assert abs(after - before) <= 2, "the row under the cursor must not move"
    assert _saved(db_path) == (LOOK_ALIKES, ["a01_p3.jpg"])

    with page.expect_response(lambda r: "/api/grouping" in r.url and r.request.method == "POST"):
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    expect(page.get_by_test_id(MAIN_TOAST)).to_contain_text("Grouping look-alikes and bursts again")
    back = _place(page, "b06_p1b.jpg")
    assert abs(back - before) <= 2, f"the row under the cursor must not move: {before} -> {back}"
    assert _saved(db_path) == (LOOK_ALIKES_AND_BURSTS, ["a01_p3.jpg"])


def _kept_with_the_list(page, db_path: str) -> None:
    """Step 5."""
    _choose(page, MAIN_GROUPING_LOOK_ALIKES)
    page.reload()
    if page.get_by_test_id(MAIN_GROUPING_BUTTON).count() == 0:
        open_manifest_via_picker(page, db_path, timeout=30_000)
    expect(page.get_by_test_id(MAIN_GROUPING_BUTTON)).to_have_text("Grouping: look-alikes ▴")
    expect(page.get_by_test_id(row_group_testid("1"))).to_contain_text("2 files")


def _room_in_the_strip(page) -> None:
    """Step 6, with the longer name."""
    _choose(page, MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS)
    strip = page.get_by_test_id(MAIN_STATUS_STRIP)
    for width in (1280, 1024, 800):
        page.set_viewport_size({"width": width, "height": 800})
        page.wait_for_timeout(150)
        too_wide = strip.evaluate("(el) => el.scrollWidth - el.clientWidth")
        print(f"probe_status: s87 strip at {width}: too wide by {too_wide}")
        assert too_wide <= 0, f"the strip is cut off at {width} pixels"


def _decide_group(page, group: int, *keys: str) -> None:
    """Look at this group in the view, press the keys, and wait until the last one is saved."""
    view = page.get_by_test_id(DECIDE_VIEW)
    expect(view).to_have_attribute("data-group", str(group))
    expect(view.locator('[data-ready="true"]')).to_be_visible(timeout=15_000)
    page.wait_for_timeout(500)
    for key in keys[:-1]:
        page.keyboard.press(key)
    with page.expect_response(lambda r: "/api/action/decide-group" in r.url) as answer:
        page.keyboard.press(keys[-1])
    assert answer.value.ok, answer.value.text()


def _press_go_on(page, testid: str) -> None:
    with page.expect_response(lambda r: "/api/grouping" in r.url and r.request.method == "POST"):
        page.get_by_test_id(testid).click()


def _go_on(page, db_path: str) -> None:
    """Step 7."""
    page.reload()
    open_manifest_via_picker(page, db_path, timeout=30_000)
    _choose(page, MAIN_GROUPING_LOOK_ALIKES)
    page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK).click()
    _open_view(page)
    _decide_group(page, 1, "2", "Enter")  # Without the second picture.
    _decide_group(page, 2, "a")
    marked = _saved(db_path)
    assert marked == (LOOK_ALIKES, ["a01_p1b.jpg"]), marked

    expect(page.get_by_test_id(DECIDE_SUMMARY)).to_be_visible()
    expect(page.get_by_test_id(DECIDE_SUMMARY_GO_ON)).to_have_text(_GO_ON)
    page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_SUMMARY)).to_be_visible()

    # The whole burst opens at once, with the mark of the first round. Undo leads back.
    _press_go_on(page, DECIDE_SUMMARY_GO_ON)
    _expect_burst(page)
    with page.expect_response(lambda r: "/api/grouping" in r.url and r.request.method == "POST"):
        page.keyboard.press("u")
    expect(page.get_by_test_id(DECIDE_SUMMARY_GO_ON)).to_have_text(_GO_ON)
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text(
        "Your last decision: all 2 files kept."
    )
    assert _saved(db_path) == marked

    # The empty list behind the view offers the same.
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(MAIN_GO_ON)).to_have_text(_GO_ON)
    _press_go_on(page, MAIN_GO_ON)
    _expect_burst(page)
    _decide_group(page, 1, "Enter")
    print(f"probe_status: s87 went on to compare, saved = {_saved(db_path)}")
    assert _saved(db_path) == (LOOK_ALIKES_AND_BURSTS, marked[1])


def _expect_burst(page) -> None:
    expect(page.get_by_test_id(DECIDE_VIEW)).to_have_attribute("data-group", "1")
    expect(page.get_by_test_id(DECIDE_MESSAGE)).to_contain_text("Nothing to do here.")
    expect(page.get_by_test_id(DECIDE_ENTER)).to_contain_text("Done, as marked")


def _all_saved(db_path: str) -> list[tuple[str, str, int, int]]:
    """Mark, lock and answer of every file."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, user_decision, is_locked, group_handled FROM migration_manifest"
        ).fetchall()
    return sorted((Path(path).name, mark or "", lock, done) for path, mark, lock, done in rows)


def _undo_in_the_other_way(page, db_path: str) -> None:
    """Step 8."""
    page.reload()
    open_manifest_via_picker(page, db_path, timeout=30_000)
    set_row_decision(page, row_decision_testid("1", "a01_p3.jpg"), "Delete")
    before = _all_saved(db_path)

    # In the list. Keep best locks the best photo and leaves the mark.
    left = "Now grouping look-alikes. 1 file to delete, 1 not in this list.·Undo"
    _undo_in_the_list(
        page,
        db_path,
        group_keep_best_testid("1"),
        "Your last decision: 1 of 5 files marked for delete.",
        "No mark changed: still 1 file to delete, 1 not in this list.",
        left,
    )
    # The toolbar takes the mark away, of a photo that is in no group after the change.
    page.get_by_test_id(row_file_testid("1", "a01_p3.jpg")).click(position={"x": 200, "y": 20})
    _undo_in_the_list(
        page,
        db_path,
        MAIN_BULK_VERB_KEEP,
        "1 file set to Keep",
        "No mark changed.",
        f"Undone: your last decision is taken back{left}",
    )

    # In the view, which offers it without a time limit. The marked photo is kept, so it is in
    # no group of the stricter way.
    _open_view(page)
    _decide_group(page, 1, "a")
    page.keyboard.press("Escape")
    _choose(page, MAIN_GROUPING_LOOK_ALIKES)
    _open_view(page)
    message = page.get_by_test_id(DECIDE_MESSAGE)
    expect(message).to_have_text("You decided this group before.")
    expect(page.get_by_test_id(DECIDE_UNDO)).to_be_enabled()
    with page.expect_response(lambda r: "/api/decision" in r.url) as answer:
        page.keyboard.press("u")
    assert answer.value.ok, answer.value.text()
    expect(message).to_have_text(
        "Undone. The files of your last decision are as they were before."
    )
    expect(page.get_by_test_id(DECIDE_VIEW)).to_have_attribute("data-group", "1")
    after = _all_saved(db_path)
    print(f"probe_status: s87 undone in the view, saved = {after}")
    assert after == before


def _undo_in_the_list(
    page, db_path: str, button: str, decided: str, regrouped: str, undone: str
) -> None:
    """Press the button, change the way, Undo, and go back to the wider way."""
    before = _all_saved(db_path)
    with page.expect_response(lambda r: r.request.method in ("POST", "PATCH")) as answer:
        page.get_by_test_id(button).click()
    assert answer.value.ok, answer.value.text()
    assert _all_saved(db_path) != before
    _choose(page, MAIN_GROUPING_LOOK_ALIKES)
    # Both sentences are up, and each has its own Undo.
    toast = page.get_by_test_id(MAIN_TOAST)
    expect(toast).to_have_text(f"{decided}·UndoNow grouping look-alikes. {regrouped}·Undo")
    expect(page.get_by_test_id(MAIN_TOAST_GROUPING_UNDO)).to_be_visible()
    _nothing_cut_off(page, toast)
    with page.expect_response(lambda r: "/api/decision" in r.url) as answer:
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    assert answer.value.ok, answer.value.text()
    # The change of grouping is still there to take back, with the marks of now.
    expect(toast).to_have_text(undone)
    after = _all_saved(db_path)
    print(f"probe_status: s87 undone in the list, saved = {after}")
    assert after == before
    _choose(page, MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS)


def _nothing_cut_off(page, toast) -> None:
    """Both sentences and both buttons can be read in a narrow window."""
    toast.hover()  # Its time stands still.
    for width in (560, 420):
        page.set_viewport_size({"width": width, "height": 800})
        page.wait_for_timeout(100)
        cut = toast.evaluate(
            "(box) => [...box.querySelectorAll('span, button')]"
            ".filter((el) => el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0"
            " || el.getBoundingClientRect().right > window.innerWidth"
            " || el.getBoundingClientRect().right > box.getBoundingClientRect().right)"
            ".map((el) => el.textContent)"
        )
        print(f"probe_status: s87 message at {width}: cut off {cut}")
        assert not cut, f"cut off at {width} pixels: {cut}"
    page.set_viewport_size({"width": 1280, "height": 800})
    toast.hover()


def _open_view(page) -> None:
    page.get_by_test_id(MAIN_RESULT_TREE).focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.get_by_test_id(DECIDE_VIEW)).to_be_visible()


def run(*, base_url: str) -> None:
    """Go to the stricter way and back, and look where the list stands."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s87_")
    db_path = os.path.join(tmpdir, "manifest.db")
    _make_list(Path(tmpdir), db_path)
    burst_path = os.path.join(tmpdir, "one_burst.db")
    _make_list(Path(tmpdir), burst_path, bursts=1, pairs=0)
    undo_path = os.path.join(tmpdir, "undo.db")
    _make_list(Path(tmpdir), undo_path, bursts=1, pairs=0)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": True}})
            page.goto("/")
            open_manifest_via_picker(page, db_path, timeout=30_000)
            _there_and_back(page, db_path)
            _kept_with_the_list(page, db_path)
            _room_in_the_strip(page)
            page.set_viewport_size({"width": 1280, "height": 800})
            _go_on(page, burst_path)
            _undo_in_the_other_way(page, undo_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
