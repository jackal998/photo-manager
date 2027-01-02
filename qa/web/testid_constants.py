"""data-testid constants for the photo-manager web UI.

Playwright locators use ``page.get_by_test_id(CONSTANT)`` so that
renaming a label in the HTML only requires updating this file —
no grep-and-replace across driver scripts.

Naming convention
-----------------
- ``MAIN_*``      — elements on the main result-list page
- ``SCAN_*``      — elements in the scan dialog / scan progress panel
- ``EXECUTE_*``   — elements in the execute-action dialog (§5 canonical)
- ``ACTION_*``    — elements in the action dialog (Set Action by Field, §5.4 contract)
- ``LOCK_*``      — lock-conflict confirmation dialog
- ``DELETE_*``    — destructive-delete confirmation dialog
- ``PRUNE_*``     — prune-singletons confirmation dialog
- ``PREVIEW_*``   — inline preview pane
- ``FULLRES_*``   — full-resolution image dialog
- ``CONTEXT_*``   — right-click context menu
- ``CTX_*``       — individual context-menu items
- ``DLGE_*``      — other dialogs (settings, etc.)
- ``ROW_*``       — helpers for per-row locators in the result tree

All constants are strings.  Keep them in sync with the actual
``data-testid="..."`` attributes set in the frontend templates.
"""
from __future__ import annotations


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

MAIN_RESULT_TREE = "main-result-tree"
"""The outer container of the grouped-file result tree.

Also carries ``data-scroll-margin`` (#699): the pixel offset the virtualizer
was told the row list starts at, which must equal the sticky column-header
row's measured height.  A scenario compares the two to prove the virtualizer's
coordinate space matches the real layout."""

COL_SORT_SUBLABEL = "col-sort-sublabel"
"""The Action header's sort sub-label (#923) — "Keep first" / "Delete first"
after the field name while the decision sort is active (rendered uppercase:
"ACTION · KEEP FIRST").  It truncates before the field name ever does."""

COL_SORT_STALE_DOT = "col-sort-stale-dot"
"""The 4px accent dot right of the Action header's ▴/▾ (#923).  Present only
while a decision changed under the Action sort — the rows deliberately stay put
(design F3's deferred re-sort) — and gone after the next re-sort."""

RESULT_COL_HEADER_ROW = "result-col-header-row"
"""Root of the sticky column-header row inside the result tree (#685/#699).

Its height is what the tree measures at runtime and feeds to the virtualizer
as ``scrollMargin``; s47 reads its bounding box both to check that value and to
assert the header stays pinned to the top of the scroll container while rows
scroll underneath it."""

MAIN_STATUS_BAR = "main-status-bar"
"""Status-bar paragraph shown at the bottom of the main page."""

MAIN_STATUS_ERROR = "main-status-error"
"""Additive error line in the footer, below MAIN_STATUS_BAR.  Renders the
store's ``manifest.error`` (a failed manifest load / decision / lock / prune /
save) as a ``role="alert"`` line so the failure is visible to the user instead
of being written to a field nothing renders (#712).  Conditional — absent when
``manifest.error`` is null."""

MAIN_EXECUTE_ERROR = "main-execute-error"
"""Additive error line in the footer, below MAIN_STATUS_ERROR.  Renders the
store's ``execute.executeError`` as a ``role="alert"`` line so failures from
main-tree actions that write this field but have no other visible surface —
notably ``revealInExplorer`` ("Open folder" in the main result-tree context
menu) — are visible even when the Execute dialog is closed. Same field is
also shown inside ExecuteDialog while it's open; this is the same #712
"silent field" pattern applied to a gap the audit found (a failed reveal was
invisible unless the user separately had the Execute dialog open). Conditional
— absent when ``execute.executeError`` is null."""

MAIN_TOAST = "main-toast"
"""Single-slot undo toast, floating above the footer (#878 layout slice G).

Raised by "Keep best · delete rest" (and by the equivalent right-click item)
and auto-dismissed after ~6 s.  Open questions Q5 replaced a confirm dialog
with this toast — «the button does not delete anything … give it an undo toast
instead» — so it is the only reversal path for a bulk decision write, which is
why it is addressable rather than found by text.  Conditional: absent when
``store.toast`` is null."""

MAIN_TOAST_UNDO = "main-toast-undo"
"""The toast's Undo button.  Restores the decision AND lock state of every row
the keep-best write touched, then dismisses the toast."""

MAIN_TOAST_GROUPING_UNDO = "main-toast-grouping-undo"
"""The Undo of the change of the way of grouping, when the toast also has the
Undo of the action before it (MAIN_TOAST_UNDO).  A toast about the change alone
has MAIN_TOAST_UNDO only."""

MAIN_SCAN_BUTTON = "main-scan-button"
"""'Scan' / 'Re-scan' button that opens the scan dialog."""

MAIN_EXECUTE_BUTTON = "main-execute-button"
"""'Execute' button that opens the execute-action dialog."""

MAIN_LANG_TOGGLE = "main-lang-toggle"
"""Language toggle button (EN / ZH)."""

MAIN_SETTINGS_BUTTON = "main-settings-button"
"""Settings / gear button."""

MAIN_MANIFEST_INPUT = "main-manifest-input"
"""Text input for typing or pasting a manifest (.db) file path."""

MAIN_MANIFEST_OPEN = "main-manifest-open-button"
"""Toolbar button that loads the manifest path typed in the adjacent input.
The filesystem *browser* is a separate affordance (File → Open Manifest and
the empty-state 'Open Manifest…' button → FsBrowser file mode)."""

MAIN_EMPTY_STATE = "main-empty-state"
"""Placeholder shown in the main content area when no manifest is loaded."""

MAIN_EMPTY_SCAN = "main-empty-scan"
"""'Scan…' action button inside the empty-state placeholder."""

MAIN_EMPTY_OPEN = "main-empty-open"
"""'Open Manifest…' action button inside the empty-state placeholder."""

# ---------------------------------------------------------------------------
# Toolbar + status bar (#878 layout slice TB)
# ---------------------------------------------------------------------------

MAIN_TOOLBAR = "main-toolbar"
"""The 52px action strip itself.  Addressable because the layout REPLY fixes
its height and specifies that EXACTLY ONE control in it carries the warm
primary fill — both of which are assertions about the strip as a whole, not
about any button in it."""

MAIN_FILTER_INPUT = "main-filter-input"
"""Toolbar filter box.  Case-insensitive substring over each row's basename AND
folder path; groups left with no matching row are hidden.  View-only: it never
writes a decision, a lock or the manifest, and it is not persisted."""

MAIN_BULK_LABEL = "main-bulk-label"
"""The counted label in front of the three bulk verbs — "Set 3 selected:" with
a selection, "Set selected:" without.  L5 put the count IN the label so
"Delete" never means an unknown number of files."""

MAIN_BULK_VERB_KEEP = "main-bulk-verb-keep"
"""Bulk 'Keep' verb — writes decision "" to the unlocked rows of the current
ctrl/shift selection."""

MAIN_BULK_VERB_DELETE = "main-bulk-verb-delete"
"""Bulk 'Delete' verb — writes decision "delete" to the unlocked rows of the
current selection.  Locked rows are skipped silently-but-visibly: the undo
toast reports "N locked file(s) unchanged" (L5, same rule as Q5)."""

MAIN_BULK_VERB_SKIP = "main-bulk-verb-skip"
"""Bulk 'Skip' verb — writes decision "ignore" to the unlocked rows of the
current selection."""

MAIN_DELETE_CTA = "main-delete-cta"
"""The toolbar's danger CTA, "⊗ Delete N files…", far right.  Opens the same
Execute dialog as MAIN_EXECUTE_BUTTON.  Never hidden: at zero marked rows it is
DISABLED with the label still reading "Delete 0 files…", so the only
destructive control on the screen never moves under the cursor."""

MAIN_OVERFLOW_MENU = "main-overflow-menu"
"""The toolbar's "⋯" overflow trigger (#918).  Rendered ONLY below the second
shed threshold (lib/toolbarShed.ts), where it replaces the inline Set Action…,
language toggle and Settings buttons so the strip fits instead of scrolling the
Delete CTA off its end.  Absent at wider widths — its items are the buttons."""

