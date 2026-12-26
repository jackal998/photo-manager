// Another way of grouping for the open list (R-REVIEW-11). It changes which files stand
// together, and never a mark, a lock or what was handled; so it asks nothing, and its Undo
// is the same change back. Where the cursor stands after it: components/result/useWayPlace.ts.
import { ApiConflictError, postGrouping } from "../api/client";
import type { Group, RegroupedResponse } from "../api/types";
import { deleteTotals } from "../lib/deleteTotals";
import { inOtherWay, isKnownWay, wayBack, type GroupingWay } from "../lib/regroup";
import { textOf, type ListOnScreen } from "./listOnScreen";
import { readAhead, readyWay } from "./otherWays";
import type { AppActions, AppStore, ImmerSetFn, UndoToast } from "./types";
import { tasksStarted } from "./writeQueue";

export function createGroupingActions(
  set: ImmerSetFn,
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  nextToastId: () => number
): Pick<AppActions, "changeGrouping" | "readOtherWays"> {
  const manifest = () => get().manifest;

  function message(before: GroupingWay, groups: readonly Group[], isUndo: boolean): UndoToast {
    const { count, notInList } = deleteTotals(groups);
    return {
      id: nextToastId(),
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
      const ready = readyWay(way, manifest());
      const groupsBefore = manifest().groups;
      const startedBefore = tasksStarted();
      let next: Group[] | null = null;

      const show = (answer: RegroupedResponse, groups: readonly Group[]) => {
        const toast = message(before, groups, isUndo);
        return (state: AppStore) => {
          state.manifest.grouping = way;
          state.manifest.totalGroups = answer.total_groups;
          state.manifest.totalFiles = answer.total_files;
          state.manifest.error = null;
          // The Undo that was offered names a group by its number.
          state.groupDecision = null;
          state.toast = toast;
        };
      };

      try {
        await listOnScreen.write({
          list,
          ...(ready !== null && {
            change: (groups: Group[]) => inOtherWay(groups, ready.answer) ?? groups,
            said: ready.groups,
            pressed: show(ready.answer, ready.groups),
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
      } catch (error) {
        if (listOnScreen.isOpen(list)) {
          set((state) => {
            state.manifest.grouping = before;
            state.manifest.totalGroups = totalGroups;
            state.manifest.totalFiles = totalFiles;
            if (state.toast?.kind.startsWith("regrouped")) state.toast = null;
          });
        }
        listOnScreen.report(list, new Error(`Grouping not saved: ${textOf(error)}`));
        if (!(error instanceof ApiConflictError)) await listOnScreen.reread(list);
        return;
      }
      if (!listOnScreen.isOpen(list)) return;
      // So that the way back is as quick. When nothing else was pressed it is known already.
      const isAlone = ready !== null && tasksStarted() === startedBefore + 1;
      const known = isAlone ? wayBack(groupsBefore, before, ready.answer) : undefined;
      void readAhead(before, manifest, known);
    },
  };
}
