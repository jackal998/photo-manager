// Zustand store STATE + ACTIONS interface — types only, no implementation.
// The concrete store (useAppStore) imports this and satisfies it.

import type { BulkDecideResult, ConfirmBelow, DecisionValue, ExecuteResult, Group, RowState, SettingsMap, WebScanRequest } from "../api/types";
import type { WritableDraft } from "immer";
import type { ColumnId, SortDirection } from "../lib/resultColumns";
import type { DecisionSnapshot } from "../lib/decisionSort";
import type { PanelId } from "../lib/panelWidths";
import type { Density } from "../lib/density";
import type { GroupingWay } from "../lib/regroup";
import type { PrunePref } from "../lib/prune";

// ---------------------------------------------------------------------------
// State slices
// ---------------------------------------------------------------------------

export type ScanStatus = "idle" | "running" | "finished" | "failed" | "cancelled";

export interface ScanState {
  taskId: string | null;
  status: ScanStatus;
  stageName: string;
  completed: number;
  total: number;
  filesPerSec: number;
  log: string[];
  error: string | null;
  /** Manifest db path emitted by the "finished" SSE event. Null until finished. */
  outputPath: string | null;
  /**
   * `Date.now()` timestamp of the most recent stage TRANSITION (not every
   * "stage" event — only when `stage_name` changes). Feeds the #424 ETA
   * min-samples gate (ScanDialog.tsx): the ETA is suppressed until enough
   * wall-clock time has elapsed on the CURRENT stage, mirroring the Qt
   * receiver's `_stage_started_at_monotonic` reset-on-stage-change bookkeeping.
   * Null before the first stage event of a scan.
   */
  stageStartedAt: number | null;
}

export interface ManifestState {
  path: string | null;
  /** Also marked files that are in no group of the list: see lib/listed.ts. */
  groups: Group[];
  /** The way of grouping the groups are made in; what a bulk action is meant for. */
  grouping?: string;
  totalGroups: number;
  totalFiles: number;
  /** PR-3 — the saved confirm threshold; the needs-look filter reads it. */
  confirmBelow?: ConfirmBelow;
  loading: boolean;
  error: string | null;
}

export interface SettingsState {
  values: SettingsMap;
  loading: boolean;
}

// ---------------------------------------------------------------------------
// Phase 2C2 — preview state
// ---------------------------------------------------------------------------

/**
 * Discriminated mode for the preview pane.
 *
 * - ``'single'`` — a file row is selected; PreviewPane shows the single-file
 *   view. ``selectedFilePath`` is non-null, ``selectedGroupId`` is null.
 * - ``'grid'`` — a group row is selected; PreviewPane will show the grid view.
 *   ``selectedGroupId`` is non-null, ``selectedFilePath`` is null.
 * - ``'empty'`` — nothing selected; PreviewPane shows EmptyState.
 */
export type PreviewMode = "single" | "grid" | "empty";

export interface PreviewState {
  /** File path currently shown in the inline preview pane. Null = nothing selected. */
  selectedFilePath: string | null;
  /** File path open in the full-resolution dialog. Null = dialog closed. */
  fullResPath: string | null;
  /**
   * Group number whose grid is shown in the preview pane. Null = no group selected.
   * Mutually exclusive with selectedFilePath: selecting a group clears
   * selectedFilePath; selecting a file clears selectedGroupId.
   *
   * Mirrors the Qt trigger at app/views/main_window.py:756 — a GROUP-row
   * click calls show_grid(all files in group); a FILE-row click calls
   * show_single. The store owns the discrimination; the PreviewPane reads
   * previewMode to decide which branch to render.
   */
  selectedGroupId: number | null;
}

// ---------------------------------------------------------------------------
// Phase 4 — main result-tree multi-selection
// ---------------------------------------------------------------------------

export interface SelectionState {
  /**
   * Ordered list of file paths in the current multi-selection.  Empty = nothing
   * selected.  An array (not a Set) so immer/zustand diff it cleanly and the
   * Shift-range can preserve visible order.  Distinct from
   * PreviewState.selectedFilePath, which is the single "focused" row whose
   * image the preview pane shows.
   */
  selectedPaths: string[];
  /**
   * The Shift-range anchor — the last plain (un-modified) click.  Shift+click
   * selects the inclusive range between this anchor and the clicked row.  Null
   * when nothing has been plain-clicked yet.
   */
  anchorPath: string | null;
  /**
   * One-shot scroll target.  When non-null the ResultTree scrolls this file
   * path into view on its next render, then clears it via clearScrollTarget().
   * Set by loadManifest({ selectKeepers }) to bring the first auto-select
   * keeper into view after a scan (Qt #239 parity — main_window scrolls to the
   * first KEEP row).  Kept distinct from selectedPaths so a plain user click —
   * which changes the selection but must NOT yank the viewport — never scrolls.
   */
  scrollToPath: string | null;
}

// ---------------------------------------------------------------------------
// #685 — result-tree column model (sort + per-column widths)
// ---------------------------------------------------------------------------

