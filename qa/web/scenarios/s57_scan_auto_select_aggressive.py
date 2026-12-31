"""Web scenario s57 — auto-select aggressive mode (#393).

Ported from the desktop s57_scan_auto_select_aggressive driver.

Qt intent:
  - Expand ScanDialog's "Advanced settings"; assert the "Also mark all other
    files for delete" sub-checkbox defaults OFF; enable the parent "Auto select
    after scan", then enable the aggressive sub-option; scan near-duplicates.
  - On completion the keeper (q95) gets user_decision="" + is_locked=1 (the s49
    contract). The desktop marked EVERY other file of the group for delete. Since
    2026-12-31 the scan marks only proven copies: the others stay, at any setting.

Web slice:
  - The aggressive sub-checkbox (SCAN_AGGRESSIVE_DELETE) is disabled until the
    parent auto-select (SCAN_AUTO_SELECT) is on. The driver expands Advanced,
    asserts the sub defaults OFF, enables the parent, enables the sub, scans, and
    reads user_decision / is_locked from GET /api/manifest.

Qt divergence:
  D1. Manifest read via GET /api/manifest JSON vs Qt SQLite.
  D2. No scan-log "Auto-select aggressive" probe (ScanProgress unmounts on SSE
      finished — fast-CI flake); the aggressive write is asserted from the
      manifest decisions instead.
  D3. PLATFORM-DEPENDENT classification: which quality variants land as
      duplicates vs the ref-tier reference depends on the JPEG pHash, which
      differs by platform (q88 is EXACT on Windows but ref-tier action='' on the
      Linux CI runner). None is a proven copy of the kept file, so all of them stay,
      also with the confirm threshold at "medium", which admits similar photos. That
      the option marks anything is shown by the pairs in the scans below.

Second scan, two files of one photo (qa/web/_metadata_twins.py), default rules:
  - The scan calls the file with fewer details its original and the score keeps
    the other one. Both hold the same compressed picture, so the original is
    marked for delete and the group needs no decision by hand.
  - The same pair with one spot retouched: both files stay.

Third scan, a photo and the smaller copy a messenger makes of it (qa/web/_small_copy.py):
  - The copy stays. Its reason says that it looks like a smaller copy.
  - The copy shows another amount (one digit): it stays without that hint.

Fourth scan, two files the scan calls exact copies that are none (qa/web/_lookalikes.py):
two colourings of one photo, and one saved again at a lower quality. Nothing is marked.

Fifth scan, a photo and the same picture in a file of an online album (qa/web/_small_copy.py):
  - Nothing is marked. The reason of that file says what it is, and Keep best
    (the suggestion in the list) offers it.
  - The other file shows another amount (one digit): no hint, and nothing is offered.

Sixth scan, a video and the same one with a rating in it (qa/web/_movie_twins.py):
  - The rated file stays and the plain one is marked. Without exiftool both stay.
  - One byte of the picture differs: they are no group, and nothing is marked.

Desktop source: the s57_scan_auto_select_aggressive driver (removed with #646)
Fixture:        qa/sandbox/near-duplicates/ (5 JPEGs; q95 = keeper)
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from qa.web._lookalikes import write_lookalikes
from qa.web._metadata_twins import write_metadata_twins
from qa.web._movie_twins import write_movie_twins
from qa.web._small_copy import write_same_pixels, write_small_copy
from qa.web._pw import PWContext
from qa.web._invariants import (
    add_scan_source,
    open_scan_dialog,
    set_output_path,
    start_scan,
    wait_manifest_loaded,
)
from qa.web.testid_constants import (
    SCAN_ADVANCED,
    SCAN_AGGRESSIVE_DELETE,
    SCAN_AUTO_SELECT,
    SCAN_CONFIRM_BELOW,
)

_REPO = Path(__file__).resolve().parents[3]
_NEAR_DUPS_DIR = str(_REPO / "qa" / "sandbox" / "near-duplicates")
_EXPECTED_KEEPER = "neardup_00_q95.jpg"
_EXPECTED_NON_KEEPERS = {
    "neardup_01_q88.jpg",
    "neardup_02_q80.jpg",
    "neardup_03_q72.jpg",
    "neardup_04_q65.jpg",
}
# Other qualities of the kept photo. None is a proven copy, so the scan marks none.


def _get_manifest(base_url: str, db_path: str) -> dict:
    encoded = urllib.parse.quote(db_path, safe="")
    url = f"{base_url.rstrip('/')}/api/manifest?path={encoded}"
    with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310
        return json.loads(resp.read())


def _collect(manifest: dict) -> dict[str, dict]:
    """Return {basename: {action, user_decision, is_locked}} across all groups."""
    out: dict[str, dict] = {}
    for group in manifest.get("groups", []):
        for it in group.get("items", []):
            out[Path(it["file_path"]).name] = {
                "action": it.get("action", "") or "",
                "user_decision": it.get("user_decision", "") or "",
                "is_locked": bool(it.get("is_locked")),
                "reason": it.get("reason", "") or "",
                "suggestion": it.get("suggestion"),
            }
    return out


def _check_metadata_twins(base_url: str, tmpdir: str, *, edited: bool) -> None:
    """Two files of one photo: the scan's original goes unless a spot differs."""
    name = "edited" if edited else "twins"
    folder = Path(tmpdir) / name
    folder.mkdir()
    original, kept = write_metadata_twins(folder, edited=edited)
    _check_pair(base_url, tmpdir, name, kept=kept, other=original, expected="" if edited else "delete")


