"""Web scenario s85 — in the list, the clip of a Live Photo goes with its photo.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
live run settles is that a press on the photo alone reaches the clip in the list file,
in one request, and that Execute then leaves no clip behind (R-REVIEW-7). The marks are
read from the SQLite file after every press, not from the page.

Fixture: a list file with four groups, written here. It is not scanned, because the
files of a Live Photo are joined by an identifier that only a camera writes. The files
are made in a temp folder; Execute sends some of them to the recycle bin.

  1. The toolbar marks the photo of a Live Photo for delete: the clip is marked too, on
     the page and in the file, by one request, and the message counts two files. Undo
     takes both back.
  2. The Delete button of the row does the same, and its Keep button frees both.
     Then the marked clip is dropped from the review, its photo goes back to Keep, and the
     drop is undone: the clip comes back into the list without its delete mark.
     Then the marked photo is dropped from the review: it stays on the disk, so its clip
     loses its mark, the message says so, and the Undo marks both again.
  3. "Keep best · delete rest" marks the other Live Photo with its clip.
  4. A locked clip: the question names it. "Unlocked only" marks the photo alone.
  5. Execute while another program holds the marked photo of group 2 open: that photo
     stays, and so does its clip. The dialog lists the photo as not deleted and the
     clip as kept, and says why. Windows only: elsewhere an open file can be deleted, so
     nothing is held open there.
  6. Execute once more: the marked photos and clips are gone. The kept ones and the
     locked clip stay.
  7. A photo with its only clip, and a copy of the photo in another folder. The photo and
     the clip are marked, each by itself. Execute takes the photo and leaves the clip,
     because the copy stays. The dialog lists it as kept, and lists nothing as failed.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect

from qa.web._invariants import (
    await_execute,
    click_context_item,
    click_row,
    open_execute_dialog,
    open_manifest_via_picker,
    right_click_row,
    set_row_decision,
)
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    CTX_SET_ACTION_REMOVE,
    EXECUTE_BTN_EXECUTE,
    EXECUTE_DIALOG,
    EXECUTE_RESULT_FAILED,
    EXECUTE_RESULT_KEPT,
    LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
    LOCK_CONFIRM_DIALOG,
    MAIN_BULK_VERB_DELETE,
    MAIN_TOAST,
    MAIN_TOAST_UNDO,
    group_keep_best_testid,
    row_decision_option_testid,
    row_decision_testid,
    row_file_testid,
    row_lock_testid,
)
from core.services.auto_select import SMALLER_COPY_REASON
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

# Three groups of two Live Photos each: a0 with its clip is the best of group 1, and so on.
_GROUPS = {1: "a", 2: "b", 3: "c"}
# And group 4: d0 is a copy of the photo d1, in another folder and without a clip.
_COPY = "copies/d0.jpg"


def _files(group: int) -> list[tuple[str, int]]:
    """The files of a group, each with its number: 0 is the best."""
    if group == 4:
        return [(_COPY, 0), ("d1.jpg", 1), ("d1.mov", 1)]
    return [(f"{_GROUPS[group]}{number}{suffix}", number) for number in (0, 1) for suffix in (".jpg", ".mov")]


def _make_list(folder: Path, db_path: str) -> None:
    rows = []
    (folder / _COPY).parent.mkdir()
    for group in (*_GROUPS, 4):
        for name, number in _files(group):
            path = folder / name
            is_clip, is_best = path.suffix == ".mov", number == 0
            if is_clip:
                path.write_bytes(path.name.encode() * 512)  # Nothing plays it.
            else:
                Image.new("RGB", (640, 480), (60 * group, 90 * number, 120)).save(path, "JPEG")
            rows.append(
                ManifestRow(
                    source_path=str(path),
                    source_label="A",
                    action="" if is_best or is_clip else "REVIEW_DUPLICATE",
                    source_hash=path.name,
                    phash=None,
                    hamming_distance=None if is_best else 2,
                    duplicate_of=None,
                    reason="" if is_best or is_clip else SMALLER_COPY_REASON,  # so Keep best marks it
                    file_size_bytes=path.stat().st_size,
                    shot_date=f"2026-04-0{group}T10:00:00",
                    mtime=f"2026-04-0{group}T10:00:00",
                    group_id=f"group-{group}",
                    pixel_width=None if is_clip else 640,
                    pixel_height=None if is_clip else 480,
                    score=None if is_clip else 0.9 - number / 10,
                    match_confidence=None if is_best else "medium",
                    content_identifier="SHOT-D" if group == 4 else f"SHOT-{path.stem.upper()}",
                    similarity=None if is_clip else 100 if is_best else 96,
                )
            )
    write_manifest(rows, Path(db_path))


def _marked(db_path: str) -> list[str]:
    """The files that the list file holds as marked for delete."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path FROM migration_manifest WHERE user_decision = 'delete' AND outcome = ''"
        ).fetchall()
    return sorted(Path(path).name for (path,) in rows)


