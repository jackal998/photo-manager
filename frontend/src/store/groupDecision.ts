// Deciding a whole group: Keep best, Keep all, Done as marked, and their Undo.
//
// The window shows a decision at once and saves it in the background, so a quick
// user never waits; store/listOnScreen.ts keeps the two the same. The server's
// answer is the truth, for the rows and for what Undo restores.

import { ApiConflictError, decideGroup as postDecideGroup, patchDecisions } from "../api/client";
import type { Group, RowState } from "../api/types";
import { filesNotSaved } from "../lib/apiErrorText";
import { undoneToast } from "../lib/bulkApplyToast";
import {
  asMarkedState,
  changedRows,
  findGroup,
  keepBestState,
  lockedThatWouldChange,
  onePerFile,
  rowsAfter,
  rowState,
  type GroupState,
} from "../lib/groupState";
import {
  clipsMarkedAlone,
  withClips,
  withLockedLeft,
  withoutFreedClips,
} from "../lib/clipsInList";
import { groupLook, groupNeedsLook } from "../lib/needsLook";
import { decideGroupOf, setRows } from "../lib/patchGroups";
import {
  rowsOf,
  restoredBy,
  undoOf,
  undoOnItsWay,
  withoutUnseenDeletes,
  type FileChange,
} from "../lib/undoRows";
import type { ListOnScreen } from "./listOnScreen";
import { lookAt } from "./pressInList";
import {
  aboutFiles,
  isLockRefusal,
  stoppedByLock,
  type Outcome,
  type Presses,
} from "./presses";
import { touch, touchedSince } from "./touches";
import type {
  AppActions,
  AppStore,
  DecideGroupArgs,
  GroupDecision,
  GroupDecisionResult,
  GroupUndo,
  ImmerSetFn,
  PressedGroup,
  UndoToast,
} from "./types";

type GroupDecisionActions = Pick<
  AppActions,
  "decideGroup" | "keepBest" | "readSuggestions" | "keepAsMarked" | "keepAllUnmarked" | "undoGroupDecision"
>;

/** lib/apiErrorText.ts turns these into words. */
const NO_SUGGESTION = "409 Conflict: suggestion_not_known";
const NONE_KEPT = "409 Conflict: none_kept";
const NONE_KEPT_FOR_LOCK = "409 Conflict: none_kept_for_lock";

const areAllDelete = (rows: readonly RowState[]) =>
  rows.every((row) => row.decision === "delete");

/**
 * The last decision as the server saved it; `saved` is null while it is not saved.
 * `lost`: why its answer never came, while nobody knows whether it was saved.
 */
let lastSent: { id: number; saved: GroupDecision | null; lost: unknown } | null = null;

