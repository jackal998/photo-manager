// ExecuteDialog — modal for reviewing and applying decided file actions.
//
// Responsibilities:
//   - Reads execute + manifest state from the Zustand store.
//   - TypeFilter (All decided / Delete only / Skip only) controls which decided rows
//     are shown in ExecuteTree.
//   - AllDeleteBanner surfaces groups where every member is marked delete.
//   - Inline preview pane (execute-preview-pane) shows the thumbnail of the
//     currently selected ExecuteTree row.
//   - Footer buttons:
//       Execute           → store.executeDecisions()
//       Execute selected  → store.executeDecisions({ scopePaths: [...selected ∩ visible] })
//       Cancel            → store.closeExecuteDialog()
//   - Does NOT render LockConfirmDialog — that is a sibling mounted by the
//     Integrate phase; we just let store.lockConflict drive it.

import { useRef, useState, useCallback, useMemo } from "react";

import { StillImage } from "@/components/StillImage";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { OverlayResizeHandle } from "@/components/ui/overlay-resize-handle";
import { useT } from "@/i18n/useT";
import { useOverlayGeometry } from "@/hooks/useOverlayGeometry";

import { useAppStore } from "@/store/useAppStore";
import { describeApiError } from "@/lib/apiErrorText";
import { nextSelection, type SelectionResult } from "@/lib/multiSelect";
import { deleteFolderBuckets } from "@/lib/deleteConfirmRows";
import { isListed, listedGroups } from "@/lib/listed";
import {
  EXECUTE_DIALOG,
  EXECUTE_BTN_EXECUTE,
  EXECUTE_BTN_EXECUTE_SELECTED,
  EXECUTE_PREVIEW_PANE,
  EXECUTE_PREVIEW_IMAGE,
  EXECUTE_BODY,
  EXECUTE_RESIZE_HANDLE,
  EXECUTE_TITLE_BAR,
} from "@/testids";