def _expect_mark(page, group: int, name: str, option: str) -> None:
    button = page.get_by_test_id(row_decision_option_testid(str(group), name, option))
    expect(button).to_have_attribute("aria-pressed", "true")


def _toolbar_and_undo(page, db_path: str, writes: list[str]) -> None:
    """Step 1, on group 1."""
    click_row(page, row_file_testid("1", "a1.jpg"))
    writes.clear()
    with page.expect_response(lambda r: "/api/decision" in r.url):
        page.get_by_test_id(MAIN_BULK_VERB_DELETE).click()
    print(f"probe_status: s85 toolbar Delete on a1.jpg = {_marked(db_path)} by {len(writes)} request(s)")
    assert _marked(db_path) == ["a1.jpg", "a1.mov"]
    assert len(writes) == 1, f"photo and clip went out in {len(writes)} requests"
    _expect_mark(page, 1, "a1.mov", "delete")
    expect(page.get_by_test_id(MAIN_TOAST)).to_contain_text("2 files")

    with page.expect_response(lambda r: "/api/decision" in r.url):
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    assert _marked(db_path) == [], "Undo must take back the photo and the clip"
    _expect_mark(page, 1, "a1.mov", "none")


def _row_buttons(page, db_path: str) -> None:
    """Step 2, on group 1. It ends with the photo marked."""
    control = row_decision_testid("1", "a1.jpg")
    for label, marked in (("Delete", ["a1.jpg", "a1.mov"]), ("Keep", []), ("Delete", ["a1.jpg", "a1.mov"])):
        set_row_decision(page, control, label)
        assert _marked(db_path) == marked, f"{label} on a1.jpg gave {_marked(db_path)}"


def _undo_of_skip_now(page, db_path: str) -> None:
    """Still step 2, on group 1. It begins and ends with the photo marked."""
    clip = page.get_by_test_id(row_file_testid("1", "a1.mov"))
    right_click_row(page, row_file_testid("1", "a1.mov"))
    with page.expect_response(lambda r: "/api/remove" in r.url):
        click_context_item(page, CTX_SET_ACTION_REMOVE)
    expect(clip).to_have_count(0)
    page.get_by_test_id(MAIN_TOAST).hover()  # It stays while the pointer is on it.
    control = row_decision_testid("1", "a1.jpg")
    set_row_decision(page, control, "Keep")
    with page.expect_response(lambda r: "/api/restore" in r.url):
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    expect(clip).to_have_count(1)
    print(f"probe_status: s85 after the Undo of Skip now on a1.mov = {_marked(db_path)}")
    assert _marked(db_path) == [], "the photo stays, so its clip must not come back marked"
    _expect_mark(page, 1, "a1.mov", "none")
    set_row_decision(page, control, "Delete")
    assert _marked(db_path) == ["a1.jpg", "a1.mov"]


def _skip_now_of_the_photo(page, db_path: str) -> None:
    """Still step 2, on group 1. It begins and ends with the photo marked."""
    photo = page.get_by_test_id(row_file_testid("1", "a1.jpg"))
    right_click_row(page, row_file_testid("1", "a1.jpg"))
    with page.expect_response(lambda r: "/api/remove" in r.url):
        click_context_item(page, CTX_SET_ACTION_REMOVE)
    expect(photo).to_have_count(0)
    print(f"probe_status: s85 after Skip now on a1.jpg = {_marked(db_path)}")
    assert _marked(db_path) == [], "the skipped photo stays, so its clip must not be deleted"
    _expect_mark(page, 1, "a1.mov", "none")
    toast = page.get_by_test_id(MAIN_TOAST)
    expect(toast).to_contain_text("1 clip no longer marked for delete")
    toast.hover()  # It stays while the pointer is on it.
    with page.expect_response(lambda r: "/api/restore" in r.url):
        page.get_by_test_id(MAIN_TOAST_UNDO).click()
    expect(photo).to_have_count(1)
    assert _marked(db_path) == ["a1.jpg", "a1.mov"], "Undo must mark the photo and the clip again"
    _expect_mark(page, 1, "a1.mov", "delete")


def _keep_best(page, db_path: str) -> None:
    """Step 3, on group 2."""
    with page.expect_response(lambda r: "/api/action/decide-group" in r.url) as answer:
        page.get_by_test_id(group_keep_best_testid("2")).click()
    assert answer.value.ok, answer.value.text()
    print(f"probe_status: s85 after Keep best on group 2 = {_marked(db_path)}")
    assert _marked(db_path) == ["a1.jpg", "a1.mov", "b1.jpg", "b1.mov"]


def _locked_clip(page, db_path: str) -> None:
    """Step 4, on group 3."""
    before = _marked(db_path)
    with page.expect_response(lambda r: "/api/lock" in r.url):
        page.get_by_test_id(row_lock_testid("3", "c1.mov")).click()
    page.get_by_test_id(row_decision_option_testid("3", "c1.jpg", "delete")).click()
    question = page.get_by_test_id(LOCK_CONFIRM_DIALOG)
    expect(question).to_contain_text("c1.mov")
    expect(question).not_to_contain_text("c1.jpg")
    assert _marked(db_path) == before, "written before the answer"
    with page.expect_response(lambda r: "/api/decision" in r.url):
        page.get_by_test_id(LOCK_CONFIRM_BTN_UNLOCKED_ONLY).click()
    expect(question).to_have_count(0)
    assert _marked(db_path) == [*before, "c1.jpg"]