MAIN_OVERFLOW_SET_ACTION = "main-overflow-set-action"
"""Overflow-menu item — opens the same Set Action dialog as ACTION_MAIN_BUTTON,
and is disabled under the same `manifestPath === null` gate (#673)."""

MAIN_OVERFLOW_LANG_EN = "main-overflow-lang-en"
"""Overflow-menu item — switch the UI to English (checked when active)."""

MAIN_OVERFLOW_LANG_ZH = "main-overflow-lang-zh"
"""Overflow-menu item — switch the UI to 中文 (繁體) (checked when active)."""

MAIN_OVERFLOW_SETTINGS = "main-overflow-settings"
"""Overflow-menu item — opens the same Settings dialog as MAIN_SETTINGS_BUTTON."""

MAIN_STATUS_STRIP = "main-status-strip"
"""The 30px status strip inside the footer.  Distinct from MAIN_STATUS_BAR (the
summary <p> inside it) because the footer also carries the two conditional
error lines BELOW the strip — a height assertion on the footer would be an
assertion about whether an error is showing."""

MAIN_STATUS_DELETE_COUNT = "main-status-delete-count"
"""'⊗ N marked to delete' in the status strip (#906).  Counts the WHOLE
manifest, not the filtered view — it is the number Execute acts on."""

MAIN_STATUS_RECLAIM = "main-status-reclaim"
"""'↺ reclaims X MB' in the status strip (#906) — the byte sum of the
delete-marked rows, through the same formatBytes the rest of the UI uses."""

MAIN_GROUPING_BUTTON = "main-grouping-button"
"""'Grouping: …' at the left end of the status strip: names the way of grouping
in use and opens the panel to change it."""

MAIN_GROUPING_PANEL = "main-grouping-panel"
"""The panel with every way of grouping, from strict to wide."""

MAIN_GROUPING_LOOK_ALIKES = "main-grouping-look-alikes"
"""The stricter way in the panel; `data-left` and `data-similar` hold its two
numbers, empty while they are not known."""

MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS = "main-grouping-look-alikes-and-bursts"
"""The wider way in the panel, with the same two attributes."""

MAIN_STATUS_NEEDS_LOOK = "main-status-needs-look"
"""'⚑ Needs your look · N' toggle in the status strip (PR-3). Counts the
groups under the confirm threshold that are not handled yet, over the WHOLE
manifest; pressing it narrows the list to those groups."""

MAIN_STATUS_HANDLED = "main-status-handled"
"""'✓ Handled · N' toggle next to it: the groups the user has decided. The two
toggles exclude each other."""

MAIN_STATUS_SIMILAR = "main-status-similar"
"""'◷ Similar photos · N' toggle after them: groups with nothing to do. Only one
of the three toggles can be on."""

MAIN_SIMILAR_NOTE = "main-similar-note"
"""The line above the list while that toggle is on."""

MAIN_MANY_NOTE = "main-many-note"
"""The line above the list while "Needs your look" is on: how many of these groups can
be decided at once."""
MAIN_MANY_OPEN = "main-many-open"
"""There: "Decide many at once" opens the full-window screen."""

MAIN_STATUS_DECIDE = "main-status-decide"
"""'Decide one by one' in the status strip: opens the full-window view."""

DECIDE_VIEW = "decide-view"
"""Root of the view "Decide one by one"; ``data-group`` is the open group.
Inside it ``[data-ready=true]`` says that the large pictures can be seen."""

DECIDE_BACK = "decide-back"
DECIDE_GROUP = "decide-group"
DECIDE_FILES = "decide-files"
DECIDE_LEFT = "decide-left"
DECIDE_FREED = "decide-freed"
DECIDE_KEEP_REST = "decide-keep-rest"
DECIDE_HANDLED = "decide-handled"
DECIDE_MESSAGE = "decide-message"
DECIDE_MESSAGE_UNDO = "decide-message-undo"

DECIDE_ENTER = "decide-enter"
DECIDE_KEEP_ALL = "decide-keep-all"
DECIDE_UNDO = "decide-undo"
DECIDE_CLOSE_UP_BTN = "decide-close-up-btn"
DECIDE_PREVIOUS = "decide-previous"
DECIDE_NEXT = "decide-next"
DECIDE_KEYS_BTN = "decide-keys-btn"

DECIDE_STAGE = "decide-stage"
"""The large pictures; ``data-kind`` is their arrangement."""

DECIDE_STRIP = "decide-strip"
"""All files of a group of five or more, below the two large pictures."""

DECIDE_CLOSE_UP = "decide-close-up"
DECIDE_KEYS_PANEL = "decide-keys-panel"
DECIDE_KEYS_START = "decide-keys-start"
DECIDE_SUMMARY = "decide-summary"
DECIDE_SUMMARY_BACK = "decide-summary-back"
DECIDE_SUMMARY_HANDLED = "decide-summary-handled"
DECIDE_SUMMARY_GO_ON = "decide-summary-go-on"
"""On the summary: go on in a wider way of grouping, when that has groups to look at."""
DECIDE_SIMILAR_NOT_COUNTED = "decide-similar-not-counted"

MANY_VIEW = "many-view"
"""Root of the screen "Decide many at once". ``data-page`` is the number of the open page,
or "none" on the summary; ``data-accepts=true`` says that Enter counts now. The message
and the keys panel are those of the view (DECIDE_MESSAGE, DECIDE_KEYS_PANEL)."""
MANY_BACK = "many-back"
MANY_COUNTS = "many-counts"
MANY_HANDLED = "many-handled"
MANY_ACCEPT = "many-accept"
MANY_TAKEN_OUT = "many-taken-out"
MANY_UNDO = "many-undo"
MANY_CLOSER_BTN = "many-closer-btn"
MANY_PREVIOUS = "many-previous"
MANY_PAGE = "many-page"
MANY_NEXT = "many-next"
MANY_KEYS_BTN = "many-keys-btn"
MANY_CLOSER = "many-closer"
"""One group of the page, large; ``data-group`` is its number."""
MANY_CLOSER_TOGGLE = "many-closer-toggle"
MANY_CLOSER_BACK = "many-closer-back"
MANY_SUMMARY = "many-summary"
MANY_SUMMARY_BACK = "many-summary-back"
MANY_SUMMARY_GO_ON = "many-summary-go-on"
MANY_SUMMARY_HANDLED = "many-summary-handled"

MAIN_LIST_EMPTY = "main-list-empty"
"""The sentence in the list when one of the two toggles leaves nothing to show."""
MAIN_GO_ON = "main-go-on"
"""There, with "Needs your look" on: the same button as DECIDE_SUMMARY_GO_ON."""
MAIN_GROUP_WIDER = "main-group-wider"
"""There, with "Similar photos" on: group in a wider way that has such groups."""
MAIN_SIMILAR_NOT_COUNTED = "main-similar-not-counted"

MAIN_DENSITY_TOGGLE = "main-density-toggle"
"""The segmented Comfortable/Compact control at the right end of the status
strip.  Writes the persisted `resultView.density` preference that layout slice
R added; the tree re-measures its virtualised rows on the change."""

MAIN_DENSITY_COMFORTABLE = "main-density-comfortable"
"""'Comfortable' segment of the density control (72px rows)."""

MAIN_DENSITY_COMPACT = "main-density-compact"
"""'Compact' segment of the density control (52px rows)."""

# ---------------------------------------------------------------------------
# Menu bar (Qt MenuController parity — File / Action / View)
# ---------------------------------------------------------------------------

MAIN_MENU_BAR = "main-menu-bar"
"""The top menu bar container (mirrors Qt's QMenuBar)."""

MAIN_SCAN_SUMMARY = "main-scan-summary"
"""The scan summary folded into the RIGHT end of the menu bar (#878 slice TB,
F3/F4): "1,284 photos · 3 groups · <source>".  The REPLY dropped the
prototype's second titlebar — «two stacked chrome bars cost 73px of an 800px
viewport» — and moved this line into the bar that already has a function.
Absent until a manifest is loaded; the source name truncates first and never
wraps."""