function decisionToast(decision: GroupDecision, id: number): UndoToast {
  const deletes = decision.after.filter((row) => row.decision === "delete").length;
  const deletesBefore = decision.before.filter((row) => row.decision === "delete").length;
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
    unmarkedCount: deletes === 0 ? deletesBefore : 0,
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
  function notSavedName(
    groupNumber: number,
    filePaths: readonly string[],
    wasLeft: boolean,
    groups: readonly Group[] = get().manifest.groups
  ) {
    const { confirmBelow } = get().manifest;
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
        ...aboutFiles(manifestPath, filePaths, lockedPaths, confirmedLocked),
        op: "decide-group",
        notSaved: stoppedByLock(`Group ${groupNumber} not saved`),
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
    // Keep best always keeps a file. But one that is left alone for its lock can be marked
    // for delete, and without a suggestion the only file kept can be the clip of a photo
    // that goes. Then no file would stay, and nobody has asked for that.
    const keepsOne = source === "keep-best" || lockedLeft > 0;
    if (keepsOne && areAllDelete(after) && !areAllDelete(before)) {
      const name = notSavedName(groupNumber, filePaths, true);
      const isLocked = lockedLeft > 0;
      const error = new Error(isLocked ? NONE_KEPT_FOR_LOCK : NONE_KEPT);
      presses.cannot({ list: manifestPath, files: filePaths, name, error });
      return { ok: false, reason: "failed", isLast: true, isLocked };
    }
    const wasHandled = group.handled ?? false;
    const rowsChange = changedRows(before, after).length > 0;
    if (!rowsChange && wasHandled) {
      // A second press writes nothing, and the Undo of the first one stays. Its
      // message starts again, so there is time to press it.
      decidedAgain(get(), groupNumber, filePaths);
      presses.alreadySo(manifestPath);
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
      opens: wasHandled ? [] : filePaths,
      lockedLeft,
      undoing: false,
    };
    // Nothing the user can see changes: nothing to report and nothing to undo.
    const isReported =
      rowsChange || (!wasHandled && groupLook(group, confirmBelow ?? "high") !== "none");
    const shownAs = new Map(after.map((row) => [row.file_path, row.decision]));
    const endsLocked = ({ file_path }: RowState) =>
      after.some((row) => row.file_path === file_path && row.locked);
    const sent: NonNullable<typeof lastSent> = { id, saved: null, lost: null };
    if (isReported) lastSent = sent;
    let [had, hadHandled] = [before, wasHandled];
    const outcome = await presses.send<GroupDecision>({
      list: manifestPath,
      files: filePaths,
      undoId: id,
      isDecision: true,
      name: (now) => notSavedName(groupNumber, filePaths, wasLeft, now),
      // With the answer: the files that are now as the window showed them. When its
      // Undo is on its way, only what that one will bring back as shown.
      sets: (saved = decision) => {
        const { groupDecision } = get();
        const isUndoing = groupDecision?.id === id && groupDecision.undoing;
        const set = saved.after.filter((row) => shownAs.get(row.file_path) === row.decision);
        const all = [...set.map(pathOf), lookAt(filePaths)];
        return isUndoing ? withoutLost(all, decision, saved) : all;
      },
      ask: (refusal) => askAboutLocks(refusal.lockedPaths ?? []),
      failed: (state) => {
        sent.lost = null;
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = null;
        if (isGroupToast(state.toast)) state.toast = null;
      },
      // Its Undo stays offered, for what the list had when it was sent.
      landed: (state) => {
        sent.saved = {
          ...decision,
          before: withoutUnseenDeletes(had, before),
          handledBefore: wasHandled && hadHandled,
          opens: wasHandled && hadHandled ? [] : filePaths,
        };
        sent.lost = null;
        if (state.groupDecision?.id !== id) return;
        const { groupNumber: number, undoing } = state.groupDecision;
        state.groupDecision = { ...sent.saved, groupNumber: number, undoing };
      },
      change: decideGroupOf(filePaths[0], wanted, confirmedLocked),
      mustKnow: clipsMarkedAlone(items, wanted.deletePaths).length > 0,
      pressed: (state) => {
        if (!isReported) return;
        state.groupDecision = decision;
        if (source !== "view") state.toast = decisionToast(decision, id);
        else if (isGroupToast(state.toast)) state.toast = null;
      },
      send: async (now, undoTo, isKnown): Promise<GroupDecision> => {
        [had, hadHandled] = [rowsOf(undoTo, filePaths), groupOf(now, filePaths)?.handled === true];
        // A lock that may have been there before is not one that this decision has set.
        if (!isKnown) had = had.map((row) => ({ ...row, locked: row.locked || endsLocked(row) }));
        const rowsNow = groupOf(now, filePaths)?.items ?? [];
        const saved = await postDecideGroup({
          manifest_path: manifestPath,
          file_paths: filePaths,
          delete_paths: withoutFreedClips(items, rowsNow, wanted.deletePaths),
          lock_paths: [...wanted.lockPaths],
          confirmed_locked: [...confirmedLocked],
        }).catch((error: unknown) => {
          if (!(error instanceof ApiConflictError)) sent.lost = error;
          throw error;
        });
        // The window had not shown it handled: then its Undo opens it again.
        const handledBefore = saved.handled_before && wasHandled;
        sent.saved = {
          ...decision,
          before: withoutUnseenDeletes(saved.before, before),
          after: saved.after,
          handledBefore,
          // A part of the group that was answered by itself stays answered.
          opens: handledBefore || !saved.handled_before ? saved.opened_by_undo : filePaths,
        };
        return sent.saved;
      },
      saved: ({ after: rows }) => setRows(rows, { filePaths, value: true }),
      done: (state, saved) => {
        if (state.groupDecision?.id !== id) return;
        // Another way of grouping can have given the group another number meanwhile.
        const { groupNumber: number, undoing } = state.groupDecision;
        state.groupDecision = { ...saved, groupNumber: number, undoing };
        const isMarked = new Set(saved.after.filter(isDelete).map(pathOf));
        const freed = decision.after.filter((row) => isDelete(row) && !isMarked.has(row.file_path));
        if (freed.length > 0) state.manifest.error ??= filesNotSaved(freed.length);
      },
    });
    if (
      outcome.is === "failed" &&
      outcome.error instanceof ApiConflictError &&
      outcome.error.code === "group_changed" &&
      listOnScreen.isOpen(manifestPath)
    ) {
      // It is told as not saved. A load would take that away, and what else is told.
      await listOnScreen.reread(manifestPath);
      return { ok: false, reason: "group_changed" };
    }
    return resultOf(outcome);
  }

  return {
    decideGroup,

    async keepBest(groupNumber, opts) {
      const { groups, path } = get().manifest;
      const isThisList = opts.pressed === undefined || opts.pressed.manifestPath === path;
      const group = findGroup(groups, groupNumber, opts.pressed?.filePaths);
      if (path !== null && isThisList && group?.isSuggestionOld === true) {
        const files = onePerFile(group.items).map((row) => row.file_path);
        presses.cannot({
          list: path,
          files,
          name: notSavedName(group.group_number, files, true),
          error: new Error(NO_SUGGESTION),
        });
        await listOnScreen.reread(path);
        return;
      }
      const items = itemsOf(groupNumber, opts.pressed);
      const best = withClips(items, keepBestState(items));
      // Ruling Q5: the header button never overrides a lock and never opens a
      // dialog; its message counts the locked files. The menu item asks.
      const left = opts.askAboutLocks ? [] : lockedThatWouldChange(items, best);
      await decideGroup({
        ...withLockedLeft(items, best, left),
        groupNumber,
        lockedLeft: left.length,
        source: "keep-best",
        pressed: opts.pressed,
      });
    },

    async readSuggestions() {
      const { path } = get().manifest;
      if (path !== null) await listOnScreen.reread(path);
    },

    async keepAsMarked(groupNumber) {
      const marks = asMarkedState(itemsOf(groupNumber));
      await decideGroup({
        ...marks,
        groupNumber,
        source: marks.deletePaths.length > 0 ? "as-marked" : "keep-all",
      });
    },

    async keepAllUnmarked(groupNumber) {
      await decideGroup({ deletePaths: [], lockPaths: [], groupNumber, source: "keep-all" });
    },

    async undoGroupDecision(opts = {}) {
      const decision = get().groupDecision;
      const manifestPath = get().manifest.path;
      if (decision === null || decision.undoing || manifestPath !== decision.manifestPath) {
        return { ok: false, reason: "nothing" };
      }
      const { id } = decision;
      const sent = lastSent?.id === id ? lastSent : { saved: decision, lost: null };
      const now = () => sent.saved ?? decision;
      const undo = undoOnItsWay(
        () => changesOf(now(), opts.excludePaths),
        () => touchedSince(manifestPath, id),
        () => get().manifest.groups,
        new Set(opts.excludePaths)
      );
      const filePaths = decision.after.map(pathOf);
      const change = (groups: Group[]) =>
        setRows(undo.of(groups).rows, { filePaths: now().opens, value: false })(groups);
      let isReopened = false;
      /** A newer decision has its own message and its own Undo. */
      const finish = (state: AppStore, isDone: boolean) => {
        if (state.groupDecision?.id !== id) return;
        state.groupDecision = isDone ? null : { ...state.groupDecision, undoing: false };
        if (!isGroupToast(state.toast) || state.toast === null) return;
        const { left } = undo.sent();
        const reopened = isReopened ? decision.groupNumber : null;
        const counts = { restored: restoredBy(undo.sent()), left: left.length };
        if (isDone) state.toast = undoneToast(nextToastId, counts, reopened);
        else state.toast.undoing = false;
      };

      const confirmed = opts.confirmedLocked ?? [];
      const outcome = await presses.send<GroupDecision | null>({
        list: manifestPath,
        files: filePaths,
        name: () => "Undo not saved",
        isUndo: true,
        mustKnow: true,
        sets: (saved = decision) =>
          saved === null ? [] : withoutLost([...undo.paths(), lookAt(filePaths)], decision, saved),
        ask: (refusal) =>
          get().groupDecision?.id === id &&
          presses.ask({
            ...aboutFiles(manifestPath, undo.paths(), refusal.lockedPaths ?? [], confirmed),
            op: "undo",
            notSaved: stoppedByLock("Undo not saved"),
            undoId: id,
            undoesGroup: true,
          }),
        // The message stays: without it nothing on the screen could take the
        // decision back.
        failed: (state) => finish(state, false),
        change,
        pressed: (state) => {
          if (state.groupDecision !== null) state.groupDecision.undoing = true;
          if (isGroupToast(state.toast) && state.toast !== null) state.toast.undoing = true;
        },
        send: async (groups) => {
          // The decision went out before its Undo, so its answer is here by now.
          const { saved, lost } = sent;
          // Nobody knows yet what there is to take back.
          if (lost !== null) throw lost;
          // It was refused, and that is told.
          if (saved === null) return null;
          const { rows } = undo.send(groups);
          isReopened = isOpenedBy(saved, groups);
          // Of a group that a Skip took out of the list, only the file knows it.
          const isThere = groupOf(groups, filePaths) !== undefined;
          const mayReopen = isReopened || (!isThere && saved.opens.length > 0);
          if (rows.length === 0 && !mayReopen) return saved;
          await patchDecisions(
            manifestPath,
            rows.map((row) => ({ ...row })),
            {
              confirmedLocked: [...new Set([...locksMadeBy(saved, rows), ...confirmed])],
              ...(saved.opens.length === 0
                ? {}
                : { handled: { file_paths: [...saved.opens], value: false } }),
            }
          );
          return saved;
        },
        saved: (saved) => (saved === null ? (groups) => groups : change),
        done: (state) => finish(state, true),
        landed: (state) => finish(state, true),
      });
      if (outcome.is === "saved" && sent.saved === null) return { ok: false, reason: "nothing" };
      const { left } = undo.sent();
      return outcome.is === "saved"
        ? { ok: true, undo: { restored: restoredBy(undo.sent()), left: left.length, isReopened } }
        : resultOf(outcome);
    },
  };
}