export interface ResultViewState {
  /**
   * Column currently driving the sort, or null for "no sort" — the DEFAULT.
   * Null means rows render in server response order, which every existing
   * result-tree scenario relies on (sort only engages after a header click,
   * which only s45 performs). Held here (not in ManifestState) so loadManifest
   * never resets it — the Qt s45 contract is that a chosen sort survives an
   * in-session manifest reopen (TreeController stashes it across refresh_model).
   */
  sortColumn: ColumnId | null;
  /** asc / desc for the active sort column. Toggles on a repeat header click. */
  sortDirection: SortDirection;
  /**
   * Per-column width in px. Hydrated from localStorage at store creation
   * (cross-launch persistence, s47) and merged over the defaults; mutated by
   * setColumnWidth on a resize drag, which also writes back to localStorage.
   */
  columnWidths: Record<ColumnId, number>;
  /**
   * Per-panel width in px (currently just the preview pane, #739). Hydrated
   * from localStorage at store creation (cross-launch persistence, key
   * "panelWidths", s39 rework) and merged over the defaults; mutated by
   * setPreviewWidth on a resize drag, which also writes back to localStorage.
   */
  panelWidths: Record<PanelId, number>;
  /**
   * Row density (#878, layout slice R). Every row metric — height, thumbnail,
   * padding, gap, decision-control height, padlock hit target, score cell — is
   * specified twice by the layout REPLY and keyed on this one value, which the
   * virtualiser's `estimateSize` reads as well as the row itself.
   *
   * Hydrated from localStorage at store creation (key "density", mirroring the
   * #739 panelWidths recipe); default "comfortable". This slice owns the
   * preference and its effect; the toggle UI is layout slice TB.
   */
  density: Density;
  /**
   * Toolbar filter text (#878, layout slice TB). Case-insensitive substring,
   * matched against each row's basename AND folder; groups left with no
   * matching row are hidden (see lib/rowFilter.ts for why both halves).
   *
   * View-only and deliberately NOT persisted, unlike the two width maps and
   * the density above: a filter that survived a reload would hide rows with
   * no visible cause. It also never reaches the delete counter or the danger
   * CTA — those count the whole manifest, which is what Execute acts on.
   */
  filterText: string;
  /**
   * PR-3 — the "Needs your look" toggle. When true, only groups holding a row
   * below `manifest.confirmBelow` are shown. View-only and not persisted, like
   * filterText. Optional so the ResultTree test literals still typecheck.
   */
  needsLookOnly?: boolean;
  /** The "Handled" switch: only groups the user has decided. The three switches
   *  exclude each other. */
  handledOnly?: boolean;
  /** The "Similar photos" switch: only groups with nothing to do. */
  similarOnly?: boolean;
  /**
   * #923 — the decisions the Action sort ordered by (lib/decisionSort.ts),
   * captured when that sort was applied or last re-sorted; null whenever
   * Action is not the sort column. Rows are ordered by THIS rather than by the
   * live decisions, so staging a decision never moves a row (design F3's
   * deferred re-sort); a live decision that differs from it is what lights the
   * header's stale dot. Not persisted — neither is the Action sort itself.
   */
  decisionSortSnapshot: DecisionSnapshot | null;
  /**
   * #923 — bumped on each EXPLICIT re-sort of a stale Action order (a header
   * click or a View-menu entry), never on a silent one. It is the only signal
   * ResultTree animates the moving rows on (F3: 120ms ease-out).
   */
  decisionResortSeq: number;
}

// ---------------------------------------------------------------------------
// Undo toast (#878, layout slice G — open questions Q5)
// ---------------------------------------------------------------------------

/** One row's decision + lock as they were BEFORE a bulk write. */
export interface KeepBestSnapshotRow {
  file_path: string;
  decision: DecisionValue;
  locked: boolean;
  /** A clip that went along with its photos: the mark it got. The others got the toast's. */
  made?: DecisionValue;
}

/** The marks go out: the list that an Undo may go back to, and the clips. */
export type MarksGoOut = (
  groups: Group[],
  along: {
    /** They go along with their photos. */
    clips: readonly string[];
    /** They would, but `leaveLockedClips` keeps them as they are. */
    lockedClips: readonly string[];
  }
) => void;

/**
 * The single-slot undo toast.
 *
 * Q5 refused a confirm dialog for "Keep best · delete rest" — «the button does
 * not delete anything … A confirm dialog in front of a reversible,
 * non-destructive action is the classic way to teach people to dismiss dialogs
 * without reading, which then costs you at Execute, where the dialog matters» —
 * and asked for an undo toast instead. That makes the toast the safety net on a
 * bulk write.
 *
 * SINGLE SLOT, deliberately: a second write REPLACES this object, so Undo always
 * reverses exactly the latest action. The alternative — queued toasts, each
 * undoing its own write — makes "which one does Undo undo?" a question the user
 * has to answer while a 6-second timer runs.
 */
export interface UndoToast {
  /** Monotonic; a new write gets a new id, which restarts the timer. */
  id: number;
  /**
   * Which bulk write raised it (#878 slice TB widened this from keep-best
   * only). A toolbar verb acts on a ctrl/shift selection that may span groups
   * and writes whichever decision was pressed.
   *
   * "keep-best" and "group-done" (Keep all, Done as marked) are about ONE group,
   * the one in `groupDecision`; their Undo is `undoGroupDecision`, which holds
   * the state to restore, so their `snapshot` is empty.
   *
   * "skip-now" (#909) is the immediate Skip — the context menu's "Skip now"
   * and List → Skip Selected now — which FINALIZES `outcome='ignored'` rather
   * than staging a decision, so its Undo goes through `undoSkipNow` (POST
   * /api/restore) instead of a decision PATCH. A skip forced through the lock
   * dialog clears the lock, so Undo sends the rows its snapshot holds as
   * locked to be locked again (#1007).
   *
   * "bulk-lock" / "bulk-unlock" (#1009) is a Set Action apply that wrote the
   * lock; its decisions go through "bulk-decision" like the toolbar's.
   */
  kind:
    | "keep-best"
    | "group-done"
    | "bulk-decision"
    | "bulk-lock"
    | "bulk-unlock"
    | "skip-now"
    /** Another way of grouping; the Undo of it gives "regrouped-back", without an Undo. */
    | "regrouped"
    | "regrouped-back"
    /** What an Undo did when it left files alone. It has no Undo itself. */
    | "undone";
  /** Delete marks that "Keep all, unmark n" took back. */
  unmarkedCount?: number;
  /** The group a group decision is about; null for a toolbar verb, and when no group of
   *  the list has exactly these files, as after a change of the way of grouping. */
  groupNumber: number | null;
  /**
   * The decision a toolbar verb wrote — the word its sentence uses. Null for
   * keep-best, which writes a MIX (`delete` on the duplicates, `` on the
   * keeper) and so has no single verb to name.
   */
  decision: DecisionValue | null;
  /** The number the toast reports: rows the write changed; for a group
   *  decision, the files of the group that are marked for delete after it. */
  affectedCount: number;
  /** "skip-now" only: clips of the skipped photos that lost their delete mark. They are
   *  still in the review, so they are not in `affectedCount`. */
  freedCount?: number;
  /** "undone" only: files left alone because they were touched since. */
  leftCount?: number;
  /** "regrouped" only: the way before it, and how many of the marked files (then
   *  `affectedCount`) are in no group of the list now. */
  wayBefore?: GroupingWay;
  notInListCount?: number;
  /** The way of grouping was changed while this message was up: that message, with its own
   *  Undo. Both are shown, for the Undo of the action must not go with the change. */
  regrouped?: UndoToast;
  /** Of a change of the way of grouping: an Undo came after it, so marks have changed. */
  isBeforeUndo?: boolean;
  /** Kind "undone": it worked, and the list does not show that by itself. */
  isReopened?: boolean;
  /** Group decision only: files kept, and all files of the group. */
  keptCount?: number;
  totalCount?: number;
  /**
   * Locked rows the write left untouched. Q5 for keep-best («it must never
   * override a lock, and it must say so when it skips one»); L5 attaches the
   * same promise to the toolbar verbs: «the verbs must respect locks
   * silently-but-visibly — same rule as Q5».
   */
  lockedCount: number;
  /** Prior state of every row the write touched. What Undo makes of it: lib/undoRows.ts. */
  snapshot: KeepBestSnapshotRow[];
  /** True while an Undo is in flight, so the button cannot fire twice. */
  undoing: boolean;
  /** Nobody knows yet whether its action was saved: it waits for that, with its Undo. */
  isUnsure?: boolean;
}

