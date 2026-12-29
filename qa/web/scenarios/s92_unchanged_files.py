"""Web scenario s92 — a second scan does not read the photos again (R-SCAN-26).

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. What only a live
run settles is that the server keeps what a scan reads from one scan to the next, and that
the switch in the scan window reaches it.

Fixture: a copy of qa/sandbox/near-duplicates/ (5 JPEGs, one group). The first scan waits
some seconds: a file that changed a moment before it is read is not trusted.

  1. The second scan says in its log that the files have not changed, and gives the same
     list as the first.
  2. A photo that is new is found, in the same group.
  3. With "Read every file again" ticked nothing is skipped, and the list is the same.
  4. The tick is gone when the window opens the next time.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect

from qa.web._invariants import (
    add_scan_source,
    open_scan_dialog,
    set_output_path,
    start_scan,
    wait_manifest_loaded,
)
from qa.web._pw import PWContext
from qa.web.testid_constants import SCAN_ADVANCED, SCAN_READ_EVERY_FILE

_PHOTOS = Path(__file__).resolve().parents[3] / "qa" / "sandbox" / "near-duplicates"
_SETTLED_MS = 11_000  # core/app_service/known_files.py::_SETTLED_NS


def _get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=15) as answer:  # noqa: S310
        return answer.read().decode("utf-8")


def _scan(page, base_url: str, photos: Path, db_path: Path, *, every_file: bool = False) -> tuple[str, list]:
    """The log of the scan, and what its list says of each file."""
    page.goto("/")
    open_scan_dialog(page)
    page.get_by_test_id(SCAN_ADVANCED).click()
    box = page.get_by_test_id(SCAN_READ_EVERY_FILE)
    expect(box).not_to_be_checked()
    box.set_checked(every_file)
    add_scan_source(page, str(photos), idx=0)
    set_output_path(page, str(db_path))
    with page.expect_response(lambda one: one.url.endswith("/api/scan") and one.request.method == "POST") as started:
        start_scan(page)
    wait_manifest_loaded(page, timeout=60_000)
    log = _get(f"{base_url.rstrip('/')}/api/scan/{started.value.json()['task_id']}/events")
    listed = json.loads(_get(f"{base_url.rstrip('/')}/api/manifest?path={urllib.parse.quote(str(db_path), safe='')}"))
    rows = sorted(
        (Path(item["file_path"]).name, group["group_number"], item["phash"], json.dumps(item["similarity"]))
        for group in listed["groups"] for item in group["items"]
    )
    return log, rows


def run(*, base_url: str) -> None:
    """Scan one folder four times: new, unchanged, with one more photo, and all again."""
    tmpdir = Path(tempfile.mkdtemp(prefix="qa_s92_"))
    photos = tmpdir / "photos"
    shutil.copytree(_PHOTOS, photos)
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.wait_for_timeout(_SETTLED_MS)
            log, first = _scan(page, base_url, photos, tmpdir / "1.db")
            assert "have not changed" not in log, "the memory of another scenario is in the way"
            assert len(first) == 5, f"expected 5 files in the group, got {first}"

            log, second = _scan(page, base_url, photos, tmpdir / "2.db")
            assert "5 files have not changed" in log, log[-2000:]
            assert second == first

            shutil.copy(photos / "neardup_00_q95.jpg", photos / "new.jpg")
            log, third = _scan(page, base_url, photos, tmpdir / "3.db")
            assert "5 files have not changed" in log and "1 are new or changed" in log, log[-2000:]
            assert {name for name, *_ in third} == {name for name, *_ in first} | {"new.jpg"}

            log, again = _scan(page, base_url, photos, tmpdir / "4.db", every_file=True)
            assert "have not changed" not in log, log[-2000:]
            assert again == third
            page.goto("/")
            open_scan_dialog(page)
            page.get_by_test_id(SCAN_ADVANCED).click()
            expect(page.get_by_test_id(SCAN_READ_EVERY_FILE)).not_to_be_checked()
            print("probe_status: s92 four scans, the same groups")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
