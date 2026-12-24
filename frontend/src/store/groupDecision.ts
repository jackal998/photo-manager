// Deciding a whole group: Keep best, Keep all, Done as marked, and their Undo.
//
// The window shows a decision at once and saves it in the background, so a quick
// user never waits. Three rules keep what is shown and what is saved the same:
//   * requests go out one after the other (store/writeQueue.ts);
//   * the server's answer is the truth, for the rows and for what Undo restores;
//   * when a request fails, the group goes back to what the server last said.

import { ApiConflictError, decideGroup as postDecideGroup, patchDecisions } from "../api/client";
import type { Group, RowState } from "../api/types";
import { accumulateConfirmed } from "../lib/confirmedLocks";
import {
  asMarkedState,
  changedRows,
  keepBestState,
  lockedThatWouldChange,
  mergeRows,
  onePerFile,
  rowsAfter,
  rowState,
  sameRow,
  withoutLocked,
  type GroupState,
} from "../lib/groupState";
import { groupNeedsLook } from "../lib/needsLook";
import type {
  AppActions,
  AppStore,
  DecideGroupArgs,
  GroupDecision,
  GroupDecisionResult,
  ImmerSetFn,
  UndoToast,
} from "./types";
import { inOrder } from "./writeQueue";

type GroupDecisionActions = Pick<
  AppActions,
  "decideGroup" | "keepBest" | "keepAsMarked" | "undoGroupDecision"
>;

// ---------------------------------------------------------------------------
// What the server last said about a group with requests on their way
// ---------------------------------------------------------------------------

interface Known {
  rows: readonly RowState[];
  handled: boolean;
}

interface OnTheirWay extends Known {
  waiting: number;
  /** What the newest of the requests asks for: the window shows this. */
  asked: Known;
}

const known = new Map<string, OnTheirWay>();

function requestStarts(key: string, now: Known, asked: Known): void {
  const entry = known.get(key) ?? { ...now, waiting: 0 };
  known.set(key, { ...entry, asked, waiting: entry.waiting + 1 });
}

/**
 * `groups` as the server answered another write, with the group decisions it had
 * not seen yet. Without this a decision made while, say, a Skip was on its way
 * would be gone from the screen although it is saved a moment later.
 */
export function withDecisionsOnTheirWay(manifestPath: string, groups: Group[]): Group[] {
  const asked = new Map<string, Known>();
  for (const [key, entry] of known) {
    if (!key.startsWith(`${manifestPath}\n`)) continue;
    for (const row of entry.asked.rows) asked.set(row.file_path, entry.asked);
  }
  if (asked.size === 0) return groups;
  return groups.map((group) => {
    const decided = asked.get(group.items[0]?.file_path);
    if (decided === undefined) return group;
    const rows = new Map(decided.rows.map((row) => [row.file_path, row]));
    return {
      ...group,
      handled: decided.handled,
      items: group.items.map((item) => {
        const row = rows.get(item.file_path);
        return row === undefined
          ? item
          : { ...item, user_decision: row.decision, is_locked: row.locked };
      }),
    };
  });
}

/**
 * @param answer  What the request saved; null when it saved nothing.
 * @returns what to show now, or null while a later request for this group is on
 *          its way: the window already shows what that one asks for.
 */
function requestEnds(key: string, answer: Known | null): Known | null {
  const entry = known.get(key);
  if (entry === undefined) return answer;
  const truth: Known =
    answer === null
      ? { rows: entry.rows, handled: entry.handled }
      : { rows: mergeRows(entry.rows, answer.rows), handled: answer.handled };
  if (entry.waiting > 1) {
    known.set(key, { ...entry, ...truth, waiting: entry.waiting - 1 });
    return null;
  }
  known.delete(key);
  return truth;
}

/** The last decision as the server saved it; null inside when it was not saved. */
let lastSaved: { id: number; answer: Promise<GroupDecision | null> } | null = null;

// ---------------------------------------------------------------------------
// Showing a group
// ---------------------------------------------------------------------------

function groupIndexOf(groups: readonly Group[], filePath: string): number {
  return groups.findIndex((group) =>
    group.items.some((row) => row.file_path === filePath)
  );
}

/**
 * Put rows and `handled` into the list. With `expected`, a row that shows
 * something else by now is left alone: the user changed it in the meantime.
 */