/**
 * Options for `undoBulk` and `undoGroupDecision` (A7). Both are set only by LockConfirmDialog's
 * op="undo" buttons: `confirmedLocked` adds the dialog's rows to the locks
 * the action itself made ("Unlock & Apply"); `excludePaths` leaves those rows out of
 * the write ("Unlocked only").
 */
export interface UndoOpts {
  confirmedLocked?: string[];
  excludePaths?: string[];
}

// ---------------------------------------------------------------------------
// Decisions about a whole group
// ---------------------------------------------------------------------------

/** "view" is the full-window view, which shows its own message, not the toast. So do
 *  "page" (many groups decided at once) and "rest" (all groups that were left, kept). */
export type GroupDecisionSource =
  | "keep-best"
  | "keep-all"
  | "as-marked"
  | "view"
  | "page"
  | "rest";

/** What the user wants for one group of a page. */
export interface GroupChoice {
  filePaths: readonly string[];
  /** The complete wanted state: every row not named here is kept. */
  deletePaths: readonly string[];
  lockPaths: readonly string[];
}

/** What Set Action was asked to do, and in which list. */
export interface BulkDecideQuestion {
  list: string | null;
  field: string;
  pattern: string;
  action: string;
}

/** A group as it was on the screen: which list, and which files. */
export interface PressedGroup {
  manifestPath: string;
  filePaths: readonly string[];
}

export interface DecideGroupArgs {
  groupNumber: number;
  /** The complete wanted state: every row not named here is kept. */
  deletePaths: readonly string[];
  lockPaths: readonly string[];
  source: GroupDecisionSource;
  /** Locked rows the user agreed to change. */
  confirmedLocked?: readonly string[];
  /** Locked files left alone on purpose, for the message. */
  lockedLeft?: number;
  /** The group a question or a menu was opened on. It counts only for this list and
   *  these files, and finds them when the group has another number by now. */
  pressed?: PressedGroup;
}

export type GroupDecisionResult =
  /** `undo`: what an Undo did, when it was one. */
  | { ok: true; undo?: GroupUndo }
  | {
      ok: false;
      /** "locked": the question is open. "nothing": there was nothing to undo.
       *  "replaced": not done, and a newer decision on the group was saved. */
      reason:
        | "no_list"
        | "locked"
        | "group_changed"
        | "failed"
        | "nothing"
        | "replaced"
        | "not_known";
      /** "not_known": comes when the list has been read. Without it: never. */
      later?: Promise<GroupDecisionResult>;
      /** Of a failed one: no later press was about its files, saved or not. */
      isLast?: boolean;
      /** A lock stopped it, and it is not asked about. */
      isLocked?: boolean;
    };

/** What the Undo of a group decision does. */
export interface GroupUndo {
  /** Files that go back, and files that stay because they were touched since. */
  restored: number;
  left: number;
  /** The group is no longer handled. */
  isReopened: boolean;
}

/** The last decision about a group, or about a page of groups: what its Undo restores. */
export interface GroupDecision {
  id: number;
  manifestPath: string;
  /** The way of grouping in which it was made. */
  grouping?: string;
  /** Null: it is about a page, or no group has exactly these files in the way of
   *  grouping in use. */
  groupNumber: number | null;
  /** The files of each group of a page. Absent: all of `after` are one group. */
  groups?: readonly (readonly string[])[];
  source: GroupDecisionSource;
  before: RowState[];
  after: RowState[];
  handledBefore: boolean;
  /** The files whose group its Undo opens again. */
  opens: readonly string[];
  lockedLeft: number;
  /** True while its Undo is on its way. */
  undoing: boolean;
}

// ---------------------------------------------------------------------------
// Phase 2C2 — execute state
// ---------------------------------------------------------------------------

/**
 * Describes a lock-conflict returned by POST /api/execute, POST /api/remove,
 * or PATCH /api/decision (#733).
 */