MENU_FILE = "menu-file"
"""'File' top-level menu trigger."""

MENU_FILE_SCAN = "menu-file-scan"
"""File → Scan Sources… menu item (opens the scan dialog)."""

MENU_FILE_OPEN = "menu-file-open"
"""File → Open Manifest… menu item (opens the filesystem file picker)."""

MENU_ACTION = "menu-action"
"""'Action' top-level menu trigger."""

MENU_ACTION_SET = "menu-action-set"
"""Action → Set Action by Regex menu item (second ActionDialog entry point)."""

MENU_ACTION_EXECUTE = "menu-action-execute"
"""Action → Execute… menu item (opens the execute-action dialog)."""

MENU_ACTION_EXECUTE_SELECTED = "menu-action-execute-selected"
"""Action → Execute (only selected)… menu item.

Gated on a non-empty main-tree multi-selection. Opens the execute-action
dialog scoped to the selected rows' groups (#430 group-pull: selecting any
row pulls its whole group into the dialog)."""

MENU_LIST = "menu-list"
"""'List' top-level menu trigger (design contract §5.1; Qt parity #678-D)."""

MENU_LIST_REMOVE_FROM_LIST = "menu-list-remove-from-list"
"""List → Remove from List menu item.

Gated on a manifest + non-empty main-tree selection (web variant of Qt's
no-selection QMessageBox: the item is disabled instead). Removes the
selected rows from the review list via the same store.removeFromList
path the context menu uses (finalize outcome='ignored', lock-aware 409)."""

MENU_VIEW = "menu-view"
"""'View' top-level menu trigger."""

MENU_VIEW_LANG_EN = "menu-view-lang-en"
"""View → Language → English menu item."""

MENU_VIEW_LANG_ZH = "menu-view-lang-zh"
"""View → Language → 中文 (zh_TW) menu item."""

MENU_VIEW_SORT_KEEP_FIRST = "menu-view-sort-keep-first"
"""View → Sort by action → Keep first (#923).  The menu MIRROR of the Action
column header's ascending sort (Keep → Skip → Delete); ticked while that order
is the active one.  Re-picking it while the order is stale re-sorts."""

MENU_VIEW_SORT_DELETE_FIRST = "menu-view-sort-delete-first"
"""View → Sort by action → Delete first (#923) — the descending order
(Delete → Skip → Keep); ticked while active."""

MENU_VIEW_DECIDE_MANY = "menu-view-decide-many"
"""View → Decide many at once; off with fewer than two such groups."""

MENU_VIEW_SORT_CLEAR = "menu-view-sort-clear"
"""View → Sort by action → Clear sort (#923).  Clears whatever sort is active
(one sort state), returning every group to the server order; disabled when no
sort is active."""

# ---------------------------------------------------------------------------
# Filesystem picker (FsBrowser — directory / file / save modes)
# ---------------------------------------------------------------------------

FS_BROWSER = "fs-browser"
"""The filesystem picker dialog wrapper."""

FS_BROWSER_UP = "fs-browser-up"
"""'Up' button — navigates to the parent directory (or roots)."""

FS_BROWSER_PATH = "fs-browser-path"
"""Current-directory display in the picker header."""

FS_BROWSER_ENTRY = "fs-browser-entry"
"""A directory or file row in the picker list (shared testid; filter by text).
``data-kind`` is ``"dir"`` or ``"file"``."""

FS_BROWSER_FILENAME = "fs-browser-filename"
"""Filename input shown in save mode (the output .db name)."""

FS_BROWSER_CONFIRM = "fs-browser-confirm"
"""Confirm button (Select folder / Open / Save depending on mode)."""

FS_BROWSER_CANCEL = "fs-browser-cancel"
"""Cancel button in the filesystem picker."""

FS_BROWSER_ERROR = "fs-browser-error"
"""Error text shown when a directory cannot be listed."""

# ---------------------------------------------------------------------------
# Scan dialog / progress panel
# ---------------------------------------------------------------------------

SCAN_ADD_SOURCE = "scan-add-source-button"
"""Button inside the scan dialog that adds a new source path entry."""

SCAN_DIALOG = "scan-dialog"
"""The scan-configuration dialog wrapper."""

SCAN_SOURCE_LIST = "scan-source-list"
"""List of source paths configured for the current scan."""

SCAN_OUTPUT_PATH = "scan-output-path"
"""Output-path input field inside the scan dialog."""

SCAN_OUTPUT_BROWSE = "scan-output-browse"
"""'Browse…' button next to the output-path field (opens FsBrowser save mode)."""

SCAN_START_BUTTON = "scan-start-button"
"""'Start scan' button inside the scan dialog."""

SCAN_EMPTY_MESSAGE = "scan-empty-message"
"""No-files message the scan dialog keeps open after an empty scan (#896)."""

SCAN_CANCEL_BUTTON = "scan-cancel-button"
"""'Cancel' button shown while a scan is running."""

SCAN_PROGRESS_LOG = "scan-progress-log"
"""Scrolling log area that receives SSE ``log`` events."""

SCAN_PROGRESS_BAR = "scan-progress-bar"
"""Progress bar shown during scan (value = completed / total)."""

SCAN_STATUS_TEXT = "scan-status-text"
"""Short status line above the progress bar (localized stage name, #740)."""

SCAN_THROUGHPUT_TEXT = "scan-throughput-text"
"""Files/sec row shown while running (#740) — hidden when the rate is 0/undefined
(no samples yet). Mirrors the Qt #424 ``_format_throughput`` wording."""

SCAN_ETA_TEXT = "scan-eta-text"
"""ETA row shown while running (#740) — hidden until the #424 min-samples gate
clears (≥5s elapsed on the current stage AND a known total)."""

SCAN_ADVANCED = "scan-advanced"
"""Collapsible 'Advanced settings' section summary/toggle in the scan dialog."""

SCAN_AUTO_SELECT = "scan-auto-select"
"""'Auto select after scan' checkbox (Advanced settings) — stamps the top-scored
row of each group admitted by the confirm threshold as action=KEEP (no lock, PR-3)."""

SCAN_AGGRESSIVE_DELETE = "scan-aggressive-delete"
"""'Also mark all other files for delete' sub-checkbox — enabled only when
auto-select is on; tags every eligible non-keeper in an admitted group user_decision=delete."""

SCAN_CONFIRM_BELOW = "scan-confirm-below"
"""'Ask me to confirm when confidence is below' select (Advanced settings, PR-3):
'high' (default) or 'medium'. Saved on change to scan.auto_select.confirm_below."""

SCAN_BURST_GROUPING = "scan-burst-grouping"
"""GROUPING 20 — the 'How new lists are grouped' radio group (Advanced
settings, above Rules). Saved on change to scan.burst_grouping."""

SCAN_BURST_GROUPING_CAMERA_RUN = "scan-burst-grouping-camera-run"
"""Its 'Look-alikes and bursts' radio (camera_run, the default)."""

SCAN_BURST_GROUPING_CONTENT = "scan-burst-grouping-content"
"""Its 'Look-alikes' radio (content)."""

SCAN_BURST_GROUPING_ERROR = "scan-burst-grouping-error"
"""The line shown when the setting could not be saved."""

SCAN_AUTOTUNE = "scan-autotune"
"""'Auto-tune reader concurrency' checkbox (Advanced settings) — default ON
(opt-out, #551 Phase 4); never changes grouping."""

SCAN_READ_EVERY_FILE = "scan-read-every-file"
"""'Read every file again' checkbox (Advanced settings) — off each time the
window opens; without it an unchanged file is not read again."""

SCAN_RULES = "scan-rules"
"""PR-4a — the 'Rules' sub-block of the scan dialog (auto-select rule toggles)."""

SCAN_RULE_B3 = "scan-rule-b3"
"""PR-4a rule toggle: exact copies (B3)."""

SCAN_RULE_B4 = "scan-rule-b4"
"""PR-4a rule toggle: RAW + JPEG keep both (B4)."""

SCAN_RULE_B5 = "scan-rule-b5"
"""PR-4a rule toggle: burst keep every frame (B5)."""

