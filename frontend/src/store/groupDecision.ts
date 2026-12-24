// Deciding a whole group: Keep best, Keep all, Done as marked, and their Undo.
//
// The window shows a decision at once and saves it in the background, so a quick
// user never waits; store/listOnScreen.ts keeps the two the same. The server's
// answer is the truth, for the rows and for what Undo restores.

import { ApiConflictError, decideGroup as postDecideGroup, patchDecisions } from "../api/client";
import type { RowState } from "../api/types";
import { accumulateConfirmed } from "../lib/confirmedLocks";
import {
  asMarkedState,
  changedRows,
  findGroup,
  keepBestState,
  lockedThatWouldChange,
  onePerFile,
  rowsAfter,
  rowState,
  withoutLocked,
  type GroupState,
} from "../lib/groupState";
import { groupNeedsLook } from "../lib/needsLook";
import { decideGroupOf, setRows } from "../lib/patchGroups";
import { isSent, pressOn, standingOf, type Press } from "./latestDecision";
import { textOf, type ListOnScreen } from "./listOnScreen";
import type {
  AppActions,
  AppStore,
  DecideGroupArgs,
  GroupDecision,
  GroupDecisionResult,
  ImmerSetFn,
  PressedGroup,
  UndoToast,
} from "./types";

type GroupDecisionActions = Pick<
  AppActions,
  "decideGroup" | "keepBest" | "keepAsMarked" | "undoGroupDecision"
>;

/** The last decision as the server saved it; null inside when it was not saved. */
let lastSaved: { id: number; answer: Promise<GroupDecision | null> } | null = null;

function decisionToast(decision: GroupDecision, id: number): UndoToast {
  const deletes = decision.after.filter((row) => row.decision === "delete").length;
  return {
    id,
    kind: decision.source === "keep-best" ? "keep-best" : "group-done",
    groupNumber: decision.groupNumber,
    decision: null,
    affectedCount: deletes,
    // A file marked Skip stays on the disk: it is kept too.
    keptCount: decision.after.length - deletes,
    totalCount: decision.after.length,
    lockedCount: decision.lockedLeft,
    snapshot: [],
    undoing: false,
  };
}

/** A question about a decision the user has replaced must not be answered any more. */
function dropOldQuestion(state: AppStore): void {
  const press = state.execute.lockConflict?.press;
  if (press && standingOf(press) !== "latest") state.execute.lockConflict = null;
}