export interface LockConflict {
  /** The paths the server reported as locked. */
  paths: string[];
  op: "execute" | "remove" | "prune" | "decision" | "decide-group" | "restore" | "undo";
  /** The list it is about. */
  manifestPath: string;
  /** The error when it ends without an answer that can be used. Absent: nothing failed. */
  notSaved?: string;
  /**
   * The original path list that triggered the conflict.
   * - execute: all decided paths that were in scope at call time (null means
   *   "all decided" — the store derives the list from manifest.groups).
   * - remove: the file_paths array that was passed to removeFromList.
   * - prune: unused (null) — the prune-context gate reads `execute.prunePending`
   *   to continue, not a re-runnable original scope.
   * - decision: the full path list passed to setDecision/setDecisions that
   *   triggered the conflict.
   * - decide-group: the files of the pressed group, sent again on retry
   *   (see `groupNumber` below).
   * - restore: the restore path list (the Undo's skipped rows + pruned
   *   singletons) — the retry re-runs restoreToReview over it (#981).
   * Used by "Unlocked Only" to compute the filtered scope without re-hitting the
   * locked files.
   */
  originalPaths: string[] | null;
  /**
   * Set only when ``op === "decision"`` — the decision value to re-apply on
   * "Unlock & Apply" / "Unlocked Only". Undefined for every other op.
   */
  pendingDecision?: DecisionValue;
  /**
   * ``op === "decision"``, ``"remove"`` or ``"restore"``: those of ``originalPaths`` that
   * are clips and only go along with their photos. The answer does not name them as files
   * the user has chosen.
   */
  clipPaths?: string[];
  /**
   * Set only when ``op === "decide-group"``: the group, and the wanted state its
   * two answers are built from.
   */
  groupNumber?: number;
  decide?: { deletePaths: string[]; lockPaths: string[]; source: GroupDecisionSource };
  /** `op === "undo"` or `"restore"`: the toast or the group decision that is undone. */
  undoId?: number;
  /** `op === "undo"`: it is the Undo of a group decision, not of a bulk verb. */
  undoesGroup?: boolean;
  /** `op === "execute"`: `listState` of the list the user agreed to, with these locks. */
  agreed?: number;
  /** `op === "execute"`: the drives where the user agreed that files are gone for good. */
  forGood?: string[];
  /** `op === "remove"`: the refused skip offers Undo, so its re-send must too (#1007). */
  undoable?: boolean;
  /** `op === "restore"`: the rows the re-send locks again (#1007). */
  relock?: string[];
  /** `op === "restore"`: the clips among `originalPaths` that the Skip has freed, and
   *  that get their delete mark back. */
  freed?: string[];
}

/** Prune prompt state — the unlocked buckets shown in the confirmation dialog. */
export interface PrunePrompt {
  /** Unlocked plain singletons (no pending decision). */
  plain: string[];
  /** Unlocked actioned singletons (un-executed delete/ignore decision). */
  actioned: string[];
  /**
   * Lock-confirmed locked singletons to prune REGARDLESS of the dialog verdict
   * (the Qt `to_prune.extend(prunable_locked)` tail — Unlock&Apply commits them
   * even if the user then clicks "Keep all"). Empty unless a lock gate ran with
   * Unlock&Apply on the "ask" path.
   */
  lockedToPrune: string[];
  /**
   * #909 — the "skip-now" toast whose skip opened this prompt (null/absent
   * for any other flow). The dialog's verdict folds its prune into THAT toast
   * only, whatever toast is standing by then.
   */
  undoToastId?: number | null;
}

/** Pending prune state held while the locked-singleton lock gate is open. */
export interface PrunePending {
  plain: string[];
  actioned: string[];
  /**
   * The standing pref that triggered this gate (never "never"). After the lock
   * gate resolves: "always" auto-sweeps the unlocked buckets + lock-confirmed
   * locked; "ask" opens the prune dialog for the unlocked buckets.
   */
  pref: PrunePref;
  /** #909 — the owning "skip-now" toast, carried through the lock gate. */
  undoToastId?: number | null;
  /**
   * #1000 — set when the gate opened on a late 409 from POST /api/prune (a row
   * locked after the candidates read). That 409 refused the whole request, so
   * Cancel writes nothing more; the pre-request gate's Cancel continues with
   * the unlocked buckets instead.
   */
  late?: boolean;
}

/** User verdict on the prune-context lock gate (LockConfirmDialog op="prune"). */
export type PruneLockVerdict = "unlock-apply" | "unlocked-only" | "cancel";

export interface ExecuteState {
  /** True when the execute dialog is open. */
  executeOpen: boolean;
  /** True while POST /api/execute (or a scoped variant) is in flight. */
  executeRunning: boolean;
  /** Last successful execute result. Null until first successful execute. */
  executeResult: ExecuteResult | null;
  /** Error message string from a failed execute (non-409). Null if none. */
  executeError: string | null;
  /** Set when a 409 locked_paths is returned by /api/execute or /api/remove. */
  lockConflict: LockConflict | null;
  /** Set when the UI wants to show a prune confirmation (the "ask" path). */
  prunePrompt: PrunePrompt | null;
  /**
   * The files that the prune after the last undoable Skip took along, as they were.
   * Its Undo must restore them too: skipping one row of a pair leaves its partner a
   * singleton, and the skipped row alone would come back as a group of one, which
   * the tree never shows. Here and not in the toast, which a newer one can replace.
   */
  prunedAfterSkip: { toastId: number; rows: RowState[] } | null;
  /** Set while the prune-context locked-singleton lock gate is open (D6). */
  prunePending: PrunePending | null;
  /**
   * The files the execute dialog is scoped to, or null for the whole list.
   *
   * Set by the "Execute (only selected)" entry, which snapshots the main-tree
   * selection at open time and expands each selected path to its whole group
   * (#430 group-pull). The dialog restricts every groups-derived view — tree,
   * banners, decided-paths, the Execute scope — to these files. Files, not group
   * numbers: those change with every answer that takes a group out of the list.
   * Reset to null by closeExecuteDialog and by the unscoped openExecuteDialog().
   */
  onlyPaths: string[] | null;
}

// ---------------------------------------------------------------------------
// Action dialog state (Set Action by Field / bulk-decide)
// ---------------------------------------------------------------------------

