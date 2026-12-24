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
import type { ListOnScreen } from "./listOnScreen";
import { isLockRefusal, lookAt, stoppedByLock, type Outcome, type Presses } from "./presses";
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

/** The last decision as the server saved it; null inside while it is not saved. */
let lastSent: { id: number; saved: GroupDecision | null } | null = null;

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
  presses: Presses,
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

  /** "It still needs your look" is only true while no decision holds. */
  function notSavedName(groupNumber: number, filePaths: readonly string[], wasLeft: boolean) {
    const { groups, confirmBelow } = get().manifest;
    const now = findGroup(groups, groupNumber, filePaths);
    const isLeft =
      now === undefined
        ? wasLeft
        : !now.handled && groupNeedsLook(now, confirmBelow ?? "high");
    return `Group ${now?.group_number ?? groupNumber} not saved${isLeft ? ", still left" : ""}`;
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
    const askAboutLocks = (lockedPaths: readonly string[]) =>
      presses.ask({
        paths: accumulateConfirmed(confirmedLocked, filePaths, lockedPaths),
        op: "decide-group",
        manifestPath,
        notSaved: stoppedByLock(`Group ${groupNumber} not saved`),
        originalPaths: [...filePaths],
        groupNumber,
        decide: {
          deletePaths: [...wanted.deletePaths],
          lockPaths: [...wanted.lockPaths],
          source,
        },
      });
    const unasked = lockedThatWouldChange(items, wanted).filter(
      (path) => !confirmedLocked.includes(path)
    );
    if (unasked.length > 0) {
      askAboutLocks(unasked);
      return { ok: false, reason: "locked" };
    }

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
    const shownAs = new Map(after.map((row) => [row.file_path, row.decision]));
    const sent: NonNullable<typeof lastSent> = { id, saved: null };
    if (isReported) lastSent = sent;
    const outcome = await presses.send<GroupDecision>({
      list: manifestPath,
      files: filePaths,
      name: () => notSavedName(groupNumber, filePaths, wasLeft),
      // With the answer: the files that are now as the window showed them.
      sets: (saved = decision) => [
        ...saved.after.filter((row) => shownAs.get(row.file_path) === row.decision).map(pathOf),
        lookAt(filePaths),
      ],
      ask: (refusal) => askAboutLocks(refusal.lockedPaths ?? []),
      failed: (state) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = null;
        if (isGroupToast(state.toast)) state.toast = null;
      },
      change: decideGroupOf(filePaths[0], wanted, confirmedLocked),
      pressed: (state) => {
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
        sent.saved = {
          ...decision,
          before: withoutUnseenDeletes(saved.before, before),
          after: saved.after,
          handledBefore: saved.handled_before,
        };
        return sent.saved;
      },
      saved: (saved, all) => setRows(saved.after, { filePaths, value: true })(all),
      done: (state, saved) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = { ...saved, undoing: state.groupDecision.undoing };
      },
    });
    if (
      outcome.is === "failed" &&
      outcome.error instanceof ApiConflictError &&
      outcome.error.code === "group_changed" &&
      listOnScreen.isOpen(manifestPath)
    ) {
      return listHadChanged(manifestPath);
    }
    return resultOf(outcome);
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
      const sent = lastSent?.id === id ? lastSent : { saved: decision };
      const outcome = await presses.send<GroupDecision | null>({
        list: manifestPath,
        files: filePaths,
        name: () => "Undo not saved",
        sets: (saved = decision) =>
          saved === null ? [] : [...rowsBack(saved).map(pathOf), lookAt(filePaths)],
        ask: (refusal) => {
          if (get().groupDecision?.id !== id) return false;
          const rowPaths = rowsBack(sent.saved ?? decision).map(pathOf);
          return presses.ask({
            paths: accumulateConfirmed(confirmed, rowPaths, refusal.lockedPaths ?? []),
            op: "undo",
            manifestPath,
            notSaved: stoppedByLock("Undo not saved"),
            originalPaths: rowPaths,
            undoId: id,
            undoesGroup: true,
          });
        },
        // The message stays: without it nothing on the screen could take the
        // decision back.
        failed: (state) => finish(state, false),
        change: takeBack(decision),
        pressed: (state) => {
          if (state.groupDecision !== null) state.groupDecision.undoing = true;
          if (isGroupToast(state.toast) && state.toast !== null) state.toast.undoing = true;
        },
        send: async () => {
          // The decision went out before its Undo, so its answer is here by now.
          const { saved } = sent;
          // It was never saved, and that is told.
          if (saved === null) return null;
          const rows = rowsBack(saved);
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
      if (outcome.is === "saved" && sent.saved === null) return { ok: false, reason: "nothing" };
      return resultOf(outcome);
    },
  };
}

const pathOf = (row: RowState) => row.file_path;

function resultOf(outcome: Outcome): GroupDecisionResult {
  if (outcome.is === "saved") return { ok: true };
  if (outcome.is === "failed") {
    const { error, isLast } = outcome;
    return { ok: false, reason: "failed", isLast, isLocked: isLockRefusal(error) };
  }
  return { ok: false, reason: outcome.is === "asked" ? "locked" : "replaced" };
}

/**
 * What Undo brings back. The clearing of a delete mark can have failed just before
 * the decision; the user has seen the file without it, so it must not come back.
 */
function withoutUnseenDeletes(saved: RowState[], seen: readonly RowState[]): RowState[] {
  const seenAs = new Map(seen.map((row) => [row.file_path, row.decision]));
  return saved.map((row) =>
    row.decision === "delete"
      ? { ...row, decision: seenAs.get(row.file_path) ?? row.decision }
      : row
  );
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