SCAN_RULE_B6 = "scan-rule-b6"
"""PR-4b rule toggle: a Live Photo video follows its photo (B6)."""

SCAN_RULE_B7 = "scan-rule-b7"
"""PR-4a rule toggle: screenshots (B7)."""


SCAN_PHASH_THRESHOLD = "scan-phash-threshold"
"""pHash Similarity Threshold number input (Advanced settings, #736) —
Hamming-distance ceiling (default 10, range 2-20 since #823) between two
64-bit pHashes before two images are grouped as near-duplicates. Sent
per-scan as ``WebScanRequest.threshold``; never persisted (mirrors Qt's
slider+spinbox, read at scan-start only)."""

SCAN_PHASH_PARITY_NOTE = "scan-phash-parity-note"
"""Helper line under the pHash threshold input (#823) — explains that the
scale starts at 2 because photographic pHash distances are always even, so
an odd value usually matches exactly what the even value below it matches
and 1 would match nothing. Localized via ``web.scan.threshold_parity_note``."""

SCAN_DHASH_THRESHOLD = "scan-dhash-threshold"
"""dHash Confidence Threshold number input (Advanced settings, #736) —
Hamming-distance ceiling (default 10, range 2-20 since #823) for the second,
independent perceptual hash that confirms a pHash near-duplicate as
high-confidence. Sent per-scan as ``WebScanRequest.dhash_threshold``; never
persisted."""

SCAN_DHASH_PARITY_NOTE = "scan-dhash-parity-note"
"""Helper line under the dHash threshold input (#823) — same
``web.scan.threshold_parity_note`` copy as the pHash note; the dHash scale
starts at 2 for the same parity reason."""

SCAN_COLOR_THRESHOLD = "scan-color-threshold"
"""Mean Color Gate number input (Advanced settings, #736) — L2 distance
ceiling (default 30, range 0-100) between two images' average RGB colors;
above it a pHash match is excluded from grouping (0 = disabled). Sent
per-scan as ``WebScanRequest.mean_color_threshold``; never persisted."""

SCAN_RESCAN_CONFIRM_DIALOG = "scan-rescan-confirm-dialog"
"""'Discard pending decisions?' confirmation shown when Start Scan is clicked
while the loaded manifest has staged (un-executed) decisions a re-scan would
discard.  Nested modal over the scan dialog.  Mirrors Qt's
MainWindow._confirm_no_pending_decisions QMessageBox — s27 (#142)."""

SCAN_RESCAN_CONFIRM_CANCEL = "scan-rescan-confirm-cancel"
"""'Cancel' button in the rescan-confirm dialog (the safe default — keeps the
pending decisions and leaves the scan dialog open, no scan)."""

SCAN_RESCAN_CONFIRM_DISCARD = "scan-rescan-confirm-discard"
"""'Discard & Rescan' button — destructive: proceeds with the scan, which
rebuilds the manifest and clears the pending decisions."""

# ---------------------------------------------------------------------------
# Execute-action dialog (§5 canonical names — Phase 2C2)
# ---------------------------------------------------------------------------

EXECUTE_DIALOG = "execute-dialog"
"""The execute-action dialog wrapper."""

EXECUTE_TITLE_BAR = "execute-title-bar"
"""Drag target that moves the execute dialog (#739).  Mousedown here starts a
move gesture; the new {x, y, w, h} is written once on mouseup to
localStorage key ``pm.overlay-geometry.execute.v1``.  s48 drags this."""

EXECUTE_RESIZE_HANDLE = "execute-resize-handle"
"""Bottom-right corner grip that resizes the execute dialog (#739).  Same
mechanism and storage key as EXECUTE_TITLE_BAR."""

EXECUTE_BODY = "execute-body"
"""Scrollable body between the execute dialog's header and its footer (#739
round 2).  Everything that can grow lives here, so at a pinned height the
body scrolls and the Execute / Cancel buttons stay inside the box."""

EXECUTE_ALL_DELETE_BANNER = "execute-all-delete-banner"
"""Warning banner shown when every scoped row is a delete."""

EXECUTE_HIDDEN_DESTRUCTIVE_BANNER = "execute-hidden-destructive-banner"
"""Warning banner shown when the active type filter HIDES pending delete
rows (filter='ignore').  Mirrors Qt's #502 hidden-destructive line so the
user is told staged deletes exist but aren't visible/committed under the
current filter.  See #676."""

EXECUTE_TYPE_FILTER = "execute-type-filter"
"""Filter control that restricts the tree to a decision type (all / delete / ignore)."""

EXECUTE_TREE = "execute-tree"
"""Scrollable file-tree inside the execute dialog showing rows to be actioned."""

EXECUTE_BTN_EXECUTE = "execute-btn-execute"
"""Primary 'Execute' button that fires POST /api/execute for all rows."""

EXECUTE_BTN_EXECUTE_SELECTED = "execute-btn-execute-selected"
"""'Execute selected' button that fires POST /api/execute with scope_paths."""

EXECUTE_PREVIEW_PANE = "execute-preview-pane"
"""Thumbnail preview pane on the right side of the execute dialog."""

EXECUTE_PREVIEW_IMAGE = "execute-preview-image"
"""The <img> element inside the execute preview pane."""

EXECUTE_ALL_DELETE_CONFIRM = "execute-all-delete-confirm"
"""'All-delete' safety confirmation sheet (shown when every row is a delete)."""

EXECUTE_ALL_DELETE_CONFIRM_YES = "execute-all-delete-confirm-yes"
"""'Yes, delete all' button inside the all-delete confirmation sheet."""

EXECUTE_ALL_DELETE_CONFIRM_NO = "execute-all-delete-confirm-no"
"""'Cancel' / 'No' button inside the all-delete confirmation sheet."""

EXECUTE_DELETE_CONFIRM_TOTALS = "execute-delete-confirm-totals"
"""Pinned totals line of the all-delete confirmation sheet (#917 / REPLY Q6):
'{n} files · {size}'.  Sits OUTSIDE the scrolling row list so the number never
scrolls out of view."""

EXECUTE_DELETE_CONFIRM_FOLDER = "execute-delete-confirm-folder"
"""One folder-bucket header inside the confirmation sheet's row list (#917):
the folder path plus that folder's count + size subtotal.  Repeated once per
folder, so drivers use ``all()``/``nth()``."""

EXECUTE_DELETE_CONFIRM_REASON = "execute-delete-confirm-reason"
"""The per-file reason line under one row of the confirmation sheet (#917),
e.g. 'Identical to beach-01.jpg, which stays on disk'.  Repeated once per delete row."""

EXECUTE_REMOVE_CONFIRM = "execute-remove-confirm"
"""Confirmation sheet shown before the execute-dialog row menu's 'Remove from
list' finalizes a row (outcome='ignored', no disk delete).  Mirrors Qt's
'Remove from List' QMessageBox (default No) in execute_action_dialog.py."""

EXECUTE_REMOVE_CONFIRM_YES = "execute-remove-confirm-yes"
"""'Yes, remove' button inside the remove-from-list confirmation sheet."""

EXECUTE_REMOVE_CONFIRM_NO = "execute-remove-confirm-no"
"""'Cancel' / 'No' button inside the remove-from-list confirmation sheet
(the default — destructive-ish action requires an explicit Yes)."""

EXECUTE_RESULT_MISSING = "execute-result-missing"
"""Files-Not-Found summary section rendered inline after an Execute whose
result carries a non-empty `missing` list (#742) — web parity with the
desktop's execute_dialog.files_not_found_* QMessageBox."""

EXECUTE_RESULT_FAILED = "execute-result-failed"
"""Files-Failed-to-Delete summary section rendered inline after an Execute
whose result carries a non-empty `failed` list (#742), each row showing the
decoded winerror reason (infrastructure/winerror_reasons.py) when available —
web parity with the desktop's execute_dialog.files_failed_* QMessageBox."""

EXECUTE_RESULT_KEPT = "execute-result-kept"
"""Files-Kept section after an Execute (#1025): the files of `failed` that stay on
purpose (locked or decided otherwise while it ran, the clip of a photo that stays, no
Recycle Bin that would take them), below the reason they share."""

