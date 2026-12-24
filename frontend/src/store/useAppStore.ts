// Zustand store implementing AppStore from store/types.ts.
// Uses immer middleware so draft mutations are safe inside each action.

import { create } from "zustand";
import { immer } from "zustand/middleware/immer";
import type { WritableDraft } from "immer";

import {
  ApiConflictError,
  applyBestCopy as apiApplyBestCopy,
  bulkDecide,
  cancelScan,
  getManifest,
  getSettings,
  patchDecisions,
  patchLocks,
  patchSettings,
  postExecute,
  postPrune,
  postPruneCandidates,
  postRemove,
  postRestore,
  postReveal,
  postSave,
  startScan,
} from "../api/client";
import type {
  BulkDecideResult,
  DecisionValue,
  FileRow,
  Group,
  ScanFailedEvent,
  ScanFinishedEvent,
  ScanHashPoolMeasuredEvent,
  ScanLogEvent,
  ScanReadKneeMeasuredEvent,
  ScanStageEvent,
} from "../api/types";
import type {
  ActionState,
  AppStore,
  ExecuteState,
  KeepBestSnapshotRow,
  ManifestState,
  PreviewMode,
  PreviewState,
  ResultViewState,
  ScanState,
  SelectionState,
  SettingsState,
} from "./types";
import { loadColumnWidths, saveColumnWidths } from "../lib/columnWidths";
import { MIN_COLUMN_WIDTH, type ColumnId, type SortDirection } from "../lib/resultColumns";
import { isDecisionSortStale, snapshotDecisions } from "../lib/decisionSort";
import { loadPanelWidths, savePanelWidths, clampPanelWidth } from "../lib/panelWidths";
import { loadDensity, saveDensity, type Density } from "../lib/density";
import { visibleSelection } from "../lib/rowFilter";
import { bulkApplyToast } from "../lib/bulkApplyToast";
import { mergeGroups } from "../lib/mergeGroups";
import { listState } from "../lib/listState";
import { normalizePrunePref } from "../lib/prune";
import type { PrunePref } from "../lib/prune";
import {
  ACTION_DIALOG_FIELD_OPTIONS,
  NUMERIC_FIELDS,
  rowValuesForSeed,
  seedPatternFor,
} from "../lib/actionDialogFields";

// ---------------------------------------------------------------------------
// Type alias for immer-wrapped set function inside create()
// ---------------------------------------------------------------------------

type ImmerSetFn = (
  nextStateOrUpdater:
    | AppStore
    | Partial<AppStore>
    | ((state: WritableDraft<AppStore>) => void)
) => void;

// Monotonic sequence for bulk-decide preview ordering. Only the latest
// preview/apply is allowed to commit its result — out-of-order responses from
// superseded requests are dropped (see previewBulkDecide / applyBulkDecide).
let _bulkDecideSeq = 0;
// Sequence number of the preview still waiting for its response, if any.
let _pendingPreviewSeq: number | null = null;
// Applies still waiting for the server. The dialog's inputs stay usable during
// one, so a preview can start and end inside it and must not end `actionRunning`.
let _appliesInFlight = 0;

/**
 * Drop the preview still in flight, because the condition it was asked for is
 * gone; its answer must not land under the new one. Returns whether there was
 * one: the caller then settles `actionRunning`, since the dropped response no
 * longer does. A running Apply is never dropped.
 */
function dropPendingPreview(): boolean {
  if (_pendingPreviewSeq === null || _pendingPreviewSeq !== _bulkDecideSeq) {
    return false;
  }
  _bulkDecideSeq++;
  _pendingPreviewSeq = null;
  return true;
}

/**
 * The list after a write. When the answer does not fit the list shown, the list is
 * loaded; the write has landed by then, so a failed load must not read as a failed write.
 */
async function groupsAfter(
  get: () => AppStore,
  manifestPath: string,
  result: BulkDecideResult
): Promise<Group[]> {
  const merged = mergeGroups(get().manifest.groups, result);
  if (merged !== null) return merged;
  try {
    return (await getManifest(manifestPath)).groups;
  } catch {
    throw new Error("409 Conflict: list_not_loaded");
  }
}

// Monotonic id for the single-slot undo toast (#878 slice G). The Toast
// component keys its 6-second timer on this, so a keep-best on a SECOND group
// replaces the toast and restarts the clock rather than inheriting the
// remainder of the first one's.
let _toastSeq = 0;

/**
 * A8 (D7, H1): the confirmed set a 409 re-opens the lock dialog with. Rows the
 * request already confirmed (within its scope) stay confirmed, then the rows
 * locked since are added. The next Unlock & Apply re-sends all of them by name,
 * so two rows do not loop, and a row locked after the dialog opened answers a
 * second 409 that names only itself.
 */
function accumulateConfirmed(
  confirmed: readonly string[],
  scope: readonly string[],
  lockedPaths: readonly string[]
): string[] {
  const prior = confirmed.filter((p) => scope.includes(p));
  const fresh = lockedPaths.filter((p) => !prior.includes(p));
  return [...prior, ...fresh];
}

// The classifier values apply-best-copy treats as a positively-identified
// duplicate, i.e. the rows it may write `delete` onto. Mirrors the server's
// allowlist (core.services.auto_select.non_keepers_for_aggressive_delete) —
// used ONLY to decide which locked rows the undo toast should report as
// skipped, never to predict the write itself, which stays the server's call.
const _DUPLICATE_ACTIONS = new Set(["EXACT", "REVIEW_DUPLICATE"]);

// ---------------------------------------------------------------------------
// Initial state slices
// ---------------------------------------------------------------------------

const initialScan: ScanState = {
  taskId: null,
  status: "idle",
  stageName: "",
  completed: 0,
  total: 0,
  filesPerSec: 0,
  log: [],
  error: null,
  outputPath: null,
  stageStartedAt: null,
};

const initialManifest: ManifestState = {
  path: null,
  groups: [],
  totalGroups: 0,
  totalFiles: 0,
  confirmBelow: "high",
  loading: false,
  error: null,
};

const initialSettings: SettingsState = {
  values: {
    "sorting.defaults": null,
    "ui.prune_singletons": null,
    "ui.scan_dialog.autotune_read_knee": null,
  },
  loading: false,
};

const initialPreview: PreviewState = {
  selectedFilePath: null,
  fullResPath: null,
  selectedGroupId: null,
};

const initialSelection: SelectionState = {
  selectedPaths: [],
  anchorPath: null,
  scrollToPath: null,
};

// sortColumn null = no sort = server order (the default every result-tree
// scenario relies on). columnWidths / panelWidths hydrate from localStorage
// (s47 / s39 cross-launch persistence) merged over the defaults — read once
// at store creation.
const initialResultView: ResultViewState = {
  sortColumn: null,
  sortDirection: "asc",
  columnWidths: loadColumnWidths(),
  panelWidths: loadPanelWidths(),
  density: loadDensity(),
  // Slice TB — view-only, and deliberately not hydrated from anywhere: a
  // filter that came back after a reload hides rows with no visible cause.
  filterText: "",
  // PR-3 — the "Needs your look" toggle. Off on every launch and every load.
  needsLookOnly: false,
  // #923 — the Action sort's decision snapshot and its explicit re-sort count.
  // Never hydrated: the Action sort does not persist (F3).
  decisionSortSnapshot: null,
  decisionResortSeq: 0,
};

const initialExecute: ExecuteState = {
  executeOpen: false,
  executeRunning: false,
  executeResult: null,
  executeError: null,
  lockConflict: null,
  prunePrompt: null,
  prunePending: null,
  scopeGroupNumbers: null,
};

const initialAction: ActionState = {
  actionDialogOpen: false,
  field: "File Name",
  pattern: "",
  action: "delete",
  previewMatched: -1,
  previewSample: [],
  previewTruncated: false,
  actionError: null,
  actionRunning: false,
  rowValues: {},
};

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

