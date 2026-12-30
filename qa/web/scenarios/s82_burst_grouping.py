"""Web scenario s82 — how new lists are grouped, and the "Another shot" chip.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646, before
the setting existed. Which shots join, and what stays protected from delete, is
pinned at layer 1 (tests/test_burst_grouping.py); the field's save-and-restore
logic by frontend/src/components/scan/BurstGroupingField.test.tsx. What only a
live run settles is the path between them: the radio saves, the scan reads it,
and the review list shows the groups and chips it leads to.

Fixtures, made here because no sandbox file carries a camera tag:
  - three JPEGs that look different, one camera, shot 1 second apart;
  - two byte copies of qa/sandbox/unique/unique_00.jpg, so the second scan
    still has a group to show.

Phase 1 — the default:
  1. "Look-alikes and bursts" is selected.
  2. The three shots share one group. Its Ref carries no chip; the two others
     carry the "Another shot" chip, undecided.

Phase 2 — "Look-alikes":
  3. After a page reload the choice is still selected: it was saved at once.
  4. A new scan opens a list that leaves the three shots out of every group; the copies
     stay.
  5. The button in the status strip names this way, and brings the burst back without
     another scan.

Cleanup restores the default and removes the temp folder.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import expect

from qa.web._invariants import (
    _patch_settings,
    add_scan_source,
    open_scan_dialog,
    set_output_path,
    start_scan,
    wait_manifest_loaded,
)
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    MAIN_GROUPING_BUTTON,
    MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS,
    SCAN_ADVANCED,
    SCAN_BURST_GROUPING_CAMERA_RUN,
    SCAN_BURST_GROUPING_CONTENT,
    SCAN_RESCAN_CONFIRM_DIALOG,
    SCAN_RESCAN_CONFIRM_DISCARD,
)

_REPO = Path(__file__).resolve().parents[3]
_UNIQUE_JPEG = _REPO / "qa" / "sandbox" / "unique" / "unique_00.jpg"
_SHOTS = ("shot_0.jpg", "shot_1.jpg", "shot_2.jpg")
_COPIES = ("copy_a.jpg", "copy_b.jpg")
_CHIP = '[data-verdict-chip="burst_joined"]'


def _make_shot(path: Path, seed: int) -> None:
    """A mosaic of random colours (each seed looks different), shot at second ``seed``."""
    rng = random.Random(seed)
    image = Image.new("RGB", (256, 192))
    draw = ImageDraw.Draw(image)
    for y in range(0, 192, 32):
        for x in range(0, 256, 32):
            draw.rectangle(
                [x, y, x + 31, y + 31], fill=tuple(rng.randrange(256) for _ in range(3))
            )
    exif = Image.Exif()
    exif[271], exif[272] = "Example Maker", "Example Phone"
    exif.get_ifd(0x8769)[36867] = f"2024:06:15 10:30:{seed:02d}"
    image.save(path, "JPEG", quality=95, exif=exif.tobytes())


def _make_folder(tmpdir: str) -> str:
    folder = Path(tmpdir) / "burst"
    folder.mkdir()
    for seed, name in enumerate(_SHOTS):
        _make_shot(folder / name, seed)
    for name in _COPIES:
        shutil.copyfile(_UNIQUE_JPEG, folder / name)
    return str(folder)


def _scan(page, base_url: str, folder: str, db_path: str) -> dict[str, dict]:
    """Scan ``folder`` from the open dialog; return the grouped rows by file name."""
    add_scan_source(page, folder, idx=0)
    set_output_path(page, db_path)
    start_scan(page)
    if page.get_by_test_id(SCAN_RESCAN_CONFIRM_DIALOG).is_visible():
        page.get_by_test_id(SCAN_RESCAN_CONFIRM_DISCARD).click()
    wait_manifest_loaded(page, timeout=120_000)
    return _grouped(base_url, db_path)


def _grouped(base_url: str, db_path: str) -> dict[str, dict]:
    """The rows that are in a group, by file name, as the server gives them."""
    url = f"{base_url.rstrip('/')}/api/manifest?path={urllib.parse.quote(db_path, safe='')}"
    with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310
        manifest = json.loads(resp.read())
    return {
        Path(item["file_path"]).name: {**item, "group": group["group_number"]}
        for group in manifest["groups"]
        for item in group["items"]
    }


def _row(page, name: str):
    """The list row of one file: the innermost element holding its name cell."""
    return page.locator('[data-col="name"]').filter(has_text=name)


def run(*, base_url: str) -> None:
    """Scan one burst with each choice and read the groups and chips."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s82_")
    try:
        folder = _make_folder(tmpdir)
        _patch_settings(base_url, {"scan.burst_grouping": "camera_run"})
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")

            open_scan_dialog(page)
            page.get_by_test_id(SCAN_ADVANCED).click()
            expect(page.get_by_test_id(SCAN_BURST_GROUPING_CAMERA_RUN)).to_be_checked()
            rows = _scan(page, base_url, folder, os.path.join(tmpdir, "whole.db"))
            assert set(_SHOTS) | set(_COPIES) == set(rows), f"grouped rows: {sorted(rows)}"
            assert len({rows[n]["group"] for n in _SHOTS}) == 1, (
                f"one burst must be one group: { {n: rows[n]['group'] for n in _SHOTS} }"
            )
            refs = [n for n in _SHOTS if rows[n]["is_ref_winner"]]
            assert len(refs) == 1, f"the burst group needs one Ref: {refs}"
            for name in _SHOTS:
                expect(_row(page, name).locator(_CHIP)).to_have_count(0 if name in refs else 1)
                assert rows[name]["user_decision"] == "", rows[name]
            for name in _COPIES:
                expect(_row(page, name).locator(_CHIP)).to_have_count(0)
            expect(page.locator(_CHIP).first).to_have_text("Another shot")

            open_scan_dialog(page)
            page.get_by_test_id(SCAN_ADVANCED).click()
            with page.expect_response(
                lambda r: r.url.endswith("/api/settings") and r.request.method == "PATCH"
            ):
                page.get_by_test_id(SCAN_BURST_GROUPING_CONTENT).check()
            page.reload()

            open_scan_dialog(page)
            page.get_by_test_id(SCAN_ADVANCED).click()
            expect(page.get_by_test_id(SCAN_BURST_GROUPING_CONTENT)).to_be_checked()
            rows = _scan(page, base_url, folder, os.path.join(tmpdir, "alike.db"))
            assert set(rows) == set(_COPIES), f"only the copies look alike: {sorted(rows)}"

            button = page.get_by_test_id(MAIN_GROUPING_BUTTON)
            expect(button).to_have_text("Grouping: look-alikes ▴")
            button.click()
            with page.expect_response(
                lambda r: "/api/grouping" in r.url and r.request.method == "POST"
            ):
                page.get_by_test_id(MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS).click()
            for name in _SHOTS:
                expect(_row(page, name)).to_have_count(1)
            rows = _grouped(base_url, os.path.join(tmpdir, "alike.db"))
            assert len({rows[n]["group"] for n in _SHOTS}) == 1, "the burst must come back"
    finally:
        try:
            _patch_settings(base_url, {"scan.burst_grouping": "camera_run"})
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