EXECUTE_RESULT_GONE = "execute-result-gone"
"""Files that an Execute deleted, but not as it should be: the list could not be updated,
or the delete reported an error although the file is gone."""

# ---------------------------------------------------------------------------
# Lock-conflict confirmation dialog
# ---------------------------------------------------------------------------

LOCK_CONFIRM_DIALOG = "lock-confirm-dialog"
"""Dialog shown when a delete would affect locked rows."""

LOCK_CONFIRM_BTN_UNLOCK_APPLY = "lock-confirm-btn-unlock-apply"
"""'Unlock and apply' button — removes locks then re-runs the operation."""

LOCK_CONFIRM_BTN_UNLOCKED_ONLY = "lock-confirm-btn-unlocked-only"
"""'Apply to unlocked only' button — skips locked rows."""

LOCK_CONFIRM_BTN_CANCEL = "lock-confirm-btn-cancel"
"""'Cancel' button in the lock-conflict dialog."""

# ---------------------------------------------------------------------------
# Destructive-delete confirmation dialog
# ---------------------------------------------------------------------------

DELETE_CONFIRM_DIALOG = "delete-confirm-dialog"
"""Generic 'Are you sure you want to delete?' confirmation dialog."""

DELETE_CONFIRM_BTN_CONFIRM = "delete-confirm-btn-confirm"
"""'Confirm delete' button in the delete confirmation dialog."""

DELETE_CONFIRM_BTN_CANCEL = "delete-confirm-btn-cancel"
"""'Cancel' button in the delete confirmation dialog."""

# ---------------------------------------------------------------------------
# Prune-singletons confirmation dialog
# ---------------------------------------------------------------------------

PRUNE_CONFIRM_DIALOG = "prune-confirm-dialog"
"""Confirmation dialog before pruning singleton groups."""

PRUNE_BTN_REMOVE = "prune-btn-remove"
"""'Remove {N}' — confirm the prune (#686). Label count is dynamic."""

PRUNE_BTN_KEEP = "prune-btn-keep"
"""'Keep all' — dismiss the prune dialog without pruning the unlocked buckets."""

PRUNE_INCLUDE_ACTIONED = "prune-include-actioned"
"""Actioned-bucket opt-in checkbox — only rendered in the MIXED layout
(both plain and actioned singletons present), default unchecked (#686)."""

PRUNE_REMEMBER = "prune-remember"
"""'Don't ask again' checkbox — Remove+remember flips the pref to 'always',
Keep+remember flips it to 'never' (#686)."""

# ---------------------------------------------------------------------------
# Inline preview pane
# ---------------------------------------------------------------------------

PREVIEW_PANE = "preview-pane"
"""Inline image-preview panel shown to the right of the result tree."""

PREVIEW_SINGLE_IMAGE = "preview-single-image"
"""The <img> element inside the inline preview pane."""

PREVIEW_INFO = "preview-info"
"""Metadata / EXIF info section below the preview image."""

PREVIEW_TITLE = "preview-title"
"""The pane's own title strip (layout slice PV / REPLY P2).

42px tall, "PREVIEW · SELECTED PHOTO"／「預覽 · 選取的照片」 at 11px/700
uppercase.  The pane had no title at all before the slice, which is what let
it read as a continuation of the table rather than as its own surface."""

PREVIEW_DECISION = "preview-decision"
"""The decision block under the preview metadata table (#905).

Three full-width stacked buttons, NOT the row's segmented track: each option's
own button is ``preview-decision-{slug}`` with the SAME slugs the row control
uses (``none`` / ``delete`` / ``ignore``), because both render the one
``DECISION_VOCAB`` table and dispatch the same ``store.setDecision``.  Disabled
together when the selected row is locked, the same rule the row control
follows."""

PREVIEW_KEEP_WORTHINESS = "preview-keep-worthiness"
"""The keep-worthiness bar under the decision block (REPLY P6).

The score the row also carries, given a label and a solid-fill bar in the pane
because the pane is where a single file is judged.  The VALUE is queryable text
(``formatScore``); the bar itself is ``aria-hidden``, like the row's."""

PREVIEW_LEGEND = "preview-legend"
"""The similarity legend pinned to the BOTTOM of the preview pane (layout
slice E; audit row P8).

Five rows, one per similarity state, each a real badge (the same
``lib/similarityBadge`` spec the row cell wears, at ``min-width: 74px`` so the
column of pills lines up) beside the phrase that says what the state means.
It is the pane's last child and sits OUTSIDE the scroller above it, so it
stays visible while the metadata scrolls — a legend that scrolls away is one
nobody finds at the moment they need it.  Present whether or not a file is
selected."""

PREVIEW_HEVC_HINT = "preview-hevc-hint"
"""The "install HEVC Video Extensions" notice (#869), under the pane's title
strip.  Raised at most ONCE per page life, the first time a video surface
chooses the H.264 transcode while the #787 probe says ``unsupported`` on a
Windows engine; never on ``supported`` / ``unknown``.  The Q9 caution banner
frame plus two outline buttons below it.  s70 forces both probe verdicts."""

PREVIEW_HEVC_HINT_STORE_LINK = "preview-hevc-hint-store-link"
"""The inline ``ms-windows-store://`` link inside the #869 notice's sentence."""

PREVIEW_HEVC_HINT_DISMISS = "preview-hevc-hint-dismiss"
"""Closes the #869 notice for this page life."""

PREVIEW_HEVC_HINT_NEVER = "preview-hevc-hint-never"
"""The "Don't show again" button — closes the #869 notice and persists
``pm.hevc-hint.dismissed.v1`` in localStorage."""

PREVIEW_RESIZE_HANDLE = "preview-resize-handle"
"""Drag handle for resizing the preview pane (#739).  Sits between the result
tree and the preview pane in App.tsx; mousedown here begins a resize drag
that mirrors the #685 column-resize recipe (ColumnHeaderRow.tsx) — live width
updates per mousemove, one localStorage write (key "panelWidths") on mouseup.
s39 (rewritten from the desktop-only window-geometry scenario) drags this
handle and asserts the width survives a page reload."""

# ---------------------------------------------------------------------------
# Full-resolution image dialog
# ---------------------------------------------------------------------------

FULLRES_DIALOG = "fullres-dialog"
"""Full-resolution image viewer dialog."""

FULLRES_IMAGE = "fullres-image"

# The small picture, until the full one is read.
FULLRES_SMALL = "fullres-small"
"""The <img> element inside the full-res dialog."""

FULLRES_TITLE_BAR = "fullres-title-bar"
"""Drag target that moves the full-res viewer window (#739).  The viewer
still OPENS filling the viewport; the first drag here turns it into a
floating window whose {x, y, w, h} persists under localStorage key
``pm.overlay-geometry.fullres.v1``.  s39 drags this."""

FULLRES_RESIZE_HANDLE = "fullres-resize-handle"
"""Bottom-right corner grip that resizes the full-res viewer (#739).  Same
mechanism and storage key as FULLRES_TITLE_BAR."""

# ---------------------------------------------------------------------------
# Right-click context menu
# ---------------------------------------------------------------------------

CONTEXT_MENU = "context-menu"
"""Context menu shown on right-click over a file row."""

CTX_SET_ACTION_KEEP = "ctx-set-action-keep"
"""Context-menu item: set decision to 'keep' (clear)."""

CTX_SET_ACTION_DELETE = "ctx-set-action-delete"
"""Context-menu item: set decision to 'delete'."""

CTX_SET_ACTION_REMOVE = "ctx-set-action-remove"
"""Context-menu item: set decision to 'remove from list'."""

CTX_OPEN_FOLDER = "ctx-open-folder"
"""Context-menu item: reveal file in Explorer (POST /api/reveal)."""

CTX_LOCK = "ctx-lock"
"""Context-menu item: lock the row."""

CTX_UNLOCK = "ctx-unlock"
"""Context-menu item: unlock the row."""

CTX_APPLY_BEST_COPY = "ctx-apply-best-copy"
"""Context-menu item: apply 'best copy' auto-selection to the group."""