/** What the decision made of each file; the shared rule says what its Undo touches. */
function changesOf(
  { before, after }: GroupDecision,
  excludePaths: readonly string[] = []
): FileChange[] {
  const made = new Map(after.map((row) => [row.file_path, row]));
  return before.flatMap((row) => {
    const now = made.get(row.file_path);
    return now === undefined || excludePaths.includes(row.file_path)
      ? []
      : [{ before: row, after: { decision: now.decision, locked: now.locked } }];
  });
}

/**
 * The user decides a group as it is already: nothing is sent, but he has pressed
 * something on its files. When that repeats the last decision, its Undo stays good.
 */
export function decidedAgain(
  { manifest, groupDecision }: AppStore,
  groupNumber: number,
  filePaths: readonly string[]
): void {
  if (manifest.path === null) return;
  const isLast = groupDecision?.groupNumber === groupNumber;
  touch(manifest.path, filePaths, {
    action: isLast ? { undoId: groupDecision.id, shown: manifest.groups } : undefined,
    isDecision: true,
  });
}

/** What an Undo pressed now would do, for the message that comes at once. */
export function undoNow(
  decision: GroupDecision,
  groups: readonly Group[],
  excludePaths?: readonly string[]
): GroupUndo {
  const touched = touchedSince(decision.manifestPath, decision.id);
  const excluded = new Set(excludePaths);
  const undo = undoOf(groups, changesOf(decision, excludePaths), touched, { excluded });
  const isReopened = isOpenedBy(decision, groups);
  return { restored: restoredBy(undo), left: undo.left.length, isReopened };
}

