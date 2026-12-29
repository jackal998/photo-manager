"""Web scenario s83 — deciding groups in the list: they leave it, and nothing is lost.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a
live run settles is that the window, the server and the list file agree after each
press: the marks are read from the SQLite file, not from the page.

Fixture: three groups of four files, made here: a picture, two copies of it, and a small one that is only similar, so every group needs a look.

With "Needs your look" on:
  1. "Keep all" on the first group: it leaves, the count goes down, no file is marked,
     and the cursor is on the next group, so the D key marks a file there at once.
  2. That mark turns the button into "Done, as marked". The mark is kept, and Undo
     brings the group back with its mark, not handled.
  3. Keep best from the right-click menu on a group with a locked copy asks first.
     Cancel writes nothing; "Unlocked only" leaves the locked file as it was.
  4. No group is left: the list says so. "Handled" shows all three, each with its chip.
  5. After a reload the three groups are still handled.
  6. Another window marks one more file. Execute then deletes nothing: it says why and
     shows that mark, so the user sees it before a second press.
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

from qa.web._invariants import open_manifest_via_picker, right_click_row, run_scan
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    CTX_APPLY_BEST_COPY,
    EXECUTE_BTN_EXECUTE,
    EXECUTE_DIALOG,
    LOCK_CONFIRM_BTN_CANCEL,
    LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
    LOCK_CONFIRM_DIALOG,
    MAIN_EMPTY_STATE,
    MAIN_EXECUTE_BUTTON,
    MAIN_LIST_EMPTY,
    MAIN_STATUS_HANDLED,
    MAIN_STATUS_NEEDS_LOOK,
    MAIN_TOAST,
    MAIN_TOAST_UNDO,
    group_done_testid,
    group_handled_testid,
    row_group_testid,
)

# Keep best marks 1 and 2, which the scan calls copies, and lets 3 stay (R-REVIEW-9).
_MADE = ((0, 512, 95), (3, 256, 60))  # (number, width, JPEG quality)


def _make_folder(tmpdir: str) -> str:
    folder = Path(tmpdir) / "pictures"
    folder.mkdir()
    for picture in range(3):
        rng = random.Random(picture)
        image = Image.new("RGB", (512, 384))
        draw = ImageDraw.Draw(image)
        for y in range(0, 384, 64):
            for x in range(0, 512, 64):
                draw.rectangle([x, y, x + 63, y + 63], fill=tuple(rng.randrange(256) for _ in range(3)))
        for number, width, quality in _MADE:
            copy = image.resize((width, width * 3 // 4))
            copy.save(folder / f"p{picture}_{number}.jpg", "JPEG", quality=quality)
        for number in (1, 2):
            shutil.copyfile(folder / f"p{picture}_0.jpg", folder / f"p{picture}_{number}.jpg")
    return str(folder)


def _stored(db_path: str) -> dict[str, tuple[str, int, int]]:
    """{file name: (decision, locked, handled)} as the list file holds it."""
    with closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT source_path, user_decision, is_locked, group_handled FROM migration_manifest"
        ).fetchall()
    return {Path(path).name: tuple(state) for path, *state in rows}


def _group_of(stored: dict[str, tuple[str, int, int]], picture: str) -> dict[str, tuple[str, int, int]]:
    return {name: state for name, state in stored.items() if name.startswith(picture)}


def _press(page, target, url: str = "/api/action/decide-group", method: str = "POST") -> None:
    """Click and wait for the answer of the write it causes."""
    with page.expect_response(
        lambda r: url in r.url and r.request.method == method, timeout=15_000
    ) as answer:
        target.click()
    assert answer.value.ok, f"{method} {url} answered {answer.value.status}: {answer.value.text()}"


def _shown_picture(page) -> str:
    """The picture ("p0") of the first group in the list."""
    return page.locator('[data-col="name"]').first.inner_text().strip()[:2]


def run(*, base_url: str) -> None:
    """Decide three groups in three ways and read the list file after each."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s83_")
    # Execute takes only a list below a scanned folder.
    db_path = os.path.join(tmpdir, "pictures", "manifest.db")
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto("/")
            run_scan(page, sources=[_make_folder(tmpdir)], output_path=db_path, scan_timeout=120_000)

            left = page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)
            handled = page.get_by_test_id(MAIN_STATUS_HANDLED)
            toast = page.get_by_test_id(MAIN_TOAST)
            groups = page.locator('[data-testid^="row-group-"]')
            expect(left).to_have_text("⚑ Needs your look · 3")
            expect(handled).to_have_text("✓ Handled · 0")
            left.click()
            expect(groups).to_have_count(3)
            fresh = _stored(db_path)
            assert set(fresh.values()) == {("", 0, 0)}, f"files must start undecided: {fresh}"

            # ── 1. Keep all ─────────────────────────────────────────────────
            first = _shown_picture(page)
            done = page.locator('[data-testid^="group-done-"]').first
            expect(done).to_have_text("Keep all")
            _press(page, done)
            expect(groups).to_have_count(2)
            expect(left).to_have_text("⚑ Needs your look · 2")
            expect(handled).to_have_text("✓ Handled · 1")
            expect(toast).to_contain_text("all 4 files kept, none marked.")
            stored = _stored(db_path)
            print(f"probe_status: s83 after Keep all = {stored}")
            assert set(_group_of(stored, first).values()) == {("", 0, 1)}, stored
            assert sum(state[2] for state in stored.values()) == 4, "another group became handled"

            # ── 2. The cursor went on: D marks a file of the next group ─────
            second = _shown_picture(page)
            assert second != first
            with page.expect_response(lambda r: "/api/decision" in r.url, timeout=15_000):
                page.keyboard.press("d")
            marked = _group_of(_stored(db_path), second)
            assert sorted(state[0] for state in marked.values()) == ["", "", "", "delete"], (
                f"D after the decision must mark one file of the next group: {marked}"
            )
            done = page.locator('[data-testid^="group-done-"]').first
            expect(done).to_have_text("Done, as marked")
            _press(page, done)
            expect(groups).to_have_count(1)
            expect(toast).to_contain_text("3 files kept, 1 marked for delete.")
            decided = {name: (mark, lock, 1) for name, (mark, lock, _) in marked.items()}
            assert _group_of(_stored(db_path), second) == decided

            _press(page, page.get_by_test_id(MAIN_TOAST_UNDO), "/api/decision", "PATCH")
            expect(groups).to_have_count(2)
            expect(left).to_have_text("⚑ Needs your look · 2")
            assert _group_of(_stored(db_path), second) == marked, "Undo must keep the mark of before"
            _press(page, page.locator('[data-testid^="group-done-"]').first)
            expect(groups).to_have_count(1)

            # ── 3. Keep best from the menu asks about a locked copy ─────────
            third = _shown_picture(page)
            group_id = groups.first.get_attribute("data-testid").removeprefix("row-group-")
            victim = f"{third}_2.jpg"
            lock = page.locator(f'[data-testid^="row-lock-"][data-testid$="{victim}"]')
            _press(page, lock, "/api/lock", "PATCH")
            before = _group_of(_stored(db_path), third)
            assert before[victim] == ("", 1, 0), before

            for answer in (LOCK_CONFIRM_BTN_CANCEL, LOCK_CONFIRM_BTN_UNLOCKED_ONLY):
                right_click_row(page, row_group_testid(group_id))
                page.get_by_test_id(CTX_APPLY_BEST_COPY).click()
                expect(page.get_by_test_id(LOCK_CONFIRM_DIALOG)).to_be_visible()
                assert _group_of(_stored(db_path), third) == before, "written before the answer"
                if answer == LOCK_CONFIRM_BTN_CANCEL:
                    page.get_by_test_id(answer).click()
                    expect(page.get_by_test_id(LOCK_CONFIRM_DIALOG)).to_have_count(0)
                    assert _group_of(_stored(db_path), third) == before, "Cancel must write nothing"
                else:
                    _press(page, page.get_by_test_id(answer))
            best = _group_of(_stored(db_path), third)
            print(f"probe_status: s83 after Keep best, unlocked only = {best}")
            assert best == {
                f"{third}_0.jpg": ("", 1, 1), f"{third}_1.jpg": ("delete", 0, 1), victim: ("", 1, 1),
                f"{third}_3.jpg": ("", 0, 1),
            }, best
            expect(toast).to_contain_text("1 locked file unchanged")

            # ── 4. Nothing left; Handled shows all three ────────────────────
            expect(page.get_by_test_id(MAIN_LIST_EMPTY)).to_have_text("No group is left to look at.")
            handled.click()
            expect(left).to_have_attribute("aria-pressed", "false")
            expect(groups).to_have_count(3)
            expect(page.get_by_test_id(group_handled_testid(group_id))).to_be_visible()
            expect(page.locator('[data-testid^="group-handled-"]')).to_have_count(3)
            expect(page.get_by_test_id(group_done_testid(group_id))).to_have_text("Done, as marked")

            # ── 5. It is saved, not only shown ──────────────────────────────
            page.reload()
            page.get_by_test_id(MAIN_EMPTY_STATE).wait_for(state="visible", timeout=10_000)
            open_manifest_via_picker(page, db_path, timeout=30_000)
            expect(page.get_by_test_id(MAIN_STATUS_HANDLED)).to_have_text("✓ Handled · 3")
            expect(page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)).to_have_text("⚑ Needs your look · 0")

            # ── 6. Execute deletes only what this window shows ──────────────
            listed = page.request.get("/api/manifest", params={"path": db_path}).json()
            files = [row["file_path"] for group in listed["groups"] for row in group["items"]]
            unseen = next(
                path for path in files if _stored(db_path)[Path(path).name] == ("", 0, 1)
            )
            other_window = page.request.patch("/api/decision", data={
                "manifest_path": db_path,
                "decisions": [{"file_path": unseen, "decision": "delete"}],
            })
            assert other_window.ok, other_window.text()
            page.get_by_test_id(MAIN_EXECUTE_BUTTON).click()
            dialog = page.get_by_test_id(EXECUTE_DIALOG)
            expect(dialog.get_by_text(Path(unseen).name)).to_have_count(0)
            with page.expect_response(lambda r: r.url.endswith("/api/execute"), timeout=15_000) as refused:
                page.get_by_test_id(EXECUTE_BTN_EXECUTE).click()
            print(f"probe_status: s83 Execute on an older list = {refused.value.status} {refused.value.text()}")
            assert refused.value.status == 409, refused.value.text()
            expect(dialog.get_by_role("alert")).to_contain_text("nothing was deleted")
            expect(dialog.get_by_text(Path(unseen).name).first).to_be_visible()
            assert all(Path(path).exists() for path in files), "a file is gone"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