CTX_SET_ACTION_BY_FIELD = "ctx-set-action-by-field"
"""Context-menu item: open the Set Action by Field (ActionDialog) bulk-decide
flow.  Present on the execute-dialog row menu AND the result-tree file-row and
group-row menus (#735); maps to ``store.openActionDialog(initialField?)`` —
the same dialog the toolbar 'Set Action' button opens, optionally pre-filled
from the right-clicked column.  Mirrors Qt's 'Set Action by Field…' item
(execute_action_dialog.py:810, context_menu.py)."""

CTX_EXECUTE_SELECTED = "ctx-execute-selected"
"""Context-menu item (file-row variant only, #735): 'Execute Action (only
selected)…' — invokes the same execute-selected-only flow as the menu-bar
Action entry (re-reads the live selection). Mirrors Qt's
context_menu.py file-row menu / action_handlers.py:85-99. Absent from the
group-row reduced menu."""

# ---------------------------------------------------------------------------
# Action dialog (Set Action by Field — §5.4 contract)
# ---------------------------------------------------------------------------

ACTION_MAIN_BUTTON = "main-action-button"
"""Toolbar entry point that opens the action dialog."""

ACTION_DIALOG = "action-dialog"
"""The action dialog wrapper (Set Action by Field)."""

ACTION_TITLE_BAR = "action-title-bar"
"""Drag target that moves the Set Action dialog (#739).  Mousedown here
starts a move gesture; the new {x, y, w, h} is written once on mouseup to
localStorage key ``pm.overlay-geometry.action.v1``.  s48 drags this."""

ACTION_RESIZE_HANDLE = "action-resize-handle"
"""Bottom-right corner grip that resizes the Set Action dialog (#739).  Same
mechanism and storage key as ACTION_TITLE_BAR."""

ACTION_BODY = "action-body"
"""Scrollable body between the Set Action dialog's header and its footer
(#739 round 2).  The preview block grows here, so at a pinned height the body
scrolls and the Apply / Cancel buttons stay inside the box."""

ACTION_FIELD_COMBO = "action-field-combo"
"""Combo box for selecting the field to match against (File Name, Score, …)."""

ACTION_SIMPLE_ROW = "action-simple-row"
"""Container row for the Simple mode inputs (prefix label + op combo + text input)."""

ACTION_SIMPLE_OP = "action-simple-op"
"""Simple mode operator combo (contains / starts with / ends with / exactly matches)."""

ACTION_SIMPLE_TEXT = "action-simple-text"
"""Simple mode text input (the literal text to match)."""

ACTION_SIMPLE_DISABLED_NOTE = "action-simple-disabled-note"
"""Note shown above Simple inputs when write-through preview is unavailable."""

ACTION_REGEX_ROW = "action-regex-row"
"""Container row for the Regex mode input."""

ACTION_REGEX_INPUT = "action-regex-input"
"""Regex input field."""

ACTION_VALIDATION_ICON = "action-validation-icon"
"""Icon (tick / cross) indicating whether the current regex is valid."""

ACTION_VALIDATION_ERROR = "action-validation-error"
"""Error text shown when the regex or threshold input is invalid."""

ACTION_NUMERIC_ROW = "action-numeric-row"
"""Container row for the numeric condition panel (shown for numeric fields)."""

ACTION_NUMERIC_MODE_THRESHOLD = "action-numeric-mode-threshold"
"""Radio / toggle selecting Threshold mode in the numeric panel."""

ACTION_NUMERIC_MODE_TOPN = "action-numeric-mode-topn"
"""Radio / toggle selecting Top-N per group mode in the numeric panel."""

ACTION_NUMERIC_CMP = "action-numeric-cmp"
"""Threshold comparison operator combo (> / >= / < / <= / == / !=)."""

ACTION_NUMERIC_VALUE = "action-numeric-value"
"""Threshold value input (number or YYYY-MM-DD for date fields)."""

ACTION_NUMERIC_ERROR = "action-numeric-error"
"""Error text shown when the threshold value cannot be parsed."""

ACTION_NUMERIC_ORDER = "action-numeric-order"
"""Top-N order combo (Top / Bottom)."""

ACTION_NUMERIC_N = "action-numeric-n"
"""Top-N count input (the N in "Top N per group")."""

ACTION_MATCH_COUNTER = "action-match-counter"
"""Live match counter showing "{matched} of {total} match" (or Top-N variant)."""

ACTION_ACTION_COMBO = "action-action-combo"
"""Combo box for selecting the action to apply to each matched row (delete / keep / …)."""

ACTION_BTN_APPLY = "action-btn-apply"
"""Primary 'Apply' button that fires POST /api/action/bulk-decide."""

ACTION_PREVIEW_LIST = "action-preview-list"
"""Scrollable list of sample affected filenames / paths from the last preview."""

ACTION_PREVIEW_TRUNCATED = "action-preview-truncated"
"""Note shown below the preview list when the server truncated the sample."""

# --- ActionDialog inline lock-conflict dialog (#674) -----------------------
# Distinct from the execute-flow ``LOCK_CONFIRM_*`` family below: this is the
# ActionDialog (Set Action by Field) bulk-decide flow's own three-verdict
# lock dialog (Unlock & Apply All / Apply to Unlocked Only / Cancel). The two
# dialogs are never open at once; the ``action-`` prefix keeps the wire values
# unambiguous.
ACTION_LOCK_CONFIRM_DIALOG = "action-lock-confirm-dialog"
"""Wrapper for the ActionDialog inline lock-conflict dialog (bulk-decide 409)."""

ACTION_LOCK_CONFIRM_BTN_UNLOCK_APPLY = "action-lock-confirm-btn-unlock-apply"
"""'Unlock & Apply' — re-POST bulk-decide naming the locked rows in confirmed_locked."""

ACTION_LOCK_CONFIRM_BTN_UNLOCKED_ONLY = "action-lock-confirm-btn-unlocked-only"
"""'Apply to Unlocked Only' — re-POST bulk-decide with skip_locked=true.
Disabled when every matched row is locked (no unlocked subset)."""

ACTION_LOCK_CONFIRM_BTN_CANCEL = "action-lock-confirm-btn-cancel"
"""'Cancel' — dismiss the inline lock dialog, write nothing."""

# --- ActionDialog "Recent" patterns (#741 sub-item B) ----------------------

ACTION_RECENT_SELECT = "action-recent-select"
"""Jump-menu combo listing recent patterns for the current field; picking an
entry fills the pattern input. Always resets to its placeholder option after
a pick (it is a trigger, not a persistent value)."""

ACTION_RECENT_CLEAR = "action-recent-clear"
"""Button that clears the whole Recent list (all fields), shown only when
at least one entry is visible for the current field."""

# --- ActionDialog pattern-aware delete-confirm (#741 sub-item C) -----------

ACTION_DELETE_CONFIRM_SUMMARY = "action-delete-confirm-summary"
"""Pattern-summary sentence inside the delete-confirm dialog body — e.g.
"File Name contains 'IMG'". Only rendered when DeleteConfirmDialog is given
a patternSummary prop (the ActionDialog bulk-decide caller; the generic
execute-flow caller never sets it)."""

# ---------------------------------------------------------------------------
# Settings dialog
# ---------------------------------------------------------------------------

DLGE_SETTINGS_DIALOG = "settings-dialog"
"""Settings dialog wrapper."""

DLGE_SETTINGS_SAVE = "settings-save-button"
"""'Save' button inside the settings dialog."""

DLGE_SETTINGS_CANCEL = "settings-cancel-button"
"""'Cancel' button inside the settings dialog."""

DLGE_SETTINGS_PRUNE_SELECT = "settings-prune-select"
"""3-value ui.prune_singletons control (ask / always / never) (#686)."""

# ---------------------------------------------------------------------------
# Generic confirmation dialogs (kept for settings-level confirmations)
# ---------------------------------------------------------------------------

DLGE_CONFIRM_CANCEL = "confirm-cancel-button"
"""Cancel button in generic confirm dialogs."""

# ---------------------------------------------------------------------------
# Row helpers
# ---------------------------------------------------------------------------


