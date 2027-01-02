"""Web scenario s13 — Destructive execute round-trip (canonical Execute Action).

Ported from the desktop s13_execute_action driver.

Qt intent:
  - Regenerate a disposable 5-JPEG near-duplicate fixture (random gradients
    at qualities 95/88/80/72/65) so the recycle bin doesn't accumulate identical
    content across runs.
  - Scan → close & load → open ExecuteActionDialog → mark ALL rows 'delete'
    via a "Set by Field / Regex" bulk-apply (field=File Name, regex=.+) → Apply
    → close inner dialog → click Execute → confirm "All Files Will Be Deleted" →
    Yes → verify (a) fixture files no longer exist on disk, (b) manifest rows
    carry executed=1 (checked via SQLite).

Web slice:
  1. Copy the 5 stable qa/sandbox/near-duplicates/*.jpg into a tmpdir to guard
     the repo fixture from real deletion.
  2. run_scan([tmpdir]) → fresh manifest.db under the same tmpdir.
  3. GET /api/manifest → assert 1 group, 5 items; extract group_id +
     5 basenames (mirrors s15 group_number extraction).
  4. Right-click each of the 5 file rows → CTX_SET_ACTION_DELETE via context menu.
  5. GET /api/manifest → assert every item has user_decision == 'delete'.
  6. open_execute_dialog(page) → wait EXECUTE_DIALOG visible.
  6b. Drives without a Recycle Bin or without an answer, and files that do not fit (R-EXEC-5), with a faked
      answer of the server: nothing goes without the tick, Cancel forgets it, and the
      request names the ticked drive. No file is touched.
  7. Click EXECUTE_BTN_EXECUTE → all-delete safety gate fires:
     wait EXECUTE_ALL_DELETE_CONFIRM visible.
  8. (Optional) Assert the confirm sheet body contains a digit (row count sanity).
  9. Click EXECUTE_ALL_DELETE_CONFIRM_YES.
  10. Poll GET /api/manifest until total_files==0 — the execute dialog does
      NOT auto-close on the web (the store keeps executeOpen=true and just
      refreshes the now-empty tree); the completion signal is the manifest
      emptying, not the dialog hiding.
  11. ASSERT absence-based (corrected — see divergence notes):
      (a) Every one of the 5 copied files is absent from disk (os.path.exists
          returns False) — files went to the OS recycle bin via send2trash.
      (b) GET /api/manifest shows total_files == 0 — the group vanished because
          all rows now have outcome='deleted', which is filtered out by the
          WHERE outcome='' predicate in ManifestRepository._LOAD_ALL_SQL.
  12. finally: shutil.rmtree(tmpdir) cleans up any file that somehow survived.

Qt divergences:
  - Qt regenerates its fixture from random gradients each run (guaranteeing
    pHash-cluster convergence across 5 retries).  The web port copies the
    stable qa/sandbox/near-duplicates/*.jpg (which already pass the scanner's
    near-duplicate threshold) to avoid the imagehash/numpy dependency and the
    random-retry logic; the scan outcome is identical.
  - Qt marks all rows via a bulk-regex "mark_all_via_regex" (ActionDialog
    field=File Name, regex=.+).  The web port drives the same result row-by-row
    via right-click context-menu CTX_SET_ACTION_DELETE.  Both paths exercise
    the same PATCH /api/decision write-path and produce user_decision='delete'
    on every row; the route through the UI differs.
  - Qt verifies post-execute state by checking a SQLite column (executed=1).
    The web port uses the CORRECTED ABSENCE-BASED assertion contract instead:
      * executed/outcome column check: NOT done — the manifest endpoint
        filters rows with WHERE outcome='' (ManifestRepository._LOAD_ALL_SQL
        line 60), so deleted rows are absent from the GET /api/manifest
        response.  Asserting item['outcome']=='deleted' on a visible item
        would be a vacuous assertion (it can never be true for a row that
        the endpoint returns).
      * Correct assertion: (a) file absent from disk, (b) total_files==0 in
        the manifest response (all rows gone).
  - Qt reads the file-system state after Execute completes by checking
    fixture_paths directly.  The web port checks copies in tmpdir — the
    actual near-duplicates sandbox files are never touched.
  - The Qt scenario uses qa/run-manifest.sqlite (a persistent shared manifest
    path). The web port creates a fresh manifest.db under tmpdir on every run,
    which avoids cross-run manifest state leakage and makes cleanup trivial.

MIXED-MANIFEST phase (#733 — the regression the OLD gate missed):
  Qt intent: ``_complete_delete_groups`` (the desktop Execute Action dialog)
  fires the pre-execute "All Files Will Be Deleted" confirm whenever ANY GROUP
  in scope would have every one of its members deleted — a per-group
  "complete" check, not a whole-scope one. Before #733 the web port's gate
  only fired when the ENTIRE execute scope was 100% delete, so a manifest with
  one fully-delete group sitting alongside a group that also carried a decided
  non-delete row (e.g. one 'ignore') silently skipped the confirm — the exact
  miss this phase pins.

  Web slice (second scan, fresh tmpdir + manifest, same PWContext):
    1. Seed TWO exif-edge exact-dup groups (s44/s60's proven deterministic
       2-distinct-source pattern): group A = 2 copies of tz_offset.jpg (both
       will be marked 'delete' — a COMPLETE group); group B = 3 copies of
       subsecond.jpg, of which only ONE is marked 'ignore' (a decided
       non-delete row) and the other two are left undecided — group B is
       therefore NOT complete-delete and must never itself trigger the gate.
       Three members in group B (not two) so group B never collapses to a
       singleton once the ignore row is finalized by Execute, sidestepping
       the prune-singleton flow entirely.
    2. Mark every group-A row 'delete' via the result-tree context menu
       (CTX_SET_ACTION_DELETE); stage group-B's one 'ignore' row via the
       per-row DecisionControl dropdown (mirrors s60 — the context menu
       "Remove from list" finalizes since #694, so staging needs the
       dropdown). Leave the other two group-B rows undecided.
    3. Click EXECUTE_BTN_EXECUTE (unscoped, filter="all" — the default) and
       assert EXECUTE_ALL_DELETE_CONFIRM DOES appear (the #733 fix — with
       the pre-fix whole-scope-only gate this manifest would NOT have
       qualified, because the overall decided scope includes a non-delete
       'ignore' row). Soft-probe the sheet's ``inner_text()`` for group A's
       group number, proving the copy names the QUALIFYING group, not just a
       generic count.
    4. Drive EXECUTE_ALL_DELETE_CONFIRM_NO first (cancel semantics): assert
       every copied file is still on disk and GET /api/manifest decisions are
       byte-for-byte unchanged from the pre-click snapshot — Cancel must be a
       true no-op, not a partial commit.
    5. Click Execute again, drive EXECUTE_ALL_DELETE_CONFIRM_YES: the
       unscoped commit (scope_paths=null) applies to EVERY decided row in the
       manifest, not just group A — group A's 2 delete rows go to the OS
       recycle bin, AND group B's 1 ignore row is finalized (outcome=
       'ignored', file untouched). Assert: (a) group A's 2 files gone from
       disk, (b) group B's 2 undecided files still on disk AND still present
       in GET /api/manifest with user_decision=='', (c) the ignore row's file
       still exists on disk but its basename is ABSENT from GET /api/manifest
       (outcome='ignored' drops it from WHERE outcome='' — the same
       absence-based contract as the primary phase above, s54's precedent).

       In this step the list cannot be read after Execute (#1029): the dialog says so,
       no file is listed as failed, and group B stays on the screen.

  Qt divergences (mixed-manifest phase):
    - Qt's ``_complete_delete_groups`` gate was unit-level on the desktop side;
      this phase is the web's layer-3 proof that ``completeDeleteGroupIds``
      (ExecuteDialog.tsx) reproduces the same per-group semantics live,
      including the DeleteConfirmDialog copy naming the qualifying group
      number(s) (#733's ``groupIds`` prop — new for this PR; the primary
      phase above predates it and only probed for a stray digit).
    - Group membership / decisions / the ignore row's finalized-outcome
      absence are all read via GET /api/manifest JSON, matching the primary
      phase's absence-based contract (never assert on outcome directly — the
      endpoint filters WHERE outcome='').
    - EXECUTE_DIALOG-closes-on-Cancel (observed live): clicking
      EXECUTE_ALL_DELETE_CONFIRM_NO also closes the parent EXECUTE_DIALOG.
      DeleteConfirmDialog is a SIBLING Radix Dialog, not nested inside
      ExecuteDialog's DOM (``ExecuteDialog.tsx`` renders
      ``<><DeleteConfirmDialog/><Dialog ...EXECUTE_DIALOG/></>``), so
      dismissing it registers as an interact-outside on ExecuteDialog; nothing
      in ExecuteDialog's ``onInteractOutside`` guards this (it only checks
      ``executeRunning``, which is still false — nothing has POSTed yet), so
      Radix closes it too. This is the SAME cascade shape s34/s53 document for
      the nested LOCK_CONFIRM_DIALOG, now also confirmed for the sibling
      DeleteConfirmDialog. Qt keeps its single dialog open across Cancel and
      lets the user retry in place; the web returns the user to the main
      review tree. This phase re-opens the execute dialog via
      ``open_execute_dialog`` before the second Execute click when the
      close is observed. The safety contract (Cancel deletes nothing, decisions
      unchanged) is identical; only the post-Cancel dialog state differs.

MISSING-FILE phase (#742 — the new 'Files Not Found' inline summary section):
  Marks one file 'delete', deletes it directly from disk (bypassing the app)
  before clicking Execute, and asserts the ``EXECUTE_RESULT_MISSING`` section
  renders the orphaned basename while ``EXECUTE_RESULT_FAILED`` stays absent
  (a missing path short-circuits before ``DeleteService`` is ever called, so
  it can never carry a decoded winerror reason). The 'Files Failed to Delete'
  side of the split needs a real OS-level sharing-violation/permission error,
  which isn't reliably forceable from a black-box browser driver — that path
  is covered by ``ExecuteDialog.test.tsx`` (vitest) plus the Python-level
  ``test_winerror_reasons.py`` / ``test_delete_service.py`` instead. See
  ``_run_missing_file_phase``'s docstring for the deterministic setup.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect

from qa.web._pw import PWContext
from qa.web._invariants import (
    await_execute,
    run_scan,
    right_click_row,
    click_row,
    click_context_item,
    open_execute_dialog,
    set_row_decision,
)
from qa.web.testid_constants import (
    CTX_SET_ACTION_DELETE,
    EXECUTE_DIALOG,
    EXECUTE_BTN_EXECUTE,
    EXECUTE_BTN_EXECUTE_SELECTED,
    execute_row_testid,
    EXECUTE_ALL_DELETE_CONFIRM,
    EXECUTE_ALL_DELETE_CONFIRM_YES,
    EXECUTE_ALL_DELETE_CONFIRM_NO,
    EXECUTE_DELETE_CONFIRM_FOLDER,
    EXECUTE_DELETE_CONFIRM_REASON,
    EXECUTE_DELETE_CONFIRM_TOTALS,
    EXECUTE_RESULT_MISSING,
    EXECUTE_RESULT_FAILED,
    MAIN_LANG_TOGGLE,
    SIMPLE_AWAY,
    SIMPLE_GONE_TICK,
    SIMPLE_NO_ROOM,
    row_file_testid,
    row_decision_testid,
)

# ---------------------------------------------------------------------------
# Fixture paths
# ---------------------------------------------------------------------------

_REPO = Path(__file__).resolve().parents[3]
_NEAR_DUPS_DIR = _REPO / "qa" / "sandbox" / "near-duplicates"
_EXIF_EDGE_DIR = _REPO / "qa" / "sandbox" / "exif-edge"

# Mixed-manifest phase fixture — two visually-distinct exif-edge sources
# (s44/s60: proven never to pHash-pair with each other) copied to form two
# independent EXACT-dup groups.
_MIXED_SRC_A = _EXIF_EDGE_DIR / "tz_offset.jpg"
_MIXED_SRC_B = _EXIF_EDGE_DIR / "subsecond.jpg"
_MIXED_GROUP_A_BASENAMES = ["s13m_groupA_00.jpg", "s13m_groupA_01.jpg"]
_MIXED_GROUP_B_BASENAMES = [
    "s13m_groupB_00.jpg",  # marked 'ignore'
    "s13m_groupB_01.jpg",  # left undecided
    "s13m_groupB_02.jpg",  # left undecided
]

# The 5 stable fixture basenames.  Listed explicitly so any addition /
# rename in the sandbox immediately causes a test failure rather than a
# silent mis-count.
_FIXTURE_BASENAMES = [
    "neardup_00_q95.jpg",
    "neardup_01_q88.jpg",
    "neardup_02_q80.jpg",
    "neardup_03_q72.jpg",
    "neardup_04_q65.jpg",
]


# ---------------------------------------------------------------------------
# #917 — the Execute confirm's auditable body (design REPLY Q6)
# ---------------------------------------------------------------------------

# Per-locale copy the confirm sheet must carry. Regexes rather than literals
# for the numeric parts: the byte figure depends on the fixture, the shape
# does not. The safety sentence IS asserted literally — Q6 calls it «the whole
# safety story», so a silent reword is the regression.
_CONFIRM_COPY = {
    "en": {
        "safety": "Files are moved to the Recycle Bin and can be restored.",
        "count_size": r"\d+ files? · [\d.]+ (?:B|KB|MB|GB)",
        "exact_reason": r"^The Ref does not stay either\. Identical to (\S+)$",
    },
    "zh_TW": {
        "safety": "檔案將移至資源回收筒，可還原。",
        "count_size": r"\d+ 個檔案 · [\d.]+ (?:B|KB|MB|GB)",
        "exact_reason": r"^Ref 也不會留下。與 (\S+) 完全相同$",
    },
}


def _execute_dialog_open(page) -> bool:
    """True when EXECUTE_DIALOG is mounted AND visible."""
    locator = page.get_by_test_id(EXECUTE_DIALOG)
    return locator.count() > 0 and locator.is_visible()


def _ensure_execute_dialog_closed(page) -> None:
    """Dismiss EXECUTE_DIALOG if it is still up.

    Since the #721 guard (ExecuteDialog's ``onInteractOutside`` calls
    ``e.preventDefault()`` unconditionally), cancelling the delete confirm
    leaves the Execute dialog OPEN — a cascade-close is no longer possible.
    Anything that needs the MAIN window reachable (the language toggle) must
    therefore close it explicitly; this helper stays tolerant of both states
    so it survives a future change in either direction.
    """
    if not _execute_dialog_open(page):
        return
    page.keyboard.press("Escape")
    page.get_by_test_id(EXECUTE_DIALOG).wait_for(state="hidden", timeout=5_000)


def _ensure_execute_dialog_open(page):
    """Open EXECUTE_DIALOG if it is not already up; return its Execute button."""
    if not _execute_dialog_open(page):
        open_execute_dialog(page)
        page.get_by_test_id(EXECUTE_DIALOG).wait_for(state="visible", timeout=10_000)
    execute_btn = page.get_by_test_id(EXECUTE_BTN_EXECUTE)
    execute_btn.wait_for(state="visible", timeout=10_000)
    return execute_btn


def _hide_the_list(page) -> None:
    """From here on the list cannot be read, neither by the server after Execute (then its
    answer has no groups, #1029) nor by the page."""

    def without_groups(route) -> None:
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "groups": None})

    page.route("**/api/execute", without_groups)
    page.route("**/api/manifest?*", lambda route: route.abort())


