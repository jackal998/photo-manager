// Another way of grouping for the open list (R-REVIEW-11). It changes which files stand
// together, and never a mark, a lock or what was handled; so it asks nothing, and its Undo
// is the same change back. Where the cursor stands after it: components/result/useWayPlace.ts.
import { ApiConflictError, postGrouping } from "../api/client";
import type { Group } from "../api/types";
import { deleteTotals } from "../lib/deleteTotals";
import { findGroup } from "../lib/groupState";
import { inOtherWay, isKnownWay, wayBack, type GroupingWay } from "../lib/regroup";
import { textOf, type ListOnScreen } from "./listOnScreen";
import { readAhead, readyWay } from "./otherWays";
import { groupsOf, isGroupToast } from "./sendDecision";
import type { AppActions, AppStore, ImmerSetFn, UndoToast } from "./types";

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
      const { path: list, grouping: before, error: said } = manifest();
      if (list === null || !isKnownWay(before) || way === before) return;
      changes += 1;
      const turn = changes;
      const pressId = nextToastId();
      const ready = readyWay(way, manifest());
      const groupsBefore = manifest().groups;
      let next: Group[] | null = null;
      let isAsRead = false;
      let atOnce: readonly Group[] | null = null;

      /** What was pressed after this change keeps its message and its Undo. */
      const offerUndo = (state: AppStore, groups: readonly Group[]) => {
        keepNewerDecision(state, pressId, groups);
        if (state.toast === null || state.toast.id < pressId) {
          state.toast = message(pressId, before, groups, isUndo);
        }
      };
      const show = (groups: readonly Group[]) => (state: AppStore) => {
        state.manifest.grouping = way;
        if (state.manifest.error === said) state.manifest.error = null;
        offerUndo(state, groups);
      };
      // Together with the list: the window finds the cursor again by both.
      const takenBack = (state: AppStore) => {
        state.manifest.grouping = before;
        if (state.toast?.kind.startsWith("regrouped")) state.toast = null;
        // It stays also when its group is not there: the change can have been saved, and if
        // not, the server refuses the decision and that takes it away.
        renumberDecision(state, state.manifest.groups);
      };

      try {
        const saving = listOnScreen.write({
          list,
          ...(ready !== null && {
            change: (groups: Group[]) => inOtherWay(groups, ready.answer) ?? groups,
            said: ready.groups,
            pressed: show(ready.groups),
            takenBack,
          }),
          send: async (groups) => {
            const answer = await postGrouping(list, way);
            next = inOtherWay(groups, answer);
            isAsRead = ready !== null && isSameList(ready.answer.replaced, answer.replaced);
            return answer;
          },
          saved: () => next,
          done: (state) => {
            if (ready === null) show(state.manifest.groups)(state);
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
          return;
        }
        const outcome = isRead ? "not saved" : "not known";
        listOnScreen.report(list, new Error(`Grouping ${outcome}: ${textOf(error)}`));
        return;
      }
      if (!listOnScreen.isOpen(list)) return;
      // So that the way back is as quick. It is known already when the server gave what the
      // window had, and nothing was pressed since.
      const isKnown = ready !== null && isAsRead && manifest().groups === atOnce;
      const known = isKnown ? wayBack(groupsBefore, before, ready.answer) : undefined;
      void readAhead(before, manifest, known);
    },
  };
}

const isSameList = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((path, i) => path === b[i]);

/** Drops the last decision about a group when it is older than `pressId` or has no group. */
function keepNewerDecision(state: AppStore, pressId: number, groups: readonly Group[]): void {
  if (state.groupDecision === null) return;
  if (state.groupDecision.id > pressId && renumberDecision(state, groups)) return;
  state.groupDecision = null;
  if (isGroupToast(state.toast)) state.toast = null;
}

/** Gives the last decision the number of its group in `groups`. False: that, or one of its page, is not there. */
function renumberDecision(state: AppStore, groups: readonly Group[]): boolean {
  const decision = state.groupDecision;
  if (decision === null) return false;
  const now = groupsOf(decision).map((paths) => {
    const group = findGroup(groups, decision.groupNumber ?? 0, paths);
    return group?.items.length === paths.length ? group : undefined;
  });
  const group = now[0];
  if (group === undefined || now.includes(undefined)) return false;
  // A page has no number of its own, and its message is on its own screen.
  if (decision.groupNumber === null) return true;
  decision.groupNumber = group.group_number;
  if (state.toast !== null && isGroupToast(state.toast)) {
    state.toast.groupNumber = group.group_number;
  }
  return true;
}