def row_file_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for a file-row in the result tree.

    Each row in the result tree has a unique testid that encodes both
    the group it belongs to and the file's basename.  Including
    ``group_id`` avoids Playwright strict-mode errors when the same
    filename (e.g. ``shared.jpg``) appears in multiple groups.

    Parameters
    ----------
    group_id:
        The ``group_id`` value from the manifest row (usually a hex
        string or an integer serialised as a string).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"row-file-{group_id}-{basename}"``
    """
    return f"row-file-{group_id}-{basename}"


def row_group_testid(group_id: str) -> str:
    """Return the ``data-testid`` value for a group header row.

    Parameters
    ----------
    group_id:
        The ``group_id`` value from the manifest row.

    Returns
    -------
    str
        ``"row-group-{group_id}"``
    """
    return f"row-group-{group_id}"


def group_keep_best_testid(group_id: str) -> str:
    """Return the ``data-testid`` for a group header's "Keep best · delete rest".

    Group-scoped rather than a bare constant because every visible group header
    renders one, and a single shared testid would make every Playwright
    ``get_by_test_id`` call a strict-mode violation the moment a fixture yields
    two groups.

    **The prefix is ``group-``, deliberately NOT ``row-group-``.** The result
    tree is counted and traversed by PREFIX, not by exact id —
    ``_invariants.count_groups`` matches ``[data-testid^="row-group-"]`` and
    s26 walks ``[data-testid^="row-file-"], [data-testid^="row-group-"]``. A
    button nested inside the group row and named ``row-group-keep-best-…``
    therefore counts as a second GROUP: it made s45 fail with "expected the
    near-duplicates fixture to form 1 group, got 2", which reads as a scanner
    or fixture regression and is neither. Any future testid added INSIDE a row
    must not extend that row's prefix.

    Parameters
    ----------
    group_id:
        The ``group_id`` value from the manifest row.

    Returns
    -------
    str
        ``"group-keep-best-{group_id}"``
    """
    return f"group-keep-best-{group_id}"


def group_done_testid(group_id: str) -> str:
    """``data-testid`` of a group header's "Keep all" / "Done, as marked" button."""
    return f"group-done-{group_id}"


def group_handled_testid(group_id: str) -> str:
    """``data-testid`` of the "✓ Handled" chip in a group header."""
    return f"group-handled-{group_id}"


def group_similar_testid(group_id: str) -> str:
    """The chip on a group that holds only photos of different moments."""
    return f"group-similar-{group_id}"


def group_unmark_testid(group_id: str) -> str:
    """'Keep all, unmark n' on such a group when it holds a delete mark."""
    return f"group-unmark-{group_id}"


def decide_picture_testid(number: int) -> str:
    """``data-testid`` of a large picture in the view, by its number."""
    return f"decide-picture-{number}"


def decide_band_testid(number: int) -> str:
    """``data-testid`` of the band "Will be kept" of a large picture."""
    return f"decide-band-{number}"


def decide_strip_testid(number: int) -> str:
    """``data-testid`` of a file in the strip of a large group."""
    return f"decide-strip-{number}"


def many_group_testid(place: int) -> str:
    """``data-testid`` of a group on the page of "Decide many at once", by its place."""
    return f"many-group-{place}"


def many_toggle_testid(place: int) -> str:
    """``data-testid`` of "Take out" / "Put back" of the group at that place."""
    return f"many-toggle-{place}"


def many_pictures_testid(place: int) -> str:
    """``data-testid`` of the pictures of that group: a click opens it large."""
    return f"many-pictures-{place}"