import { AllDeleteBanner } from "./AllDeleteBanner";
import { HiddenDestructiveBanner } from "./HiddenDestructiveBanner";
import { TypeFilter, type TypeFilterValue } from "./TypeFilter";
import { ExecuteTree, type ExecuteTreeHandle } from "./ExecuteTree";
import { ExecuteContextMenu } from "./ExecuteContextMenu";
import { ExecuteResultSummary } from "./ExecuteResultSummary";
import { DeleteConfirmDialog } from "@/components/dialogs/DeleteConfirmDialog";
import { RemoveFromListConfirmDialog } from "@/components/dialogs/RemoveFromListConfirmDialog";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Returns the group IDs (as strings) whose visible scope is entirely "delete".
 *
 * The "visible scope" is governed by the active type filter (#676/#502),
 * mirroring Qt's ``_complete_delete_groups(paths_filter=visible)``:
 *   - filter "all":    every member (including undecided) must be delete —
 *     the unfiltered all-delete-group check.
 *   - filter "delete": narrow to the visible delete rows; any group holding
 *     ≥1 delete row qualifies (every visible row is delete by definition).
 *   - filter "ignore": the visible rows are all ignore, so no group qualifies.
 *
 * Narrowing matters because the banner's jump anchors scroll the ExecuteTree,
 * which omits groups with no row matching the filter — an unfiltered banner
 * would point at groups the user can't see under a non-"all" filter.
 */
export function findAllDeleteGroupIds(
  groups: ReturnType<typeof useAppStore.getState>["manifest"]["groups"],
  filter: TypeFilterValue
): string[] {
  const ids: string[] = [];
  // A file that is in no group of the list has no group to warn about.
  for (const group of listedGroups(groups)) {
    if (group.items.length === 0) continue;
    if (filter === "all") {
      if (group.items.every((item) => item.user_decision === "delete")) {
        ids.push(String(group.group_number));
      }
      continue;
    }
    const visible = group.items.filter(
      (item) => item.user_decision === filter
    );
    if (
      visible.length > 0 &&
      visible.every((item) => item.user_decision === "delete")
    ) {
      ids.push(String(group.group_number));
    }
  }
  return ids;
}

/** Returns the group IDs (as strings, sorted numerically) that are "complete
 * delete" within ``scopePaths`` — Qt parity with
 * ``_complete_delete_groups(paths_filter=...)``
 * (app/views/dialogs/execute_action_dialog.py:301-338).
 *
 * - ``scopePaths === null``: a group qualifies when EVERY item (including
 *   undecided) has ``user_decision === "delete"``.
 * - ``scopePaths`` set: narrow to each group's IN-SCOPE items (file_path in
 *   ``scopePaths``); a group qualifies when that in-scope subset is
 *   non-empty and every one of them is "delete". Out-of-scope rows don't
 *   count for or against "complete" — mirrors Qt's ``paths_filter``
 *   narrowing so partial-execute doesn't false-positive on unselected kept
 *   rows or false-negative on a group whose only selected rows are delete.
 *
 * A file that is in no group of the list counts as one: the user has not seen it in
 * this list, so it is asked about too.
 *
 * This is the PRE-EXECUTE BLOCKING gate (§5.5/#733) — distinct from
 * ``findAllDeleteGroupIds`` (the passive banner), which narrows by the
 * active TypeFilter instead of an explicit scope.
 */
export function completeDeleteGroupIds(
  groups: ReturnType<typeof useAppStore.getState>["manifest"]["groups"],
  scopePaths: string[] | null
): string[] {
  const scope = scopePaths === null ? null : new Set(scopePaths);
  const ids: number[] = [];
  for (const group of groups) {
    // Of a photo in no group of the list only the marked files are asked about.
    const items = isListed(group)
      ? group.items
      : group.items.filter((item) => item.user_decision === "delete");
    if (items.length === 0) continue;
    if (scope === null) {
      if (items.every((item) => item.user_decision === "delete")) {
        ids.push(group.group_number);
      }
      continue;
    }
    const inScope = items.filter((item) => scope.has(item.file_path));
    if (
      inScope.length > 0 &&
      inScope.every((item) => item.user_decision === "delete")
    ) {
      ids.push(group.group_number);
    }
  }
  return ids.sort((a, b) => a - b).map(String);
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function ExecuteDialog() {
  const executeOpen = useAppStore((s) => s.execute.executeOpen);
  const executeRunning = useAppStore((s) => s.execute.executeRunning);
  const executeError = useAppStore((s) => s.execute.executeError);
  const executeResult = useAppStore((s) => s.execute.executeResult);
  const groups = useAppStore((s) => s.manifest.groups);
  const onlyPaths = useAppStore((s) => s.execute.onlyPaths);
  const closeExecuteDialog = useAppStore((s) => s.closeExecuteDialog);
  const executeDecisions = useAppStore((s) => s.executeDecisions);
  const removeFromList = useAppStore((s) => s.removeFromList);
  const t = useT();

  // Movable/resizable window geometry (#739, divergence D6) — the SAME
  // mechanism the full-res viewer and the Set Action dialog use. No default is
  // passed: the centered `max-w-4xl` layout below IS the default, and the
  // first gesture seeds from the rendered rect.
  const overlay = useOverlayGeometry("execute", executeOpen);

  // -------------------------------------------------------------------------
  // Local dialog state
  // -------------------------------------------------------------------------

  const [filter, setFilter] = useState<TypeFilterValue>("all");
  // selectedFilePath is the preview/focus target (the last-clicked row).
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);
  // Multi-selection for "Execute selected" (#697 — Ctrl/Cmd toggle, Shift
  // range). Held LOCAL so the execute dialog's selection is independent of the
  // main result tree's store.selection. Resolved via lib/multiSelect.
  const [sel, setSel] = useState<SelectionResult>({
    selectedPaths: [],
    anchorPath: null,
  });
  // The dialog stays mounted while it is closed. It opens with nothing selected, so
  // that no row from the last time goes with "Execute selected" (#966).
  const [wasOpen, setWasOpen] = useState(executeOpen);
  if (executeOpen !== wasOpen) {
    setWasOpen(executeOpen);
    if (executeOpen) {
      setSelectedFilePath(null);
      setSel({ selectedPaths: [], anchorPath: null });
    }
  }
  // Pre-execute all-delete confirmation gate (§5.5).
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  // The complete-delete group IDs backing the currently-open confirm (#733).
  const [deleteConfirmGroupIds, setDeleteConfirmGroupIds] = useState<string[]>([]);
  // The scope_paths the queued execute call will send, mirrored into state so
  // the confirm dialog's row list can be narrowed by it (#917). `null` = the
  // unscoped commit. Kept beside the group IDs rather than read off
  // `pendingExecOptsRef` because a ref does not re-render the dialog, and a
  // list that lags one gate behind would name the PREVIOUS run's files.
  const [deleteConfirmScopePaths, setDeleteConfirmScopePaths] = useState<
    string[] | null
  >(null);
  // Pending execute opts queued while the delete-confirm dialog is open.
  const pendingExecOptsRef = useRef<{ scopePaths?: string[]; confirmedLocked?: string[] } | null>(null);

  const treeRef = useRef<ExecuteTreeHandle>(null);

  // Row context menu (cluster B). Coordinates are stored RELATIVE to the
  // menu layer (the dialog content box) so the menu — which lives inside the
  // Radix modal to dodge its pointer-events/interact-outside traps — lands
  // under the cursor even though DialogContent is transform-positioned.
  const menuLayerRef = useRef<HTMLDivElement>(null);
  const [ctxMenu, setCtxMenu] = useState<{
    open: boolean;
    x: number;
    y: number;
    filePath: string;
    isLocked: boolean;
  }>({ open: false, x: 0, y: 0, filePath: "", isLocked: false });
  // Pending "remove from list" target awaiting confirm (null = closed).
  const [removeConfirmPath, setRemoveConfirmPath] = useState<string | null>(
    null
  );

  // -------------------------------------------------------------------------
  // Derived data
  // -------------------------------------------------------------------------

  /**
   * The groups this dialog operates on. When the "Execute (only selected)"
   * entry scoped the dialog (onlyPaths !== null), restrict every
   * downstream view — tree, banners, decided-paths, the Execute scope — to the
   * files of the selected rows' groups (#430 group-pull). Files that have left
   * the list just drop out. When unscoped this is identically
   * `groups`, so the toolbar/menu "Execute…" path is unchanged.
   */
  const scopedGroups = useMemo(() => {
    if (onlyPaths === null) return groups;
    const wanted = new Set(onlyPaths);
    return groups.flatMap((group) => {
      const items = group.items.filter((row) => wanted.has(row.file_path));
      return items.length === 0 ? [] : [{ ...group, items }];
    });
  }, [groups, onlyPaths]);

  /** All decided rows (across scoped groups), filtered by current TypeFilter. */
  const decidedPaths = useMemo(() => {
    const paths: string[] = [];
    for (const group of scopedGroups) {
      for (const item of group.items) {
        if (item.user_decision === "") continue;
        if (filter === "delete" && item.user_decision !== "delete") continue;
        if (filter === "ignore" && item.user_decision !== "ignore") continue;
        paths.push(item.file_path);
      }
    }
    return paths;
  }, [scopedGroups, filter]);

  /**
   * The highlighted rows the user can still SEE — the "Execute selected"
   * scope. #502: the filter and the highlight intersect (Qt's
   * `effective_filter = type_paths ∩ paths_filter`), so a row highlighted
   * under "All decided" and then hidden by the filter is never committed.
   * `decidedPaths` is exactly the tree's rendered row set, so this also drops
   * rows that left the tree for any other reason (executed, decision cleared).
   */
  const visibleSelectedPaths = useMemo(() => {
    const visible = new Set(decidedPaths);
    return sel.selectedPaths.filter((p) => visible.has(p));
  }, [sel.selectedPaths, decidedPaths]);

  const allDeleteGroupIds = useMemo(
    () => findAllDeleteGroupIds(scopedGroups, filter),
    [scopedGroups, filter]
  );

  // #676/#502 — count of pending delete rows HIDDEN by the active filter.
  // Mirrors Qt's _hidden_pending_delete_count: zero under "all" (deletes
  // are visible) and "delete" (deletes ARE the visible subset); under
  // "ignore" the delete rows are hidden, so the user must be told they are
  // still staged but not part of this filtered Execute's scope.
  const hiddenDeleteCount = useMemo(() => {
    if (filter !== "ignore") return 0;
    let n = 0;
    for (const group of scopedGroups) {
      for (const item of group.items) {
        if (item.user_decision === "delete") n++;
      }
    }
    return n;
  }, [scopedGroups, filter]);

  // Selected file's thumbnail URL for the preview pane.
  const previewThumbnailUrl = useMemo(() => {
    if (selectedFilePath === null) return null;
    for (const group of scopedGroups) {
      const item = group.items.find((f) => f.file_path === selectedFilePath);
      if (item) return item.thumbnail_url;
    }
    return null;
  }, [selectedFilePath, scopedGroups]);

  // -------------------------------------------------------------------------
  // Handlers
  // -------------------------------------------------------------------------

  const handleRowSelect = useCallback(
    (
      filePath: string,
      mods: { ctrl: boolean; shift: boolean },
      orderedFilePaths: string[]
    ) => {
      // The clicked row is always the preview/focus target (even a Ctrl+click
      // that toggles it OUT of the selection — mirrors the main tree).
      setSelectedFilePath(filePath);
      setSel((prev) =>
        nextSelection(
          prev.selectedPaths,
          prev.anchorPath,
          filePath,
          mods,
          orderedFilePaths
        )
      );
    },
    []
  );

  const handleJumpToGroup = useCallback((groupId: string) => {
    treeRef.current?.scrollToGroup(groupId);
  }, []);

  // Row right-click → open the execute context menu at the cursor, converting
  // the viewport click coords to coords relative to the menu layer.
  const handleRowContextMenu = useCallback(
    (filePath: string, isLocked: boolean, clientX: number, clientY: number) => {
      const rect = menuLayerRef.current?.getBoundingClientRect();
      setCtxMenu({
        open: true,
        x: rect ? clientX - rect.left : clientX,
        y: rect ? clientY - rect.top : clientY,
        filePath,
        isLocked,
      });
    },
    []
  );

  const handleCtxClose = useCallback(() => {
    setCtxMenu((prev) => ({ ...prev, open: false }));
  }, []);

  // The menu's Skip item defers the destructive finalize to a confirm.
  const handleRequestRemove = useCallback((filePath: string) => {
    setRemoveConfirmPath(filePath);
  }, []);

  const handleRemoveConfirm = useCallback(() => {
    const path = removeConfirmPath;
    setRemoveConfirmPath(null);
    if (path !== null) void removeFromList([path]);
  }, [removeConfirmPath, removeFromList]);

  const handleRemoveCancel = useCallback(() => {
    setRemoveConfirmPath(null);
  }, []);

  const handleExecute = useCallback(() => {
    // #676/#502 "visible = committed": when a non-"all" type filter is
    // active, scope the commit to the currently-visible rows (decidedPaths)
    // so the filter can never silently execute — or hide — decisions the
    // user can't see. The unfiltered, UNSCOPED path keeps scope_paths=null
    // (commit every decided row), preserving the original no-argument call.
    // When the dialog is group-scoped ("Execute (only selected)"), decidedPaths
    // is already confined to the scoped groups, so route through the scoped
    // branch even under the "all" filter so the commit stays inside the scope.
    if (filter === "all" && onlyPaths === null) {
      const ids = completeDeleteGroupIds(scopedGroups, null);
      if (ids.length > 0) {
        pendingExecOptsRef.current = {};
        setDeleteConfirmGroupIds(ids);
        setDeleteConfirmScopePaths(null);
        setDeleteConfirmOpen(true);
      } else {
        void executeDecisions();
      }
      return;
    }
    const scopePaths = decidedPaths;
    // Gate scope ≠ commit scope under the group-scoped + "all"-filter branch:
    // Qt runs the complete-group check UNFILTERED over the dialog's groups
    // (paths_filter=None), so undecided rows count AGAINST "complete". Passing
    // decidedPaths here would drop them from the check and false-positive on
    // groups with undecided leftovers. Non-"all" filters keep decidedPaths
    // (= Qt's visible-rows paths_filter, #502).
    const gateScope = filter === "all" ? null : scopePaths;
    const ids = completeDeleteGroupIds(scopedGroups, gateScope);
    if (ids.length > 0) {
      pendingExecOptsRef.current = { scopePaths };
      setDeleteConfirmGroupIds(ids);
      // The COMMIT scope, not `gateScope`: the confirm lists what will be
      // deleted, and the two deliberately differ in this branch (see above).
      setDeleteConfirmScopePaths(scopePaths);
      setDeleteConfirmOpen(true);
    } else {
      void executeDecisions({ scopePaths });
    }
  }, [executeDecisions, scopedGroups, filter, decidedPaths, onlyPaths]);

  const handleExecuteSelected = useCallback(() => {
    if (visibleSelectedPaths.length === 0) return;
    const scopePaths = visibleSelectedPaths;
    const ids = completeDeleteGroupIds(scopedGroups, scopePaths);
    if (ids.length > 0) {
      pendingExecOptsRef.current = { scopePaths };
      setDeleteConfirmGroupIds(ids);
      setDeleteConfirmScopePaths(scopePaths);
      setDeleteConfirmOpen(true);
    } else {
      void executeDecisions({ scopePaths });
    }
  }, [executeDecisions, visibleSelectedPaths, scopedGroups]);

  const handleDeleteConfirmConfirm = useCallback(() => {
    setDeleteConfirmOpen(false);
    const opts = pendingExecOptsRef.current ?? {};
    pendingExecOptsRef.current = null;
    void executeDecisions(opts);
  }, [executeDecisions]);

  const handleDeleteConfirmCancel = useCallback(() => {
    setDeleteConfirmOpen(false);
    pendingExecOptsRef.current = null;
  }, []);

  const handleOpenChange = useCallback(
    (nextOpen: boolean) => {
      if (!nextOpen && !executeRunning) {
        closeExecuteDialog();
      }
    },
    [executeRunning, closeExecuteDialog]
  );

  // -------------------------------------------------------------------------
  // Render
  // -------------------------------------------------------------------------

  // Count of delete rows for the DeleteConfirmDialog body — narrowed by the
  // SAME scope_paths the queued execute call will send (#917), because the
  // dialog's job is to describe that call. Unscoped ("Execute" with no
  // filter) keeps every delete row, as before. Summed from the same
  // `deleteFolderBuckets` the dialog renders, so the sentence, the pinned
  // total and the list below it cannot disagree.
  const deleteCount = useMemo(
    () =>
      deleteFolderBuckets(scopedGroups, deleteConfirmScopePaths).reduce(
        (acc, bucket) => acc + bucket.count,
        0
      ),
    [scopedGroups, deleteConfirmScopePaths]
  );

  return (
    <>
    <DeleteConfirmDialog
      open={deleteConfirmOpen}
      deleteCount={deleteCount}
      groups={scopedGroups}
      scopePaths={deleteConfirmScopePaths}
      groupIds={deleteConfirmGroupIds.filter((id) => Number(id) >= 0)}
      onConfirm={handleDeleteConfirmConfirm}
      onCancel={handleDeleteConfirmCancel}
    />
    <Dialog open={executeOpen} onOpenChange={handleOpenChange}>
      <DialogContent
        ref={overlay.containerRef}
        data-testid={EXECUTE_DIALOG}
        // The classes are the DEFAULT layout (unchanged first open); once the
        // user moves/resizes, overlay.style pins explicit left/top/width/
        // height and clears the centering transform + max-width.
        // NOT overflow-hidden: the row context-menu layer below is an
        // `absolute inset-0` child whose menu may legitimately extend past the
        // dialog edge (s30) — clipping it would be a regression.
        className="max-w-4xl w-full max-h-[90vh] flex flex-col"
        style={overlay.style}
        onInteractOutside={(e) => {
          // #721 — never dismiss the Execute review dialog via an interaction
          // OUTSIDE it. Two reasons: (1) it stages destructive actions, so a
          // stray backdrop click must not discard the review; (2) the sibling
          // LockConfirmDialog (a Radix modal portaled at App level, NOT a DOM
          // child of this dialog) fires spurious outside-interactions on this
          // layer as it unmounts on Cancel — first a `focusin` focus-return,
          // then, once it has closed, a `pointerdown` that is no longer
          // stack-gated (verified live: both events fire with executeRunning
          // false). Either would cascade-close the Execute dialog when the user
          // merely cancelled the lock prompt. Blocking ALL outside-interaction
          // is race-free; a lockConflict/state guard loses the race against the
          // child's synchronous clearConflict(). Escape is deliberately left
          // alone below: Radix routes it only to the topmost layer, so an idle
          // Execute dialog still closes on Escape (s33 / s51 / s61) and never
          // while the lock prompt is up.
          e.preventDefault();
        }}
        onEscapeKeyDown={(e) => {
          if (executeRunning) e.preventDefault();
        }}
      >
        {/* Header doubles as the window drag bar (#739) */}
        <DialogHeader
          data-testid={EXECUTE_TITLE_BAR}
          className="cursor-move select-none flex-shrink-0"
          onMouseDown={overlay.onMoveStart}
        >
          <DialogTitle>
            {t("web.execute_dialog.title", "Execute Actions — Review")}
          </DialogTitle>
        </DialogHeader>

        {/* Scrollable body (#739 round 2). `flex-auto` is flex:1 1 auto, so its
            hypothetical size is its CONTENT size: at the dialog's natural
            (unpinned) height nothing changes, and when the user pins a shorter
            height this shrinks and scrolls instead of squeezing the tree to
            nothing and pushing the footer out of the box. */}
        <div
          data-testid={EXECUTE_BODY}
          className="flex flex-auto min-h-0 flex-col overflow-y-auto"
        >
        {/* Toolbar row: TypeFilter */}
        <div className="flex items-center gap-3 mt-2 flex-shrink-0">
          <span className="text-sm text-ink-muted">
            {t("web.execute_dialog.show_label", "Show:")}
          </span>
          <TypeFilter value={filter} onChange={setFilter} />
          <span className="text-xs text-ink-muted ml-auto">
            {/* Singular/plural translated separately, not flattened to
                "(s)" (review finding) — zh_TW keys carry the same word for
                both counts since Chinese has no plural marking. */}
            {t("web.execute_dialog.file_count", "{n} {fileWord}", {
              n: decidedPaths.length,
              fileWord:
                decidedPaths.length === 1
                  ? t("web.execute_dialog.file_singular", "file")
                  : t("web.execute_dialog.file_plural", "files"),
            })}
          </span>
        </div>

        {/* All-delete warning banner (narrowed to the visible filter scope) */}
        {allDeleteGroupIds.length > 0 && (
          <AllDeleteBanner
            allDeleteGroupIds={allDeleteGroupIds}
            onJumpToGroup={handleJumpToGroup}
          />
        )}

        {/* Hidden-destructive banner — the active filter hides pending deletes */}
        {hiddenDeleteCount > 0 && (
          <HiddenDestructiveBanner count={hiddenDeleteCount} />
        )}

        {/* Main area: tree + preview */}
        <div className="flex gap-3 flex-1 min-h-0 mt-2" style={{ height: "480px" }}>
          {/* Execute tree */}
          <div className="flex-1 min-w-0 flex flex-col">
            <ExecuteTree
              ref={treeRef}
              groups={scopedGroups}
              filter={filter}
              selectedPaths={sel.selectedPaths}
              onSelectFile={handleRowSelect}
              onContextMenu={handleRowContextMenu}
              emptyText={
                onlyPaths !== null && scopedGroups.length === 0
                  ? t(
                      "web.execute_dialog.selected_gone",
                      "None of the selected files is in the list any more, so there is nothing to execute here."
                    )
                  : undefined
              }
            />
          </div>

          {/* Preview pane */}
          <div
            data-testid={EXECUTE_PREVIEW_PANE}
            className="w-56 flex-shrink-0 flex flex-col items-center justify-start gap-2 rounded border border-hairline p-3 bg-panel"
          >
            {previewThumbnailUrl !== null ? (
              <StillImage
                key={previewThumbnailUrl}
                data-testid={EXECUTE_PREVIEW_IMAGE}
                src={previewThumbnailUrl}
                alt={t("web.execute_dialog.preview_alt", "Preview")}
                className="w-full object-contain rounded max-h-48"
              />
            ) : (
              <div className="text-xs text-ink-muted text-center pt-8">
                {t("web.execute_dialog.select_row_to_preview", "Select a row to preview")}
              </div>
            )}
          </div>
        </div>

        {/* Error message */}
        {executeError !== null && (
          <p role="alert" className="text-sm text-danger-warm mt-1">
            {describeApiError(executeError, t).message}{" "}
            {describeApiError(executeError, t).detail}
          </p>
        )}

        {/* Files-Not-Found / Files-Failed-to-Delete split (#742) — inline
            summary of the last Execute's per-file outcome, distinct from the
            whole-operation `executeError` alert above. */}
        {executeResult !== null && (
          <ExecuteResultSummary
            missing={executeResult.missing}
            failed={executeResult.failed}
            unwritten={executeResult.db_write_failed}
            goneWithError={executeResult.gone_with_error}
            isStopped={executeResult.stopped}
          />
        )}
        </div>
        {/* end scrollable body */}

        {/* Footer — never scrolls away: flex-shrink-0 keeps Execute reachable
            at any pinned height. */}
        <DialogFooter className="mt-3 gap-2 sm:gap-2 flex-shrink-0">
          <Button
            type="button"
            variant="outline"
            onClick={closeExecuteDialog}
            disabled={executeRunning}
          >
            {t("web.execute_dialog.cancel", "Cancel")}
          </Button>
          <Button
            type="button"
            variant="outline"
            data-testid={EXECUTE_BTN_EXECUTE_SELECTED}
            onClick={handleExecuteSelected}
            disabled={executeRunning || visibleSelectedPaths.length === 0}
          >
            {t("web.execute_dialog.execute_selected", "Execute selected")}
          </Button>
          <Button
            type="button"
            data-testid={EXECUTE_BTN_EXECUTE}
            onClick={handleExecute}
            disabled={executeRunning || decidedPaths.length === 0}
          >
            {executeRunning
              ? t("web.execute_dialog.executing", "Executing…")
              : t("web.execute_dialog.execute", "Execute")}
          </Button>
        </DialogFooter>

        {/* Row context-menu layer (cluster B). Absolute-fills DialogContent so
            it is INSIDE the Radix modal (pointer-events:auto, never counts as
            interact-outside) yet overlays the virtualized tree without being
            clipped by its scroll container. pointer-events-none on the layer
            keeps the tree clickable when no menu is open. */}
        <div
          ref={menuLayerRef}
          className="absolute inset-0 pointer-events-none"
        >
          {ctxMenu.open && (
            <ExecuteContextMenu
              x={ctxMenu.x}
              y={ctxMenu.y}
              filePath={ctxMenu.filePath}
              isLocked={ctxMenu.isLocked}
              onClose={handleCtxClose}
              onRequestRemove={handleRequestRemove}
            />
          )}
        </div>

        {/* Resize grip (#739) */}
        <OverlayResizeHandle
          data-testid={EXECUTE_RESIZE_HANDLE}
          onMouseDown={overlay.onResizeStart}
          className="text-ink-muted"
          label={t("web.overlay.resize", "Resize window")}
        />
      </DialogContent>
    </Dialog>
    <RemoveFromListConfirmDialog
      open={removeConfirmPath !== null}
      basename={
        removeConfirmPath !== null
          ? removeConfirmPath.split(/[\\/]/).pop() ?? ""
          : ""
      }
      onConfirm={handleRemoveConfirm}
      onCancel={handleRemoveCancel}
    />
    </>
  );
}