def _check_small_copy(base_url: str, tmpdir: str, *, changed: bool) -> None:
    """A messenger's smaller copy is named as one and stays."""
    name = "other_amount" if changed else "small_copy"
    folder = Path(tmpdir) / name
    folder.mkdir()
    photo, copy = write_small_copy(folder, changed=changed)
    state = _check_pair(base_url, tmpdir, name, kept=photo, other=copy, expected="")
    assert ("smaller copy" in state[copy.name]["reason"]) is not changed, state


def _check_same_pixels(base_url: str, tmpdir: str, *, changed: bool) -> None:
    """The camera's file stays; the one an album made of it is offered, not marked."""
    name = "pixels_other_amount" if changed else "same_pixels"
    folder = Path(tmpdir) / name
    folder.mkdir()
    photo, saved = write_same_pixels(folder, changed=changed)
    state = _check_pair(base_url, tmpdir, name, kept=photo, other=saved, expected="")
    assert ("very same picture" in state[saved.name]["reason"]) is not changed, state
    assert (state[saved.name]["suggestion"] == "delete") is not changed, state
    assert state[photo.name]["suggestion"] != "delete", state


def _check_lookalikes(base_url: str, tmpdir: str, kind: str) -> None:
    """Looks the same in the scan's small pictures, but is not the same picture."""
    folder = Path(tmpdir) / kind
    folder.mkdir()
    kept, other = write_lookalikes(folder, kind)
    state = _check_pair(base_url, tmpdir, kind, kept=kept, other=other, expected="")
    assert state[other.name]["action"] == "EXACT", f"The pair no longer tests anything: {state}"


def _check_movie_twins(base_url: str, tmpdir: str, *, other_take: bool) -> None:
    """The video without the rating goes, and only when both play the same."""
    name = "movie_other_take" if other_take else "movie_twins"
    folder = Path(tmpdir) / name
    folder.mkdir()
    plain, rated = write_movie_twins(folder, other_take=other_take)
    if other_take:
        assert _scan(base_url, tmpdir, name, folder) == {}, "Two takes are no group."
        return
    # Without exiftool (the CI job) nobody knows the date of a video, so both stay.
    expected = "delete" if shutil.which("exiftool") else ""
    state = _check_pair(base_url, tmpdir, name, kept=rated, other=plain, expected=expected)
    assert "same sound and picture" in state[rated.name]["reason"] + state[plain.name]["reason"], state


def _check_pair(base_url: str, tmpdir: str, name: str, *, kept: Path, other: Path, expected: str) -> dict[str, dict]:
    """Scan one pair of files with aggressive auto-select and the default rules."""
    state = _scan(base_url, tmpdir, name, kept.parent)
    assert state[kept.name]["user_decision"] == "", "The kept file must stay."
    assert state[other.name]["user_decision"] == expected, (
        f"{name}: expected user_decision={expected!r} on {other.name}, got {state[other.name]}"
    )
    assert other.exists() and kept.exists(), "A scan only marks; it must delete nothing."
    return state