def row_decision_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for a per-row decision control.

    Each file row in the result tree exposes a decision selector (delete /
    ignore / keep) whose testid encodes both the group and the filename so
    Playwright strict-mode never sees duplicate locators.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` from the manifest Group object
        (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"row-decision-{group_id}-{basename}"``
    """
    return f"row-decision-{group_id}-{basename}"


def row_decision_option_testid(group_id: str, basename: str, option: str) -> str:
    """Return the ``data-testid`` for one button of a per-row decision control.

    The DecisionControl renders three direct-click buttons (``none`` / ``delete``
    / ``ignore``); each button carries the group testid with the option slug
    appended so Playwright can click a specific decision without opening a menu.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.
    option:
        The button slug: ``"none"``, ``"delete"`` or ``"ignore"``.

    Returns
    -------
    str
        ``"row-decision-{group_id}-{basename}-{option}"``
    """
    return f"row-decision-{group_id}-{basename}-{option}"


def row_lock_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for a per-row lock toggle.

    Each file row in the result tree exposes a lock checkbox whose testid
    encodes both the group and the filename so Playwright strict-mode never
    sees duplicate locators.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` from the manifest Group object
        (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"row-lock-{group_id}-{basename}"``
    """
    return f"row-lock-{group_id}-{basename}"


def execute_all_delete_jump_testid(group_id: str) -> str:
    """Return the ``data-testid`` value for the jump-to-group link in the
    all-delete warning banner of the execute dialog.

    The banner lists every group that consists entirely of delete rows and
    provides an anchor link so the user can scroll to that group in the
    execute tree.  Each link has a unique testid keyed by ``group_id`` so
    Playwright can target individual groups without strict-mode errors.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` from the manifest Group object
        (use ``str(group_number)``).

    Returns
    -------
    str
        ``"execute-all-delete-jump-{group_id}"``
    """
    return f"execute-all-delete-jump-{group_id}"


# ---------------------------------------------------------------------------
# Scan source-row helpers (idx = 0-based position in the source list)
# ---------------------------------------------------------------------------


def scan_source_label_testid(idx: int) -> str:
    """Return the ``data-testid`` for the label input of the i-th source row.

    Parameters
    ----------
    idx:
        0-based position of the source row in the ScanDialog source list.

    Returns
    -------
    str
        ``"scan-source-{idx}-label"``
    """
    return f"scan-source-{idx}-label"


def scan_source_path_testid(idx: int) -> str:
    """Return the ``data-testid`` for the path input of the i-th source row.

    Parameters
    ----------
    idx:
        0-based position of the source row in the ScanDialog source list.

    Returns
    -------
    str
        ``"scan-source-{idx}-path"``
    """
    return f"scan-source-{idx}-path"


def scan_source_recursive_testid(idx: int) -> str:
    """Return the ``data-testid`` for the recursive checkbox of the i-th source row.

    Parameters
    ----------
    idx:
        0-based position of the source row in the ScanDialog source list.

    Returns
    -------
    str
        ``"scan-source-{idx}-recursive"``
    """
    return f"scan-source-{idx}-recursive"


def scan_source_browse_testid(idx: int) -> str:
    """Return the ``data-testid`` for the 'Browse…' button of the i-th source row.

    Opens the FsBrowser in directory mode to pick the source folder.

    Parameters
    ----------
    idx:
        0-based position of the source row in the ScanDialog source list.

    Returns
    -------
    str
        ``"scan-source-{idx}-browse"``
    """
    return f"scan-source-{idx}-browse"


# ---------------------------------------------------------------------------
# Execute file-row helper
# ---------------------------------------------------------------------------


def action_cheatsheet_testid(token: str) -> str:
    """Return the ``data-testid`` for a cheatsheet chip in the action dialog.

    Each chip in the Regex cheatsheet section has a unique testid that
    encodes the token it inserts.  The token value is the raw insertion
    text (e.g. ``".*"``, ``"\\\\d"``, ``"^"``, ``"$"``, ``"\\\\."`` etc.).

    Parameters
    ----------
    token:
        The insertion text for the chip (e.g. ``".*"``, ``"\\\\d"``).

    Returns
    -------
    str
        ``"action-cheatsheet-{token}"``
    """
    return f"action-cheatsheet-{token}"


def col_header_testid(col_id: str) -> str:
    """Return the ``data-testid`` for a result-tree column header cell.

    The sticky column-header row (#685) renders one cell per metadata column
    (``name`` / ``similarity`` / ``action`` / ``score`` / ``dims`` / ``size`` /
    ``date`` — the ids from ``frontend/src/lib/resultColumns.ts``). Sortable
    cells (``name`` / ``size``) toggle the sort when clicked; s45 drives them.

    Parameters
    ----------
    col_id:
        The column id (e.g. ``"name"``, ``"size"``).

    Returns
    -------
    str
        ``"col-header-{col_id}"``
    """
    return f"col-header-{col_id}"


def col_resize_testid(col_id: str) -> str:
    """Return the ``data-testid`` for a column's right-edge resize handle.

    Each header cell exposes a resize grab strip; s47 drags ``name``'s handle
    to a known width and asserts the width restores after a reload.

    Parameters
    ----------
    col_id:
        The column id whose resize handle this is (e.g. ``"name"``).

    Returns
    -------
    str
        ``"col-resize-{col_id}"``
    """
    return f"col-resize-{col_id}"


# ---------------------------------------------------------------------------
# Group grid (multi-tile video feature)
# ---------------------------------------------------------------------------

GRID_CONTAINER = "grid-container"
"""Outer div of the GroupGrid tile grid.  Present when a group row is selected
in the result tree and the preview pane switches to grid mode."""

# ---------------------------------------------------------------------------
# GroupMediaController bar elements (GMC_*)
# ---------------------------------------------------------------------------

GMC_BAR = "gmc-bar"
"""Outer div of the GroupMediaController control bar — the canonical testid for
the controller bar rendered below the tile grid when the group contains at
least one video tile."""

GMC_PLAY_PAUSE = "gmc-play-pause"
"""Play / pause button in the GroupMediaController bar.  Clicking broadcasts
play or pause to all registered video tiles via a majority-vote algorithm."""

GMC_PROGRESS_SLIDER = "gmc-progress-slider"
"""Master progress range input in the GroupMediaController bar.  Dragging and
releasing seeks all registered video tiles to the slider position (in ms)."""

GMC_CURRENT_TIME = "gmc-current-time"
"""Current-time span in the GroupMediaController bar.  Displays the master
playback position as MM:SS (or HH:MM:SS when duration exceeds one hour)."""

GMC_DURATION = "gmc-duration"
"""Total-duration span in the GroupMediaController bar.  Displays the maximum
duration across all registered video tiles as MM:SS / HH:MM:SS."""

GMC_MUTE_BUTTON = "gmc-mute-button"
"""Mute toggle button in the GroupMediaController bar.  Clicking toggles the
shared volume between 0 (muted) and the last non-zero value (default 50/100)."""

GMC_VOLUME_SLIDER = "gmc-volume-slider"
"""Volume range input (0–100) in the GroupMediaController bar.  Changing the
slider broadcasts the new volume (divided by 100) to all registered tiles."""


def grid_video_tile_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for a VideoTile inside GroupGrid.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"grid-video-tile-{group_id}-{basename}"``
    """
    return f"grid-video-tile-{group_id}-{basename}"


# ---------------------------------------------------------------------------
# The simple way (components/simple). A step is in ``data-step`` of SIMPLE_VIEW.
# ---------------------------------------------------------------------------

MENU_SIMPLE = "menu-simple"
"""First in the menu bar of the full screen: back to the simple way."""

SIMPLE_VIEW = "simple-view"
SIMPLE_PHOTOS = "simple-photos"
SIMPLE_ALL_TOOLS = "simple-all-tools"
SIMPLE_HEADING = "simple-heading"
SIMPLE_NOTE = "simple-note"
SIMPLE_BACK = "simple-back"

SIMPLE_PLACE = "simple-place"
"""One tile for each place, with its folder in ``data-path``."""
SIMPLE_PLACE_ADD = "simple-place-add"
SIMPLE_START = "simple-start"

SIMPLE_BAR = "simple-bar"
SIMPLE_STOP = "simple-stop"
SIMPLE_STOP_NO = "simple-stop-no"
SIMPLE_STOP_YES = "simple-stop-yes"

SIMPLE_CLEAR = "simple-clear"
SIMPLE_SEE = "simple-see"
SIMPLE_KIND = "simple-kind"
"""One box for each kind of copy, named in ``data-kind``."""
SIMPLE_AGAIN = "simple-again"
SIMPLE_OTHER = "simple-other"

SIMPLE_TAB = "simple-tab"
"""One for each tab, named in ``data-tab``."""
SIMPLE_PAIR = "simple-pair"
"""One card for each pair, with the file that would go in ``data-path``."""
SIMPLE_KEEP = "simple-keep"
SIMPLE_KEPT = "simple-kept"
SIMPLE_PREVIOUS = "simple-previous"
SIMPLE_NEXT = "simple-next"
SIMPLE_SUM = "simple-sum"
SIMPLE_LARGE = "simple-large"
SIMPLE_LARGE_KEEP = "simple-large-keep"

SIMPLE_QUESTION = "simple-question"
SIMPLE_NOT_NOW = "simple-not-now"
SIMPLE_YES = "simple-yes"
SIMPLE_NO_ROOM = "simple-no-room"
SIMPLE_AWAY = "simple-away"
SIMPLE_GONE_TICK = "simple-gone-tick"

SIMPLE_GO_ON = "simple-go-on"
SIMPLE_OPEN_BIN = "simple-open-bin"
SIMPLE_SIMILAR = "simple-similar"
SIMPLE_UNREADABLE = "simple-unreadable"
SIMPLE_UNREADABLE_LIST = "simple-unreadable-list"
SIMPLE_UNREADABLE_CLOSE = "simple-unreadable-close"


def grid_image_tile_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for an ImageTile inside GroupGrid.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"grid-image-tile-{group_id}-{basename}"``
    """
    return f"grid-image-tile-{group_id}-{basename}"


def execute_row_testid(group_id: str, basename: str) -> str:
    """Return the ``data-testid`` value for a file row in the execute tree.

    Mirrors the inline template used by ExecuteFileRow in ExecuteTree.tsx
    (``execute-row-{groupId}-{basename}``).  Having a single Python helper
    means scenario drivers never drift from the emitted HTML attribute.

    Parameters
    ----------
    group_id:
        The string form of ``group_number`` from the manifest Group object
        (use ``str(group_number)``).
    basename:
        The filename component only — *not* the full path.

    Returns
    -------
    str
        ``"execute-row-{group_id}-{basename}"``
    """
    return f"execute-row-{group_id}-{basename}"


# ---------------------------------------------------------------------------
# All photos (components/library). The number of a photo is in ``data-number``.
# ---------------------------------------------------------------------------

LIBRARY_VIEW = "library-view"
LIBRARY_ELSEWHERE = "library-elsewhere"
LIBRARY_CLEAN = "library-clean"
LIBRARY_ROWS = "library-rows"
LIBRARY_DAY = "library-day"
LIBRARY_TILE = "library-tile"
LIBRARY_YEAR = "library-year"
LIBRARY_READING = "library-reading"
LIBRARY_PAUSE = "library-pause"
LIBRARY_AWAY = "library-away"
LIBRARY_PHOTO = "library-photo"
LIBRARY_LARGE = "library-large"
LIBRARY_STRIP = "library-strip"
LIBRARY_FOLDER = "library-folder"
LIBRARY_SAME_DAY = "library-same-day"
SEARCH_VIEW = "search-view"
SEARCH_FIELD = "search-field"
SEARCH_GO = "search-go"
SEARCH_KEEP = "search-keep"
SEARCH_EXAMPLE = "search-example"
SEARCH_START = "search-start"
SEARCH_PAUSE = "search-pause"
SEARCH_PROGRESS = "search-progress"
SEARCH_ADD = "search-add"
SEARCH_YEAR = "search-year"
SEARCH_KIND = "search-kind"
SEARCH_MORE = "search-more"
SEARCH_COLOUR = "search-colour"
SEARCH_CHIP = "search-chip"
SEARCH_TOLD = "search-told"
SEARCH_BACK = "search-back"
SEARCH_CLOSE = "search-close"
SEARCH_KEPT = "search-kept"
SEARCH_SPREAD = "search-spread"
SEARCH_AROUND = "search-around"
SEARCH_FOUND = "search-found"
SEARCH_CARD = "search-card"
SEARCH_NOT = "search-not"
SEARCH_LARGER = "search-larger"
SEARCH_ALIKE = "search-alike"
SEARCH_NONE = "search-none"
SEARCH_AGAIN = "search-again"
