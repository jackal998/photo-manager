// Shows a decision about one group, or about a page of groups, and saves it in the
// background. What is the same for both is here: the answer is the truth for the rows
// and for what the Undo restores, and there is one last decision to take back.

import { ApiConflictError } from "../api/client";
import type { DecideGroupResult, FileRow, Group, RowState } from "../api/types";
import { filesNotSaved } from "../lib/apiErrorText";
import { clipsMarkedAlone, withoutFreedClips } from "../lib/clipsInList";
import type { GroupState } from "../lib/groupState";
import { decideGroupsOf, setRows } from "../lib/patchGroups";
import { rowsOf, withoutUnseenDeletes } from "../lib/undoRows";
import type { ListOnScreen } from "./listOnScreen";
import { lookAt } from "./pressInList";
import { isLockRefusal, type Outcome, type Press, type Presses } from "./presses";
import type { AppStore, GroupDecision, GroupDecisionResult, UndoToast } from "./types";

interface SentDecision {
  id: number;
  saved: GroupDecision | null;
  lost: unknown;
}

/**
 * The last decision as the server saved it; `saved` is null while it is not saved.
 * `lost`: why its answer never came, while nobody knows whether it was saved.
 */
export const lastDecision: { sent: SentDecision | null } = { sent: null };

export const pathOf = (row: RowState) => row.file_path;
const isDelete = (row: RowState) => row.decision === "delete";

/** The message on the screen is about the last group decision, and so is its Undo. */
export function isGroupToast(toast: UndoToast | null): boolean {
  return toast?.kind === "keep-best" || toast?.kind === "group-done";
}

/** The files of each group it is about. */
export const groupsOf = ({ groups, after }: GroupDecision): readonly (readonly string[])[] =>
  groups ?? [after.map(pathOf)];

/** The group of these files. Some of them can have been skipped since. */
export function groupOf(
  groups: readonly Group[],
  filePaths: readonly string[]
): Group | undefined {
  const paths = new Set(filePaths);
  return groups.find((group) => group.items.some((row) => paths.has(row.file_path)));
}

export function sameFiles(a: readonly string[], b: readonly string[]): boolean {
  const paths = new Set(a);
  return a.length === b.length && b.every((path) => paths.has(path));
}

/**
 * `set` without what was on its way when the group was decided and did not get there.
 * An Undo goes back to the group without it, so it has to be told as not saved.
 */
export function withoutLost(
  set: string[],
  shown: GroupDecision,
  saved: GroupDecision
): string[] {
  const marks = new Map(shown.before.map((row) => [row.file_path, row.decision]));
  const lost = saved.before
    .filter((row) => marks.get(row.file_path) !== row.decision)
    .map(pathOf);
  if (shown.handledBefore !== saved.handledBefore) lost.push(...groupsOf(shown).map(lookAt));
  return set.filter((one) => !lost.includes(one));
}

export function resultOf(outcome: Outcome): GroupDecisionResult {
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

/** One group: its rows as the user saw them, and what they are to be. */
export interface DecisionPart {
  items: readonly FileRow[];
  wanted: GroupState;
}

interface DecisionToSend extends Pick<Press<GroupDecision>, "name" | "ask" | "pressed"> {
  /** As the window shows it at once. */
  decision: GroupDecision;
  parts: readonly DecisionPart[];
  confirmedLocked?: readonly string[];
  /** False: nothing the user can see changes, so there is nothing to undo. */
  isReported?: boolean;
  /** Saves it. `deletePaths` is what each group marks as the list is now; one answer each. */
  post(deletePaths: readonly string[][]): Promise<readonly DecideGroupResult[]>;
}

export async function sendDecision(
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  presses: Presses,
  { decision, parts, confirmedLocked = [], isReported = true, ...press }: DecisionToSend
): Promise<GroupDecisionResult> {
  const { id, manifestPath, before, after, handledBefore: wasHandled } = decision;
  const files = groupsOf(decision);
  const filePaths = files.flat();
  const shownAs = new Map(after.map((row) => [row.file_path, row]));
  const endsLocked = ({ file_path }: RowState) => shownAs.get(file_path)?.locked === true;
  const sent: SentDecision = { id, saved: null, lost: null };
  if (isReported) lastDecision.sent = sent;
  let [had, hadHandled] = [before, wasHandled];

  const outcome = await presses.send<GroupDecision>({
    list: manifestPath,
    files: filePaths,
    undoId: id,
    isDecision: true,
    name: press.name,
    ask: press.ask,
    pressed: press.pressed,
    // With the answer: the files that are now as the window showed them. When its
    // Undo is on its way, only what that one will bring back as shown.
    sets: (saved = decision) => {
      const { groupDecision } = get();
      const isUndoing = groupDecision?.id === id && groupDecision.undoing;
      const set = saved.after.filter(
        (row) => shownAs.get(row.file_path)?.decision === row.decision
      );
      const all = [...set.map(pathOf), ...files.map(lookAt)];
      return isUndoing ? withoutLost(all, decision, saved) : all;
    },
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
      const { groupNumber, undoing } = state.groupDecision;
      state.groupDecision = { ...sent.saved, groupNumber, undoing };
    },
    change: decideGroupsOf(
      parts.map(({ wanted }, i) => ({ filePath: files[i][0], wanted })),
      confirmedLocked
    ),
    mustKnow: parts.some(({ items, wanted }) => clipsMarkedAlone(items, wanted.deletePaths).length > 0),
    send: async (now, undoTo, isKnown): Promise<GroupDecision> => {
      const groupsNow = files.map((paths) => groupOf(now, paths));
      had = rowsOf(undoTo, filePaths);
      hadHandled = groupsNow.every((group) => group?.handled === true);
      // A lock that may have been there before is not one that this decision has set.
      if (!isKnown) had = had.map((row) => ({ ...row, locked: row.locked || endsLocked(row) }));
      const deletePaths = parts.map(({ items, wanted }, i) =>
        withoutFreedClips(items, groupsNow[i]?.items ?? [], wanted.deletePaths)
      );
      const saved = await press.post(deletePaths).catch((error: unknown) => {
        if (!(error instanceof ApiConflictError)) sent.lost = error;
        throw error;
      });
      // The window had not shown it handled: then its Undo opens it again.
      const handledBefore = wasHandled && saved.every((group) => group.handled_before);
      sent.saved = {
        ...decision,
        before: withoutUnseenDeletes(saved.flatMap((group) => group.before), before),
        after: saved.flatMap((group) => group.after),
        handledBefore,
        // A part of the group that was answered by itself stays answered.
        opens: saved.flatMap((group, i) =>
          handledBefore || !group.handled_before ? group.opened_by_undo : files[i]
        ),
      };
      return sent.saved;
    },
    saved: ({ after: rows }) => setRows(rows, { filePaths, value: true }),
    done: (state, saved) => {
      if (state.groupDecision?.id !== id) return;
      // Another way of grouping can have given the group another number meanwhile.
      const { groupNumber, undoing } = state.groupDecision;
      state.groupDecision = { ...saved, groupNumber, undoing };
      const isMarked = new Set(saved.after.filter(isDelete).map(pathOf));
      const freed = after.filter((row) => isDelete(row) && !isMarked.has(row.file_path));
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