def _scan(base_url: str, tmpdir: str, name: str, folder: Path) -> dict[str, dict]:
    """The files in the groups of a scan with aggressive auto-select and the default rules."""
    db_path = os.path.join(tmpdir, f"{name}.db")
    with PWContext(base_url=base_url) as ctx:
        page = ctx.new_page()
        page.goto("/")
        open_scan_dialog(page)
        page.get_by_test_id(SCAN_ADVANCED).click()
        page.get_by_test_id(SCAN_AUTO_SELECT).click()
        page.get_by_test_id(SCAN_AGGRESSIVE_DELETE).click()
        # The first scan left the level at Medium; back to the default.
        page.get_by_test_id(SCAN_CONFIRM_BELOW).select_option("high")
        add_scan_source(page, str(folder), idx=0)
        set_output_path(page, db_path)
        start_scan(page)
        wait_manifest_loaded(page, timeout=60_000)

        state = _collect(_get_manifest(base_url, db_path))
        print(f"probe_status: s57 {name}={state}")
        return state


def run(*, base_url: str) -> None:
    """Enable aggressive auto-select, scan, assert keeper-lock + non-keeper deletes."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s57_")
    db_path = os.path.join(tmpdir, "manifest.db")
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")

            open_scan_dialog(page)

            # Expand Advanced settings; assert the aggressive sub defaults OFF.
            page.get_by_test_id(SCAN_ADVANCED).click()
            aggressive = page.get_by_test_id(SCAN_AGGRESSIVE_DELETE)
            aggressive.wait_for(state="visible", timeout=5_000)
            assert not aggressive.is_checked(), (
                "Aggressive sub-checkbox must default OFF (destructive, opt-in)."
            )

            # Enable parent auto-select, then the aggressive sub-option.
            auto = page.get_by_test_id(SCAN_AUTO_SELECT)
            auto.click()
            assert auto.is_checked(), "Parent auto-select did not turn ON."
            aggressive.click()
            assert aggressive.is_checked(), (
                "Aggressive sub-checkbox did not turn ON after the parent enabled it."
            )
            # At "medium" nothing holds the similar photos back but the rule that they stay
            # (R-SCAN-7); at "high" the threshold would do it too, see s80.
            page.get_by_test_id(SCAN_CONFIRM_BELOW).select_option("medium")

            add_scan_source(page, _NEAR_DUPS_DIR, idx=0)
            set_output_path(page, db_path)
            start_scan(page)
            wait_manifest_loaded(page, timeout=120_000)

            state = _collect(_get_manifest(base_url, db_path))
            print(f"probe_status: s57 state={ {k: state[k] for k in sorted(state)} }")

            assert len(state) == 5, f"Expected 5 near-dup rows, got {sorted(state)}"

            # Keeper: stamped KEEP, canonical-empty decision, NOT locked (PR-3).
            assert _EXPECTED_KEEPER in state, (
                f"Expected keeper {_EXPECTED_KEEPER!r} missing from the manifest."
            )
            keeper = state[_EXPECTED_KEEPER]
            assert keeper["user_decision"] == "", (
                f"{_EXPECTED_KEEPER}.user_decision={keeper['user_decision']!r}, "
                f"expected '' (canonical keep — #425)."
            )
            assert keeper["is_locked"] is False, (
                f"{_EXPECTED_KEEPER}.is_locked={keeper['is_locked']!r}, expected False "
                f"(PR-3: auto-select stamps without a lock)."
            )

            # The others are photos saved again at a lower quality: similar, or called a copy
            # that is not proven. Which is which depends on the platform (docstring D3).
            for name in _EXPECTED_NON_KEEPERS:
                assert name in state, f"Expected non-keeper {name!r} missing from the manifest."
                assert state[name]["user_decision"] == "", (
                    f"{name} is no proven copy and must stay: {state[name]!r}"
                )
                assert state[name]["is_locked"] is False, f"{name} must stay editable."
            assert any(row["action"] == "REVIEW_DUPLICATE" for row in state.values()), (
                "No similar photo in the list: this scan proves nothing."
            )

        # That the option marks at all is what the pairs below show.
        _check_metadata_twins(base_url, tmpdir, edited=False)
        _check_metadata_twins(base_url, tmpdir, edited=True)
        _check_small_copy(base_url, tmpdir, changed=False)
        _check_small_copy(base_url, tmpdir, changed=True)
        _check_same_pixels(base_url, tmpdir, changed=False)
        _check_same_pixels(base_url, tmpdir, changed=True)
        _check_lookalikes(base_url, tmpdir, "colour")
        _check_lookalikes(base_url, tmpdir, "quality")
        _check_movie_twins(base_url, tmpdir, other_take=False)
        _check_movie_twins(base_url, tmpdir, other_take=True)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