/** The message on the screen is about the last group decision, and so is its Undo. */
export function isGroupToast(toast: UndoToast | null): boolean {
  return toast?.kind === "keep-best" || toast?.kind === "group-done";
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

export function createGroupDecisionActions(
  set: ImmerSetFn,
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  nextToastId: () => number
): GroupDecisionActions {
  const itemsOf = (groupNumber: number, pressed?: PressedGroup) =>
    onePerFile(
      findGroup(get().manifest.groups, groupNumber, pressed?.filePaths)?.items ?? []
    );

  /** The group is other files than the server has: show the list as it is, say so. */
  async function listHadChanged(manifestPath: string): Promise<GroupDecisionResult> {
    await get().loadManifest(manifestPath);
    // A load that fails puts its own error there.
    if (get().manifest.error === null) {
      set((state) => {
        state.manifest.error = "409 Conflict: group_changed";
      });
    }
    return { ok: false, reason: "group_changed" };
  }

  async function decideGroup(args: DecideGroupArgs): Promise<GroupDecisionResult> {
    const { source, pressed, confirmedLocked = [], lockedLeft = 0 } = args;
    const { path: manifestPath, groups, confirmBelow } = get().manifest;
    // An answer to the lock question is only for the list it was asked in.
    if (
      manifestPath === null ||
      (pressed !== undefined && pressed.manifestPath !== manifestPath)
    ) {
      return { ok: false, reason: "no_list" };
    }
    const group = findGroup(groups, args.groupNumber, pressed?.filePaths);
    const items = onePerFile(group?.items ?? []);
    const filePaths = items.map((row) => row.file_path);
    if (group === undefined || !sameFiles(filePaths, pressed?.filePaths ?? filePaths)) {
      return listHadChanged(manifestPath);
    }
    const groupNumber = group.group_number;

    const wanted: GroupState = {
      deletePaths: [...new Set(args.deletePaths)],
      lockPaths: [...new Set(args.lockPaths)],
    };
    const askAboutLocks = (
      lockedPaths: readonly string[],
      press: Press
    ): GroupDecisionResult => {
      set((state) => {
        state.execute.lockConflict = {
          paths: accumulateConfirmed(confirmedLocked, filePaths, lockedPaths),
          op: "decide-group",
          originalPaths: [...filePaths],
          groupNumber,
          manifestPath,
          decide: {
            deletePaths: [...wanted.deletePaths],
            lockPaths: [...wanted.lockPaths],
            source,
          },
          press,
        };
      });
      return { ok: false, reason: "locked" };
    };
    const unasked = lockedThatWouldChange(items, wanted).filter(
      (path) => !confirmedLocked.includes(path)
    );
    if (unasked.length > 0) return askAboutLocks(unasked, pressOn(manifestPath, filePaths));

    const before = items.map(rowState);
    const after = rowsAfter(items, wanted, confirmedLocked);
    const wasHandled = group.handled ?? false;
    const rowsChange = changedRows(before, after).length > 0;
    if (!rowsChange && wasHandled) {
      // A second press writes nothing, and the Undo of the first one stays. Its
      // message starts again, so there is time to press it.
      set((state) => {
        if (state.groupDecision?.groupNumber !== groupNumber) return;
        if (isGroupToast(state.toast) && state.toast !== null) state.toast.id = nextToastId();
      });
      return { ok: true };
    }

    const wasLeft = !wasHandled && groupNeedsLook(group, confirmBelow ?? "high");
    const id = nextToastId();
    const decision: GroupDecision = {
      id,
      manifestPath,
      groupNumber,
      source,
      before,
      after,
      handledBefore: wasHandled,
      lockedLeft,
      undoing: false,
    };
    // Nothing the user can see changes: nothing to report and nothing to undo.
    const isReported = rowsChange || wasLeft;
    const press = pressOn(manifestPath, filePaths);
    isSent(press);
    const request = listOnScreen.write({
      list: manifestPath,
      change: decideGroupOf(filePaths[0], wanted, confirmedLocked),
      pressed: (state) => {
        state.manifest.error = null;
        dropOldQuestion(state);
        if (!isReported) return;
        state.groupDecision = decision;
        if (source !== "view") state.toast = decisionToast(decision, id);
        else if (isGroupToast(state.toast)) state.toast = null;
      },
      send: async (): Promise<GroupDecision> => {
        const saved = await postDecideGroup({
          manifest_path: manifestPath,
          file_paths: filePaths,
          delete_paths: [...wanted.deletePaths],
          lock_paths: [...wanted.lockPaths],
          confirmed_locked: [...confirmedLocked],
        });
        return {
          ...decision,
          before: saved.before,
          after: saved.after,
          handledBefore: saved.handled_before,
        };
      },
      saved: (saved, all) => setRows(saved.after, { filePaths, value: true })(all),
      done: (state, saved) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = { ...saved, undoing: state.groupDecision.undoing };
      },
    });
    if (isReported) lastSaved = { id, answer: request.catch(() => null) };

    try {
      await request;
      return { ok: true };
    } catch (err) {
      const isOpen = listOnScreen.isOpen(manifestPath);
      set((state) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = null;
        if (isGroupToast(state.toast)) state.toast = null;
      });
      const standing = standingOf(press);
      if (standing === "replaced") return { ok: false, reason: "replaced" };
      const isLocked = err instanceof ApiConflictError && err.code === "locked_paths";
      if (isOpen && isLocked && standing === "latest") {
        // A lock this window had not read yet.
        return askAboutLocks(err.lockedPaths ?? [], press);
      }
      if (isOpen && err instanceof ApiConflictError && err.code === "group_changed") {
        return listHadChanged(manifestPath);
      }
      listOnScreen.report(
        manifestPath,
        wasLeft
          ? `Group ${groupNumber} not saved, still left: ${textOf(err)}`
          : `Group ${groupNumber} not saved: ${textOf(err)}`
      );
      return { ok: false, reason: "failed" };
    }
  }

  return {
    decideGroup,

    async keepBest(groupNumber, opts) {
      const items = itemsOf(groupNumber, opts.pressed);
      const best = keepBestState(items);
      // Ruling Q5: the header button never overrides a lock and never opens a
      // dialog; its message counts the locked files. The menu item asks.
      const left = opts.askAboutLocks ? [] : lockedThatWouldChange(items, best);
      await decideGroup({
        ...withoutLocked(items, best, left),
        groupNumber,
        lockedLeft: left.length,
        source: "keep-best",
        pressed: opts.pressed,
      });
    },

    async keepAsMarked(groupNumber) {
      const marks = asMarkedState(itemsOf(groupNumber));
      await decideGroup({
        ...marks,
        groupNumber,
        source: marks.deletePaths.length > 0 ? "as-marked" : "keep-all",
      });
    },

    async undoGroupDecision(opts = {}) {
      const decision = get().groupDecision;
      const manifestPath = get().manifest.path;
      if (decision === null || decision.undoing || manifestPath !== decision.manifestPath) {
        return { ok: false, reason: "nothing" };
      }
      const { id } = decision;
      const excluded = new Set(opts.excludePaths ?? []);
      const rowsBack = (d: GroupDecision) =>
        changedRows(d.before, d.after).filter((row) => !excluded.has(row.file_path));

      const filePaths = decision.after.map((row) => row.file_path);
      const takeBack = (d: GroupDecision) =>
        setRows(rowsBack(d), { filePaths, value: d.handledBefore });
      /** A newer decision has its own message and its own Undo. */
      const finish = (state: AppStore, isDone: boolean) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = isDone ? null : { ...state.groupDecision, undoing: false };
        if (!isGroupToast(state.toast) || state.toast === null) return;
        if (isDone) state.toast = null;
        else state.toast.undoing = false;
      };

      const confirmed = opts.confirmedLocked ?? [];
      const answer = lastSaved?.id === id ? lastSaved.answer : Promise.resolve(decision);
      let rowPaths: string[] = [];
      const press = pressOn(manifestPath, filePaths);
      isSent(press);
      try {
        const takenBack = await listOnScreen.write({
          list: manifestPath,
          change: takeBack(decision),
          pressed: (state) => {
            state.manifest.error = null;
            if (state.groupDecision !== null) state.groupDecision.undoing = true;
            if (isGroupToast(state.toast) && state.toast !== null) state.toast.undoing = true;
          },
          send: async () => {
            // The decision went out before its Undo, so its answer is here by now.
            const saved = await answer;
            // It was never saved, and its own error is on the screen.
            if (saved === null) return null;
            const rows = rowsBack(saved);
            rowPaths = rows.map((row) => row.file_path);
            await patchDecisions(
              manifestPath,
              rows.map((row) => ({ ...row })),
              {
                confirmedLocked: [...new Set([...locksMadeBy(saved, rows), ...confirmed])],
                handled: { file_paths: filePaths, value: saved.handledBefore },
              }
            );
            return saved;
          },
          saved: (saved, all) => (saved === null ? all : takeBack(saved)(all)),
          done: (state) => finish(state, true),
        });
        return takenBack === null ? { ok: false, reason: "nothing" } : { ok: true };
      } catch (err) {
        // The message stays: without it nothing on the screen could take the
        // decision back.
        set((state) => finish(state, false));
        const standing = standingOf(press);
        if (standing === "replaced") return { ok: false, reason: "replaced" };
        if (
          standing === "latest" &&
          err instanceof ApiConflictError &&
          err.code === "locked_paths" &&
          listOnScreen.isOpen(manifestPath) &&
          // The answer goes to the last decision, and that is another group's by now.
          get().groupDecision?.id === id
        ) {
          const paths = accumulateConfirmed(confirmed, rowPaths, err.lockedPaths ?? []);
          set((state) => {
            state.execute.lockConflict = {
              paths,
              op: "undo",
              originalPaths: rowPaths,
              undoesGroup: true,
              press,
            };
          });
          return { ok: false, reason: "locked" };
        }
        listOnScreen.report(manifestPath, err);
        return { ok: false, reason: "failed" };
      }
    },
  };
}

/**
 * The locks this decision made: Undo takes those back without a question. Any
 * other lock in the way is the user's own, so the server refuses and we ask.
 */
function locksMadeBy(saved: GroupDecision, rows: readonly RowState[]): string[] {
  const lockedAfter = new Set(
    saved.after.filter((row) => row.locked).map((row) => row.file_path)
  );
  return rows
    .filter((row) => !row.locked && lockedAfter.has(row.file_path))
    .map((row) => row.file_path);
}

function sameFiles(a: readonly string[], b: readonly string[]): boolean {
  const paths = new Set(a);
  return a.length === b.length && b.every((path) => paths.has(path));
}