export const useAppStore = create<AppStore>()(
  immer((set, get) => ({
    scan: { ...initialScan },
    manifest: { ...initialManifest },
    settings: { ...initialSettings },
    preview: { ...initialPreview },
    selection: { ...initialSelection },
    resultView: {
      ...initialResultView,
      columnWidths: { ...initialResultView.columnWidths },
      panelWidths: { ...initialResultView.panelWidths },
    },
    execute: { ...initialExecute },
    action: { ...initialAction },
    toast: null,
    keepBestPending: [],

    // -----------------------------------------------------------------------
    // Scan actions
    // -----------------------------------------------------------------------

    async startScan(req) {
      const result = await startScan(req);
      set((state) => {
        state.scan = {
          ...initialScan,
          taskId: result.task_id,
          status: "running",
        };
      });
    },

    async cancelScan() {
      const { taskId } = get().scan;
      if (taskId === null) return;
      await cancelScan(taskId);
    },

    ingestScanEvent(name, payload) {
      set((state) => {
        switch (name) {
          case "log": {
            const ev = payload as ScanLogEvent;
            state.scan.log.push(ev.msg);
            break;
          }
          case "stage": {
            const ev = payload as ScanStageEvent;
            // #740 — reset the ETA min-samples gate's clock on a stage
            // TRANSITION only (mirrors Qt's `_stage_started_at_monotonic`
            // reset in `_on_stage_progress`): re-stamping on every same-stage
            // emit would keep the gate perpetually "just started" and the
            // ETA would never clear the ≥5s threshold.
            if (ev.stage_name !== state.scan.stageName) {
              state.scan.stageStartedAt = Date.now();
            }
            state.scan.stageName = ev.stage_name;
            state.scan.completed = ev.completed;
            state.scan.total = ev.total;
            state.scan.filesPerSec = ev.files_per_sec;
            break;
          }
          case "finished": {
            const ev = payload as ScanFinishedEvent;
            state.scan.status = "finished";
            state.scan.outputPath = ev.output_path;
            // Surface output_path in the log so the UI can show it.
            state.scan.log.push(`Scan finished. Output: ${ev.output_path}`);
            break;
          }
          case "failed": {
            const ev = payload as ScanFailedEvent;
            // Clean cancel is msg === "Scan cancelled."
            if (ev.msg === "Scan cancelled.") {
              state.scan.status = "cancelled";
              state.scan.log.push("Scan cancelled.");
            } else {
              state.scan.status = "failed";
              state.scan.error = ev.msg;
              state.scan.log.push(`Scan failed: ${ev.msg}`);
            }
            break;
          }
          case "completed_empty": {
            state.scan.status = "finished";
            state.scan.log.push("Scan complete — no files found.");
            break;
          }
          case "hash_pool_measured": {
            const ev = payload as ScanHashPoolMeasuredEvent;
            state.scan.log.push(
              `Hash pool measured: ${JSON.stringify(ev)}`
            );
            break;
          }
          case "read_knee_measured": {
            const ev = payload as ScanReadKneeMeasuredEvent;
            state.scan.log.push(
              `Read knee measured: device=${ev.device}, knee=${ev.knee}`
            );
            break;
          }
          // Unknown event names are intentionally ignored — forward-compatible.
        }
      });
    },

    resetScan() {
      set((state) => {
        state.scan = { ...initialScan };
      });
    },

    // -----------------------------------------------------------------------
    // Manifest actions
    // -----------------------------------------------------------------------

    async loadManifest(path, opts) {
      set((state) => {
        state.manifest.loading = true;
        state.manifest.error = null;
        // #909 review F1 — an undo toast describes rows in the manifest that
        // was loaded when it was raised, and both Undo actions send them to
        // whatever manifest is loaded when Undo is PRESSED. Once another one
        // starts loading, that is the wrong file: drop the toast rather than
        // let its Undo write to a manifest the rows never lived in.
        state.toast = null;
      });
      try {
        const data = await getManifest(path);
        set((state) => {
          state.manifest.path = data.manifest_path;
          state.manifest.groups = data.groups;
          state.manifest.totalGroups = data.total_groups;
          state.manifest.totalFiles = data.total_files;
          state.manifest.confirmBelow = data.confirm_below ?? "high";
          // PR-3 — a freshly loaded manifest starts with the toggle off.
          state.resultView.needsLookOnly = false;
          state.manifest.loading = false;
          // #923 — an Action sort survives the load (one sort state, like
          // name/size), but its snapshot described the OLD rows. Left alone,
          // a new manifest's rows would sort by their LIVE decisions (so a
          // decision change moves them) and re-opened rows by stale ones.
          // The loaded manifest therefore starts a fresh, not-stale order.
          if (state.resultView.sortColumn === "action") {
            state.resultView.decisionSortSnapshot = snapshotDecisions(data.groups);
          }
          // A fresh manifest invalidates any prior selection (paths may vanish),
          // so by default we clear it. The post-scan auto-select call site
          // (opts.selectKeepers) instead selects the action==="KEEP" rows and
          // scrolls the first into view — Qt #239 parity. When auto-select was
          // off there are no KEEP rows, so keeperPaths is empty and this still
          // clears, matching the default.
          const keeperPaths = opts?.selectKeepers
            ? data.groups
                .flatMap((g) => g.items)
                .filter((row) => row.action === "KEEP")
                .map((row) => row.file_path)
            : [];
          state.selection.selectedPaths = keeperPaths;
          state.selection.anchorPath =
            keeperPaths.length > 0 ? keeperPaths[keeperPaths.length - 1] : null;
          state.selection.scrollToPath =
            keeperPaths.length > 0 ? keeperPaths[0] : null;
        });
      } catch (err) {
        set((state) => {
          state.manifest.loading = false;
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async setDecision(filePath, decision) {
      // Routes through setDecisions so the 409 locked_paths handling (#733)
      // isn't duplicated between the single-path and batch entry points.
      await get().setDecisions([filePath], decision);
    },

    async setLock(filePath, locked) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // #718 — clear any stale error from a previous action before this one
      // has a chance to fail; must run before the try/await below so a
      // clear-then-fail sequence keeps this action's own error.
      set((state) => {
        state.manifest.error = null;
      });

      // Save previous value for revert.
      const previousLocked = readFileRowField(
        get().manifest,
        filePath,
        (row) => row.is_locked
      );

      // Optimistic apply.
      applyFileRowPatch(set as ImmerSetFn, filePath, (row) => {
        row.is_locked = locked;
      });

      try {
        await patchLocks(manifestPath, [{ file_path: filePath, locked }]);
      } catch (err) {
        // Revert on failure.
        // Guard is `!== null` (not falsy) because `false` (unlocked) is a
        // valid previous value — a falsy check would wrongly skip reverting
        // a row that was previously unlocked.
        if (previousLocked !== null) {
          applyFileRowPatch(set as ImmerSetFn, filePath, (row) => {
            row.is_locked = previousLocked;
          });
        }
        set((state) => {
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    // -----------------------------------------------------------------------
    // Batch decision / lock actions (multi-selection context menu)
    // -----------------------------------------------------------------------

    async setDecisions(paths, decision, opts = {}) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null || paths.length === 0) return;

      // #718 — clear any stale error from a previous action before this one
      // has a chance to fail; must run before the try/await below so a
      // clear-then-fail sequence keeps this action's own error.
      set((state) => {
        state.manifest.error = null;
      });

      // Snapshot prior values per path so a failed PATCH reverts every row.
      const previous = patchFileRows(
        get().manifest,
        set as ImmerSetFn,
        "user_decision",
        new Map(paths.map((p) => [p, decision]))
      );

      try {
        await patchDecisions(
          manifestPath,
          paths.map((p) => ({ file_path: p, decision })),
          { confirmedLocked: opts.confirmedLocked ?? [] }
        );
      } catch (err) {
        // Revert the optimistic apply on EVERY failure (conflict or not) —
        // mirrors removeFromList's 409 flow.
        patchFileRows(get().manifest, set as ImmerSetFn, "user_decision", previous);
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          // H1: rows the user already confirmed stay in the reopened dialog, so
          // the next Unlock & Apply re-sends them with the new ones. The server
          // names only the unconfirmed rows, so without this a second lock makes
          // the re-send drop the first and the loop never ends.
          const priorConfirmed = (opts.confirmedLocked ?? []).filter((p) =>
            paths.includes(p)
          );
          const newlyLocked = (err.lockedPaths ?? []).filter(
            (p) => !priorConfirmed.includes(p)
          );
          set((state) => {
            state.execute.lockConflict = {
              paths: [...priorConfirmed, ...newlyLocked],
              op: "decision",
              // Preserve the original path list so "Unlocked Only" can filter
              // out the locked paths and re-apply the decision to the rest.
              originalPaths: [...paths],
              pendingDecision: decision,
            };
          });
        } else {
          set((state) => {
            state.manifest.error =
              err instanceof Error ? err.message : String(err);
          });
        }
      }
    },

    async setLocks(paths, locked) {
      const manifestPath = get().manifest.path;
      // A no-op (nothing to lock) is a success, not a failure — callers that
      // branch on the result must not treat an empty list as a rejection.
      if (manifestPath === null || paths.length === 0) return true;

      // #718 — clear any stale error from a previous action before this one
      // has a chance to fail; must run before the try/await below so a
      // clear-then-fail sequence keeps this action's own error.
      set((state) => {
        state.manifest.error = null;
      });

      const previous = patchFileRows(
        get().manifest,
        set as ImmerSetFn,
        "is_locked",
        new Map(paths.map((p) => [p, locked]))
      );

      try {
        await patchLocks(
          manifestPath,
          paths.map((p) => ({ file_path: p, locked }))
        );
        return true;
      } catch (err) {
        patchFileRows(get().manifest, set as ImmerSetFn, "is_locked", previous);
        set((state) => {
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
        return false;
      }
    },

    // -----------------------------------------------------------------------
    // Selection actions (main result-tree multi-selection)
    // -----------------------------------------------------------------------

    setSelection(paths) {
      set((state) => {
        state.selection.selectedPaths = [...paths];
        state.selection.anchorPath =
          paths.length > 0 ? paths[paths.length - 1] : null;
      });
    },

    toggleSelection(path) {
      set((state) => {
        const idx = state.selection.selectedPaths.indexOf(path);
        if (idx === -1) {
          state.selection.selectedPaths.push(path);
        } else {
          state.selection.selectedPaths.splice(idx, 1);
        }
        // Ctrl/Cmd+click re-anchors so a following Shift+click ranges from here.
        state.selection.anchorPath = path;
      });
    },

    extendSelection(toPath, orderedVisiblePaths) {
      set((state) => {
        const anchor = state.selection.anchorPath;
        const ai = anchor === null ? -1 : orderedVisiblePaths.indexOf(anchor);
        const ti = orderedVisiblePaths.indexOf(toPath);
        if (ai === -1 || ti === -1) {
          // No usable anchor (or one scrolled out of the visible order) →
          // behave like a plain click on toPath.
          state.selection.selectedPaths = [toPath];
          state.selection.anchorPath = toPath;
          return;
        }
        const [lo, hi] = ai <= ti ? [ai, ti] : [ti, ai];
        state.selection.selectedPaths = orderedVisiblePaths.slice(lo, hi + 1);
        // Anchor stays put — successive Shift+clicks re-range from the origin.
      });
    },

    clearSelection() {
      set((state) => {
        state.selection.selectedPaths = [];
        state.selection.anchorPath = null;
      });
    },

    clearScrollTarget() {
      set((state) => {
        state.selection.scrollToPath = null;
      });
    },

    // -----------------------------------------------------------------------
    // #685 — result-tree column model (sort + widths)
    // -----------------------------------------------------------------------

    toggleSort(column: ColumnId) {
      if (column === "action") {
        // #923 — the Action header CYCLES (design F3): whatever was active →
        // asc (Keep first) → desc (Delete first) → cleared. A stale order is
        // the exception: the click re-sorts in place and the cycle waits.
        const { resultView, manifest } = get();
        const snapshot = resultView.decisionSortSnapshot;
        if (
          resultView.sortColumn === "action" &&
          snapshot !== null &&
          isDecisionSortStale(manifest.groups, snapshot)
        ) {
          const fresh = snapshotDecisions(manifest.groups);
          set((state) => {
            state.resultView.decisionSortSnapshot = fresh;
            state.resultView.decisionResortSeq += 1;
          });
          return;
        }
        set((state) => {
          const view = state.resultView;
          if (view.sortColumn === "action" && view.sortDirection === "desc") {
            view.sortColumn = null;
            view.sortDirection = "asc";
            view.decisionSortSnapshot = null;
            return;
          }
          view.sortDirection = view.sortColumn === "action" ? "desc" : "asc";
          view.sortColumn = "action";
          view.decisionSortSnapshot = snapshotDecisions(manifest.groups);
        });
        return;
      }
      set((state) => {
        // ONE sort state: picking another column replaces an Action sort.
        state.resultView.decisionSortSnapshot = null;
        if (state.resultView.sortColumn === column) {
          // Repeat click on the active column flips direction (asc <-> desc).
          state.resultView.sortDirection =
            state.resultView.sortDirection === "asc" ? "desc" : "asc";
        } else {
          // New column always starts ascending (Qt first-click semantics).
          state.resultView.sortColumn = column;
          state.resultView.sortDirection = "asc";
        }
      });
    },

    setDecisionSort(direction: SortDirection | null) {
      // #923 — the View-menu mirror writes the SAME state the header does.
      const { resultView, manifest } = get();
      if (direction === null) {
        set((state) => {
          state.resultView.sortColumn = null;
          state.resultView.sortDirection = "asc";
          state.resultView.decisionSortSnapshot = null;
        });
        return;
      }
      // Re-picking the active order is F3's "or the menu entry" re-sort; it
      // only animates when it actually moves something (the order was stale).
      const resortsStale =
        resultView.sortColumn === "action" &&
        resultView.sortDirection === direction &&
        resultView.decisionSortSnapshot !== null &&
        isDecisionSortStale(manifest.groups, resultView.decisionSortSnapshot);
      const fresh = snapshotDecisions(manifest.groups);
      set((state) => {
        state.resultView.sortColumn = "action";
        state.resultView.sortDirection = direction;
        state.resultView.decisionSortSnapshot = fresh;
        if (resortsStale) state.resultView.decisionResortSeq += 1;
      });
    },

    refreshDecisionSort() {
      // #923 — F3's silent re-sort: no animation, and the dot simply clears
      // because the snapshot matches the live decisions again.
      const { resultView, manifest } = get();
      if (resultView.sortColumn !== "action") return;
      const fresh = snapshotDecisions(manifest.groups);
      set((state) => {
        state.resultView.decisionSortSnapshot = fresh;
      });
    },

    setColumnWidth(column: ColumnId, width: number, persist = true) {
      // Clamp defensively so a fast/overshooting drag can never persist a
      // 0 / negative width that would make the column un-grabbable.
      const clamped = Math.max(MIN_COLUMN_WIDTH, Math.round(width));
      set((state) => {
        state.resultView.columnWidths[column] = clamped;
      });
      // A resize drag passes persist=false per mousemove (live feedback only) and
      // persist=true once on mouseup — avoids a synchronous localStorage write per
      // move. Read back the committed state so the blob matches the store exactly.
      if (persist) {
        saveColumnWidths({ ...get().resultView.columnWidths });
      }
    },

    // -----------------------------------------------------------------------
    // #739 — preview-panel resize + persistence (mirrors setColumnWidth)
    // -----------------------------------------------------------------------

    setPreviewWidth(width: number, persist = true) {
      // Clamp to [MIN_PANEL_WIDTH, 60% of the viewport] so a fast/overshooting
      // drag can never persist a 0-width preview pane or swallow the whole tree.
      const clamped = clampPanelWidth(width);
      set((state) => {
        state.resultView.panelWidths.preview = clamped;
      });
      // A resize drag passes persist=false per mousemove (live feedback only) and
      // persist=true once on mouseup — avoids a synchronous localStorage write per
      // move. Read back the committed state so the blob matches the store exactly.
      if (persist) {
        savePanelWidths({ ...get().resultView.panelWidths });
      }
    },

    // -----------------------------------------------------------------------
    // #878 layout slice R — row density
    // -----------------------------------------------------------------------

    setDensity(density: Density) {
      set((state) => {
        state.resultView.density = density;
      });
      // No drag to throttle here (a density change is one discrete choice), so
      // unlike the two width setters this always writes through.
      saveDensity(density);
      // #923 — a density change is one of F3's silent re-sort triggers.
      get().refreshDecisionSort();
    },

    // -----------------------------------------------------------------------
    // #878 layout slice TB — toolbar filter
    // -----------------------------------------------------------------------

    setFilterText(text: string) {
      set((state) => {
        state.resultView.filterText = text;
      });
      // #923 — a filter change is one of F3's silent re-sort triggers.
      get().refreshDecisionSort();
    },

    /** PR-3 — the "Needs your look" group filter. View state, like filterText. */
    setNeedsLookOnly(on: boolean) {
      set((state) => {
        state.resultView.needsLookOnly = on;
      });
      get().refreshDecisionSort();
    },

    // -----------------------------------------------------------------------
    // Settings actions
    // -----------------------------------------------------------------------

    async loadSettings() {
      set((state) => {
        state.settings.loading = true;
      });
      try {
        const values = await getSettings();
        set((state) => {
          state.settings.values = values;
          state.settings.loading = false;
        });
      } catch {
        set((state) => {
          state.settings.loading = false;
        });
      }
    },

    async saveSettings(updates) {
      await patchSettings(updates);
      // Reload to get canonical server values.
      await get().loadSettings();
    },

    // -----------------------------------------------------------------------
    // Preview actions
    // -----------------------------------------------------------------------

    setSelectedFile(path) {
      set((state) => {
        state.preview.selectedFilePath = path;
        // Selecting a file clears any group selection — the two are mutually
        // exclusive (mirrors Qt: FILE-row click → show_single clears the grid).
        state.preview.selectedGroupId = null;
      });
    },

    setSelectedGroup(groupId) {
      set((state) => {
        state.preview.selectedGroupId = groupId;
        // Selecting a group clears the file selection — mutually exclusive
        // (mirrors Qt: GROUP-row click → show_grid clears the single-file view).
        state.preview.selectedFilePath = null;
      });
    },

    openFullRes(path) {
      set((state) => {
        state.preview.fullResPath = path;
      });
    },

    closeFullRes() {
      set((state) => {
        state.preview.fullResPath = null;
      });
    },

    // -----------------------------------------------------------------------
    // Execute dialog actions
    // -----------------------------------------------------------------------

    openExecuteDialog(scopePaths = null) {
      set((state) => {
        state.execute.executeOpen = true;
        state.execute.executeError = null;
        state.execute.lockConflict = null;
        // "Execute (only selected)": expand the selected paths to their whole
        // groups (#430 group-pull) and scope the dialog to those group numbers.
        // An empty/absent selection opens unscoped (scopeGroupNumbers = null).
        if (scopePaths && scopePaths.length > 0) {
          const wanted = new Set(scopePaths);
          const touched = new Set<number>();
          for (const group of state.manifest.groups) {
            if (group.items.some((item) => wanted.has(item.file_path))) {
              touched.add(group.group_number);
            }
          }
          state.execute.scopeGroupNumbers =
            touched.size > 0 ? [...touched] : null;
        } else {
          state.execute.scopeGroupNumbers = null;
        }
      });
    },

    closeExecuteDialog() {
      set((state) => {
        state.execute.executeOpen = false;
        state.execute.executeError = null;
        state.execute.lockConflict = null;
        state.execute.scopeGroupNumbers = null;
      });
    },

    async executeDecisions(opts = {}) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // Capture the in-scope decided paths BEFORE the request so that if a
      // locked_paths 409 fires, "Unlocked Only" can filter them correctly.
      const scopedPaths: string[] = opts.scopePaths
        ? [...opts.scopePaths]
        : get().manifest.groups.flatMap((g) =>
            g.items
              .filter((f) => f.user_decision !== "")
              .map((f) => f.file_path)
          );

      set((state) => {
        state.execute.executeRunning = true;
        state.execute.executeError = null;
        state.execute.lockConflict = null;
        // Clear any prior run's per-file result (#742): otherwise a stale
        // Files-Not-Found / Files-Failed summary keeps rendering next to a
        // fresh executeError if THIS run throws before setting a new result.
        state.execute.executeResult = null;
      });

      try {
        const result = await postExecute({
          manifest_path: manifestPath,
          scope_paths: opts.scopePaths ?? null,
          recycle: true,
          confirmed_locked: opts.confirmedLocked ?? [],
        });

        set((state) => {
          state.execute.executeRunning = false;
          state.execute.executeResult = result;
          // Replace groups from the authoritative server response.
          state.manifest.groups = result.groups;
          // Executed/removed rows leave the manifest — drop the stale selection.
          state.selection.selectedPaths = [];
          state.selection.anchorPath = null;
          // The decisions were carried out: their Undo would look like it
          // worked and bring no file back. A Skip's Undo is still good.
          if (state.toast !== null && state.toast.kind !== "skip-now") {
            state.toast = null;
          }
        });
        // Offer / auto-run a singleton prune now the groups reflect the execute
        // (the Qt `_maybe_offer_singleton_prune` tail).
        await get().maybeOfferPrune();
      } catch (err) {
        if (err instanceof ApiConflictError) {
          if (err.code === "locked_paths") {
            set((state) => {
              state.execute.executeRunning = false;
              state.execute.lockConflict = {
                paths: accumulateConfirmed(
                  opts.confirmedLocked ?? [],
                  scopedPaths,
                  err.lockedPaths ?? []
                ),
                op: "execute",
                originalPaths: scopedPaths,
              };
            });
          } else {
            // execute_already_running or other 409
            set((state) => {
              state.execute.executeRunning = false;
              state.execute.executeError = err.message;
            });
          }
        } else {
          set((state) => {
            state.execute.executeRunning = false;
            state.execute.executeError =
              err instanceof Error ? err.message : String(err);
          });
        }
      }
    },

    async removeFromList(paths, confirmedLocked = [], opts = {}) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // #909 — the immediate Skip's undo toast. The rows it records are read
      // BEFORE the write: after it they are gone from the groups. Only rows
      // actually in the review count — they are what the toast reports and
      // what Undo puts back.
      const snapshot: KeepBestSnapshotRow[] = [];
      if (opts.undoable === true) {
        const wanted = new Set(paths);
        for (const group of get().manifest.groups) {
          for (const row of group.items) {
            if (!wanted.has(row.file_path)) continue;
            snapshot.push({
              file_path: row.file_path,
              decision: row.user_decision,
              // A row the lock dialog named was locked, even when this
              // screen had not read that lock yet.
              locked: row.is_locked || confirmedLocked.includes(row.file_path),
            });
          }
        }
      }

      // #718 — clear any stale error from a previous action before this one
      // has a chance to fail; must run before the try/await below so a
      // clear-then-fail sequence keeps this action's own error.
      set((state) => {
        state.manifest.error = null;
      });

      try {
        const result = await postRemove({
          manifest_path: manifestPath,
          file_paths: paths,
          confirmed_locked: confirmedLocked,
        });

        let undoToastId: number | undefined;
        if (snapshot.length > 0) {
          _toastSeq += 1;
          undoToastId = _toastSeq;
        }
        set((state) => {
          state.manifest.groups = result.groups;
          // Removed rows are gone — clear any selection referencing them.
          state.selection.selectedPaths = [];
          state.selection.anchorPath = null;
          // Raised only on success: a 409 wrote nothing (the service checks
          // locks before any write), so there would be nothing to undo.
          if (undoToastId !== undefined) {
            state.toast = {
              id: undoToastId,
              kind: "skip-now",
              // A selection can span groups, as with the toolbar verbs.
              groupNumber: null,
              decision: null,
              affectedCount: snapshot.length,
              lockedCount: 0,
              snapshot,
              prunedPaths: [],
              undoing: false,
            };
          }
        });
        // #686 — a finalizing remove can collapse groups to singletons, so
        // offer / auto-run a prune (the desktop "Remove from List" parity).
        await get().maybeOfferPrune(undoToastId);
      } catch (err) {
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          set((state) => {
            state.execute.lockConflict = {
              paths: accumulateConfirmed(
                confirmedLocked,
                paths,
                err.lockedPaths ?? []
              ),
              op: "remove",
              undoable: opts.undoable === true,
              // Preserve the original path list so "Unlocked Only" can filter
              // out the locked paths and remove the rest.
              originalPaths: [...paths],
            };
          });
        } else {
          set((state) => {
            state.manifest.error =
              err instanceof Error ? err.message : String(err);
          });
        }
      }
    },

    async maybeOfferPrune(undoToastId) {
      // #909 — the skip toast this flow belongs to. It travels WITH the flow
      // (lock gate → prompt → applyPrune) rather than living in one shared
      // slot: with pref "always" nothing serialises two skips, so a slow prune
      // from the first can resolve after the second has started (review F2).
      const owner = undoToastId ?? null;
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // The web review view drops single-member groups (manifest_repository
      // orphan-skip), so the FE never sees singletons in its own groups (unlike
      // the Qt in-memory vm). Ask the backend, which classifies via SQL. Fail
      // safe — no offer if the classification can't be fetched.
      let plain: string[];
      let actioned: string[];
      let locked: string[];
      try {
        const candidates = await postPruneCandidates({ manifest_path: manifestPath });
        ({ plain, actioned, locked } = candidates);
      } catch {
        return;
      }
      if (plain.length === 0 && actioned.length === 0 && locked.length === 0) {
        return; // no singletons — nothing to offer
      }

      // Authoritative pref: fetch fresh (mirrors Qt reading settings.json each
      // time). The store's settings.values can be stale — the in-app
      // SettingsDialog is the only writer and QA PATCHes the server out-of-band.
      let pref: PrunePref;
      try {
        const values = await getSettings();
        pref = normalizePrunePref(values["ui.prune_singletons"]);
        set((state) => {
          state.settings.values = values;
        });
      } catch {
        pref = normalizePrunePref(get().settings.values["ui.prune_singletons"]);
      }
      if (pref === "never") return;

      // D6: locked singletons must pass the LockConfirmDialog gate FIRST, on
      // BOTH the "ask" and "always" paths — the standing "always" instruction
      // does not bypass the lock confirmation.
      if (locked.length > 0) {
        set((state) => {
          state.execute.prunePending = {
            plain,
            actioned,
            pref,
            undoToastId: owner,
          };
          state.execute.lockConflict = {
            paths: locked,
            op: "prune",
            originalPaths: null,
          };
        });
        return;
      }

      if (pref === "always") {
        // Sweep both unlocked buckets in one explicit-paths call.
        await get().applyPrune([...plain, ...actioned], owner);
        return;
      }

      // "ask" with no locked singletons — open the prune dialog for the
      // unlocked buckets (guaranteed non-empty: we returned early if all three
      // buckets were empty, and locked is empty on this branch).
      set((state) => {
        state.execute.prunePrompt = {
          plain,
          actioned,
          lockedToPrune: [],
          undoToastId: owner,
        };
      });
    },

    async applyPrune(paths, undoToastId, confirmedLocked) {
      // Read before anything clears the prompt: the dialog resolves the prompt
      // its flow opened, so an omitted owner is the one recorded there.
      const prompt = get().execute.prunePrompt;
      const owner =
        undoToastId !== undefined
          ? undoToastId
          : prompt?.undoToastId ?? null;
      // #983 / A8 (B-3): name only the lock-confirmed singletons. The gate's
      // verdict passes them explicitly; otherwise the open prompt's lockedToPrune
      // decides. A locked singleton that was never confirmed is never named, so
      // one locked after the classify read answers a 409 instead of being pruned.
      const confirmed =
        confirmedLocked ??
        (prompt?.lockedToPrune ?? []).filter((p) => paths.includes(p));
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      if (paths.length === 0) {
        // Nothing to prune (e.g. Keep-all with no lock-confirmed locked) —
        // just clear the transient prune state.
        set((state) => {
          state.execute.prunePrompt = null;
          state.execute.prunePending = null;
        });
        return;
      }

      try {
        const result = await postPrune({
          manifest_path: manifestPath,
          paths,
          confirmed_locked: confirmed,
        });

        set((state) => {
          state.manifest.groups = result.groups;
          state.execute.prunePrompt = null;
          state.execute.prunePending = null;
          // Pruned rows leave the manifest — drop the stale selection.
          state.selection.selectedPaths = [];
          state.selection.anchorPath = null;
          // #909 — this prune is the tail of an immediate Skip whose toast is
          // still up: its Undo has to bring these partners back as well. Only
          // THAT skip's toast — a later skip's toast gets its own prune.
          if (
            owner !== null &&
            state.toast !== null &&
            state.toast.kind === "skip-now" &&
            state.toast.id === owner
          ) {
            state.toast.prunedPaths = [
              ...(state.toast.prunedPaths ?? []),
              ...result.pruned,
            ];
            state.toast.prunedLocked = [
              ...(state.toast.prunedLocked ?? []),
              ...confirmed.filter((p) => result.pruned.includes(p)),
            ];
          }
        });
      } catch (err) {
        // #1000 — a row locked after the candidates read: the server refused
        // the whole prune with 409 locked_paths. Open the lock-confirm gate
        // (op "prune") instead of showing the raw error. The unlocked rows keep
        // their bucket (plain/actioned) from the open prompt, if there is one.
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          const lockedNow = (err.lockedPaths ?? []).filter((p) =>
            paths.includes(p)
          );
          if (lockedNow.length > 0) {
            const promptActioned = new Set(prompt?.actioned ?? []);
            // A8 (H1): rows already confirmed stay confirmed in the reopened gate,
            // so they are neither re-offered as unlocked nor dropped from the re-send.
            const confirmedNow = confirmed.filter((p) => paths.includes(p));
            const unlocked = paths.filter(
              (p) => !lockedNow.includes(p) && !confirmedNow.includes(p)
            );
            const actioned = unlocked.filter((p) => promptActioned.has(p));
            const plain = unlocked.filter((p) => !promptActioned.has(p));
            const pref = normalizePrunePref(
              get().settings.values["ui.prune_singletons"]
            );
            set((state) => {
              state.execute.prunePrompt = null;
              state.execute.prunePending = {
                plain,
                actioned,
                pref,
                undoToastId: owner,
                late: true,
              };
              state.execute.lockConflict = {
                paths: accumulateConfirmed(confirmed, paths, lockedNow),
                op: "prune",
                originalPaths: null,
              };
            });
            return;
          }
        }
        set((state) => {
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
          state.execute.prunePrompt = null;
          state.execute.prunePending = null;
        });
      }
    },

    async resolvePruneLock(verdict) {
      // #718 — clear any stale error from a previous action first. This
      // action may itself LATER set its own "held back" unlock-failure error
      // (below, on a failed unlock) — that later set is unaffected because it
      // comes after this entry clear, not before it.
      set((state) => {
        state.manifest.error = null;
      });

      const pending = get().execute.prunePending;
      const locked = get().execute.lockConflict?.paths ?? [];
      // Close the lock dialog.
      set((state) => {
        state.execute.lockConflict = null;
      });
      if (pending === null) return; // defensive — gate resolved without context

      // Close the gate now: the verdict is being resolved, so prunePending must
      // not survive any early return below (a failed unlock) and re-fire later.
      const { plain, actioned, pref } = pending;
      // #909 — the skip toast (if any) this gate's flow belongs to.
      const owner = pending.undoToastId ?? null;
      set((state) => {
        state.execute.prunePending = null;
      });
      // #1000 — a late 409 refused the whole request, so Cancel writes nothing
      // more. (The pre-request gate's Cancel continues with the unlocked buckets.)
      if (pending.late === true && verdict === "cancel") return;

      let lockedToPrune: string[] = [];
      if (verdict === "unlock-apply") {
        // #983: no separate unlock request (that was unlock-before-apply, the
        // #985 bug class). The locked singletons join the prune request, named
        // in confirmed_locked, and the server unlocks each in the same write as its
        // ignored outcome. A failed write leaves every row locked and un-pruned.
        lockedToPrune = locked;
      }
      // "unlocked-only" / "cancel": hold the locked singletons (lockedToPrune=[]).

      if (pref === "always") {
        await get().applyPrune(
          [...plain, ...actioned, ...lockedToPrune],
          owner,
          lockedToPrune
        );
        return;
      }

      // "ask": if there are unlocked buckets to confirm, open the dialog (the
      // lock-confirmed locked fold in on Remove OR Keep). If the unlocked
      // buckets are empty there is nothing to ask — prune the already-decided
      // set (just lockedToPrune, possibly empty) directly.
      if (plain.length === 0 && actioned.length === 0) {
        await get().applyPrune(lockedToPrune, owner, lockedToPrune);
        return;
      }
      set((state) => {
        state.execute.prunePrompt = {
          plain,
          actioned,
          lockedToPrune,
          undoToastId: owner,
        };
      });
    },

    async saveManifest(targetPath) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // #718 — clear any stale error from a previous action before this one
      // has a chance to fail; must run before the try/await below so a
      // clear-then-fail sequence keeps this action's own error.
      set((state) => {
        state.manifest.error = null;
      });

      try {
        await postSave({
          manifest_path: manifestPath,
          target_path: targetPath ?? null,
        });
      } catch (err) {
        set((state) => {
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async revealInExplorer(path) {
      try {
        await postReveal({ file_path: path });
      } catch (err) {
        // Non-fatal: surface as a transient executeError.
        set((state) => {
          state.execute.executeError =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    // -----------------------------------------------------------------------
    // Action dialog actions (Set Action by Field / bulk-decide)
    // -----------------------------------------------------------------------

    openActionDialog(initialField, rowPath) {
      dropPendingPreview();
      set((state) => {
        // #735: guard against non-string / unrecognised values — callers
        // wired straight to a DOM event handler (e.g. onClick={openActionDialog})
        // pass the event object as the first arg, which must fall back to
        // the default field rather than corrupt the dialog's <select>.
        const field =
          typeof initialField === "string" &&
          ACTION_DIALOG_FIELD_OPTIONS.has(initialField)
            ? initialField
            : initialAction.field;

        // #893: which row seeds the pattern. `null` means "explicitly none"
        // (group-row menu / Execute dialog — Qt passes no row_values there);
        // omitted means "whatever row is highlighted", which is what the
        // toolbar button and the menu-bar item get. selectedPaths[0] is the
        // web analog of Qt's `sel.selectedRows()[0]`; preview.selectedFilePath
        // is the fallback for a row focused without a multi-select entry.
        let path: string | null = null;
        if (typeof rowPath === "string") {
          path = rowPath === "" ? null : rowPath;
        } else if (rowPath === undefined) {
          path = state.selection.selectedPaths[0] ?? state.preview.selectedFilePath;
        }
        const row =
          path === null
            ? null
            : state.manifest.groups
                .flatMap((g) => g.items)
                .find((r) => r.file_path === path) ?? null;
        const rowValues = rowValuesForSeed(row);

        state.action = {
          ...initialAction,
          actionDialogOpen: true,
          field,
          rowValues,
          pattern: seedPatternFor(rowValues, field),
        };
      });
    },

    closeActionDialog() {
      dropPendingPreview();
      set((state) => {
        state.action.actionDialogOpen = false;
        state.action.actionError = null;
        state.action.actionRunning = false;
      });
    },

    setActionField(field) {
      const dropped = dropPendingPreview();
      set((state) => {
        if (dropped) state.action.actionRunning = _appliesInFlight > 0;
        // #893 — re-seed from the highlighted row, but never over the user's
        // own work. Qt's A1 (#347, select_dialog.py:2094-2116): replace only
        // when the box still holds the PREVIOUS field's auto-seed, or is
        // empty. When the previous field had no seed, `prevSeed` is "" and
        // this collapses to the empty-box case — same as Qt, where
        // `re.escape(row_values.get(prev, ""))` is also "".
        //
        // #963 — a numeric field on either side always re-seeds. Its panel
        // opens blank, so a kept pattern would be a condition nobody can see:
        // Score >= 5 carried to Size (Bytes) matches every file.
        const prevField = state.action.field;
        const prevSeed = seedPatternFor(state.action.rowValues, prevField);
        const crossesNumeric =
          field !== prevField &&
          (NUMERIC_FIELDS.has(prevField) || NUMERIC_FIELDS.has(field));
        if (
          crossesNumeric ||
          state.action.pattern === prevSeed ||
          state.action.pattern === ""
        ) {
          state.action.pattern = seedPatternFor(state.action.rowValues, field);
        }
        state.action.field = field;
        // Clear preview when field changes.
        state.action.previewMatched = -1;
        state.action.previewSample = [];
        state.action.previewTruncated = false;
        state.action.actionError = null;
      });
    },

    setActionPattern(pattern) {
      const dropped = dropPendingPreview();
      set((state) => {
        if (dropped) state.action.actionRunning = _appliesInFlight > 0;
        state.action.pattern = pattern;
        // Clear stale preview on every pattern keystroke.
        state.action.previewMatched = -1;
        state.action.previewSample = [];
        state.action.previewTruncated = false;
        state.action.actionError = null;
      });
    },

    setActionAction(action) {
      set((state) => {
        state.action.action = action;
      });
    },

    async previewBulkDecide() {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;
      const { field, pattern, action: actionValue } = get().action;

      // Claim this preview's order. Only the latest preview is allowed to
      // commit — an out-of-order response from a superseded request must be
      // dropped, or the displayed count/sample could mis-state what Apply
      // touches (adversarial-review ship-blocker: the old component-side
      // seqRef guarded an already-committed store write, i.e. did nothing).
      const seq = ++_bulkDecideSeq;
      _pendingPreviewSeq = seq;

      set((state) => {
        state.action.actionRunning = true;
        state.action.actionError = null;
      });

      try {
        const result = await bulkDecide({
          manifest_path: manifestPath,
          field,
          pattern,
          action: actionValue,
          preview: true,
        });

        if (seq !== _bulkDecideSeq) return; // superseded by a newer request
        _pendingPreviewSeq = null;
        set((state) => {
          state.action.actionRunning = _appliesInFlight > 0;
          state.action.previewMatched = result.matched;
          // Server may return up to a bounded sample; show all returned paths.
          state.action.previewSample = result.affected_paths;
          // If matched count exceeds the returned sample size, list is truncated.
          state.action.previewTruncated =
            result.matched > result.affected_paths.length;
        });
      } catch (err) {
        if (seq !== _bulkDecideSeq) return; // stale error — drop
        _pendingPreviewSeq = null;
        set((state) => {
          state.action.actionRunning = _appliesInFlight > 0;
          state.action.actionError =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async applyBulkDecide(opts = {}) {
      const { confirmedLocked = [], skipLocked = false, lockedCount = 0 } = opts;
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;
      const { field, pattern, action: actionValue } = get().action;
      // #1009 — the rows as they are BEFORE the write; which of them it touches
      // is only known from the response.
      const groupsBefore = get().manifest.groups;

      // A real apply supersedes any in-flight preview (groups are about to
      // change), so bump the sequence to invalidate pending preview responses.
      _bulkDecideSeq++;
      _appliesInFlight++;

      set((state) => {
        state.action.actionRunning = true;
        state.action.actionError = null;
      });

      try {
        const result = await bulkDecide({
          manifest_path: manifestPath,
          field,
          pattern,
          action: actionValue,
          confirmed_locked: confirmedLocked,
          skip_locked: skipLocked,
          preview: false,
          shown_state: listState(groupsBefore),
        });
        if (get().manifest.path !== manifestPath) {
          // Another list was opened meanwhile; this answer is not about it.
          set((state) => {
            state.action.actionRunning = false;
          });
          return;
        }
        const groups = await groupsAfter(get, manifestPath, result);

        set((state) => {
          state.action.actionRunning = false;
          state.action.previewMatched = result.matched;
          state.action.previewSample = result.affected_paths;
          state.action.previewTruncated =
            result.matched > result.affected_paths.length;
          state.manifest.groups = groups;
          // Bulk-decide may drop rows (ignore/remove) — clear the selection.
          state.selection.selectedPaths = [];
          state.selection.anchorPath = null;
          // #1009 — the same Undo as the toolbar's bulk verbs.
          const toast = bulkApplyToast(
            groupsBefore,
            result,
            actionValue,
            confirmedLocked,
            lockedCount
          );
          if (toast !== null) {
            _toastSeq += 1;
            state.toast = { ...toast, id: _toastSeq };
          }
        });
      } catch (err) {
        set((state) => {
          state.action.actionRunning = false;
        });
        // RE-THROW the locked-rows conflict so the component can open the
        // lock-confirm dialog (and retry with the rows it showed, named). Swallowing
        // it here made the 409 → Unlock & Apply flow unreachable in production
        // (adversarial-review ship-blocker, masked by a store-mocking test).
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          throw err;
        }
        set((state) => {
          state.action.actionError =
            err instanceof Error ? err.message : String(err);
        });
      } finally {
        _appliesInFlight--;
      }
    },

    clearActionError() {
      set((state) => {
        state.action.actionError = null;
      });
    },

    async applyBestCopy(groupNumber, opts = {}) {
      const { confirmedLocked = [], skipLocked = false, pressed } = opts;
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;
      // A lock-dialog retry writes only into the list its group was pressed in.
      if (pressed !== undefined && pressed.manifestPath !== manifestPath) return;

      // A second apply on the SAME group while the first is still in flight is
      // refused outright. The UI disables both entry points for the duration,
      // so this is the belt to that braces: a double-click or an Enter repeat
      // that slips through would otherwise snapshot a half-applied group.
      if (get().keepBestPending.includes(groupNumber)) return;

      // #718 — clear any stale error before this action has a chance to fail.
      set((state) => {
        state.manifest.error = null;
        state.keepBestPending.push(groupNumber);
      });

      // Q5's undo replaces the confirm dialog, so the state it restores has to
      // be read BEFORE the write — after it, the server's response is the only
      // truth left and the prior decisions are gone.
      const before = new Map(
        (
          get().manifest.groups.find((g) => g.group_number === groupNumber)
            ?.items ?? []
        ).map((row) => [
          row.file_path,
          { decision: row.user_decision, locked: row.is_locked },
        ])
      );

      const filePaths = pressed?.filePaths ?? [...before.keys()];
      try {
        const result = await apiApplyBestCopy({
          manifest_path: manifestPath,
          group_number: groupNumber,
          confirmed_locked: confirmedLocked,
          skip_locked: skipLocked,
          shown_state: listState(get().manifest.groups),
          file_paths: filePaths,
        });
        if (get().manifest.path !== manifestPath) return;
        const groups = await groupsAfter(get, manifestPath, result);

        const affected = new Set(result.affected_paths);
        const after =
          groups.find((g) => g.group_number === groupNumber)?.items ?? [];
        // What the toast reports: rows the write actually marked for deletion,
        // and locked rows it left alone. Both are derived here rather than read
        // off the response, which carries only `matched` (keeper + deletes, one
        // number) and no locked count at all.
        const deletedCount = after.filter(
          (row) => affected.has(row.file_path) && row.user_decision === "delete"
        ).length;
        // Locked rows the write left alone. Counting every locked row that is
        // not in `affected` over-reports: the group's Ref-tier passengers and
        // its keeper are never delete-targets, so a lock on one of them was
        // never "skipped" by anything. Count only rows the classifier
        // positively identified as duplicates — the same allowlist the server
        // uses to build the write-set (core.services.auto_select.
        // non_keepers_for_aggressive_delete). Under a named confirmation those rows ARE
        // in `affected`, so the count is correctly 0.
        let lockedCount = 0;
        for (const row of after) {
          const prev = before.get(row.file_path);
          if (prev === undefined || !prev.locked) continue;
          if (affected.has(row.file_path)) continue;
          if (!_DUPLICATE_ACTIONS.has(row.action)) continue;
          lockedCount += 1;
        }

        set((state) => {
          // The groups as the server answers them — no
          // optimistic update (mirrors applyBulkDecide; the write mixes
          // "" and "delete" across rows, so there is no single value to
          // optimistically apply).
          state.manifest.groups = groups;
          // A write that touched nothing (every member a passenger, or every
          // target locked) gets no toast — there is nothing to undo and
          // nothing to report.
          if (affected.size === 0) return;
          // Pressing the button TWICE on one group must not cost the user the
          // undo. The second apply reads an already-applied group, so its own
          // "before" is the FIRST apply's result — snapshotting that would make
          // Undo restore the damage rather than reverse it. So when the
          // standing toast belongs to this same group, the earlier recording of
          // each path wins and only paths it never saw are added.
          const carried =
            state.toast !== null && state.toast.groupNumber === groupNumber
              ? state.toast.snapshot
              : [];
          const snapshot = [...carried];
          const seen = new Set(carried.map((row) => row.file_path));
          for (const path of affected) {
            if (seen.has(path)) continue;
            snapshot.push({
              file_path: path,
              decision: before.get(path)?.decision ?? "",
              locked: before.get(path)?.locked ?? false,
            });
          }
          // A7 (#999): the locks THIS call's write created. Derived from this
          // call's own pre-write state (`before`) and the rows it wrote
          // (`affected`), never from the carried snapshot: a carried row that
          // the user locked between two applies must not be confirmed. A row
          // already locked before this call (D10 (a)) is not in this list.
          const lockedAfter = new Map(after.map((row) => [row.file_path, row.is_locked]));
          const createdNow = [...affected].filter(
            (path) =>
              !(before.get(path)?.locked ?? false) &&
              lockedAfter.get(path) === true
          );
          const priorActionLocked =
            state.toast !== null && state.toast.groupNumber === groupNumber
              ? (state.toast.actionLocked ?? [])
              : [];
          const actionLocked = Array.from(
            new Set([...priorActionLocked, ...createdNow])
          );
          _toastSeq += 1;
          state.toast = {
            id: _toastSeq,
            kind: "keep-best",
            groupNumber,
            decision: null,
            affectedCount: deletedCount,
            lockedCount,
            snapshot,
            undoing: false,
            actionLocked,
          };
        });
      } catch (err) {
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          // Another list opened meanwhile: its lock answer is not for this one.
          if (get().manifest.path !== manifestPath) return;
          set((state) => {
            state.execute.lockConflict = {
              paths: accumulateConfirmed(
                confirmedLocked,
                filePaths,
                err.lockedPaths ?? []
              ),
              op: "apply-best-copy",
              // The retry sends these same files, not whatever the number holds then.
              originalPaths: filePaths,
              groupNumber,
              manifestPath,
            };
          });
        } else {
          // The numbers moved: show the list as it is now, then say so. A load
          // that fails puts its own error there.
          if (get().manifest.path !== manifestPath) return;
          if (err instanceof ApiConflictError && err.code === "group_changed") {
            await get().loadManifest(manifestPath);
            if (get().manifest.error !== null) return;
          }
          set((state) => {
            state.manifest.error =
              err instanceof Error ? err.message : String(err);
          });
        }
      } finally {
        // In `finally`, not at the end of the happy path: a 409 opens the
        // LockConfirmDialog whose own buttons re-run applyBestCopy, and a
        // group left marked pending would refuse that retry forever.
        set((state) => {
          state.keepBestPending = state.keepBestPending.filter(
            (n) => n !== groupNumber
          );
        });
      }
    },

    async applyBulkDecision(decision: DecisionValue) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;
      // VISIBLE selected rows only. The selection survives the toolbar filter,
      // so it can name rows the filter is hiding; writing to those would be a
      // bulk write whose extent the user cannot see, and it would disagree with
      // the count the verb's own label just showed them. Same selector the
      // label uses (lib/rowFilter.ts) so the two cannot drift.
      const selected = visibleSelection(get());
      if (selected.length === 0) return;

      // Index the manifest ONCE. The selection is a path list with no row data
      // on it, and the two things this action needs per path — the lock and the
      // prior decision — both live on the row.
      const rowByPath = new Map<string, { locked: boolean; decision: DecisionValue }>();
      for (const group of get().manifest.groups) {
        for (const row of group.items) {
          rowByPath.set(row.file_path, {
            locked: row.is_locked,
            decision: row.user_decision,
          });
        }
      }

      // Split on the LOCK, client-side. L5: «the verbs must respect locks
      // silently-but-visibly — same rule as Q5». Sending a locked path and
      // letting the route answer 409 would raise the LockConfirmDialog, and Q5
      // ruled a modal out in front of a reversible bulk decision; the toast's
      // "N locked file(s) unchanged" line is the "visibly" half instead.
      const writable: string[] = [];
      const snapshot: KeepBestSnapshotRow[] = [];
      let lockedCount = 0;
      for (const path of selected) {
        const row = rowByPath.get(path);
        // Not in the manifest any more (a reload landed between the click and
        // here): not ours to write, and not a lock we skipped either.
        if (row === undefined) continue;
        if (row.locked) {
          lockedCount += 1;
          continue;
        }
        writable.push(path);
        snapshot.push({ file_path: path, decision: row.decision, locked: false });
      }

      if (writable.length > 0) {
        // Through setDecisions, not a raw PATCH: it already owns the optimistic
        // apply and the revert-everything-on-failure path. Locked rows are gone
        // by now, so its 409 branch is unreachable from here.
        await get().setDecisions(writable, decision);
        // setDecisions swallows its failure rather than throwing, so its two
        // landing places are what "did the write land" has to read. A toast
        // offering to undo a write that never happened is worse than no toast:
        // its Undo would PATCH the "prior" values back over rows that still
        // hold them, and the user would believe both steps worked.
        //
        // BOTH branches, not just manifest.error: a `locked_paths` 409 reverts
        // the optimistic apply and routes to execute.lockConflict instead
        // (setDecisions above), leaving manifest.error null. The lock filter
        // here makes that rare rather than impossible — a row locked by
        // another surface between the index and the PATCH still reaches it —
        // and when it happens the LockConfirmDialog opens over a toast
        // claiming "N files set to Delete" that never happened.
        if (
          get().manifest.error !== null ||
          get().execute.lockConflict !== null
        ) {
          return;
        }
      }

      set((state) => {
        _toastSeq += 1;
        state.toast = {
          id: _toastSeq,
          kind: "bulk-decision",
          // A ctrl/shift selection can span groups, so there is no ONE group
          // to name — which is also what makes undo walk every group.
          groupNumber: null,
          decision,
          affectedCount: writable.length,
          lockedCount,
          snapshot,
          undoing: false,
        };
      });
    },

    async undoKeepBest(opts = {}) {
      const toast = get().toast;
      const manifestPath = get().manifest.path;
      if (toast === null || toast.undoing || manifestPath === null) return;
      // "Unlocked only" leaves its excluded rows exactly as they are. When
      // nothing is left to write, an empty PATCH body would be a 422, so the
      // toast is simply dismissed.
      const excluded = new Set(opts.excludePaths ?? []);
      // A lock verb wrote no decision, so its Undo keeps the one each row has now:
      // the user may have changed it since (#1009).
      const lockOnly = toast.kind === "bulk-lock" || toast.kind === "bulk-unlock";
      const decisionNow = new Map(
        lockOnly
          ? get().manifest.groups.flatMap((g) =>
              g.items.map((row) => [row.file_path, row.user_decision] as const)
            )
          : []
      );
      const rows = toast.snapshot
        .filter((row) => !excluded.has(row.file_path))
        .map((row) => ({
          ...row,
          decision: decisionNow.get(row.file_path) ?? row.decision,
        }));
      if (rows.length === 0) {
        set((state) => {
          state.toast = null;
        });
        return;
      }

      set((state) => {
        if (state.toast !== null) state.toast.undoing = true;
        state.manifest.error = null;
      });

      // A7 (#999): ONE PATCH. Each row carries its prior decision and prior
      // lock. The confirmed set is what the action created, plus every row the
      // dialog's earlier rounds and this round confirmed. Anything else locked
      // answers 409 and writes nothing.
      const confirmed = Array.from(
        new Set([...(toast.actionLocked ?? []), ...(opts.confirmedLocked ?? [])])
      );
      try {
        await patchDecisions(
          manifestPath,
          rows.map((row) => ({
            file_path: row.file_path,
            decision: row.decision,
            locked: row.locked,
          })),
          { confirmedLocked: confirmed }
        );
        const restored = new Map(rows.map((row) => [row.file_path, row]));
        set((state) => {
          // Rows are matched by path: after a write the group numbers can move.
          for (const group of state.manifest.groups) {
            for (const item of group.items) {
              const prev = restored.get(item.file_path);
              if (prev === undefined) continue;
              item.user_decision = prev.decision;
              item.is_locked = prev.locked;
            }
          }
          state.toast = null;
        });
      } catch (err) {
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          // A lock set after the toast (or a D10 keeper): ask, keep the toast.
          // As in the decision 409 (H1), rows the user already confirmed stay in
          // the reopened dialog, so the next Unlock & Apply re-sends them too.
          const priorConfirmed = (opts.confirmedLocked ?? []).filter((p) =>
            rows.some((row) => row.file_path === p)
          );
          const newlyLocked = (err.lockedPaths ?? []).filter(
            (p) => !priorConfirmed.includes(p)
          );
          set((state) => {
            if (state.toast !== null) state.toast.undoing = false;
            state.execute.lockConflict = {
              paths: [...priorConfirmed, ...newlyLocked],
              op: "undo",
              originalPaths: rows.map((row) => row.file_path),
            };
          });
          return;
        }
        // Leave the toast up on failure — dismissing it would strand the user
        // with a bulk write they asked to reverse and no way left to reverse
        // it. The error line under the status bar says what happened.
        set((state) => {
          if (state.toast !== null) state.toast.undoing = false;
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async undoSkipNow() {
      const toast = get().toast;
      const manifestPath = get().manifest.path;
      if (
        toast === null ||
        toast.kind !== "skip-now" ||
        toast.undoing ||
        manifestPath === null
      ) {
        return;
      }

      set((state) => {
        if (state.toast !== null) state.toast.undoing = true;
        state.manifest.error = null;
      });

      const restorePaths = [
        ...toast.snapshot.map((row) => row.file_path),
        ...(toast.prunedPaths ?? []),
      ];
      // #1007 — a row the lock dialog forced lost its lock with the skip (or
      // with the prune after it). Undo puts the lock back.
      const relock = [
        ...toast.snapshot.filter((row) => row.locked).map((row) => row.file_path),
        ...(toast.prunedLocked ?? []),
      ];
      try {
        // A skip writes outcome='ignored' and clears a confirmed lock (no
        // file I/O, no CSV, no decision change), and so does POST /api/prune
        // after it, so resetting both on the same rows is the whole reversal.
        const result = await postRestore({
          manifest_path: manifestPath,
          file_paths: restorePaths,
          relock,
        });
        set((state) => {
          // An Undo already in flight when another manifest was opened still
          // lands in the right file (it captured manifestPath), but its groups
          // must not replace the newly loaded manifest's.
          if (state.manifest.path === manifestPath) {
            state.manifest.groups = result.groups;
          }
          if (state.toast?.id === toast.id) state.toast = null;
        });
      } catch (err) {
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          // #981 — a locked dismissed row. Restore is gated like every other
          // locked action: the lock-confirm dialog owns the retry (op
          // "restore"). The toast stays up, so Cancel keeps its Undo.
          set((state) => {
            if (state.toast?.id === toast.id) state.toast.undoing = false;
            state.execute.lockConflict = {
              paths: err.lockedPaths ?? [],
              op: "restore",
              originalPaths: restorePaths,
              relock,
            };
          });
          return;
        }
        // Leave the toast up on failure, as undoKeepBest does — dismissing it
        // would take the only way back with it.
        set((state) => {
          if (state.toast?.id === toast.id) state.toast.undoing = false;
          state.manifest.error =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async restoreToReview(paths, opts = {}) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // #718 — clear any stale error from a previous action before this one.
      set((state) => {
        state.manifest.error = null;
      });

      try {
        const result = await postRestore({
          manifest_path: manifestPath,
          file_paths: paths,
          confirmed_locked: opts.confirmedLocked ?? [],
          // The dialog said a row it named comes back unlocked.
          relock: (opts.relock ?? []).filter(
            (p) => !(opts.confirmedLocked ?? []).includes(p)
          ),
        });
        set((state) => {
          // Same guard as undoSkipNow: a manifest opened meanwhile keeps its groups.
          if (state.manifest.path === manifestPath) {
            state.manifest.groups = result.groups;
          }
          // The retry restored the skipped rows, so the skip toast's Undo is spent.
          if (state.toast?.kind === "skip-now") state.toast = null;
        });
      } catch (err) {
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          set((state) => {
            state.execute.lockConflict = {
              paths: accumulateConfirmed(
                opts.confirmedLocked ?? [],
                paths,
                err.lockedPaths ?? []
              ),
              op: "restore",
              originalPaths: [...paths],
              relock: opts.relock ?? [],
            };
          });
        } else {
          set((state) => {
            state.manifest.error =
              err instanceof Error ? err.message : String(err);
          });
        }
      }
    },

    dismissToast() {
      set((state) => {
        state.toast = null;
      });
    },
  }))
);

// ---------------------------------------------------------------------------
// Derived selectors — exported for use in components
// ---------------------------------------------------------------------------

/**
 * Derive the preview mode from the current preview state.
 *
 * - 'grid'   — a group is selected (selectedGroupId non-null)
 * - 'single' — a file is selected (selectedFilePath non-null)
 * - 'empty'  — nothing selected
 *
 * The two fields are mutually exclusive (setSelectedFile clears selectedGroupId
 * and vice versa), so only one branch ever fires. The 'grid' check comes first
 * so a stale selectedFilePath (which setSelectedGroup clears) can't accidentally
 * produce 'single'.
 *
 * Usage in a component:
 *   const mode = useAppStore(selectPreviewMode);
 */
export function selectPreviewMode(state: AppStore): PreviewMode {
  // Use loose != to treat undefined the same as null. Tests call
  // useAppStore.setState with a partial preview object that may omit
  // selectedGroupId; strict !== would treat the missing field as non-null
  // and incorrectly return 'grid'.
  if (state.preview.selectedGroupId != null) return "grid";
  if (state.preview.selectedFilePath != null) return "single";
  return "empty";
}

// ---------------------------------------------------------------------------
// Internal helpers — not exported
// ---------------------------------------------------------------------------

/**
 * Read a single field from the FileRow matching filePath.
 * Returns null if the row is not found.
 */
function readFileRowField<T>(
  manifest: ManifestState,
  filePath: string,
  read: (row: FileRow) => T
): T | null {
  for (const group of manifest.groups) {
    const row = group.items.find((f) => f.file_path === filePath);
    if (row !== undefined) return read(row);
  }
  return null;
}

/**
 * Write one field of many rows in a single store update, and return the values
 * it replaced (rows that are not in the manifest are left out). One update per
 * row would make every subscriber run once per row: marking 200 rows of a large
 * manifest took seconds.
 */
function patchFileRows<K extends "user_decision" | "is_locked">(
  manifest: ManifestState,
  set: ImmerSetFn,
  field: K,
  values: ReadonlyMap<string, FileRow[K]>
): Map<string, FileRow[K]> {
  const previous = new Map<string, FileRow[K]>();
  const spots: [group: number, item: number, value: FileRow[K]][] = [];
  manifest.groups.forEach((group, g) => {
    group.items.forEach((row, i) => {
      const value = values.get(row.file_path);
      if (value === undefined || previous.has(row.file_path)) return;
      previous.set(row.file_path, row[field]);
      spots.push([g, i, value]);
    });
  });
  set((state) => {
    for (const [g, i, value] of spots) {
      (state.manifest.groups[g].items[i] as FileRow)[field] = value;
    }
  });
  return previous;
}

/**
 * Locate a FileRow by file_path and run a mutating patch function on it.
 * Immer makes the mutation safe.
 */
function applyFileRowPatch(
  set: ImmerSetFn,
  filePath: string,
  patch: (row: WritableDraft<FileRow>) => void
): void {
  set((state) => {
    for (const group of state.manifest.groups) {
      const row = group.items.find((f) => f.file_path === filePath);
      if (row !== undefined) {
        patch(row);
        break;
      }
    }
  });
}