export interface ActionState {
  /** True when the action dialog is open. */
  actionDialogOpen: boolean;
  /**
   * The canonical English field label currently selected in the dialog.
   * Must match one of the _FIELD_LABEL_KEYS in select_dialog.py.
   * Default: "File Name".
   */
  field: string;
  /**
   * The pattern string — plain regex OR "__cmp__:OP:VALUE" OR "__top_n__:N:asc|desc".
   * Empty string means no pattern entered yet.
   */
  pattern: string;
  /**
   * The action to apply on match: "" (keep/clear) | "delete" | "__ignore__" | "__lock__" | "__unlock__".
   * Default: "delete".
   */
  action: string;
  /** Number of rows matched by the last preview call. -1 = no preview run yet. */
  previewMatched: number;
  /** Sample affected basenames (or paths) from the last preview call. */
  previewSample: string[];
  /** True when the server truncated the affected_paths list in the preview response. */
  previewTruncated: boolean;
  /** Error message from a failed bulk-decide call (non-409). Null if none. */
  actionError: string | null;
  /** True while an Apply is in flight. Counting the matches (a preview) does not set it. */
  actionRunning: boolean;
  /**
   * #893 — the highlighted row's value per seedable field, captured when the
   * dialog opens. Empty when no row was highlighted. Read by `setActionField`
   * to decide whether a field change may replace the pattern, and by the
   * dialog to seed the initial one. Web analog of the `row_values` dict Qt's
   * `_get_highlighted_row_values` passed to `ActionDialog`
   * (app/views/handlers/dialog_handler.py:119-160).
   */
  rowValues: Readonly<Record<string, string>>;
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

export interface AppActions {
  /**
   * POST /api/scan with the given request, set taskId, transition to "running",
   * and open the SSE stream via ingestScanEvent.
   */
  startScan(req: WebScanRequest): Promise<void>;

  /** POST /api/scan/{taskId}/cancel. */
  cancelScan(): Promise<void>;

  /**
   * Apply one SSE event from the scan stream into scan state.
   * Called for every `message` event received from EventSource.
   * Terminal events (finished / failed / completed_empty) update status.
   */
  ingestScanEvent(name: string, payload: unknown): void;

  /** Reset scan state back to "idle" (clears log, taskId, error). */
  resetScan(): void;

  /**
   * GET /api/manifest?path=<path>, set manifest state.
   * Side effect: server registers manifest roots so thumbnails resolve.
   *
   * ``opts.selectKeepers`` (the post-scan auto-select call site only) selects
   * the ``action === "KEEP"`` rows and scrolls the first into view instead of
   * clearing the selection — the web port of Qt #239 (main_window selects the
   * auto-selected keepers after a scan).  The manifest-OPEN call sites pass
   * nothing, so opening an existing manifest still clears the selection.
   */
  loadManifest(path: string, opts?: { selectKeepers?: boolean }): Promise<void>;

  /**
   * Optimistically apply a decision to the matching FileRow in manifest.groups,
   * then PATCH /api/decision.
   *
   * - On 409 locked_paths: reverts the optimistic apply, then sets
   *   execute.lockConflict (op="decision") instead of manifest.error.
   * - On other errors: reverts the optimistic apply and sets manifest.error.
   *
   * Routes through setDecisions([filePath], decision) — no duplicated logic.
   */
  setDecision(filePath: string, decision: DecisionValue): Promise<void>;

  /**
   * Optimistically apply a lock to the matching FileRow in manifest.groups,
   * then PATCH /api/lock.
   */
  setLock(filePath: string, locked: boolean): Promise<void>;

  /**
   * Batch variant of setDecision — optimistically apply the same decision to
   * every path, then PATCH /api/decision once with the whole list (one
   * round-trip, the desktop's atomic "set action on selection" parity).  No-op
   * for an empty list.
   *
   * - On success: nothing further (optimistic apply already reflects it).
   * - On 409 locked_paths (#733): reverts every optimistic apply, then sets
   *   execute.lockConflict = { paths: lockedPaths, op: "decision",
   *   originalPaths: [...paths], pendingDecision: decision } instead of
   *   manifest.error — mirrors the removeFromList 409 flow.
   * - On other errors: reverts every optimistic apply and sets manifest.error.
   *
   * ``opts.confirmedLocked`` threads through to patchDecisions's
   * confirmed_locked (A6) — the locked rows the user confirmed by name, used by
   * LockConfirmDialog's "Unlock & Apply" re-run. A second 409 for a row locked
   * after the dialog opened reopens the dialog, naming only that row.
   *
   * ``opts.sending`` gets the list that an Undo may go back to when the marks go out, and
   * ``opts.undoId`` is the message that will offer to take them back.
   *
   * The clip of a Live Photo goes along with its photos, in the same request
   * (lib/clipsInList.ts). A locked one is asked about like any locked file, except with
   * ``opts.leaveLockedClips``. ``opts.leftForLock``: files that were chosen too and stay
   * as they are for their lock. A delete mark leaves the clip of a photo among them too.
   *
   * Resolves ``true`` when the marks are saved (or there was nothing to do).
   */
  setDecisions(
    paths: string[],
    decision: DecisionValue,
    opts?: {
      confirmedLocked?: string[];
      sending?: MarksGoOut;
      undoId?: number;
      leaveLockedClips?: boolean;
      leftForLock?: string[];
    }
  ): Promise<boolean>;

  /**
   * Batch variant of setLock — optimistically apply the lock to every path,
   * then PATCH /api/lock once.  Reverts all on failure.  No-op for empty list.
   * Resolves ``true`` when the PATCH succeeded (or there was nothing to do),
   * ``false`` when it was rejected and every row was reverted — callers that
   * chain a follow-up mutation (e.g. the prune unlock-then-apply path) must
   * branch on this so they don't act on rows that are still locked.
   */
  setLocks(paths: string[], locked: boolean): Promise<boolean>;

  // -------------------------------------------------------------------------
  // Phase 4 — main result-tree multi-selection
  // -------------------------------------------------------------------------

  /** Replace the selection with exactly ``paths`` and set the anchor to its last entry. */
  setSelection(paths: string[]): void;

  /** Toggle ``path`` in/out of the selection (Ctrl/Cmd+click) and re-anchor to it. */
  toggleSelection(path: string): void;

