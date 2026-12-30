// Undo of what was done to many files: a toolbar mark, Set Action, and Skip. The Undo
// of a decision about one group is in groupDecision.ts. Which files an Undo may touch
// is one rule for all of them: lib/undoRows.ts.

import { patchDecisions, patchLocks, postRestore } from "../api/client";
import type { Group, RowState } from "../api/types";
import { undoneToast } from "../lib/bulkApplyToast";
import { lockFiles, setRows } from "../lib/patchGroups";
import {
  restoredBy,
  undoOnItsWay,
  UNTOUCHED,
  type FileChange,
  type MadeOf,
  type Touched,
} from "../lib/undoRows";
import { filesAlone } from "./filesAlone";
import { aboutFiles, stoppedByLock, type Presses } from "./presses";
import { touchedSince } from "./touches";
import type { AppActions, AppStore, UndoToast } from "./types";
import { showUndone } from "./undoneMessage";

type UndoActions = Pick<AppActions, "undoBulk" | "undoSkipNow" | "restoreToReview">;

interface RestoreOpts {
  confirmedLocked?: readonly string[];
  /** Files that he has left out, by his answer to the question about locks. */
  leftForLock?: readonly string[];
}

const UNDO = "Undo not saved";
const pathOf = (row: RowState) => row.file_path;

function madeOf({ kind, decision }: UndoToast): MadeOf {
  if (kind === "skip-now") return "gone";
  if (kind === "bulk-lock" || kind === "bulk-unlock") return { locked: kind === "bulk-lock" };
  return { decision: decision ?? "", locked: false };
}

const changesOf = (toast: UndoToast): FileChange[] =>
  toast.snapshot.map(({ made, ...before }) => ({
    before,
    after: made === undefined ? madeOf(toast) : { decision: made, locked: false },
  }));

/** A clip that a Skip has freed: it stayed in the review, unless the prune took it out. */
const freedClip = (before: RowState, isPruned: boolean): FileChange => ({
  before,
  after: isPruned ? "gone" : { decision: "", locked: false },
  mayBeHidden: true,
});

const touchedAfter = (list: string, undoId: number | undefined): Touched =>
  undoId === undefined ? UNTOUCHED : touchedSince(list, undoId);

const isUndoneBulk = ({ kind }: UndoToast) => kind.startsWith("bulk-");

