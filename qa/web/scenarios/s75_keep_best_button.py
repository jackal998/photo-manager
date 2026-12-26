"""Web scenario s75 — "Keep best · delete rest" in the group header (#878).

WEB-ONLY. Layout slice G promotes the #744 right-click action to a visible
button on the group header, per open questions Q5: «Promote it to the group
header, and do not add a confirm step — add undo instead … it is the fast path
through the entire screen and a right-click action is invisible to the users
who most need it».

s72 already covers the ACTION's manifest semantics through the context menu.
What this scenario exists for is the three things Q5 attached to the promoted
button, none of which a unit test can settle:

  1. **It never overrides a lock, with no dialog in the way.** The button
     leaves locked rows out, so a locked row keeps both its decision and its
     lock — and, crucially, the user is NOT interrupted by the LockConfirmDialog
     the right-click item still raises. Those are two different flows through
     the same store action, and only a live run exercises the button's.
  2. **The toast says what happened, in the user's language.** Q5 made the
     toast the replacement for a confirm step, so its sentence is the entire
     account of a bulk write: the group, the count, and «1 locked file
     unchanged». Asserted in BOTH locales, because a toast that silently falls
     back to English is exactly the R8 defect the group header itself had.
  3. **Undo actually reverses it.** The toast's Undo is the only way back from
     a bulk decision write. A jsdom test can prove the button dispatches; only
     a live run proves the decisions and locks come BACK — including the lock
     Keep best put on the keeper, which is the thing that would otherwise
     refuse the undo's own write.
  4. **It never leaves a group without a file (R-REVIEW-8).** With the best copy marked
     for delete and locked, the button writes nothing, and the status bar says why.

Fixture: qa/sandbox/near-duplicates/ (5 JPEGs, one group), the fixture of
s72/s73/s74, with the q80 file replaced by a byte copy of the q88 one: Keep best
marks only copies (R-REVIEW-9), and this scenario needs two of them.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from qa.web._pw import PWContext
from qa.web._invariants import run_scan, set_row_decision
from qa.web.testid_constants import (
    MAIN_LANG_TOGGLE,
    MAIN_STATUS_ERROR,
    MAIN_TOAST,
    MAIN_TOAST_UNDO,
    group_keep_best_testid,
    row_decision_testid,
    row_group_testid,
    row_lock_testid,
)

_REPO = Path(__file__).resolve().parents[3]
_NEAR_DUPS_DIR = str(_REPO / "qa" / "sandbox" / "near-duplicates")

_EXPECTED_KEEPER = "neardup_00_q95.jpg"
# Only a copy goes (R-REVIEW-9). A similar file or the reference is never a write
# target — so it is never a row whose lock could be "skipped", and picking it as the
# locked victim would make this scenario green for the wrong reason.
_COPY = "EXACT"


def _with_two_copies(tmpdir: str) -> str:
    folder = Path(tmpdir) / "pictures"
    shutil.copytree(_NEAR_DUPS_DIR, folder)
    shutil.copyfile(folder / "neardup_01_q88.jpg", folder / "neardup_02_q80.jpg")
    return str(folder)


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
                "handled": group.get("handled"),
            }
    return out


def _patch_locale(base_url: str, locale: str) -> None:
    """PATCH /api/settings to set ui.locale — the restore step.

    `ui.locale` is persisted SERVER-side, so a scenario that toggles the
    language leaves every scenario after it in the batch running against a
    zh_TW UI. That is not hypothetical: the first live run of this file left
    the server in zh_TW and s74 then timed out for two minutes waiting on a
    status bar whose English regex could never match 「1 個群組 · 5 個檔案」.
    Same restore contract as s22_language_switch.
    """
    url = f"{base_url.rstrip('/')}/api/settings"
    body = json.dumps({"updates": {"ui.locale": locale}}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method="PATCH",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"PATCH /api/settings failed ({exc.code}): {exc.read().decode()}"
        ) from exc


def _read_shot_date(page) -> "str | None":
    """Text of the first rendered Shot Date cell, or None if the column is shed."""
    # Scoped INSIDE a file row: the column header carries `data-col-basis`, not
    # `data-col`, but scoping anyway keeps this reading a data cell even if that
    # changes — a header hit would make the assertion about a label, not a date.
    return page.evaluate(
        """() => {
  const row = document.querySelector('[data-testid^="row-file-"]');
  const cell = row ? row.querySelector('[data-col="date"]') : null;
  return cell ? cell.textContent.trim() : null;
}"""
    )


def _click_keep_best(page, group_id: str) -> None:
    """Click the header button and block until ITS write has responded."""
    button = page.get_by_test_id(group_keep_best_testid(group_id))
    button.wait_for(state="visible", timeout=10_000)
    with page.expect_response(
        lambda r: "/api/action/decide-group" in r.url
        and r.request.method == "POST",
        timeout=15_000,
    ):
        button.click()
    page.wait_for_timeout(400)


def _click_lock(page, group_id: str, name: str) -> None:
    with page.expect_response(
        lambda r: "/api/lock" in r.url and r.request.method == "PATCH",
        timeout=15_000,
    ):
        page.get_by_test_id(row_lock_testid(group_id, name)).click()


def _best_is_locked_and_marked(
    page, base_url: str, db_path: str, group_id: str, locked_victim: str
) -> None:
    """R-REVIEW-8: Keep best on a group where no file would stay writes nothing.

    The best copy is marked for delete and locked, and no other file is locked. The files
    that are only similar are marked by hand, as Keep best would let them stay. It ends
    with the list as it began.
    """
    control = row_decision_testid(group_id, _EXPECTED_KEEPER)
    began = _collect(_get_manifest(base_url, db_path))
    similar = [name for name, row in began.items() if row["action"] == "REVIEW_DUPLICATE"]
    _click_lock(page, group_id, locked_victim)
    for name in similar:
        set_row_decision(page, row_decision_testid(group_id, name), "Delete")
    set_row_decision(page, control, "Delete")
    _click_lock(page, group_id, _EXPECTED_KEEPER)
    before = _collect(_get_manifest(base_url, db_path))
    assert before[_EXPECTED_KEEPER]["user_decision"] == "delete", before
    assert before[_EXPECTED_KEEPER]["is_locked"] is True, before

    writes: list[str] = []

    def see(request) -> None:
        if "/api/action/decide-group" in request.url:
            writes.append(request.url)

    page.on("request", see)
    page.get_by_test_id(group_keep_best_testid(group_id)).click()
    message = page.get_by_test_id(MAIN_STATUS_ERROR)
    message.wait_for(state="visible", timeout=5_000)
    said = message.inner_text()
    page.remove_listener("request", see)
    after = _collect(_get_manifest(base_url, db_path))
    print(f"probe_status: s75 Keep best with the best copy locked and marked = {said!r}")
    assert "No file of this group would be kept, so nothing was marked" in said, said
    assert "unlock it to keep it" in said, said
    assert writes == [], f"Keep best was sent: {writes}"
    assert after == before, f"Keep best changed the list.\n  before: {before}\n  after: {after}"

    _click_lock(page, group_id, _EXPECTED_KEEPER)
    for name in similar:
        set_row_decision(page, row_decision_testid(group_id, name), "Keep")
    set_row_decision(page, control, "Keep")
    _click_lock(page, group_id, locked_victim)
    ended = _collect(_get_manifest(base_url, db_path))
    assert ended == began, f"The list is not as before.\n  before: {began}\n  now: {ended}"


def run(*, base_url: str) -> None:
    """Lock one duplicate, press the header button, read the toast, undo."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s75_")
    db_path = os.path.join(tmpdir, "manifest.db")
    try:
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto("/")

            # Plain scan — auto-select OFF, every row starts undecided/unlocked.
            run_scan(
                page,
                sources=[_with_two_copies(tmpdir)],
                output_path=db_path,
                scan_timeout=120_000,
            )

            manifest_data = _get_manifest(base_url, db_path)
            assert manifest_data["total_groups"] >= 1, "Expected at least one group"
            group_number = manifest_data["groups"][0]["group_number"]
            group_id = str(group_number)

            pre = _collect(manifest_data)
            assert len(pre) == 5, f"Expected 5 near-dup rows, got {sorted(pre)}"
            for name, row in pre.items():
                assert row["user_decision"] == "" and row["is_locked"] is False, (
                    f"Pre-condition violated: {name} already decided/locked: {row}"
                )

            # The locked victim must be a row the write WOULD otherwise touch —
            # a positively-classified duplicate that is not the keeper. Chosen
            # from the manifest rather than hardcoded: which variant classifies
            # as the ref tier is platform-dependent (s57 D3 / s72).
            duplicates = sorted(
                name
                for name, row in pre.items()
                if name != _EXPECTED_KEEPER and row["action"] == _COPY
            )
            print(f"probe_status: s75 duplicate non-keepers = {duplicates}")
            assert len(duplicates) >= 2, (
                "s75 needs at least two duplicate non-keepers — one to lock and "
                f"one to be marked for deletion. Got {duplicates}."
            )
            locked_victim = duplicates[0]
            expect_deleted = duplicates[1:]

            # ── 1. Lock one duplicate through the UI ────────────────────────
            lock = page.get_by_test_id(row_lock_testid(group_id, locked_victim))
            lock.wait_for(state="visible", timeout=10_000)
            with page.expect_response(
                lambda r: "/api/lock" in r.url and r.request.method == "PATCH",
                timeout=15_000,
            ):
                lock.click()
            page.wait_for_timeout(300)
            after_lock = _collect(_get_manifest(base_url, db_path))
            assert after_lock[locked_victim]["is_locked"] is True, (
                f"s75 setup: {locked_victim} did not lock; the rest of this "
                "scenario would pass while testing nothing about locks."
            )

            # ── 2. Press the header button (EN) ─────────────────────────────
            # Q5's real requirement for this button is BEHAVIOURAL: pressing it
            # must not also collapse the group. A px gap between the button and
            # the caret is not that assertion — with the button flex-pushed to
            # the right end, any viewport wide enough passes it. So read the
            # collapse state either side of the click, and then prove the row
            # DOES still toggle, or "never collapses" would be satisfied by a
            # header whose toggle is broken outright.
            group_row = page.get_by_test_id(row_group_testid(group_id))
            expanded_before = group_row.get_attribute("aria-expanded")

            _click_keep_best(page, group_id)

            expanded_after = group_row.get_attribute("aria-expanded")
            print(
                "probe_status: s75 aria-expanded across the button click = "
                f"{expanded_before!r} → {expanded_after!r}"
            )
            assert expanded_after == expanded_before, (
                "Q5 — clicking 'Keep best · delete rest' changed the group's "
                f"collapse state ({expanded_before!r} → {expanded_after!r}). The "
                "expensive misclick on this screen is collapse-into-bulk-"
                "decision; the button must stop its click reaching the row."
            )

            # The control half of that pair: the row itself still toggles.
            page.get_by_test_id(row_group_testid(group_id)).locator(
                "span", has_text="Group"
            ).first.click()
            page.wait_for_timeout(200)
            toggled = group_row.get_attribute("aria-expanded")
            print(f"probe_status: s75 aria-expanded after a row click = {toggled!r}")
            assert toggled != expanded_after, (
                "Clicking the group header's title did not toggle the group "
                f"(aria-expanded stayed {toggled!r}) — the assertion above would "
                "then be passing because nothing toggles at all."
            )
            page.get_by_test_id(row_group_testid(group_id)).locator(
                "span", has_text="Group"
            ).first.click()
            page.wait_for_timeout(200)

            post = _collect(_get_manifest(base_url, db_path))
            print(f"probe_status: s75 post keep-best state = {post}")

            # Keep best is a decision about the group; Undo (4.) takes that back too.
            assert post[_EXPECTED_KEEPER]["handled"] is True, (
                "The group is not handled after Keep best — it stays on the list "
                "of groups to look at."
            )
            # Q5: «it must never override a lock».
            assert post[locked_victim]["is_locked"] is True, (
                f"Q5 — the keep-best button UNLOCKED {locked_victim}. The button "
                "must leave locked rows out; a locked row keeps its lock."
            )
            assert post[locked_victim]["user_decision"] == "", (
                f"Q5 — the keep-best button wrote "
                f"{post[locked_victim]['user_decision']!r} onto the locked row "
                f"{locked_victim}. A lock means the decision is not the "
                "button's to change."
            )
            for name in expect_deleted:
                assert post[name]["user_decision"] == "delete", (
                    f"The unlocked duplicate {name} is "
                    f"{post[name]['user_decision']!r}, expected 'delete' — the "
                    "button skipped more than the locked row."
                )
            similar = sorted(set(post) - {_EXPECTED_KEEPER, *duplicates})
            assert similar and all(post[name]["user_decision"] == "" for name in similar), (
                f"Files that are only similar must stay: {post}"
            )
            assert post[_EXPECTED_KEEPER]["user_decision"] == "", (
                f"The keeper {_EXPECTED_KEEPER} is "
                f"{post[_EXPECTED_KEEPER]['user_decision']!r}, expected ''."
            )
            assert post[_EXPECTED_KEEPER]["is_locked"] is True, (
                f"The keeper {_EXPECTED_KEEPER} was not locked by the write."
            )

            # ── 3. The toast, in English ────────────────────────────────────
            toast = page.get_by_test_id(MAIN_TOAST)
            toast.wait_for(state="visible", timeout=5_000)
            toast_en = toast.inner_text()
            print(f"probe_status: s75 toast (en) = {toast_en!r}")
            assert f"Group {group_number}" in toast_en, (
                f"The toast does not name the group: {toast_en!r}"
            )
            assert "marked for deletion" in toast_en, (
                f"The toast does not say what it did: {toast_en!r}"
            )
            assert str(len(expect_deleted)) in toast_en, (
                f"The toast does not carry the count "
                f"{len(expect_deleted)}: {toast_en!r}"
            )
            # Q5: «it must say so when it skips one».
            assert "1 locked file unchanged" in toast_en, (
                "The toast does not report the locked row it skipped — the "
                f"promise Q5 attached to this button: {toast_en!r}"
            )
            assert "Undo" in toast_en, f"The toast has no Undo: {toast_en!r}"

            # ── 3b. The toast is not a full-width click shield ──────────────
            # Its positioning wrapper spans the viewport so the box can centre
            # in it; only `pointer-events-none` on the wrapper (with `-auto` on
            # the box) stops that from swallowing every click in the band. The
            # breakage is silent — nothing throws, clicks simply stop landing —
            # so this hit-tests BOTH halves: a point inside the wrapper but
            # outside the box must resolve to something that is not the toast,
            # and the box's own centre must resolve to the toast (otherwise the
            # first assertion would pass with the toast simply absent).
            hit = page.evaluate(
                """(testid) => {
  const box = document.querySelector(`[data-testid="${testid}"]`);
  if (!box) return null;
  const wrapper = box.parentElement;
  const wr = wrapper.getBoundingClientRect();
  const br = box.getBoundingClientRect();
  const outside = document.elementFromPoint(wr.left + 4, br.top + br.height / 2);
  const inside = document.elementFromPoint(br.left + br.width / 2, br.top + br.height / 2);
  return {
    outsideIsToast: outside === wrapper || box.contains(outside),
    insideIsToast: inside === box || box.contains(inside),
    outsideTag: outside ? outside.tagName : null,
  };
}""",
                MAIN_TOAST,
            )
            print(f"probe_status: s75 toast hit-test = {hit}")
            assert hit is not None, "The toast was not in the DOM for the hit test."
            assert hit["outsideIsToast"] is False, (
                "The toast's positioning wrapper is intercepting clicks outside "
                "the toast box — it spans the full viewport width, so losing "
                "`pointer-events-none` turns it into an invisible shield over "
                "the result tree."
            )
            assert hit["insideIsToast"] is True, (
                "A point at the centre of the toast box does not hit the toast "
                f"(got {hit['outsideTag']!r}) — the assertion above would then "
                "be passing for the wrong reason."
            )

            # ── 4. Undo restores the decisions AND the locks ────────────────
            # A7 (#999): Undo is ONE PATCH /api/decision that carries each row's
            # prior lock; the old second PATCH /api/lock is gone. The keeper's
            # lock is named (the write created it), so no lock dialog opens.
            with page.expect_response(
                lambda r: "/api/decision" in r.url and r.request.method == "PATCH",
                timeout=15_000,
            ):
                page.get_by_test_id(MAIN_TOAST_UNDO).click()
            page.wait_for_timeout(500)

            undone = _collect(_get_manifest(base_url, db_path))
            print(f"probe_status: s75 post-undo state = {undone}")
            assert undone == after_lock, (
                "Undo did not restore the group to its pre-button state.\n"
                f"  expected: {after_lock}\n  got:      {undone}"
            )
            # In particular the keeper's lock — the one Keep best CREATED,
            # and the one that refuses the undo's own decision write unless it
            # is forced.
            assert undone[_EXPECTED_KEEPER]["is_locked"] is False, (
                f"Undo left {_EXPECTED_KEEPER} locked; the lock was created by "
                "the write it was reversing."
            )
            page.get_by_test_id(MAIN_TOAST).wait_for(state="detached", timeout=5_000)

            _best_is_locked_and_marked(page, base_url, db_path, group_id, locked_victim)

            # ── 4b. The Shot Date cell follows the APP's locale ─────────────
            # `formatDate(iso, locale?)` takes an OPTIONAL locale, and every
            # call site passed `undefined` until this PR — which silently means
            # "the browser's locale", so an English UI on a zh machine printed
            # 「2024年2月1日」 in this column. Nothing threw, no test went red,
            # and on an en-* dev machine it looked perfect. Only a live read of
            # the same cell under BOTH UI locales can catch it, which is why the
            # English half is taken here, before the language toggle below.
            date_en = _read_shot_date(page)
            print(f"probe_status: s75 shot-date cell (en UI) = {date_en!r}")
            assert date_en is not None, "No Shot Date cell rendered."
            assert "年" not in date_en, (
                f"The Shot Date cell reads {date_en!r} in the ENGLISH UI — "
                "formatDate is following the browser's locale, not the app's."
            )

            # ── 5. The same toast in zh-TW ──────────────────────────────────
            page.get_by_test_id(MAIN_LANG_TOGGLE).click()
            page.wait_for_timeout(800)

            date_zh = _read_shot_date(page)
            print(f"probe_status: s75 shot-date cell (zh_TW UI) = {date_zh!r}")
            assert date_zh is not None and "年" in date_zh, (
                f"The Shot Date cell reads {date_zh!r} after switching to "
                "zh_TW — the language switch must reach the dates too, or the "
                "English assertion above passes on a machine whose browser is "
                "simply English."
            )

            _click_keep_best(page, group_id)

            toast_zh = page.get_by_test_id(MAIN_TOAST)
            toast_zh.wait_for(state="visible", timeout=5_000)
            zh_text = toast_zh.inner_text()
            print(f"probe_status: s75 toast (zh_TW) = {zh_text!r}")
            assert f"群組 {group_number}" in zh_text, (
                f"zh_TW toast does not name the group: {zh_text!r}"
            )
            assert "待刪除" in zh_text, (
                f"zh_TW toast does not say what it did: {zh_text!r}"
            )
            assert "1 個鎖定的檔案未變更" in zh_text, (
                f"zh_TW toast does not report the skipped lock: {zh_text!r}"
            )
            assert "復原" in zh_text, f"zh_TW toast has no Undo: {zh_text!r}"
            # The R8 defect, one surface over: English leaking into a zh session.
            for leaked in ("Group", "marked for deletion", "Undo"):
                assert leaked not in zh_text, (
                    f"English {leaked!r} leaked into the zh_TW toast: {zh_text!r}"
                )
    finally:
        # ALWAYS put the server back to English, whether or not step 5 ran —
        # `ui.locale` lives in the server's settings file, not in the browser
        # context PWContext throws away.
        _patch_locale(base_url, "en")
        import shutil

        shutil.rmtree(tmpdir, ignore_errors=True)