def _assert_no_failure_and_the_rest_stays(page, gone_group, gone, kept_group, kept) -> None:
    """The files that went leave the screen and the other group stays. The dialog says that the
    list could not be read again, and not that a file failed."""
    for name in gone:
        page.get_by_test_id(row_file_testid(gone_group, name)).wait_for(state="detached", timeout=5_000)
    for name in kept:
        rows = page.get_by_test_id(row_file_testid(kept_group, name)).count()
        assert rows == 1, f"{name!r} was not executed, but it is on the screen {rows} times"
    told = page.get_by_test_id(EXECUTE_DIALOG).get_by_role("alert").inner_text()
    assert told.startswith("Execute has ended, but the list could not be read again."), told
    failed = page.get_by_test_id(EXECUTE_RESULT_FAILED).count()
    assert failed == 0, "Execute worked, but the dialog shows files that failed"


def _patch_locale(base_url: str, locale: str) -> None:
    """PATCH /api/settings to set ui.locale (mirrors s22's helper)."""
    url = f"{base_url.rstrip('/')}/api/settings"
    body = json.dumps({"updates": {"ui.locale": locale}}).encode()
    req = urllib.request.Request(
        url, data=body, method="PATCH", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        resp.read()


def _sheet_text(confirm_sheet, locale_label: str) -> str:
    """The text of the confirm sheet, read once the Recycle-Bin sentence is in it.

    The sheet opens at once, but while the app asks how much room is in the bin, a
    waiting line stands where the sentence goes.
    """
    expect(
        confirm_sheet,
        f"[{locale_label}] the confirm sheet must always carry the Recycle-Bin sentence",
    ).to_contain_text(
        _CONFIRM_COPY[locale_label]["safety"], use_inner_text=True, timeout=10_000
    )
    return confirm_sheet.inner_text()


def _probe_confirm_body(
    page,
    confirm_sheet,
    locale_label: str,
    expected_folder: str,
    expected_rows: int,
    known_basenames: list[str],
) -> None:
    """Assert the #917 confirm body: totals, folder buckets, reason lines,
    the Recycle-Bin sentence, and the pinned (non-scrolling) confirm button.

    Q6's argument for all of it: a bare count «can only be accepted or
    cancelled wholesale», while a list with reasons can be *checked*. Each
    assertion below is one of those affordances actually reaching the screen.
    """
    copy = _CONFIRM_COPY[locale_label]

    # 1. Pinned totals — "N files · X KB".
    totals = page.get_by_test_id(EXECUTE_DELETE_CONFIRM_TOTALS)
    totals.wait_for(state="visible", timeout=5_000)
    totals_text = totals.inner_text().strip()
    assert re.search(copy["count_size"], totals_text), (
        f"[{locale_label}] confirm totals must read '<count> <files> · <size>'; "
        f"got {totals_text!r}"
    )
    print(f"probe_status: s13 confirm[{locale_label}] totals={totals_text!r}")

    # 2. Folder buckets — the header carries the folder AND its own subtotal.
    folders = page.get_by_test_id(EXECUTE_DELETE_CONFIRM_FOLDER)
    assert folders.count() >= 1, (
        f"[{locale_label}] expected at least one folder bucket header in the "
        f"confirm sheet, found {folders.count()}"
    )
    folder_text = folders.nth(0).inner_text()
    assert expected_folder in folder_text, (
        f"[{locale_label}] folder bucket header must name the folder the rows "
        f"live in ({expected_folder!r}); got {folder_text!r}"
    )
    assert re.search(copy["count_size"], folder_text), (
        f"[{locale_label}] folder bucket header must carry its own count+size "
        f"subtotal; got {folder_text!r}"
    )
    print(
        f"probe_status: s13 confirm[{locale_label}] folders={folders.count()} "
        f"first_header={folder_text!r}"
    )

    # 3. One reason line per file, and at least one of them NAMES the Ref.
    reasons = page.get_by_test_id(EXECUTE_DELETE_CONFIRM_REASON)
    assert reasons.count() == expected_rows, (
        f"[{locale_label}] expected one reason line per delete row "
        f"({expected_rows}); got {reasons.count()}"
    )
    reason_texts = [reasons.nth(i).inner_text().strip() for i in range(reasons.count())]
    named_ref = None
    for text in reason_texts:
        match = re.search(copy["exact_reason"], text)
        if match is not None and match.group(1) in known_basenames:
            named_ref = match.group(1)
            break
    assert named_ref is not None, (
        f"[{locale_label}] no reason line names the group's Ref basename "
        f"(expected one of {known_basenames}); got {reason_texts!r}"
    )
    print(
        f"probe_status: s13 confirm[{locale_label}] reasons={reason_texts!r} "
        f"named_ref={named_ref!r}"
    )

    # 4. The safety sentence, verbatim, in both locales.
    sheet_text = _sheet_text(confirm_sheet, locale_label)
    assert copy["safety"] in sheet_text, (
        f"[{locale_label}] the confirm sheet must always carry the "
        f"Recycle-Bin sentence {copy['safety']!r}; got {sheet_text!r}"
    )

    # 5. The confirm button is PINNED outside the scroll area: scrolling the
    #    row list to its bottom must not move the button out of the viewport.
    #    (With a small fixture the list may not overflow at all — the
    #    invariant under test is the pinned layout, which holds either way.)
    page.evaluate(
        """(testid) => {
            const sheet = document.querySelector(`[data-testid="${testid}"]`);
            const scroller = sheet && sheet.querySelector('.overflow-y-auto');
            if (scroller) scroller.scrollTop = scroller.scrollHeight;
        }""",
        EXECUTE_ALL_DELETE_CONFIRM,
    )
    yes_box = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_YES).bounding_box()
    viewport = page.viewport_size
    assert yes_box is not None, (
        f"[{locale_label}] confirm button has no bounding box — it is not "
        "rendered or has zero size"
    )
    assert (
        yes_box["y"] >= 0
        and yes_box["x"] >= 0
        and yes_box["y"] + yes_box["height"] <= viewport["height"]
        and yes_box["x"] + yes_box["width"] <= viewport["width"]
    ), (
        f"[{locale_label}] confirm button must stay inside the viewport after "
        f"the row list is scrolled to the bottom; box={yes_box} "
        f"viewport={viewport}"
    )
    print(
        f"probe_status: s13 confirm[{locale_label}] yes_box_in_viewport=True "
        f"box={yes_box} viewport={viewport}"
    )