  /**
   * Extend the selection to the inclusive range between the anchor and ``toPath``
   * over ``orderedVisiblePaths`` (Shift+click).  Falls back to a single-path
   * selection when there is no usable anchor.  The anchor is left unchanged so
   * successive Shift+clicks re-range from the same origin.
   */
  extendSelection(toPath: string, orderedVisiblePaths: string[]): void;

  /** Clear the selection and anchor. */
  clearSelection(): void;

  /** Clear the one-shot scrollToPath once the ResultTree has consumed it. */
  clearScrollTarget(): void;

  // -------------------------------------------------------------------------
  // #685 — result-tree column model (sort + widths)
  // -------------------------------------------------------------------------

  /**
   * Toggle the sort on ``column``. First click on a column sorts ascending;
   * a repeat click on the same column flips to descending. Switching columns
   * resets to ascending. The result tree re-sorts each group's rows by the
   * new (column, direction); group order is unchanged.
   *
   * ``action`` (#923) CYCLES instead: asc (Keep first) → desc (Delete first)
   * → cleared. While its order is stale a click re-sorts in place rather than
   * advancing the cycle — the stale dot's tooltip promises exactly that.
   */
  toggleSort(column: ColumnId): void;

  /**
   * #923 — the View menu's mirror of the Action header: ``"asc"`` (Keep
   * first) / ``"desc"`` (Delete first) applies that order, re-sorting in
   * place if it is already the active one; ``null`` (Clear sort) clears
   * whatever sort is active. Same single sort state as the header.
   */
  setDecisionSort(direction: SortDirection | null): void;

  /**
   * #923 — re-sort a live Action order silently (no animation, no dot): the
   * F3 triggers are a group collapse/expand, a filter change and a density
   * change. A no-op when Action is not the sort column.
   */
  refreshDecisionSort(): void;

  /**
   * Set the width (px) of ``column``. During a resize drag this is called per
   * mousemove with ``persist: false`` (live in-memory feedback only); on mouseup
   * it is called once with ``persist: true`` to write the full width map to
   * localStorage (cross-launch). ``persist`` defaults to true so a one-shot
   * programmatic set still persists.
   */
  setColumnWidth(column: ColumnId, width: number, persist?: boolean): void;

  /**
   * Set the preview pane's width (px, #739). During a resize drag this is
   * called per mousemove with ``persist: false`` (live in-memory feedback
   * only); on mouseup it is called once with ``persist: true`` to write the
   * width map to localStorage under key "panelWidths" (cross-launch).
   * Clamped to [MIN_PANEL_WIDTH, 60% of the viewport] — see
   * lib/panelWidths.ts::clampPanelWidth.
   */
  setPreviewWidth(width: number, persist?: boolean): void;

  /**
   * Set the result-tree row density (#878, layout slice R) and persist it to
   * localStorage under key "density" (cross-launch). Unlike the two width
   * setters there is no drag to throttle, so every call persists.
   */
  setDensity(density: Density): void;

  /**
   * Set the toolbar filter text (#878, layout slice TB). Pure view state —
   * not persisted, never written to the manifest. See ResultViewState.filterText.
   */
  setFilterText(text: string): void;

  /** PR-3 — toggle the "Needs your look" group filter. View state only. */
  setNeedsLookOnly(on: boolean): void;

  /** Toggle the "Handled" group filter; switching one on switches the others off. */
  setHandledOnly(on: boolean): void;

  /** Toggle the "Similar photos" group filter. */
  setSimilarOnly(on: boolean): void;

  /** GET /api/settings and populate settings.values. */
  loadSettings(): Promise<void>;

  /** PATCH /api/settings with the given updates map. */
  saveSettings(updates: Partial<SettingsMap>): Promise<void>;

  // -------------------------------------------------------------------------
  // Phase 2C2 — preview actions
  // -------------------------------------------------------------------------

  /** Set the file path for the inline preview pane. Pass null to clear. */
  setSelectedFile(path: string | null): void;

  /** Open the full-resolution dialog for the given file path. */
  openFullRes(path: string): void;

  /** Close the full-resolution dialog. */
  closeFullRes(): void;

  /**
   * Select a group row to show its grid in the preview pane.
   * Clears selectedFilePath (the two selections are mutually exclusive).
   * Pass null to clear the group selection without selecting a file.
   *
   * Mirrors the Qt trigger at app/views/main_window.py:756:
   * GROUP-row click → show_grid(all files in group).
   */
  setSelectedGroup(groupId: number | null): void;

  // -------------------------------------------------------------------------
  // Phase 2C2 — execute dialog actions
  // -------------------------------------------------------------------------

  /**
   * Open the execute dialog.
   *
   * Pass `scopePaths` (the main-tree selection) to scope the dialog to those
   * rows' groups (#430 group-pull — "Execute (only selected)"). Omit it (or
   * pass null/empty) to open unscoped over every decided row (the toolbar/menu
   * "Execute…" entry).
   */
  openExecuteDialog(scopePaths?: string[] | null): void;

  /** Close the execute dialog and clear transient state (error, lockConflict). */
  closeExecuteDialog(): void;

  /**
   * POST /api/execute with the manifest path from store.
   *
   * - On success: sets executeResult, replaces manifest.groups from response.groups,
   *   clears executeRunning.
   * - On 409 locked_paths: sets lockConflict (with op="execute"), clears executeRunning.
   * - On 409 execute_already_running: sets executeError, clears executeRunning.
   * - On other errors: sets executeError, clears executeRunning.
   */
  executeDecisions(opts?: {
    scopePaths?: string[];
    confirmedLocked?: string[];
    /** An answer to a question: it covers the list the user agreed to, no other. */
    agreed?: number;
    /** The drives without a recycle bin where the user agreed that files are gone for good. */
    forGood?: string[];
  }): Promise<void>;