export function createUndoActions(
  get: () => AppStore,
  presses: Presses,
  nextToastId: () => number
): UndoActions {
  /** What the prune after this Skip took along so far: it can still be on its way. */
  const prunedAfter = (undoId: number | undefined): RowState[] => {
    const last = get().execute.prunedAfterSkip;
    return last !== null && last.toastId === undoId ? last.rows : [];
  };

  /**
   * Skipped files come back, and those that the prune after the Skip took along. The
   * clips that the Skip had freed get their delete mark back.
   * @param undoId the message of the Skip
   * @param freed the clips among `changes` that the Skip had freed
   */
  async function bringBack(
    undoId: number | undefined,
    changes: () => FileChange[],
    freed: ReadonlySet<string>,
    isMine: (toast: UndoToast) => boolean,
    { confirmedLocked = [], leftForLock = [] }: RestoreOpts = {}
  ): Promise<void> {
    const list = get().manifest.path;
    if (list === null) return;
    const undo = undoOnItsWay(
      changes,
      () => touchedAfter(list, undoId),
      () => get().manifest.groups,
      new Set(leftForLock)
    );
    const setUndoing = (undoing: boolean) => (state: AppStore) => {
      if (state.toast !== null && isMine(state.toast)) state.toast.undoing = undoing;
    };
    // A Skip and a prune write outcome='ignored' and clear a confirmed lock, so
    // resetting both on the same rows is the whole reversal (#909, #1007).
    const relock = () => undo.sent().rows.filter((row) => row.locked).map(pathOf);
    await presses.send({
      list,
      files: changes().map(({ before }) => before.file_path),
      name: () => UNDO,
      isUndo: true,
      mustKnow: true,
      // #981 — a locked dismissed row is gated like every other locked action.
      ask: (refusal) =>
        presses.ask({
          ...aboutFiles(
            list,
            undo.sent().rows.map(pathOf),
            refusal.lockedPaths ?? [],
            confirmedLocked
          ),
          op: "restore",
          notSaved: stoppedByLock(UNDO),
          relock: relock(),
          ...(freed.size > 0 ? { freed: [...freed] } : {}),
          ...(undo.sent().freed ? { clipPaths: undo.sent().freed } : {}),
          undoId,
        }),
      // The message stays up: it is the only way back.
      failed: setUndoing(false),
      pressed: setUndoing(true),
      send: async (now) => {
        const { rows, unmark, freed: also } = undo.send(now);
        if (rows.length === 0) return null;
        const pruned = new Set(prunedAfter(undoId).map(pathOf));
        const isInReview = (path: string) =>
          also?.includes(path) === true || (freed.has(path) && !pruned.has(path));
        const unmarked = [...(unmark ?? []), ...(also ?? [])];
        const mark = rows
          .map(pathOf)
          .filter((path) => freed.has(path) && !unmarked.includes(path));
        return postRestore({
          manifest_path: list,
          file_paths: rows.map(pathOf).filter((path) => !isInReview(path)),
          ...(confirmedLocked.length > 0 ? { confirmed_locked: [...confirmedLocked] } : {}),
          relock: relock(),
          ...(unmarked.length > 0 ? { unmark: unmarked } : {}),
          ...(mark.length > 0 ? { mark } : {}),
        });
      },
      saved: (answer) => (answer === null ? (groups) => groups : answer.groups),
      done: (state, answer) => {
        if (state.toast === null || !isMine(state.toast)) return;
        const { left } = undo.sent();
        const wanted = restoredBy(undo.sent());
        const restored = Math.min(answer?.restored ?? 0, wanted);
        const others = wanted + left.length - restored;
        const said = undoneToast(nextToastId, { restored, left: others });
        showUndone(state, said, undo.sent().rows.map(pathOf), nextToastId);
      },
    });
  }

  return {
    async undoBulk(opts = {}) {
      const { toast, manifest } = get();
      const list = manifest.path;
      if (toast === null || toast.undoing || list === null || !isUndoneBulk(toast)) return;
      // "Unlocked only" leaves its excluded rows exactly as they are.
      const excluded = new Set(opts.excludePaths ?? []);
      const changes = changesOf(toast).filter(({ before }) => !excluded.has(before.file_path));
      if (changes.length === 0) return get().dismissToast();

      const isLockOnly = toast.kind !== "bulk-decision";
      const alone = filesAlone(() => get().manifest);
      const undo = undoOnItsWay(
        () => alone.in(changes),
        () => touchedAfter(list, toast.id),
        () => get().manifest.groups,
        excluded
      );
      // The Undo of a lock has no opinion on the marks, and sends none.
      const wasLocked = toast.kind === "bulk-unlock";
      const change = (groups: Group[]) => {
        const { rows } = undo.of(groups);
        return (isLockOnly ? lockFiles(rows.map(pathOf), wasLocked) : setRows(rows))(groups);
      };
      const finish = (state: AppStore) => {
        if (state.toast?.id !== toast.id) return;
        const { left } = undo.sent();
        const restored = restoredBy(undo.sent());
        const counts = { restored, left: left.length, named: toast.affectedCount };
        const said = undoneToast(nextToastId, counts);
        showUndone(state, said, undo.sent().rows.map(pathOf), nextToastId);
      };
      // A7 (#999): ONE PATCH. Each row carries its prior decision and prior lock.
      // A row locked since answers 409 and nothing is written, unless the dialog
      // confirmed it.
      const confirmedLocked = opts.confirmedLocked ?? [];
      await presses.send({
        list,
        files: undo.paths(),
        name: () => UNDO,
        isUndo: true,
        isMark: !isLockOnly,
        mustKnow: true,
        sets: () => (isLockOnly ? [] : undo.paths()),
        // A lock set after the message: ask, and keep the message.
        ask: (refusal) =>
          get().toast?.id === toast.id &&
          presses.ask({
            ...aboutFiles(list, undo.paths(), refusal.lockedPaths ?? [], opts.confirmedLocked),
            op: "undo",
            undoId: toast.id,
            notSaved: stoppedByLock(UNDO),
          }),
        // Leave the message up on failure: without it there is no way left to
        // take back what the user asked to take back.
        failed: (state) => {
          if (state.toast?.id === toast.id) state.toast.undoing = false;
        },
        change,
        pressed: (state) => {
          if (state.toast !== null) state.toast.undoing = true;
        },
        readsFirst: (groups) => alone.read(list, groups, undo.paths()),
        send: async (groups) => {
          const { rows } = undo.send(alone.withThem(groups));
          if (rows.length === 0) return;
          if (isLockOnly) {
            const locks = rows.map((row) => ({ file_path: row.file_path, locked: wasLocked }));
            await patchLocks(list, locks);
            return;
          }
          await patchDecisions(list, rows.map((row) => ({ ...row })), { confirmedLocked });
        },
        saved: () => change,
        done: finish,
        landed: finish,
      });
    },

    async undoSkipNow() {
      const toast = get().toast;
      if (toast === null || toast.kind !== "skip-now" || toast.undoing) return;
      const clips = toast.snapshot.filter((row) => row.made !== undefined);
      const freed = new Set(clips.map(pathOf));
      const skipped = changesOf({ ...toast, snapshot: toast.snapshot.filter((row) => !freed.has(row.file_path)) });
      // Read when it is sent: the prune can still be on its way at the press.
      const changes = (): FileChange[] => {
        const pruned = prunedAfter(toast.id);
        const isPruned = (path: string) => pruned.some((row) => row.file_path === path);
        const others = pruned.filter((row) => !freed.has(row.file_path));
        return [
          ...skipped,
          ...others.map((before): FileChange => ({ before, after: "gone" })),
          ...clips.map(({ file_path, decision, locked }) =>
            freedClip({ file_path, decision, locked }, isPruned(file_path))
          ),
        ];
      };
      await bringBack(toast.id, changes, freed, ({ id }) => id === toast.id);
    },

    async restoreToReview(paths, opts = {}) {
      const { confirmedLocked = [], relock = [], freed = [], undoId, leftForLock } = opts;
      // The dialog said a row it named comes back unlocked.
      const isRelocked = (path: string) =>
        relock.includes(path) && !confirmedLocked.includes(path);
      const change = (path: string): FileChange => {
        const row = { file_path: path, locked: isRelocked(path) };
        if (!freed.includes(path)) return { before: { ...row, decision: "" }, after: "gone" };
        const isPruned = prunedAfter(undoId).some((one) => one.file_path === path);
        return freedClip({ ...row, decision: "delete" }, isPruned);
      };
      await bringBack(
        undoId,
        () => paths.map(change),
        new Set(freed),
        ({ kind }) => kind === "skip-now",
        { confirmedLocked, leftForLock }
      );
    },
  };
}