# ---------------------------------------------------------------------------
# HTTP helper (mirrors s31 / s51 / s56 — self-contained per convention)
# ---------------------------------------------------------------------------


def _get_manifest(base_url: str, db_path: str) -> dict:
    """Return the full manifest JSON via GET /api/manifest?path=<db_path>.

    Uses urllib (stdlib only) to keep the module dependency-free at import
    time, matching the convention established by s15/s31/s51/s56.
    """
    encoded = urllib.parse.quote(db_path, safe="")
    url = f"{base_url.rstrip('/')}/api/manifest?path={encoded}"
    with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310
        return json.loads(resp.read())


def _extract_decisions(manifest: dict) -> dict[str, str]:
    """Return {basename: user_decision} for all visible manifest items.

    Iterates group["items"] (the server-side serialisation key, NOT "files").
    Empty string means no decision set.  Only rows with outcome=='' appear
    in the manifest (WHERE outcome='' in _LOAD_ALL_SQL).
    """
    decisions: dict[str, str] = {}
    for group in manifest.get("groups", []):
        for file_row in group.get("items", []):
            basename = Path(file_row["file_path"]).name
            decisions[basename] = file_row.get("user_decision", "")
    return decisions


def _basename_to_group(manifest: dict) -> dict[str, str]:
    """Return {basename: group_id(str)} for every visible manifest item."""
    out: dict[str, str] = {}
    for group in manifest.get("groups", []):
        gid = str(group["group_number"])
        for item in group.get("items", []):
            out[Path(item["file_path"]).name] = gid
    return out