  /**
   * POST /api/remove for the given file paths.
   *
   * - On success: replaces manifest.groups from response.groups.
   * - On 409 locked_paths: sets lockConflict (with op="remove").
   * - `undoable` (#909): the immediate Skip entry points (context menu, List
   *   menu) pass it so a success raises the "skip-now" undo toast. The
   *   Execute dialog's Skip does not — it is already behind a confirm.
   * - `leftForLock`: see `setDecisions`.
   */
  removeFromList(
    paths: string[],
    confirmedLocked?: string[],
    opts?: { undoable?: boolean; leftForLock?: string[] }
  ): Promise<void>;

  /**
   * After a destructive op (execute / finalizing remove) updates the groups,
   * decide whether to offer / auto-run a singleton prune. Reads the AUTHORITATIVE
   * `ui.prune_singletons` pref from the server (GET /api/settings — the in-app
   * SettingsDialog is the only writer, and QA PATCHes the server out-of-band, so
   * the store value can be stale), classifies the post-op singletons into
   * plain/actioned/locked, and branches: never→noop; locked→open the lock gate;
   * always→auto-prune; ask→open the prune dialog. The web port of Qt's
   * `_maybe_offer_singleton_prune`.
   *
   * `undoToastId` (#909): the "skip-now" toast whose skip triggered this
   * offer. It travels with this flow (the lock gate's pending state, the
   * prompt, the applyPrune call), and whatever the flow ends up pruning is
   * added to `execute.prunedAfterSkip` for THAT toast, never for a later skip's,
   * so its Undo can restore the partners the skip orphaned.
   *
   * `press`: the press it follows (store/presses.ts). A locked file is asked about
   * only while that is the last one; otherwise this offers nothing.
   */
  maybeOfferPrune(undoToastId?: number, press?: number): Promise<void>;

  /**
   * POST /api/prune with an explicit `paths` set (#686) to finalize exactly those
   * singletons (outcome='ignored'). Replaces manifest.groups from the response and
   * clears the transient prune state. A no-op (clears state only) for an empty set.
   *
   * `undoToastId` (#909): the "skip-now" toast that started this prune flow
   * (null for none); the pruned paths fold into that toast only. The store's
   * own callers pass it; when it is omitted — PruneConfirmDialog resolving
   * the open prompt — the owner recorded on that prompt is used.
   */
  applyPrune(
    paths: string[],
    undoToastId?: number | null,
    confirmedLocked?: string[]
  ): Promise<void>;

  /**
   * Resolve the prune-context lock gate (LockConfirmDialog op="prune").
   * - "unlock-apply": fold the locked singletons into the prune, naming them in confirmed_locked;
   *   the server unlocks each in the same write (#983, no separate unlock).
   * - "unlocked-only" / "cancel": hold the locked singletons; continue with the
   *   unlocked buckets only (faithful to Qt — Cancel does NOT abort the prune).
   * Then continues per the stashed pref: "always" auto-prunes; "ask" opens the
   * prune dialog for the unlocked buckets (lock-confirmed locked fold in either way).
   */
  resolvePruneLock(verdict: PruneLockVerdict): Promise<void>;

  /**
   * POST /api/save to persist manifest decisions in-place or to a new path.
   */
  saveManifest(targetPath?: string): Promise<void>;

  /**
   * POST /api/reveal to open Explorer at the given file.
   * Non-fatal: surfaces 403 / 501 as a transient executeError message.
   */
  revealInExplorer(path: string): Promise<void>;

  // -------------------------------------------------------------------------
  // Action dialog actions (Set Action by Field / bulk-decide)
  // -------------------------------------------------------------------------

  /**
   * Open the action dialog (resets transient state). When `initialField` is
   * provided and is one of the valid ActionDialog field-option values
   * (#735 — right-click "Set Action by Field…" pre-fill), the dialog opens
   * with that field selected instead of the default. Omitted / invalid
   * values fall back to the default field — unchanged prior behaviour for
   * every existing argless callsite.
   *
   * `rowPath` (#893) names the highlighted row whose values seed the pattern:
   *   - a path  → seed from that row (the right-clicked row),
   *   - `null`  → no seed (Qt parity: the group-row menu and the Execute
   *               dialog's Select-by both call `ActionDialog` without
   *               `row_values` — execute_action_dialog.py:1043),
   *   - omitted → seed from the store's own highlighted row.
   */
  openActionDialog(initialField?: string, rowPath?: string | null): void;

  /** Close the action dialog and clear transient state. */
  closeActionDialog(): void;

  /**
   * Update the selected field label.
   *
   * #893 — also re-seeds the pattern from `action.rowValues`, but ONLY when
   * the current pattern is still the previous field's seed (or empty). A
   * pattern the user typed or edited survives a field change, exactly as in
   * Qt's `_on_field_changed` (A1 from #347, select_dialog.py:2094-2116).
   */
  setActionField(field: string): void;

  /** Update the pattern string. */
  setActionPattern(pattern: string): void;

  /** Update the action value. */
  setActionAction(action: string): void;

  /**
   * POST /api/action/bulk-decide in preview mode (preview=true).
   * Populates previewMatched / previewSample / previewTruncated.
   * Does not modify manifest state.
   *
   * - On success: updates preview state.
   * - On 409 locked_paths: sets actionError with a summary message.
   * - On other errors: sets actionError.
   */
  previewBulkDecide(): Promise<void>;

  /**
   * POST /api/action/bulk-decide for real (preview=false).
   * On success: replaces manifest.groups from response.groups.
   *
   * - On success: updates manifest.groups and clears actionRunning.
   * - On 409 locked_paths: re-throws ApiConflictError so the dialog opens.
   * - On other errors: sets actionError.
   *
   * Lock verdicts (#674) are mutually exclusive:
   * - confirmedLocked: the locked rows the dialog showed, named (Unlock & Apply).
   * - skipLocked: apply to the unlocked subset only (Apply to Unlocked Only).
   */
  applyBulkDecide(opts?: {
    confirmedLocked?: string[];
    skipLocked?: boolean;
    /** With skipLocked: how many locked rows it leaves out, for the toast. */
    lockedCount?: number;
    /** What the user asked for when the lock question came: the answer sends exactly this. */
    asked?: BulkDecideQuestion;
  }): Promise<void>;

