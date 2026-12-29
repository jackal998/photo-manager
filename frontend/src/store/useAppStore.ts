// Zustand store implementing AppStore from store/types.ts.
// Uses immer middleware so draft mutations are safe inside each action.

import { create } from "zustand";
import { immer } from "zustand/middleware/immer";

import {
  ApiConflictError,
  bulkDecide,
  cancelScan,
  getSettings,
  patchDecisions,
  patchLocks,
  patchSettings,
  postExecute,
  postPrune,
  postPruneCandidates,
  postRemove,
  postReveal,
  postSave,
  startScan,
} from "../api/client";
import { useI18nStore } from "../i18n/useI18nStore";
import type {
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
  ImmerSetFn,
  KeepBestSnapshotRow,
  ManifestState,
  MarksGoOut,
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
import { pathsInList, visibleSelection } from "../lib/rowFilter";
import { ALSO, saidOf } from "../lib/apiErrorText";
import { bulkApplyToast } from "../lib/bulkApplyToast";
import { unconfirmedLocks } from "../lib/confirmedLocks";
import { frozenAsOne } from "../lib/frozenAsOne";
import { hasSameGroups, listState } from "../lib/listState";
import { normalizePrunePref } from "../lib/prune";
import type { PrunePref } from "../lib/prune";
import { chosenFiles, clipMarkOf, clipsOnSkip } from "../lib/clipsInList";
import { rowState } from "../lib/groupState";
import { lockFiles, markWithClips, setRows, withoutFiles } from "../lib/patchGroups";
import { createGroupDecisionActions } from "./groupDecision";
import { createPageDecision } from "./pageDecision";
import { createGroupingActions } from "./grouping";
import { createListOnScreen, headOf, textOf } from "./listOnScreen";
import { aboutFiles, createPresses, isLockRefusal, stoppedByLock } from "./presses";
import { tookAlong, touch } from "./touches";
import { createUndoActions } from "./undoActions";
import { rowsOf, withoutUnseenDeletes } from "../lib/undoRows";
import { failedSaves, saveInOrder, writesOnTheirWay } from "./writeQueue";
import {
  ACTION_DIALOG_FIELD_OPTIONS,
  NUMERIC_FIELDS,
  rowValuesForSeed,
  seedPatternFor,
} from "../lib/actionDialogFields";

// Monotonic sequence for bulk-decide preview ordering. Only the latest
// preview/apply is allowed to commit its result — out-of-order responses from
// superseded requests are dropped (see previewBulkDecide / applyBulkDecide).
let _bulkDecideSeq = 0;

/**
 * Drop the preview still in flight, because the condition it was asked for is
 * gone; its answer must not land under the new one. A running Apply does not
 * look at the sequence, so it is never dropped.
 */
function dropPendingPreview(): void {
  _bulkDecideSeq++;
}

const LIST_CHANGED = "409 Conflict: list_changed";

/** These files leave the list. The others that the user has chosen stay chosen. */
function deselect({ selection }: AppStore, paths: readonly string[]): void {
  const gone = new Set(paths);
  if (selection.selectedPaths.some((path) => gone.has(path))) {
    selection.selectedPaths = selection.selectedPaths.filter((path) => !gone.has(path));
  }
  if (selection.anchorPath !== null && gone.has(selection.anchorPath)) selection.anchorPath = null;
}

// Monotonic id for the single-slot undo toast (#878 slice G). The Toast
// component keys its 6-second timer on this, so a keep-best on a SECOND group
// replaces the toast and restarts the clock rather than inheriting the
// remainder of the first one's.
let _toastSeq = 0;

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
  handledOnly: false,
  similarOnly: false,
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
  prunedAfterSkip: null,
  onlyPaths: null,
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

// The only writer of `manifest.groups`.
const listOnScreen = createListOnScreen(
  (change) => useAppStore.setState(change),
  () => useAppStore.getState()
);

const presses = createPresses(
  (change) => useAppStore.setState(change),
  listOnScreen
);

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
    groupDecision: null,

    // -----------------------------------------------------------------------
    // Scan actions
    // -----------------------------------------------------------------------

    async startScan(req) {
      // The server cannot know the language of the page while nobody has chosen one.
      const result = await startScan({ ...req, locale: useI18nStore.getState().locale });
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
      presses.next();
      set((state) => {
        state.manifest.loading = true;
        state.manifest.error = null;
        // #909 review F1 — an undo toast describes rows in the manifest that
        // was loaded when it was raised, and both Undo actions send them to
        // whatever manifest is loaded when Undo is PRESSED. Once another one
        // starts loading, that is the wrong file: drop the toast rather than
        // let its Undo write to a manifest the rows never lived in.
        state.toast = null;
        state.groupDecision = null;
      });
      try {
        await listOnScreen.load(path, (state, data) => {
          headOf(data)(state);
          state.manifest.confirmBelow = data.confirm_below ?? "high";
          // PR-3 — a freshly loaded manifest starts with the toggle off.
          state.resultView.needsLookOnly = false;
          state.resultView.handledOnly = false;
          state.resultView.similarOnly = false;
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
          // What was told since the press stays.
          const told = state.manifest.error === null ? "" : `${state.manifest.error}${ALSO}`;
          state.manifest.error = told + textOf(err);
        });
      }
    },

    async setDecision(filePath, decision) {
      // Routes through setDecisions so the 409 locked_paths handling (#733)
      // isn't duplicated between the single-path and batch entry points.
      await get().setDecisions([filePath], decision);
    },

    async setLock(filePath, locked) {
      await get().setLocks([filePath], locked);
    },

    // -----------------------------------------------------------------------
    // Batch decision / lock actions (multi-selection context menu)
    // -----------------------------------------------------------------------

    async setDecisions(chosen, decision, opts = {}) {
      const manifestPath = get().manifest.path;
      const { groups: shown } = get().manifest;
      const paths = pathsInList(shown, chosen);
      if (manifestPath === null || paths.length === 0) return true;
      const { confirmedLocked = [], leaveLockedClips = false } = opts;
      const leftForLock = new Set(opts.leftForLock);
      // Every mark on chosen files comes through here, and so do the clips of the Live
      // Photos among them: in the same request, or a photo could go without its clip.
      const isTooLate = decision === "delete" && get().execute.executeRunning;
      const left = new Set([
        // The toolbar leaves the clips that are locked when the mark goes out.
        ...(leaveLockedClips ? [] : leftForLock),
        ...(isTooLate ? clipsOnSkip(shown, new Set(paths)) : []),
      ]);
      const markOn = (stays: (row: FileRow) => boolean) =>
        markWithClips(shown, paths, leftForLock, decision, confirmedLocked, stays);
      const isLeft = (row: FileRow) => left.has(row.file_path);
      let mark = markOn(isLeft);
      let lockedClips: string[] = [];
      if (leaveLockedClips) {
        const isLocked = (row: FileRow) => row.is_locked;
        lockedClips = mark.clipsIn(shown).filter(isLocked).map((row) => row.file_path);
        if (lockedClips.length > 0) mark = markOn((row) => isLocked(row) || isLeft(row));
      }
      const { own } = mark;
      const clips = mark.clipsIn(shown).map((row) => row.file_path);
      if (own.length === 0 && clips.length === 0) return true;
      const files = clips.length > 0 ? [...own, ...clips] : own;
      const ask = (lockedPaths: readonly string[]) =>
        presses.ask({
          ...aboutFiles(manifestPath, files, lockedPaths, confirmedLocked),
          op: "decision",
          pendingDecision: decision,
          ...(clips.length > 0 ? { clipPaths: clips.filter((path) => !paths.includes(path)) } : {}),
        });
      const locked = unconfirmedLocks(shown, files, confirmedLocked);
      if (locked.length > 0) {
        ask(locked);
        return false;
      }

      const { is } = await presses.send<readonly string[]>({
        list: manifestPath,
        files,
        isMark: true,
        undoId: opts.undoId,
        // A clip depends on the marks of its photos, so those have to be known.
        mustKnow: mark.isAboutClips,
        sets: (along) => (along === undefined ? files : [...own, ...along]),
        ask: (refusal) => ask(refusal.lockedPaths ?? []),
        change: mark.change,
        send: async (groups, undoTo) => {
          const along = mark.clipsIn(groups).map((row) => row.file_path);
          opts.sending?.(undoTo, { clips: along, lockedClips });
          const decisions = own.map((p) => ({ file_path: p, decision }));
          const clipDecision = clipMarkOf(decision);
          const ofClips = along.map((p) => ({ file_path: p, decision: clipDecision }));
          await patchDecisions(manifestPath, [...decisions, ...ofClips], { confirmedLocked });
          return along;
        },
        saved: (along) => mark.savedAs(along),
      });
      return is === "saved";
    },

    async setLocks(chosen, locked) {
      const manifestPath = get().manifest.path;
      const paths = pathsInList(get().manifest.groups, chosen);
      // A no-op (nothing to lock) is a success, not a failure — callers that
      // branch on the result must not treat an empty list as a rejection.
      if (manifestPath === null || paths.length === 0) return true;
      const change = lockFiles(paths, locked);
      const { is } = await presses.send({
        list: manifestPath,
        files: paths,
        change,
        send: () =>
          patchLocks(
            manifestPath,
            paths.map((p) => ({ file_path: p, locked }))
          ),
        saved: () => change,
      });
      return is === "saved";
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
        if (on) state.resultView.handledOnly = state.resultView.similarOnly = false;
      });
      get().refreshDecisionSort();
    },

    /** The "Handled" group filter. The three switches exclude each other. */
    setHandledOnly(on: boolean) {
      set((state) => {
        state.resultView.handledOnly = on;
        if (on) state.resultView.needsLookOnly = state.resultView.similarOnly = false;
      });
      get().refreshDecisionSort();
    },

    /** The "Similar photos" group filter: nothing has to be done in them. */
    setSimilarOnly(on: boolean) {
      set((state) => {
        state.resultView.similarOnly = on;
        if (on) state.resultView.needsLookOnly = state.resultView.handledOnly = false;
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
        // groups (#430 group-pull) and scope the dialog to those files. A selection
        // that is not in the list scopes to nothing, never to the whole list.
        const wanted = new Set(scopePaths);
        state.execute.onlyPaths =
          scopePaths === null
            ? null
            : get()
                .manifest.groups.filter((g) => g.items.some((row) => wanted.has(row.file_path)))
                .flatMap((g) => g.items.map((row) => row.file_path));
      });
    },

    closeExecuteDialog() {
      set((state) => {
        state.execute.executeOpen = false;
        state.execute.executeError = null;
        state.execute.lockConflict = null;
        state.execute.onlyPaths = null;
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
      const press = presses.next();
      // Files go by the marks in the list file, and the user agreed to the marks on
      // the screen. The server deletes nothing when the two differ.
      let agreedGroups = get().manifest.groups;
      let agreed = listState(agreedGroups);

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
        if (opts.agreed !== undefined && opts.agreed !== agreed) throw new Error(LIST_CHANGED);
        const saving = writesOnTheirWay(manifestPath);
        if (saving !== null) {
          const failed = failedSaves();
          await saving;
          const { groups } = get().manifest;
          if (!hasSameGroups(groups, agreedGroups)) {
            const isSaved = failedSaves() === failed;
            throw new Error(isSaved ? LIST_CHANGED : "409 Conflict: marks_not_saved");
          }
          // With the numbers that the groups have now.
          agreedGroups = groups;
          agreed = listState(groups);
        }
        // Not in the row of writes: a mark taken back while files are being
        // deleted has to reach the server before that file's turn comes.
        const result = await listOnScreen.besideWrites({
          list: manifestPath,
          send: () =>
            postExecute({
              manifest_path: manifestPath,
              scope_paths: opts.scopePaths ?? null,
              for_good: opts.forGood ?? [],
              confirmed_locked: opts.confirmedLocked ?? [],
              shown_state: agreed,
            }),
          saved: (answer) => answer.groups,
          // A file whose outcome could not be written is still in the list file.
          own: ({ success_paths: deleted, ignored, db_write_failed: stay }) =>
            withoutFiles([...deleted, ...ignored].filter((path) => !stay.includes(path))),
          done: (state) => {
            // Executed/removed rows leave the manifest — drop the stale selection.
            state.selection.selectedPaths = [];
            state.selection.anchorPath = null;
            // The decisions were carried out: their Undo would look like it
            // worked and bring no file back. A Skip's Undo is still good.
            if (state.toast !== null && state.toast.kind !== "skip-now") {
              state.toast = null;
            }
            state.groupDecision = null;
          },
        });
        set((state) => {
          state.execute.executeRunning = false;
          state.execute.executeResult = result;
        });
        const isRead = result.groups !== null || (await listOnScreen.reread(manifestPath));
        if (!listOnScreen.isOpen(manifestPath)) return;
        if (!isRead) {
          set((state) => {
            state.execute.executeError = "409 Conflict: list_not_read";
          });
          return;
        }
        // Offer / auto-run a singleton prune now the groups reflect the execute
        // (the Qt `_maybe_offer_singleton_prune` tail).
        await get().maybeOfferPrune(undefined, press);
      } catch (err) {
        const locked = isLockRefusal(err) ? (err.lockedPaths ?? []) : [];
        const known = unconfirmedLocks(get().manifest.groups, locked, []);
        // Another window changed the list, or locked a file: show it as it is now, or
        // a re-send would be refused because the two lists differ.
        let isRead = true;
        if (
          known.length < locked.length ||
          (err instanceof ApiConflictError && err.code === "list_changed")
        ) {
          isRead = await listOnScreen.reread(manifestPath);
        }
        // As for every press (presses.ts): asked about only while it is the last. The
        // answer may cover the list the user agreed to and these locks, nothing else.
        const isLast =
          isRead && isLockRefusal(err) && presses.last() === press && listOnScreen.isOpen(manifestPath);
        const withLocks = listState(lockFiles(locked, true)(agreedGroups));
        const isSame = !isLast || listState(get().manifest.groups) === withLocks;
        const mayAsk = isLast && isSame;
        set((state) => {
          state.execute.executeRunning = false;
          if (!mayAsk) state.execute.executeError = isSame ? textOf(err) : LIST_CHANGED;
        });
        if (!mayAsk) return;
        presses.ask({
          ...aboutFiles(manifestPath, scopedPaths, locked, opts.confirmedLocked),
          op: "execute",
          agreed: withLocks,
          forGood: opts.forGood,
          notSaved: textOf(err),
        });
      }
    },

    async removeFromList(chosen, confirmedLocked = [], opts = {}) {
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;

      // #909 — the immediate Skip's undo toast. The rows it records are read
      // BEFORE the write: after it they are gone from the groups. Only rows
      // actually in the review count — they are what the toast reports and
      // what Undo puts back.
      const snapshot: KeepBestSnapshotRow[] = [];
      // A skipped photo stays on the disk, so its clip loses its delete mark as when the
      // photo is kept: by the same rule, in the same request, and with the same Undo.
      const { groups: shown } = get().manifest;
      const left = new Set(opts.leftForLock);
      const isLeft = (row: FileRow) => left.has(row.file_path);
      const inList = pathsInList(shown, chosen);
      const mark = markWithClips(shown, inList, left, "", confirmedLocked, isLeft);
      const paths = [...mark.own];
      if (paths.length === 0) return;
      const clipsIn = (groups: Group[]) => mark.clipsIn(groups).map((row) => row.file_path);
      const files = [...paths, ...clipsIn(shown)];
      const isAsked = unconfirmedLocks(shown, files, confirmedLocked).length > 0;
      const { selection: selectedBefore } = get();
      let selectedAfter = selectedBefore;
      let freed: KeepBestSnapshotRow[] = [];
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

      let undoToastId: number | undefined;
      const undoId = (_toastSeq += 1);
      const sending = presses.send({
        list: manifestPath,
        files: paths,
        undoId,
        // A clip depends on the marks of its photos, so those have to be known.
        mustKnow: mark.isAboutClips,
        // At once: a slow drive can take many seconds to answer. A locked file stays until
        // the user has said yes to it.
        change: isAsked ? undefined : (groups) => withoutFiles(paths)(mark.change(groups)),
        pressed: (state) => {
          if (!isAsked) deselect(state, paths);
        },
        // With the files that come back, unless the user has chosen others by then.
        takenBack: (state) => {
          if (get().selection === selectedAfter) state.selection = selectedBefore;
        },
        ask: (refusal) =>
          presses.ask({
            ...aboutFiles(manifestPath, files, refusal.lockedPaths ?? [], confirmedLocked),
            op: "remove",
            undoable: opts.undoable === true,
            ...(files.length > paths.length ? { clipPaths: clipsIn(shown) } : {}),
          }),
        send: (groups, undoTo) => {
          const along = mark.clipsIn(groups);
          const clips = along.map((row) => row.file_path);
          // Mostly it is one and the same list, and these are its rows.
          const rowsIn = (list: Group[]) => (list === groups ? along.map(rowState) : rowsOf(list, clips));
          const seen = rowsIn(shown);
          const saved = undoTo === shown ? seen : rowsIn(undoTo);
          freed = withoutUnseenDeletes(saved, seen)
            .filter((row) => row.decision === "delete")
            .map((row) => ({ ...row, made: "" }));
          return postRemove({
            manifest_path: manifestPath,
            file_paths: paths,
            confirmed_locked: confirmedLocked,
            ...(clips.length > 0 ? { unmark: clips } : {}),
          });
        },
        saved: (answer) => answer.groups,
        done: (state) => {
          deselect(state, paths);
          // Raised only on success: a 409 wrote nothing (the service checks
          // locks before any write), so there would be nothing to undo.
          if (snapshot.length === 0) return;
          undoToastId = undoId;
          state.toast = {
            id: undoId,
            kind: "skip-now",
            // A selection can span groups, as with the toolbar verbs.
            groupNumber: null,
            decision: null,
            affectedCount: snapshot.length,
            freedCount: freed.length,
            lockedCount: 0,
            snapshot: frozenAsOne([...snapshot, ...freed]),
            undoing: false,
          };
          state.execute.prunedAfterSkip = { toastId: undoToastId, rows: [] };
        },
      });
      selectedAfter = get().selection;
      const press = presses.last();
      const { is } = await sending;
      // #686 — a finalizing remove can collapse groups to singletons, so
      // offer / auto-run a prune (the desktop "Remove from List" parity).
      if (is === "saved" && listOnScreen.isOpen(manifestPath)) {
        await get().maybeOfferPrune(undoToastId, press);
      }
    },

    async maybeOfferPrune(undoToastId, press = presses.last()) {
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
      if (pref === "never" || !listOnScreen.isOpen(manifestPath)) return;

      // D6: locked singletons must pass the LockConfirmDialog gate FIRST, on
      // BOTH the "ask" and "always" paths — the standing "always" instruction
      // does not bypass the lock confirmation.
      if (locked.length > 0) {
        // Nothing is lost: the next Skip or Execute offers it again.
        if (presses.last() !== press) return;
        presses.ask({ paths: locked, op: "prune", manifestPath, originalPaths: null }, (state) => {
          state.execute.prunePending = { plain, actioned, pref, undoToastId: owner };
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

      // #1000 — a row locked after the candidates read: the server refused the whole
      // prune. Open the lock-confirm gate (op "prune"). The unlocked rows keep their
      // bucket (plain/actioned) from the open prompt, if there is one.
      const askAgain = (lockedPaths: readonly string[]) => {
        const lockedNow = lockedPaths.filter((p) => paths.includes(p));
        if (lockedNow.length === 0) return false;
        // A8 (H1): rows already confirmed stay confirmed in the reopened gate, so
        // they are neither re-offered as unlocked nor dropped from the re-send.
        const question = aboutFiles(manifestPath, paths, lockedNow, confirmed);
        const unlocked = paths.filter((p) => !question.paths.includes(p));
        const isActioned = (p: string) => prompt?.actioned.includes(p) ?? false;
        return presses.ask({ ...question, op: "prune", originalPaths: null }, (state) => {
          state.execute.prunePending = {
            plain: unlocked.filter((p) => !isActioned(p)),
            actioned: unlocked.filter(isActioned),
            pref: normalizePrunePref(get().settings.values["ui.prune_singletons"]),
            undoToastId: owner,
            late: true,
          };
        });
      };
      await presses.send({
        list: manifestPath,
        files: paths,
        isTail: true,
        // At once, and not again with the answer: another question can be open by then.
        pressed: (state) => {
          state.execute.prunePrompt = null;
          state.execute.prunePending = null;
        },
        ask: (refusal) => askAgain(refusal.lockedPaths ?? []),
        send: () =>
          postPrune({ manifest_path: manifestPath, paths, confirmed_locked: confirmed }),
        saved: (answer) => answer.groups,
        done: (state, answer) => {
          deselect(state, paths);
          // #909 — this prune is the tail of an immediate Skip: its Undo has to
          // bring these partners back as well. Only THAT Skip's; a later one gets
          // its own prune.
          const ofSkip = state.execute.prunedAfterSkip;
          const isOfSkip = ofSkip !== null && ofSkip.toastId === owner;
          tookAlong(manifestPath, answer.pruned, isOfSkip ? ofSkip.toastId : undefined);
          if (!isOfSkip) return;
          for (const path of answer.pruned) {
            const locked = confirmed.includes(path);
            ofSkip.rows.push({ file_path: path, decision: "", locked });
          }
        },
      });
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
        await saveInOrder(manifestPath, () =>
          postSave({ manifest_path: manifestPath, target_path: targetPath ?? null })
        );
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
      dropPendingPreview();
      set((state) => {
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
      dropPendingPreview();
      set((state) => {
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

      set((state) => {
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
        set((state) => {
          state.action.previewMatched = result.matched;
          // Server may return up to a bounded sample; show all returned paths.
          state.action.previewSample = result.affected_paths;
          // If matched count exceeds the returned sample size, list is truncated.
          state.action.previewTruncated =
            result.matched > result.affected_paths.length;
        });
      } catch (err) {
        if (seq !== _bulkDecideSeq) return; // stale error — drop
        set((state) => {
          state.action.actionError =
            err instanceof Error ? err.message : String(err);
        });
      }
    },

    async applyBulkDecide(opts = {}) {
      const { confirmedLocked = [], skipLocked = false, lockedCount = 0, asked } = opts;
      const manifestPath = get().manifest.path;
      if (manifestPath === null) return;
      const { field, pattern, action: actionValue } = asked ?? get().action;
      // #1009 — the rows as they are BEFORE the write; which of them it touches
      // is only known from the response.
      let groupsBefore: Group[] = [];
      const groupsSeen = get().manifest.groups;
      let refusal: ApiConflictError | null = null;
      const name = "Set Action not saved";
      /** False: the dialog is closed, nobody would see it there. */
      const tellInDialog = (message: string) => {
        if (!get().action.actionDialogOpen) return false;
        set((state) => {
          state.action.actionError = message;
        });
        return true;
      };
      if (asked !== undefined && asked.list !== manifestPath) {
        tellInDialog(stoppedByLock(name));
        return;
      }

      // A real apply supersedes any in-flight preview (groups are about to
      // change), so bump the sequence to invalidate pending preview responses.
      _bulkDecideSeq++;

      set((state) => {
        state.action.actionRunning = true;
        state.action.actionError = null;
      });

      const undoId = (_toastSeq += 1);
      // The server says which files the pattern finds; not when it refuses.
      const nameFiles = touch(manifestPath, null, { action: { undoId, shown: groupsSeen } });
      const { grouping } = get().manifest;
      const outcome = await presses.send({
        list: manifestPath,
        files: [],
        name: () => name,
        ask: (error) => {
          refusal = error;
          return presses.ask(null);
        },
        tell: (error, said) =>
          tellInDialog(
            isLockRefusal(error)
              ? stoppedByLock(name)
              : said === "not known"
                ? `${saidOf(name, said)}: ${textOf(error)}`
                : textOf(error)
          ),
        send: async (groups, undoTo, isKnown) => {
          // Which locks were there before is not known: then there is no Undo of these.
          groupsBefore = isKnown || actionValue !== "__lock__" ? undoTo : [];
          const answer = await bulkDecide({
            manifest_path: manifestPath,
            field,
            pattern,
            action: actionValue,
            confirmed_locked: confirmedLocked,
            skip_locked: skipLocked,
            preview: false,
            shown_state: listState(groups),
            grouping,
          });
          nameFiles([...answer.affected_paths, ...(answer.freed_clips ?? [])]);
          return answer;
        },
        saved: ({ changed, groups }) => (changed ? setRows(changed) : groups),
        done: (state, answer) => {
          state.action.previewMatched = answer.matched;
          state.action.previewSample = answer.affected_paths;
          state.action.previewTruncated =
            answer.matched > answer.affected_paths.length;
          // Bulk-decide may drop rows (ignore/remove) — clear the selection.
          state.selection.selectedPaths = [];
          state.selection.anchorPath = null;
          // #1009 — the same Undo as the toolbar's bulk verbs.
          const toast = bulkApplyToast(
            groupsBefore,
            answer,
            actionValue,
            confirmedLocked,
            lockedCount
          );
          if (toast !== null) {
            const seen = rowsOf(groupsSeen, toast.snapshot.map((row) => row.file_path));
            const snapshot = frozenAsOne(withoutUnseenDeletes(toast.snapshot, seen));
            state.toast = { ...toast, snapshot, id: undoId };
          }
        },
      });
      if (
        outcome.is === "failed" &&
        outcome.error instanceof ApiConflictError &&
        outcome.error.code === "list_changed"
      ) {
        await listOnScreen.reread(manifestPath);
      }
      set((state) => {
        state.action.actionRunning = false;
      });
      // The component opens the lock-confirm dialog of Set Action, and sends again
      // naming the rows it showed.
      if (refusal !== null) throw refusal as ApiConflictError;
    },

    clearActionError() {
      set((state) => {
        state.action.actionError = null;
      });
    },

    ...createGroupDecisionActions(
      set as ImmerSetFn,
      get,
      listOnScreen,
      presses,
      () => (_toastSeq += 1)
    ),
    ...createPageDecision(get, listOnScreen, presses, () => (_toastSeq += 1)),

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
      let writable: readonly string[] = [];
      let snapshot: KeepBestSnapshotRow[] = [];
      const locked: string[] = [];
      const unlocked: string[] = [];
      /** The clips that go along with their photos; see setDecisions. */
      let clips: readonly string[] = [];
      for (const path of selected) {
        const row = rowByPath.get(path);
        // Not in the manifest any more (a reload landed between the click and
        // here): not ours to write, and not a lock we skipped either.
        if (row === undefined) continue;
        if (row.locked) locked.push(path);
        else unlocked.push(path);
      }

      const id = (_toastSeq += 1);
      if (locked.length > 0) touch(manifestPath, locked);
      if (unlocked.length > 0) {
        // Delete leaves the clip of a photo that is left for its lock.
        const { groups } = get().manifest;
        writable = chosenFiles(groups, unlocked, new Set(locked), decision).own;
        snapshot = writable.map((path) => ({
          file_path: path,
          decision: rowByPath.get(path)!.decision,
          locked: false,
        }));
        // Through setDecisions, not a raw PATCH: it already owns the optimistic
        // apply and the revert-everything-on-failure path. Locked rows are gone
        // by now, so its 409 branch is unreachable from here.
        // A toast offering to undo a write that never happened, or one in a list
        // that is not open any more, would be worse than no toast.
        // Undo goes back to what the file held, not to a mark that failed meanwhile.
        const seen = get().manifest.groups;
        const sending: MarksGoOut = (groups, along) => {
          clips = along.clips;
          for (const path of along.lockedClips) if (!locked.includes(path)) locked.push(path);
          const seenClips = clips.map((path) => ({ file_path: path, ...rowByPath.get(path)! }));
          snapshot = [...snapshot, ...seenClips];
          if (groups === seen) return;
          snapshot = withoutUnseenDeletes(rowsOf(groups, [...writable, ...clips]), snapshot);
        };
        const isSaved = await get().setDecisions(unlocked, decision, {
          sending,
          undoId: id,
          leaveLockedClips: true,
          leftForLock: [...locked],
        });
        if (!isSaved || !listOnScreen.isOpen(manifestPath)) return;
        const wentAlong = new Set(clips);
        const made = clipMarkOf(decision);
        snapshot = snapshot.map((row) => (wentAlong.has(row.file_path) ? { ...row, made } : row));
      }

      set((state) => {
        state.toast = {
          id,
          kind: "bulk-decision",
          // A ctrl/shift selection can span groups, so there is no ONE group
          // to name — which is also what makes undo walk every group.
          groupNumber: null,
          decision,
          affectedCount: writable.length + clips.length,
          lockedCount: locked.length,
          snapshot: frozenAsOne(snapshot),
          undoing: false,
        };
      });
    },

    ...createUndoActions(get, presses, () => (_toastSeq += 1)),
    ...createGroupingActions(set as ImmerSetFn, get, listOnScreen, () => (_toastSeq += 1)),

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