# ---------------------------------------------------------------------------
# Scenario entry point
# ---------------------------------------------------------------------------


def run(*, base_url: str) -> None:
    """Three independent phases against the destructive execute round-trip:

    1. The original all-delete round-trip (unchanged — see the module
       docstring's "Web slice" section).
    2. The MIXED-MANIFEST pre-execute gate phase added for #733 (see the
       module docstring's "MIXED-MANIFEST phase" section) — a fresh scan,
       fresh tmpdir, fresh manifest, run in its own PWContext so it starts
       from a clean app state independent of phase 1's outcome.
    3. The MISSING-FILE phase added for #742 — a delete-decided row whose
       source file vanished before Execute runs renders in the new
       'Files Not Found' summary section (see
       ``_run_missing_file_phase``'s docstring).
    """
    _run_full_delete_phase(base_url)
    _run_mixed_manifest_phase(base_url)
    _run_missing_file_phase(base_url)


def _run_full_delete_phase(base_url: str) -> None:
    """Destructive execute round-trip: scan copies → mark all delete → Execute.

    Copies the 5 near-duplicate fixture JPEGs into an isolated tmpdir before
    scanning, so POST /api/execute deletes only the copies (which go to the
    OS recycle bin via send2trash) and never touches the repo sandbox files.
    """
    # ── Set up tmpdir with fresh copies of the fixture ───────────────────────
    tmpdir = tempfile.mkdtemp(prefix="qa_s13_")
    try:
        # Copy each fixture file into tmpdir.
        copied_paths: list[str] = []
        for basename in _FIXTURE_BASENAMES:
            src = _NEAR_DUPS_DIR / basename
            dst = os.path.join(tmpdir, basename)
            shutil.copy(str(src), dst)
            copied_paths.append(dst)

        db_path = os.path.join(tmpdir, "s13_manifest.db")

        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")

            # ── Step 1: scan the tmpdir copies ───────────────────────────────
            run_scan(
                page,
                sources=[tmpdir],
                output_path=db_path,
                scan_timeout=120_000,
            )

            # ── Step 2: read manifest; extract group_id + basenames ───────────
            # Mirror s15 exactly: first_group["group_number"] cast to str.
            manifest = _get_manifest(base_url, db_path)
            assert manifest["total_groups"] >= 1, (
                f"Expected at least 1 group after scanning near-duplicate "
                f"copies, got total_groups={manifest['total_groups']}"
            )
            first_group = manifest["groups"][0]
            group_id = str(first_group["group_number"])

            # Confirm all 5 basenames are present in the first group.
            present_basenames = [
                Path(f["file_path"]).name
                for f in first_group.get("items", [])
            ]
            assert len(present_basenames) == 5, (
                f"Expected 5 near-duplicate rows in group {group_id}, "
                f"got {len(present_basenames)}: {sorted(present_basenames)}"
            )

            # ── Step 3: mark each row 'delete' via the context menu ───────────
            # Drives the same write-path as s15 step (a), repeated for all 5.
            for basename in present_basenames:
                row_tid = row_file_testid(group_id, basename)
                right_click_row(page, row_tid)
                click_context_item(page, CTX_SET_ACTION_DELETE)

            # ── Step 4: verify all 5 items carry user_decision='delete' ───────
            post_decision = _get_manifest(base_url, db_path)
            decisions = _extract_decisions(post_decision)
            for basename in present_basenames:
                assert decisions.get(basename) == "delete", (
                    f"Pre-execute: expected user_decision='delete' for "
                    f"{basename!r}, got {decisions.get(basename)!r}"
                )

            # ── Step 5: open the execute dialog ──────────────────────────────
            open_execute_dialog(page)
            page.get_by_test_id(EXECUTE_DIALOG).wait_for(
                state="visible", timeout=10_000
            )

            # ── Step 6: click Execute → all-delete safety gate fires ──────────
            # All rows are marked 'delete', so the frontend surfaces the
            # EXECUTE_ALL_DELETE_CONFIRM sheet before proceeding.
            execute_btn = page.get_by_test_id(EXECUTE_BTN_EXECUTE)
            execute_btn.wait_for(state="visible", timeout=10_000)
            _check_places(page, execute_btn, copied_paths)
            execute_btn.click()

            # ── Step 7: wait for the all-delete confirmation sheet ────────────
            confirm_sheet = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM)
            confirm_sheet.wait_for(state="visible", timeout=10_000)

            # Sanity: the confirmation sheet body should mention a digit (the
            # count of files to be deleted).  This is a soft check — we do not
            # assert the exact wording to avoid coupling to copy changes.
            confirm_text = _sheet_text(confirm_sheet, "en")
            assert re.search(r"[1-9]", confirm_text), (
                f"All-delete confirmation sheet text does not mention a row "
                f"count (expected at least one digit 1-9): {confirm_text!r}"
            )

            # ── Step 8: click Yes to confirm and fire POST /api/execute ───────
            confirm_yes = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_YES)
            confirm_yes.wait_for(state="visible", timeout=5_000)
            with await_execute(page):
                confirm_yes.click()

            # ── Step 9: wait for the execute to COMPLETE ──────────────────────
            # The web execute dialog does NOT auto-close on completion — the
            # store replaces manifest.groups from the server response but leaves
            # executeOpen=true (useAppStore.executeDecisions, ~line 414).  The
            # completion signal is therefore the manifest emptying, NOT the
            # dialog hiding.  Poll GET /api/manifest until total_files==0 (every
            # row now has outcome='deleted' and is filtered out by WHERE
            # outcome='' in _LOAD_ALL_SQL).
            deadline = time.monotonic() + 30.0
            post_execute = _get_manifest(base_url, db_path)
            while post_execute.get("total_files", -1) != 0:
                if time.monotonic() >= deadline:
                    raise AssertionError(
                        "Timed out after 30s waiting for total_files==0 after "
                        f"Execute; last total_files={post_execute.get('total_files')} "
                        f"groups={post_execute.get('groups', [])}"
                    )
                time.sleep(0.5)
                post_execute = _get_manifest(base_url, db_path)

            # ── Step 10: ABSENCE-BASED assertions (see docstring) ─────────────
            #
            # (a) total_files==0 confirmed by the poll above — the group vanished
            #     because all rows have outcome='deleted' (do NOT assert
            #     item['outcome']; deleted rows are absent, not visible).
            assert post_execute["total_files"] == 0  # invariant held by the poll

            # (b) Every copied file must be gone from disk.  POST /api/execute
            #     calls send2trash (recycle=true default), which moves files to
            #     the OS recycle bin.  The tmpdir path is the authoritative
            #     check — files are gone from that path.
            still_present = [p for p in copied_paths if os.path.exists(p)]
            assert not still_present, (
                f"POST /api/execute should have deleted all 5 copied files "
                f"but {len(still_present)} are still on disk:\n"
                + "\n".join(f"  {p}" for p in still_present)
            )

    finally:
        # Clean up the tmpdir.  Any files that survive the execute call
        # (e.g. if the test failed before Execute) are removed here so the
        # machine's filesystem stays tidy across repeated runs.
        shutil.rmtree(tmpdir, ignore_errors=True)