  /** Clear the actionError field. */
  clearActionError(): void;

  /**
   * Save one decision about a whole group and mark the group as handled. The
   * window shows it at once; requests to one list go out one after the other.
   * A locked row that would change opens the lock question first, and nothing is
   * shown or saved until it is answered. When saving fails the group goes back to
   * how it was and `manifest.error` says so.
   */
  decideGroup(args: DecideGroupArgs): Promise<GroupDecisionResult>;

  /**
   * The same for several groups in one step: all of them are saved, or none. Their Undo
   * is one step too. It never asks about locks; when one is in the way, nothing is saved.
   */
  decidePage(manifestPath: string, choices: readonly GroupChoice[]): Promise<GroupDecisionResult>;

  /**
   * The groups of these files are done, and every file stays as it is marked and locked in
   * the list file, also where this window shows something older. Undo opens them again.
   */
  keepRestAsMarked(
    manifestPath: string,
    groups: readonly (readonly string[])[]
  ): Promise<GroupDecisionResult>;

  /**
   * "Keep best · delete rest" on one group: what `FileRow.suggestion` says.
   * The header button leaves locked files alone (Q5); the menu item asks. While that is
   * not known (`Group.isSuggestionOld`) it marks nothing, says so and reads the list.
   */
  keepBest(
    groupNumber: number,
    opts: { askAboutLocks: boolean; pressed?: PressedGroup }
  ): Promise<void>;

  /** Read the list for the suggestions that are missing (`Group.isSuggestionOld`). */
  readSuggestions(): Promise<void>;

  /** "Keep all" / "Done, as marked": the marks stay as they are, the group is handled. */
  keepAsMarked(groupNumber: number): Promise<void>;

  /** "Keep all, unmark n": the delete marks are taken back, the group is handled. */
  keepAllUnmarked(groupNumber: number): Promise<void>;

  /**
   * Take back the last group decision: marks, locks and "handled" go back to just
   * before it. Nothing happens a second time. `opts` comes from the lock question.
   */
  undoGroupDecision(opts?: UndoOpts): Promise<GroupDecisionResult>;

  /**
   * Write `decision` onto the current ctrl/shift selection (#878 slice TB,
   * REPLY L5's counted toolbar verbs), skipping LOCKED rows, and raise the
   * undo toast describing what it did.
   *
   * L5: «the verbs must respect locks silently-but-visibly — same rule as Q5,
   * with the undo toast reporting "1 locked file unchanged"». So the locked
   * rows are filtered out HERE rather than sent and refused: the 409 path
   * raises the LockConfirmDialog, and a modal in front of a reversible bulk
   * decision is exactly what Q5 ruled out. No-op on an empty selection.
   */
  applyBulkDecision(decision: DecisionValue): Promise<void>;

  /**
   * Reverse the bulk write the current toast describes (#878 slice G, open
   * questions Q5; slice TB reuses it for the toolbar verbs), then dismiss it. Only
   * files that still hold what it set, and that the user has pressed nothing on
   * since, go back (lib/undoRows.ts).
   * No-op when there is no toast or an Undo is already in flight.
   *
   * A7 (#999): ONE PATCH /api/decision. Each restored row carries its prior
   * decision AND its prior lock (`locked`). A row locked after the toast is not
   * named: the server answers 409, the store opens LockConfirmDialog on op "undo", and
   * the toast stays up. Cancel writes nothing. The Undo of a lock or an unlock
   * sends locks only (PATCH /api/lock).
   *
   * `opts` is set only by that dialog: see UndoOpts.
   */
  undoBulk(opts?: UndoOpts): Promise<void>;

  /**
   * Reverse the immediate Skip the current "skip-now" toast describes (#909):
   * POST /api/restore for the skipped rows plus any singletons the follow-up
   * prune took, then dismiss the toast. Same no-op and failure rules as
   * `undoBulk` — a failed restore leaves the toast up.
   */
  undoSkipNow(): Promise<void>;

  /**
   * POST /api/restore for `paths` — the retry behind the lock-confirm dialog
   * for op="restore" (#981). "Unlock & Apply" names the rows the dialog showed
   * in `confirmedLocked`; "Unlocked only" passes the unlocked subset. On success
   * replaces manifest.groups and clears a skip-now toast; on 409 locked_paths
   * sets lockConflict again.
   */
  restoreToReview(
    paths: string[],
    opts?: {
      confirmedLocked?: string[];
      relock?: string[];
      freed?: string[];
      undoId?: number;
      leftForLock?: string[];
    }
  ): Promise<void>;

  /**
   * Show the list in another way of grouping. No mark, lock or answer changes. At once
   * when `readOtherWays` has read that way before; else with the answer to the write.
   */
  changeGrouping(way: GroupingWay, isUndo?: boolean): Promise<void>;

  /** Read the list in these ways (store/otherWays.ts); the one in use needs no read. */
  readOtherWays(ways: readonly GroupingWay[]): Promise<void>;

  /** Clear the toast (its timer expired, or Undo finished). */
  dismissToast(): void;
}

// ---------------------------------------------------------------------------
// immer's `set`, for actions written outside create()
// ---------------------------------------------------------------------------

export type ImmerSetFn = (
  nextStateOrUpdater:
    | AppStore
    | Partial<AppStore>
    | ((state: WritableDraft<AppStore>) => void)
) => void;

// ---------------------------------------------------------------------------
// Combined store interface
// ---------------------------------------------------------------------------

export interface AppStore extends AppActions {
  scan: ScanState;
  manifest: ManifestState;
  settings: SettingsState;
  preview: PreviewState;
  selection: SelectionState;
  resultView: ResultViewState;
  execute: ExecuteState;
  action: ActionState;
  /** The single-slot undo toast, or null when nothing is showing (slice G). */
  toast: UndoToast | null;
  /** The last decision about a group: what `undoGroupDecision` takes back. */
  groupDecision: GroupDecision | null;
}

// Re-export BulkDecideResult so callers can import from store/types.
export type { BulkDecideResult };