/** The group of these files. Some of them can have been skipped since. */
function groupOf(groups: readonly Group[], filePaths: readonly string[]): Group | undefined {
  const paths = new Set(filePaths);
  return groups.find((group) => group.items.some((row) => paths.has(row.file_path)));
}

function isOpenedBy({ opens }: GroupDecision, groups: readonly Group[]): boolean {
  return groupOf(groups, opens)?.handled === true;
}

/**
 * `set` without what was on its way when the group was decided and did not get there.
 * An Undo goes back to the group without it, so it has to be told as not saved.
 */
function withoutLost(set: string[], shown: GroupDecision, saved: GroupDecision): string[] {
  const marks = new Map(shown.before.map((row) => [row.file_path, row.decision]));
  const lost = saved.before
    .filter((row) => marks.get(row.file_path) !== row.decision)
    .map(pathOf);
  if (shown.handledBefore !== saved.handledBefore) lost.push(lookAt(shown.after.map(pathOf)));
  return set.filter((one) => !lost.includes(one));
}

const pathOf = (row: RowState) => row.file_path;
const isDelete = (row: RowState) => row.decision === "delete";

function resultOf(outcome: Outcome): GroupDecisionResult {
  if (outcome.is === "saved") return { ok: true };
  if (outcome.is === "not known") {
    return { ok: false, reason: "not_known", later: outcome.later?.then(resultOf) };
  }
  if (outcome.is === "failed") {
    const { error, isLast } = outcome;
    return { ok: false, reason: "failed", isLast, isLocked: isLockRefusal(error) };
  }
  return { ok: false, reason: outcome.is === "asked" ? "locked" : "replaced" };
}

/**
 * The locks this decision made: Undo takes those back without a question. Any
 * other lock in the way is the user's own, so the server refuses and we ask.
 */
function locksMadeBy(saved: GroupDecision, rows: readonly RowState[]): string[] {
  const lockedIn = (all: readonly RowState[]) =>
    new Set(all.filter((row) => row.locked).map((row) => row.file_path));
  const [before, after] = [lockedIn(saved.before), lockedIn(saved.after)];
  return rows
    .map((row) => row.file_path)
    .filter((path) => after.has(path) && !before.has(path));
}

function sameFiles(a: readonly string[], b: readonly string[]): boolean {
  const paths = new Set(a);
  return a.length === b.length && b.every((path) => paths.has(path));
}