def _check_places(page, execute_btn, paths: list[str]) -> None:
    """Drives where files do not simply go to the Recycle Bin (R-EXEC-5). This computer has
    none, so the page gets the answer of one that has."""
    nothing = {"files": 0, "bytes": 0, "waiting_files": 0, "waiting_bytes": 0,
               "large_files": 0, "large_bytes": 0, "is_known": True}
    drives = {
        "C:": nothing | {"kind": "bin", "waiting_files": 3, "waiting_bytes": 9_000_000},
        "D:": nothing | {"kind": "gone", "files": 2, "bytes": 5_000_000},
        "E:": nothing | {"kind": "bin", "large_files": 1, "large_bytes": 7_000_000_000},
        "N:": nothing | {"kind": "away", "files": 4, "bytes": 8_000_000},
    }
    page.route(re.compile(r"/api/execute/question$"), lambda route: route.fulfill(json={"drives": drives}))
    sent: list[dict] = []

    def not_really(route) -> None:
        sent.append(route.request.post_data_json)
        route.fulfill(status=409, json={"detail": {"code": "execute_already_running"}})

    page.route(re.compile(r"/api/execute$"), not_really)

    execute_btn.click()
    sheet = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM)
    yes = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_YES)
    no_room, too_large = page.get_by_test_id(SIMPLE_NO_ROOM).nth(0), page.get_by_test_id(SIMPLE_NO_ROOM).nth(1)
    expect(no_room).to_contain_text("3 files do not fit")
    expect(no_room.get_by_role("button")).to_be_visible()
    expect(too_large).to_contain_text("1 file is larger than the Recycle Bin")
    expect(too_large.get_by_role("button")).to_be_hidden()  # to empty the bin does not help
    expect(page.get_by_test_id(SIMPLE_AWAY)).to_contain_text("4 files are on a drive that does not answer")
    expect(page.get_by_test_id(SIMPLE_GONE_TICK)).to_have_count(1)
    expect(sheet).to_contain_text("has no recycle bin")
    expect(sheet).not_to_contain_text("can be restored")
    expect(yes).to_be_disabled()
    page.get_by_test_id(SIMPLE_GONE_TICK).check()
    expect(yes).to_have_text("Delete 2 files for good")
    expect(yes).to_be_in_viewport()

    # Cancel forgets the tick.
    page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_NO).click()
    execute_btn.click()
    expect(page.get_by_test_id(SIMPLE_GONE_TICK)).not_to_be_checked()
    page.get_by_test_id(SIMPLE_GONE_TICK).check()
    with await_execute(page):
        yes.click()
    print(f"probe_status: s13 places sent for_good={[body['for_good'] for body in sent]}")
    assert [body["for_good"] for body in sent] == [["D:"]], sent
    assert all(os.path.exists(path) for path in paths), "a file is gone"
    page.unroute(re.compile(r"/api/execute/question$"))
    page.unroute(re.compile(r"/api/execute$"))


# ---------------------------------------------------------------------------
# Mixed-manifest phase (#733)
# ---------------------------------------------------------------------------