function showGroup(state: AppStore, shown: Known, expected?: readonly RowState[]): void {
  if (shown.rows.length === 0) return;
  const index = groupIndexOf(state.manifest.groups, shown.rows[0].file_path);
  if (index < 0) return;
  const group = state.manifest.groups[index];
  const rows = new Map(shown.rows.map((row) => [row.file_path, row]));
  const expectedRows = new Map(expected?.map((row) => [row.file_path, row]));
  for (const item of group.items) {
    const row = rows.get(item.file_path);
    if (row === undefined) continue;
    if (expected !== undefined) {
      const before = expectedRows.get(item.file_path);
      if (before === undefined || !sameRow(before, rowState(item))) continue;
    }
    item.user_decision = row.decision;
    item.is_locked = row.locked;
  }
  group.handled = shown.handled;
}

function decisionToast(decision: GroupDecision, id: number): UndoToast {
  const count = (value: string) =>
    decision.after.filter((row) => row.decision === value).length;
  return {
    id,
    kind: decision.source === "keep-best" ? "keep-best" : "group-done",
    groupNumber: decision.groupNumber,
    decision: null,
    affectedCount: count("delete"),
    keptCount: count(""),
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
  nextToastId: () => number
): GroupDecisionActions {
  const itemsOf = (groupNumber: number) =>
    onePerFile(
      get().manifest.groups.find((g) => g.group_number === groupNumber)?.items ?? []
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
    const { groupNumber, source, pressed, confirmedLocked = [], lockedLeft = 0 } = args;
    const { path: manifestPath, groups, confirmBelow } = get().manifest;
    // An answer to the lock question is only for the list it was asked in.
    if (
      manifestPath === null ||
      (pressed !== undefined && pressed.manifestPath !== manifestPath)
    ) {
      return { ok: false, reason: "no_list" };
    }
    const group = groups.find((g) => g.group_number === groupNumber);
    const items = onePerFile(group?.items ?? []);
    const filePaths = items.map((row) => row.file_path);
    if (group === undefined || !sameFiles(filePaths, pressed?.filePaths ?? filePaths)) {
      return listHadChanged(manifestPath);
    }

    const wanted: GroupState = {
      deletePaths: [...new Set(args.deletePaths)],
      lockPaths: [...new Set(args.lockPaths)],
    };
    const askAboutLocks = (lockedPaths: readonly string[]): GroupDecisionResult => {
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
        };
      });
      return { ok: false, reason: "locked" };
    };
    const unasked = lockedThatWouldChange(items, wanted).filter(
      (path) => !confirmedLocked.includes(path)
    );
    if (unasked.length > 0) return askAboutLocks(unasked);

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
    const key = knownKey(manifestPath, filePaths);
    requestStarts(
      key,
      { rows: before, handled: wasHandled },
      { rows: after, handled: true }
    );
    set((state) => {
      state.manifest.error = null;
      showGroup(state, { rows: after, handled: true });
      if (!isReported) return;
      state.groupDecision = decision;
      if (source !== "view") state.toast = decisionToast(decision, id);
      else if (isGroupToast(state.toast)) state.toast = null;
    });

    const request = inOrder(manifestPath, () =>
      postDecideGroup({
        manifest_path: manifestPath,
        file_paths: filePaths,
        delete_paths: [...wanted.deletePaths],
        lock_paths: [...wanted.lockPaths],
        confirmed_locked: [...confirmedLocked],
      })
    );
    const answer = request.then(
      (saved): GroupDecision => ({
        ...decision,
        before: saved.before,
        after: saved.after,
        handledBefore: saved.handled_before,
      })
    );
    if (isReported) lastSaved = { id, answer: answer.catch(() => null) };

    try {
      const saved = await answer;
      const truth = requestEnds(key, { rows: saved.after, handled: true });
      set((state) => {
        if (state.manifest.path !== manifestPath) return;
        if (truth !== null) showGroup(state, truth, after);
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = { ...saved, undoing: state.groupDecision.undoing };
      });
      return { ok: true };
    } catch (err) {
      const truth = requestEnds(key, null);
      // Another list opened meanwhile: this answer is not about it.
      if (get().manifest.path !== manifestPath) return { ok: false, reason: "failed" };
      set((state) => {
        if (truth !== null) showGroup(state, truth, after);
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = null;
        if (isGroupToast(state.toast)) state.toast = null;
      });
      if (err instanceof ApiConflictError && err.code === "locked_paths") {
        // A lock this window had not read yet.
        return askAboutLocks(err.lockedPaths ?? []);
      }
      if (err instanceof ApiConflictError && err.code === "group_changed") {
        return listHadChanged(manifestPath);
      }
      const raw = err instanceof Error ? err.message : String(err);
      set((state) => {
        state.manifest.error = wasLeft
          ? `Group ${groupNumber} not saved, still left: ${raw}`
          : `Group ${groupNumber} not saved: ${raw}`;
      });
      return { ok: false, reason: "failed" };
    }
  }

  return {
    decideGroup,

    async keepBest(groupNumber, opts) {
      const items = itemsOf(groupNumber);
      const best = keepBestState(items);
      // Ruling Q5: the header button never overrides a lock and never opens a
      // dialog; its message counts the locked files. The menu item asks.
      const left = opts.askAboutLocks ? [] : lockedThatWouldChange(items, best);
      await decideGroup({
        ...withoutLocked(items, best, left),
        groupNumber,
        lockedLeft: left.length,
        source: "keep-best",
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
      const key = knownKey(manifestPath, filePaths);
      const { groups } = get().manifest;
      const group = groups[groupIndexOf(groups, filePaths[0])];
      const now: Known = {
        rows: onePerFile(group?.items ?? []).map(rowState),
        handled: group?.handled ?? false,
      };
      const shown = mergeRows(now.rows, rowsBack(decision));
      const asked: Known = { rows: shown, handled: decision.handledBefore };
      requestStarts(key, now, asked);
      set((state) => {
        state.manifest.error = null;
        showGroup(state, asked);
        if (state.groupDecision !== null) state.groupDecision.undoing = true;
        if (isGroupToast(state.toast) && state.toast !== null) state.toast.undoing = true;
      });

      const finish = (saved: Known | null, isDone: boolean) => {
        const truth = requestEnds(key, saved);
        set((state) => {
          if (state.manifest.path !== manifestPath) return;
          if (truth !== null) showGroup(state, truth, shown);
          // A newer decision has its own message and its own Undo.
          if (state.groupDecision?.id !== id) return;
          state.groupDecision = isDone ? null : { ...state.groupDecision, undoing: false };
          if (!isGroupToast(state.toast) || state.toast === null) return;
          if (isDone) state.toast = null;
          else state.toast.undoing = false;
        });
      };

      const confirmed = opts.confirmedLocked ?? [];
      const answer = lastSaved?.id === id ? lastSaved.answer : Promise.resolve(decision);
      let rowPaths: string[] = [];
      return inOrder(manifestPath, async (): Promise<GroupDecisionResult> => {
        // The decision went out before its Undo, so its answer is here by now.
        const saved = await answer;
        if (saved === null) {
          // It was never saved, and its own error is on the screen.
          finish(null, true);
          return { ok: false, reason: "nothing" };
        }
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
        finish({ rows, handled: saved.handledBefore }, true);
        return { ok: true };
      }).catch((err: unknown): GroupDecisionResult => {
        // The message stays: without it nothing on the screen could take the
        // decision back.
        finish(null, false);
        if (get().manifest.path !== manifestPath) return { ok: false, reason: "failed" };
        if (err instanceof ApiConflictError && err.code === "locked_paths") {
          const paths = accumulateConfirmed(confirmed, rowPaths, err.lockedPaths ?? []);
          set((state) => {
            state.execute.lockConflict = {
              paths,
              op: "undo",
              originalPaths: rowPaths,
              undoesGroup: true,
            };
          });
          return { ok: false, reason: "locked" };
        }
        set((state) => {
          state.manifest.error = err instanceof Error ? err.message : String(err);
        });
        return { ok: false, reason: "failed" };
      });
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

function knownKey(manifestPath: string, filePaths: readonly string[]): string {
  return `${manifestPath}\n${filePaths[0]}`;
}

function sameFiles(a: readonly string[], b: readonly string[]): boolean {
  const paths = new Set(a);
  return a.length === b.length && b.every((path) => paths.has(path));
}
