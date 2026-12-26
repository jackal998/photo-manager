// Another way of grouping for the open list (R-REVIEW-11). It changes which files stand
// together, and never a mark, a lock or what was handled; so it asks nothing, and its Undo
// is the same change back. Where the cursor stands after it: components/result/useWayPlace.ts.
import { ApiConflictError, postGrouping } from "../api/client";
import type { Group, RegroupedResponse } from "../api/types";
import { deleteTotals } from "../lib/deleteTotals";
import { findGroup } from "../lib/groupState";
import { inOtherWay, isKnownWay, wayBack, type GroupingWay } from "../lib/regroup";
import { isGroupToast } from "./groupDecision";
import { textOf, type ListOnScreen } from "./listOnScreen";
import { readAhead, readyWay } from "./otherWays";
import type { AppActions, AppStore, ImmerSetFn, UndoToast } from "./types";
import { tasksStarted, writesOnTheirWay } from "./writeQueue";

export function createGroupingActions(
  set: ImmerSetFn,
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  nextToastId: () => number
): Pick<AppActions, "changeGrouping" | "readOtherWays"> {
  const manifest = () => get().manifest;
  let changes = 0;

  function message(
    id: number,
    before: GroupingWay,
    groups: readonly Group[],
    isUndo: boolean
  ): UndoToast {
    const { count, notInList } = deleteTotals(groups);
    return {
      id,
      kind: isUndo ? "regrouped-back" : "regrouped",
      wayBefore: before,
      notInListCount: notInList,
      groupNumber: null,
      decision: null,
      affectedCount: count,
      lockedCount: 0,
      snapshot: [],
      undoing: false,
    };
  }

  return {
    async readOtherWays(ways) {
      const { grouping } = manifest();
      await Promise.all(
        ways.filter((way) => way !== grouping).map((way) => readAhead(way, manifest))
      );
    },

    async changeGrouping(way, isUndo = false) {
      const { path: list, grouping: before, totalGroups, totalFiles } = manifest();
      if (list === null || !isKnownWay(before) || way === before) return;
      changes += 1;
      const turn = changes;
      const pressId = nextToastId();
      const ready = readyWay(way, manifest());
      const groupsBefore = manifest().groups;
      const startedBefore = tasksStarted();
      let next: Group[] | null = null;
      let atOnce: readonly Group[] | null = null;

      /** What was pressed after this change keeps its message and its Undo. */
      const offerUndo = (state: AppStore, groups: readonly Group[]) => {
        keepNewerDecision(state, pressId, groups);
        if (state.toast === null || state.toast.id < pressId) {
          state.toast = message(pressId, before, groups, isUndo);
        }
      };
      const show =
        (answer: RegroupedResponse, groups: readonly Group[]) => (state: AppStore) => {
          state.manifest.grouping = way;
          state.manifest.totalGroups = answer.total_groups;
          state.manifest.totalFiles = answer.total_files;
          state.manifest.error = null;
          offerUndo(state, groups);
        };
      // A mark made while the old way was still on the screen can be on a file that the
      // server did not name, because it was not marked yet. A read that waits already can
      // be in front of that mark, so this one comes after both.
      const readAfterMarks = async () => {
        await writesOnTheirWay(list);
        await listOnScreen.reread(list);
      };
      // Together with the list: the window finds the cursor again by both.
      const takenBack = (state: AppStore) => {
        state.manifest.grouping = before;
        state.manifest.totalGroups = totalGroups;
        state.manifest.totalFiles = totalFiles;
        if (state.toast?.kind.startsWith("regrouped")) state.toast = null;
      };

      try {
        const saving = listOnScreen.write({
          list,
          ...(ready !== null && {
            change: (groups: Group[]) => inOtherWay(groups, ready.answer) ?? groups,
            said: ready.groups,
            pressed: show(ready.answer, ready.groups),
            takenBack,
          }),
          send: async (groups) => {
            const answer = await postGrouping(list, way);
            next = inOtherWay(groups, answer);
            return answer;
          },
          saved: () => next,
          done: (state, answer) => {
            if (ready === null) show(answer, state.manifest.groups)(state);
            state.manifest.totalGroups = answer.total_groups;
            state.manifest.totalFiles = answer.total_files;
          },
        });
        if (ready !== null) atOnce = manifest().groups;
        await saving;
      } catch (error) {
        // It can have been saved without an answer: only the list can tell.
        const isRefused = error instanceof ApiConflictError;
        const isRead = isRefused || (await listOnScreen.reread(list));
        if (turn !== changes) return; // a later change has said how the list stands
        if (!isRefused && isRead && manifest().grouping === way) {
          set((state) => offerUndo(state, state.manifest.groups));
          if (writesOnTheirWay(list) !== null) await readAfterMarks();
          return;
        }
        const said = isRead ? "not saved" : "not known";
        listOnScreen.report(list, new Error(`Grouping ${said}: ${textOf(error)}`));
        return;
      }
      if (!listOnScreen.isOpen(list)) return;
      if (ready === null && tasksStarted() !== startedBefore + 1) {
        await readAfterMarks();
      }
      // So that the way back is as quick. It is known already when the server gave what the
      // window had, and nothing was pressed since.
      const isAsRead = ready !== null && manifest().groups === atOnce;
      const known = isAsRead ? wayBack(groupsBefore, before, ready.answer) : undefined;
      void readAhead(before, manifest, known);
    },
  };
}

/**
 * Drops the last decision about a group when it is older than `pressId`. A newer one stays,
 * with the number that its group has among `groups`.
 */
function keepNewerDecision(state: AppStore, pressId: number, groups: readonly Group[]): void {
  const decision = state.groupDecision;
  if (decision === null) return;
  const paths = decision.after.map((row) => row.file_path);
  const group = findGroup(groups, decision.groupNumber, paths);
  if (decision.id < pressId || group?.items.length !== paths.length) {
    state.groupDecision = null;
    if (isGroupToast(state.toast)) state.toast = null;
    return;
  }
  decision.groupNumber = group.group_number;
  if (state.toast !== null && isGroupToast(state.toast)) {
    state.toast.groupNumber = group.group_number;
  }
}