def _run_mixed_manifest_phase(base_url: str) -> None:
    """Prove the pre-execute confirm fires on a PARTIALLY-delete manifest.

    Group A (2 files) is marked entirely 'delete' — a complete-delete group.
    Group B (3 files) has exactly ONE row marked 'ignore' and two left
    undecided — never complete-delete. The old whole-scope gate only fired
    when 100% of the decided scope was 'delete'; since group B's 'ignore' row
    is also decided, the pre-#733 scope was NOT 100% delete and the confirm
    was silently skipped. See the module docstring's "MIXED-MANIFEST phase"
    section for the full contract.
    """
    tmpdir = tempfile.mkdtemp(prefix="qa_s13_mixed_")
    db_path = os.path.join(tmpdir, "s13_mixed_manifest.db")
    try:
        for src, names in (
            (_MIXED_SRC_A, _MIXED_GROUP_A_BASENAMES),
            (_MIXED_SRC_B, _MIXED_GROUP_B_BASENAMES),
        ):
            assert src.exists(), (
                f"exif-edge fixture missing: {src} "
                "(expected qa/sandbox/exif-edge/ with tz_offset.jpg + subsecond.jpg)"
            )
            for name in names:
                shutil.copy(str(src), os.path.join(tmpdir, name))

        group_a_paths = [os.path.join(tmpdir, n) for n in _MIXED_GROUP_A_BASENAMES]
        group_b_paths = [os.path.join(tmpdir, n) for n in _MIXED_GROUP_B_BASENAMES]
        ignore_path = group_b_paths[0]
        undecided_b_basenames = _MIXED_GROUP_B_BASENAMES[1:]

        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")

            # ── Step 1: scan the tmpdir copies → two distinct groups ──────────
            run_scan(page, sources=[tmpdir], output_path=db_path, scan_timeout=60_000)

            manifest = _get_manifest(base_url, db_path)
            b2g = _basename_to_group(manifest)
            all_basenames = _MIXED_GROUP_A_BASENAMES + _MIXED_GROUP_B_BASENAMES
            for name in all_basenames:
                assert name in b2g, (
                    f"{name!r} missing from the manifest after scan — b2g={b2g}"
                )
            a_ids = {b2g[n] for n in _MIXED_GROUP_A_BASENAMES}
            b_ids = {b2g[n] for n in _MIXED_GROUP_B_BASENAMES}
            assert len(a_ids) == 1 and len(b_ids) == 1 and a_ids != b_ids, (
                f"Each cluster must form exactly one group and stay separate: "
                f"A={sorted(a_ids)} B={sorted(b_ids)}"
            )
            group_a_id = a_ids.pop()
            group_b_id = b_ids.pop()
            print(
                f"probe_status: s13 mixed groups A={group_a_id} B={group_b_id} "
                f"total_groups={manifest.get('total_groups')}"
            )

            # ── Step 2: mark group A entirely 'delete'; stage group B's ONE
            #    'ignore' row; leave the other two group-B rows undecided ─────
            for name in _MIXED_GROUP_A_BASENAMES:
                right_click_row(page, row_file_testid(group_a_id, name))
                click_context_item(page, CTX_SET_ACTION_DELETE)
            set_row_decision(
                page,
                row_decision_testid(group_b_id, _MIXED_GROUP_B_BASENAMES[0]),
                "Skip",
            )

            pre_decisions = _extract_decisions(_get_manifest(base_url, db_path))
            for name in _MIXED_GROUP_A_BASENAMES:
                assert pre_decisions.get(name) == "delete", (
                    f"setup: group-A {name!r} expected decision 'delete', got "
                    f"{pre_decisions.get(name)!r}"
                )
            assert pre_decisions.get(_MIXED_GROUP_B_BASENAMES[0]) == "ignore", (
                f"setup: group-B ignore row expected decision 'ignore', got "
                f"{pre_decisions.get(_MIXED_GROUP_B_BASENAMES[0])!r}"
            )
            for name in undecided_b_basenames:
                assert pre_decisions.get(name) == "", (
                    f"setup: group-B {name!r} must stay undecided, got "
                    f"{pre_decisions.get(name)!r}"
                )

            # ── Step 3: open the execute dialog, click Execute (unscoped) ─────
            open_execute_dialog(page)
            page.get_by_test_id(EXECUTE_DIALOG).wait_for(
                state="visible", timeout=10_000
            )
            execute_btn = page.get_by_test_id(EXECUTE_BTN_EXECUTE)
            execute_btn.wait_for(state="visible", timeout=10_000)
            execute_btn.click()

            # ── Step 4: the #733 fix — confirm DOES appear on a manifest that
            #    is only PARTIALLY delete overall (group A qualifies, group B
            #    does not) ────────────────────────────────────────────────────
            confirm_sheet = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM)
            confirm_sheet.wait_for(state="visible", timeout=10_000)
            confirm_text = _sheet_text(confirm_sheet, "en")
            assert group_a_id in confirm_text, (
                f"All-delete confirm body must name the qualifying group "
                f"({group_a_id!r}) so the user knows which group triggered "
                f"it; got: {confirm_text!r}"
            )
            print(f"probe_status: s13 mixed confirm_text={confirm_text!r}")

            # ── Step 4b (#917): the auditable body, in English ────────────────
            # Group A is a byte-identical pair whose BOTH rows are marked delete,
            # so the sheet shows one folder bucket, two reason lines, and the Ref
            # row's sibling says that the Ref does not stay either.
            _probe_confirm_body(
                page,
                confirm_sheet,
                "en",
                # The leaf dir name, not the absolute path: the manifest stores
                # the native Windows path and the assertion must not hinge on
                # separator style.
                os.path.basename(tmpdir),
                len(_MIXED_GROUP_A_BASENAMES),
                _MIXED_GROUP_A_BASENAMES,
            )

            # ── Step 5: drive NO first — cancel must be a true no-op ──────────
            confirm_no = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_NO)
            confirm_no.wait_for(state="visible", timeout=5_000)
            confirm_no.click()
            confirm_sheet.wait_for(state="hidden", timeout=5_000)

            # HISTORICAL (kept because the probe below still reports it):
            # DeleteConfirmDialog is a SIBLING Radix Dialog, not nested inside
            # ExecuteDialog's DOM (ExecuteDialog.tsx renders
            # ``<><DeleteConfirmDialog/><Dialog ...EXECUTE_DIALOG/></>``), so
            # dismissing it once registered as an interact-outside on
            # ExecuteDialog and cascade-closed it — the same shape s34/s53
            # document for the nested LOCK_CONFIRM_DIALOG. #721 ended that:
            # ExecuteDialog's ``onInteractOutside`` now calls
            # ``e.preventDefault()`` UNCONDITIONALLY (ExecuteDialog.tsx, the
            # #721 comment block), so Cancel leaves the Execute dialog OPEN and
            # the probe below reports False. The steps that follow do not
            # assume either way — they use ``_ensure_execute_dialog_{closed,open}``.
            execute_dialog_closed_after_cancel = (
                page.get_by_test_id(EXECUTE_DIALOG).count() == 0
                or not page.get_by_test_id(EXECUTE_DIALOG).is_visible()
            )
            print(
                "probe_status: s13 mixed execute_dialog_closed_after_cancel="
                f"{execute_dialog_closed_after_cancel}"
            )

            still_all_present = [
                p for p in group_a_paths + group_b_paths if not os.path.exists(p)
            ]
            assert not still_all_present, (
                f"Cancel must delete nothing; missing from disk: {still_all_present}"
            )
            post_cancel_decisions = _extract_decisions(_get_manifest(base_url, db_path))
            assert post_cancel_decisions == pre_decisions, (
                "Cancel must leave every decision unchanged. "
                f"pre={pre_decisions} post={post_cancel_decisions}"
            )

            # ── Step 5b (#917): the same body again, in zh_TW ─────────────────
            # Cancel dropped us back to the main tree (the divergence noted
            # above), so the language toggle is reachable. Both catalogs must
            # carry the whole body — a key missing from zh_TW renders English
            # and is exactly the leak s22 exists to catch, one dialog deeper.
            _ensure_execute_dialog_closed(page)
            page.get_by_test_id(MAIN_LANG_TOGGLE).click()
            page.wait_for_function(
                """() => {
                    const el = document.querySelector('[data-testid="main-scan-button"]');
                    return el && el.innerText.trim() === '掃描';
                }""",
                timeout=15_000,
            )
            execute_btn = _ensure_execute_dialog_open(page)
            execute_btn.click()
            confirm_sheet.wait_for(state="visible", timeout=10_000)
            _probe_confirm_body(
                page,
                confirm_sheet,
                "zh_TW",
                os.path.basename(tmpdir),
                len(_MIXED_GROUP_A_BASENAMES),
                _MIXED_GROUP_A_BASENAMES,
            )
            page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_NO).click()
            confirm_sheet.wait_for(state="hidden", timeout=5_000)

            # Back to English before the rest of the phase (and before any
            # later scenario in the batch inherits a zh_TW settings.json —
            # the `finally` below re-asserts it even if an assert fires here).
            _ensure_execute_dialog_closed(page)
            page.get_by_test_id(MAIN_LANG_TOGGLE).click()
            page.wait_for_function(
                """() => {
                    const el = document.querySelector('[data-testid="main-scan-button"]');
                    return el && el.innerText.trim() === 'Scan';
                }""",
                timeout=15_000,
            )

            # ── Step 5c (#917 review, HIGH): the confirm follows the SCOPE ────
            # "Execute (only selected)" sends scope_paths=selection. The confirm
            # must list exactly the selected row — listing the whole group would
            # name a file the run will NOT delete and pin a total the server
            # then contradicts. Group A holds two delete rows; select ONE.
            execute_btn = _ensure_execute_dialog_open(page)
            selected_basename = _MIXED_GROUP_A_BASENAMES[1]
            other_basename = _MIXED_GROUP_A_BASENAMES[0]
            click_row(page, execute_row_testid(group_a_id, selected_basename))
            exec_selected_btn = page.get_by_test_id(EXECUTE_BTN_EXECUTE_SELECTED)
            exec_selected_btn.wait_for(state="visible", timeout=10_000)
            exec_selected_btn.click()
            confirm_sheet.wait_for(state="visible", timeout=10_000)

            scoped_reasons = page.get_by_test_id(EXECUTE_DELETE_CONFIRM_REASON)
            scoped_reason_texts = [
                scoped_reasons.nth(i).inner_text()
                for i in range(scoped_reasons.count())
            ]
            scoped_totals = (
                page.get_by_test_id(EXECUTE_DELETE_CONFIRM_TOTALS).inner_text().strip()
            )
            scoped_sheet_text = _sheet_text(confirm_sheet, "en")
            # The ROW list with the reason lines subtracted. The out-of-scope
            # row's basename legitimately appears INSIDE a reason line — it is
            # group A's Ref, and "Identical to <ref>" must keep naming it
            # whether or not the Ref itself was selected. What must not appear
            # is a ROW for it.
            listed_rows_text = scoped_sheet_text
            for text in scoped_reason_texts:
                listed_rows_text = listed_rows_text.replace(text, "")
            print(
                f"probe_status: s13 confirm[scoped] totals={scoped_totals!r} "
                f"reasons={scoped_reason_texts!r} selected={selected_basename!r}"
            )

            assert len(scoped_reason_texts) == 1, (
                "Execute-selected confirm must list exactly the 1 selected row; "
                f"got {len(scoped_reason_texts)} reason lines: {scoped_reason_texts!r}"
            )
            assert re.search(r"\b1 file\b", scoped_totals), (
                "Execute-selected confirm total must say '1 file' (the row the "
                f"server will be sent); got {scoped_totals!r}"
            )
            assert selected_basename in listed_rows_text, (
                f"the selected row {selected_basename!r} is missing from the "
                f"scoped confirm's row list; got {listed_rows_text!r}"
            )
            assert other_basename not in listed_rows_text, (
                f"the UNSELECTED row {other_basename!r} is listed as a ROW in "
                "the scoped confirm — the dialog is naming a file "
                f"Execute-selected will not delete; got {listed_rows_text!r}"
            )

            page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_NO).click()
            confirm_sheet.wait_for(state="hidden", timeout=5_000)
            # Cancel is a no-op: both group-A files must still be on disk, so
            # the unscoped Execute below still has both to delete.
            for path in group_a_paths:
                assert os.path.exists(path), (
                    f"Cancelling the scoped confirm must delete nothing; "
                    f"{path!r} is gone"
                )

            # ── Step 6: Execute again, drive YES this time ────────────────────
            execute_btn = _ensure_execute_dialog_open(page)
            execute_btn.click()
            confirm_sheet.wait_for(state="visible", timeout=10_000)
            confirm_yes = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_YES)
            confirm_yes.wait_for(state="visible", timeout=5_000)
            _hide_the_list(page)
            with await_execute(page):
                confirm_yes.click()
            _assert_no_failure_and_the_rest_stays(
                page, group_a_id, _MIXED_GROUP_A_BASENAMES, group_b_id, undecided_b_basenames
            )

            # Unscoped commit (scope_paths=null) applies to EVERY decided row —
            # group A's 2 deletes AND group B's 1 ignore row. Poll until BOTH
            # leave the manifest: delete outcomes are finalized PER FILE inside
            # the execute call but ignore rows are finalized in one batch at
            # the END (execute_service), so group A's absence alone is not the
            # full completion signal — a GET landing between the two commits
            # still shows the ignore row (observed as a CI-only flake; local
            # runs never hit the window).
            deadline = time.monotonic() + 30.0
            post_execute = _get_manifest(base_url, db_path)
            post_b2g = _basename_to_group(post_execute)
            while (
                any(n in post_b2g for n in _MIXED_GROUP_A_BASENAMES)
                or _MIXED_GROUP_B_BASENAMES[0] in post_b2g
            ):
                if time.monotonic() >= deadline:
                    raise AssertionError(
                        "Timed out after 30s waiting for group A + the ignore "
                        "row to leave the manifest; last "
                        f"groups={post_execute.get('groups', [])}"
                    )
                time.sleep(0.5)
                post_execute = _get_manifest(base_url, db_path)
                post_b2g = _basename_to_group(post_execute)

            # ── Step 7: post-execute assertions ────────────────────────────────
            # (a) group A's files gone from disk.
            a_surviving = [p for p in group_a_paths if os.path.exists(p)]
            assert not a_surviving, (
                f"group-A files should have been deleted but remain on disk: "
                f"{a_surviving}"
            )
            # (b) group B's two undecided files still on disk AND still visible
            #     in the manifest with user_decision=='' (never touched).
            b_undecided_paths = group_b_paths[1:]
            missing_b_undecided = [
                p for p in b_undecided_paths if not os.path.exists(p)
            ]
            assert not missing_b_undecided, (
                f"group-B undecided files must survive Execute but are gone: "
                f"{missing_b_undecided}"
            )
            post_decisions = _extract_decisions(post_execute)
            for name in undecided_b_basenames:
                assert name in post_decisions, (
                    f"group-B undecided {name!r} must remain visible in the "
                    f"manifest, got basenames={sorted(post_decisions)}"
                )
                assert post_decisions[name] == "", (
                    f"group-B undecided {name!r} decision must stay '', got "
                    f"{post_decisions[name]!r}"
                )
            # (c) the ignore row was FINALIZED: file remains on disk but its
            #     basename vanished from the manifest (outcome='ignored' is
            #     filtered by WHERE outcome='' — absence-based, same contract
            #     as the primary phase's deleted rows).
            assert os.path.exists(ignore_path), (
                f"the 'ignore' row's file must remain on disk (ignore never "
                f"deletes): {ignore_path}"
            )
            assert _MIXED_GROUP_B_BASENAMES[0] not in post_decisions, (
                f"the 'ignore' row must be ABSENT from GET /api/manifest after "
                f"Execute (outcome='ignored' filtered by WHERE outcome=''), but "
                f"{_MIXED_GROUP_B_BASENAMES[0]!r} is still present: "
                f"{sorted(post_decisions)}"
            )
            print("probe_status: s13 mixed-manifest gate + commit OK")
    finally:
        # The zh_TW round-trip above persists ui.locale via PATCH /api/settings,
        # so an assertion firing mid-switch would leave every LATER scenario in
        # the batch running in Chinese (s22's own restore-step reasoning).
        try:
            _patch_locale(base_url, "en")
        except Exception as exc:  # pragma: no cover — best-effort restore
            print(f"probe_status: s13 locale restore FAILED: {exc!r}")
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Missing-file phase (#742 — Files-Not-Found summary section)
# ---------------------------------------------------------------------------


def _run_missing_file_phase(base_url: str) -> None:
    """A delete-decided row whose source file vanished before Execute runs
    surfaces in the 'Files Not Found' summary section (#742), not a silent
    no-op or a crash.

    Deterministic forcing of the 'missing' outcome (unlike 'failed', which
    would need a real OS-level sharing violation/permission error — not
    reliably forceable from a black-box browser driver): mark exactly one
    file 'delete', then ``os.remove()`` it directly — simulating a stale
    path (drive unmounted mid-review, external cleanup pass) — before
    clicking Execute. ``_load_decided_rows`` (core/app_service/execute_service.py)
    still returns the path from SQLite (the row-identity source of truth,
    #123/s24 precedent); the pre-delete ``os.path.exists()`` check inside
    ``execute_decisions`` (execute_service.py:190) is what routes it to
    ``missing`` instead of attempting ``send2trash`` — so this never reaches
    ``DeleteService`` at all, and 'Files Failed to Delete' must NOT render.

    Only ONE of the two group members is marked 'delete' (its pair is left
    undecided) so the group is never "complete-delete" — the #733 all-delete
    confirm gate does not fire, and clicking Execute commits immediately.
    """
    tmpdir = tempfile.mkdtemp(prefix="qa_s13_missing_")
    db_path = os.path.join(tmpdir, "s13_missing_manifest.db")
    try:
        # Two copies of the same source file form one exact-dup group — a
        # lone scanned file would be a singleton and dropped by the review
        # load's orphan-skip (manifest_repository), same constraint s24 works
        # around.
        basename = "s13_missing_00.jpg"
        basename_pair = "s13_missing_01.jpg"
        src = _NEAR_DUPS_DIR / _FIXTURE_BASENAMES[0]
        dst = os.path.join(tmpdir, basename)
        dst_pair = os.path.join(tmpdir, basename_pair)
        shutil.copy(str(src), dst)
        shutil.copy(str(src), dst_pair)

        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")

            run_scan(page, sources=[tmpdir], output_path=db_path, scan_timeout=60_000)

            manifest = _get_manifest(base_url, db_path)
            assert manifest["total_groups"] >= 1, (
                f"expected at least 1 group after scanning the missing-file "
                f"fixture pair, got total_groups={manifest['total_groups']}"
            )
            group = manifest["groups"][0]
            group_id = str(group["group_number"])
            present = {Path(f["file_path"]).name for f in group.get("items", [])}
            assert basename in present, (
                f"{basename!r} missing from group {group_id} items: {sorted(present)}"
            )

            # Mark ONLY the target file 'delete'; its pair stays undecided so
            # the group is not complete-delete (no all-delete confirm gate).
            right_click_row(page, row_file_testid(group_id, basename))
            click_context_item(page, CTX_SET_ACTION_DELETE)

            # ── ORPHAN: remove the file directly, bypassing the app ──────────
            os.remove(dst)
            assert not os.path.exists(dst), f"setup: {dst} still on disk after os.remove"

            open_execute_dialog(page)
            page.get_by_test_id(EXECUTE_DIALOG).wait_for(state="visible", timeout=10_000)
            execute_btn = page.get_by_test_id(EXECUTE_BTN_EXECUTE)
            execute_btn.wait_for(state="visible", timeout=10_000)
            execute_btn.click()

            # The group is NOT complete-delete (its pair is undecided), so no
            # DeleteConfirmDialog interrupts — the commit fires immediately.
            missing_section = page.get_by_test_id(EXECUTE_RESULT_MISSING)
            missing_section.wait_for(state="visible", timeout=15_000)
            missing_text = missing_section.inner_text()
            assert basename in missing_text, (
                f"'Files Not Found' section must name the orphaned file "
                f"{basename!r}; got: {missing_text!r}"
            )
            assert page.get_by_test_id(EXECUTE_RESULT_FAILED).count() == 0, (
                "no delete was ever attempted (missing short-circuits before "
                "send2trash), so 'Files Failed to Delete' must not render"
            )
            # The pair was never touched — still on disk.
            assert os.path.exists(dst_pair), (
                f"the undecided pair file must survive Execute untouched: {dst_pair}"
            )
            print(
                "probe_status: s13 missing-file section OK "
                f"missing_text={missing_text!r}"
            )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