def _execute(page, folder: Path) -> list[str]:
    with await_execute(page):
        page.get_by_test_id(EXECUTE_BTN_EXECUTE).click()
    left = sorted(path.name for path in folder.glob("[abc]*") if path.suffix in (".jpg", ".mov"))
    print(f"probe_status: s85 files on disk after Execute = {left}")
    return left


def _execute_with_a_photo_in_use(page, folder: Path, db_path: str) -> None:
    """Step 5, on group 2."""
    with open(folder / "b1.jpg", "rb"):
        left = _execute(page, folder)
    assert left == [
        "a0.jpg", "a0.mov", "b0.jpg", "b0.mov", "b1.jpg", "b1.mov", "c0.jpg", "c0.mov", "c1.mov",
    ], left
    assert _marked(db_path) == ["b1.jpg", "b1.mov"], "both stay in the list with their marks"
    failed = page.get_by_test_id(EXECUTE_RESULT_FAILED).get_by_role("listitem")
    expect(failed).to_have_count(1)
    expect(failed).to_contain_text("b1.jpg")
    cut = failed.evaluate(_CUT_WORDS)
    print(f"probe_status: s85 words of the reason that go over two lines = {cut}")
    assert cut == [], "only a long path may break inside a word"
    kept = page.get_by_test_id(EXECUTE_RESULT_KEPT).get_by_role("listitem")
    expect(kept).to_have_count(1)
    expect(kept).to_contain_text("b1.mov")
    expect(page.get_by_test_id(EXECUTE_RESULT_KEPT)).to_contain_text("A photo of the same Live Photo stays")


# The words after the path that do not fit on one line. Only a browser breaks lines.
_CUT_WORDS = """line => {
  const text = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
  const cut = [];
  let isReason = false;
  while (text.nextNode()) {
    for (const word of text.currentNode.data.matchAll(/\\S+/g)) {
      const range = document.createRange();
      range.setStart(text.currentNode, word.index);
      range.setEnd(text.currentNode, word.index + word[0].length);
      const tops = new Set([...range.getClientRects()].map((box) => Math.round(box.top)));
      if (isReason && tops.size > 1) cut.push(word[0]);
      isReason ||= word[0] === "—";
    }
  }
  return cut;
}"""


def _execute_leaves_the_last_clip(page, folder: Path, db_path: str) -> None:
    """Step 7, on group 4."""
    page.keyboard.press("Escape")
    expect(page.get_by_test_id(EXECUTE_DIALOG)).to_have_count(0)
    for name in ("d1.jpg", "d1.mov"):
        set_row_decision(page, row_decision_testid("4", name), "Delete")
    assert _marked(db_path) == ["d1.jpg", "d1.mov"]
    open_execute_dialog(page)
    _execute(page, folder)
    assert sorted(path.name for path in folder.rglob("d*.*")) == ["d0.jpg", "d1.mov"]
    kept = page.get_by_test_id(EXECUTE_RESULT_KEPT).get_by_role("listitem")
    expect(kept).to_have_count(1)
    expect(kept).to_contain_text("d1.mov")
    expect(page.get_by_test_id(EXECUTE_RESULT_KEPT)).to_contain_text("A photo of the same Live Photo stays")
    assert kept.evaluate("line => line.scrollWidth <= line.clientWidth"), "the path runs out of the box"
    expect(page.get_by_test_id(EXECUTE_RESULT_FAILED)).to_have_count(0)


def run(*, base_url: str) -> None:
    """Mark Live Photos in the list, undo, mark again, and execute."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s85_")
    folder = Path(tmpdir) / "pictures"
    folder.mkdir()
    db_path = os.path.join(folder, "manifest.db")
    _make_list(folder, db_path)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto("/")
            open_manifest_via_picker(page, db_path, timeout=30_000)
            writes: list[str] = []
            page.on(
                "request",
                lambda r: writes.append(r.url) if r.method == "PATCH" and "/api/decision" in r.url else None,
            )
            _toolbar_and_undo(page, db_path, writes)
            _row_buttons(page, db_path)
            _undo_of_skip_now(page, db_path)
            _skip_now_of_the_photo(page, db_path)
            _keep_best(page, db_path)
            _locked_clip(page, db_path)

            open_execute_dialog(page)
            if sys.platform == "win32":
                _execute_with_a_photo_in_use(page, folder, db_path)
            left = _execute(page, folder)
            assert left == [
                "a0.jpg", "a0.mov", "b0.jpg", "b0.mov", "c0.jpg", "c0.mov", "c1.mov",
            ], left
            _execute_leaves_the_last_clip(page, folder, db_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
