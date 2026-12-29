// Deciding a whole group: Keep best, Keep all, Done as marked, and their Undo.
//
// The window shows a decision at once and saves it in the background, so a quick
// user never waits; store/listOnScreen.ts keeps the two the same. The server's
// answer is the truth, for the rows and for what Undo restores.

import { decideGroup as postDecideGroup, patchDecisions } from "../api/client";
import type { Group, RowState } from "../api/types";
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
import { withClips, withLockedLeft } from "../lib/clipsInList";
import { groupLook, groupNeedsLook } from "../lib/needsLook";
import { setRows } from "../lib/patchGroups";
import { restoredBy, undoOf, undoOnItsWay, type FileChange } from "../lib/undoRows";
import { groupsOf, isAboutGroup, isGroupToast, sameFiles } from "./decidedGroup";
import type { ListOnScreen } from "./listOnScreen";
import { lookAt } from "./pressInList";
import { filesAlone } from "./filesAlone";
import { aboutFiles, stoppedByLock, type Presses } from "./presses";
import { showUndone } from "./undoneMessage";
import {
  groupOf,
  lastDecision,
  pathOf,
  resultOf,
  sendDecision,
  withoutLost,
} from "./sendDecision";
import { touch, touchedSince } from "./touches";
import type {
  AppActions,
  AppStore,
  DecideGroupArgs,
  GroupDecision,
  GroupDecisionResult,
  GroupUndo,
  ImmerSetFn,
  ManifestState,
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
    const { path: manifestPath, groups, confirmBelow, grouping } = get().manifest;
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
      decidedAgain(get(), filePaths);
      presses.alreadySo(manifestPath);
      set((state) => {
        if (!isAboutGroup(state.groupDecision, filePaths)) return;
        if (isGroupToast(state.toast) && state.toast !== null) state.toast.id = nextToastId();
      });
      return { ok: true };
    }

    const wasLeft = !wasHandled && groupNeedsLook(group, confirmBelow ?? "high");
    const id = nextToastId();
    const decision: GroupDecision = {
      id,
      manifestPath,
      grouping,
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
    return sendDecision(get, listOnScreen, presses, {
      decision,
      parts: [{ items, wanted }],
      confirmedLocked,
      isReported,
      name: (now) => notSavedName(groupNumber, filePaths, wasLeft, now),
      ask: (refusal) => askAboutLocks(refusal.lockedPaths ?? []),
      pressed: (state) => {
        if (!isReported) return;
        state.groupDecision = decision;
        if (source !== "view") state.toast = decisionToast(decision, id);
        else if (isGroupToast(state.toast)) state.toast = null;
      },
      post: async ([deletePaths]) => [
        await postDecideGroup({
          manifest_path: manifestPath,
          file_paths: filePaths,
          delete_paths: deletePaths,
          lock_paths: [...wanted.lockPaths],
          confirmed_locked: [...confirmedLocked],
        }),
      ],
    });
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
      const last = lastDecision.sent;
      const sent = last?.id === id ? last : { saved: decision, lost: null };
      const now = () => sent.saved ?? decision;
      const alone = filesAlone(() => get().manifest);
      const undo = undoOnItsWay(
        () => alone.in(changesOf(now(), opts.excludePaths)),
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
        const { groupNumber } = state.groupDecision;
        state.groupDecision = isDone ? null : { ...state.groupDecision, undoing: false };
        if (!isGroupToast(state.toast) || state.toast === null) return;
        const { left } = undo.sent();
        const counts = { restored: restoredBy(undo.sent()), left: left.length };
        if (!isDone) state.toast.undoing = false;
        // An answer that was taken back is seen in the list, or `showUndone` tells it.
        else {
          const isTold = isReopened && left.length === 0;
          const about = isReopened ? groupNumber : null;
          const said = isTold ? null : undoneToast(nextToastId, counts, about);
          const back = undo.sent().rows.map(pathOf);
          showUndone(state, said && { ...said, isReopened }, back.length > 0 ? back : filePaths, nextToastId);
        }
      };

      const confirmed = opts.confirmedLocked ?? [];
      const outcome = await presses.send<GroupDecision | null>({
        list: manifestPath,
        files: filePaths,
        name: () => "Undo not saved",
        isUndo: true,
        mustKnow: true,
        sets: (saved = decision) =>
          saved === null
            ? []
            : withoutLost([...undo.paths(), ...groupsOf(decision).map(lookAt)], decision, saved),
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
        readsFirst: (groups) => alone.read(manifestPath, groups, undo.paths()),
        send: async (groups) => {
          // The decision went out before its Undo, so its answer is here by now.
          const { saved, lost } = sent;
          // Nobody knows yet what there is to take back.
          if (lost !== null) throw lost;
          // It was refused, and that is told.
          if (saved === null) return null;
          const { rows } = undo.send(alone.withThem(groups));
          isReopened = isOpenedBy(saved, { groups, grouping: get().manifest.grouping });
          // Of a group that a Skip took out of the list, only the file knows it.
          const isThere = groupsOf(decision).every((files) => groupOf(groups, files) !== undefined);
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
      // Its files are in other groups here: what is open in those, only the server can say.
      const isOtherWay = get().manifest.grouping !== decision.grouping;
      if (outcome.is === "saved" && isOtherWay) void listOnScreen.reread(manifestPath);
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
  filePaths: readonly string[]
): void {
  if (manifest.path === null) return;
  const isLast = isAboutGroup(groupDecision, filePaths);
  touch(manifest.path, filePaths, {
    action: isLast ? { undoId: groupDecision.id, shown: manifest.groups } : undefined,
    isDecision: true,
  });
}

/** What an Undo pressed now would do, for the message that comes at once. */
export function undoNow(
  decision: GroupDecision,
  manifest: ManifestState,
  excludePaths?: readonly string[]
): GroupUndo {
  const { groups } = manifest;
  const touched = touchedSince(decision.manifestPath, decision.id);
  const excluded = new Set(excludePaths);
  const changes = filesAlone(() => manifest).in(changesOf(decision, excludePaths));
  const undo = undoOf(groups, changes, touched, { excluded });
  const isReopened = isOpenedBy(decision, manifest);
  return { restored: restoredBy(undo), left: undo.left.length, isReopened };
}

/** Of a page: one of its groups is still handled. In another way of grouping the list does
 *  not say it: a wider group is open also when another part of it is. */
function isOpenedBy(
  { groups, opens, grouping }: GroupDecision,
  list: Pick<ManifestState, "groups" | "grouping">
): boolean {
  if (list.grouping !== grouping) return opens.length > 0;
  return (groups ?? [opens]).some((files) => groupOf(list.groups, files)?.handled === true);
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
