// "Decide many at once": one decision about a page of groups. It is saved as a whole or
// not at all, and it is the last decision like any other: its Undo is `undoGroupDecision`.

import { decideGroups as postDecideGroups } from "../api/client";
import { groupsOfFirst, lockedThatWouldChange, onePerFile, rowsAfter, rowState, type GroupState } from "../lib/groupState";
import { isGroupToast, sameFiles } from "./decidedGroup";
import type { ListOnScreen } from "./listOnScreen";
import type { Presses } from "./presses";
import { pathOf, sendDecision } from "./sendDecision";
import type { AppActions, AppStore, GroupDecision, GroupDecisionResult } from "./types";

export function createPageDecision(
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  presses: Presses,
  nextId: () => number
): Pick<AppActions, "decidePage" | "keepRestAsMarked"> {
  /** @param wanted One for each group. Null: all stay as they are marked. */
  async function savePage(
    manifestPath: string,
    lists: readonly (readonly string[])[],
    wanted: readonly GroupState[] | null
  ): Promise<GroupDecisionResult> {
    const { path, groups, grouping } = get().manifest;
    if (path !== manifestPath || lists.length === 0) return { ok: false, reason: "no_list" };
    const parts = groupsOfFirst(groups, lists).map((group, i) => ({
      items: onePerFile(group?.items ?? []),
      wanted: wanted?.[i] ?? null,
    }));
    const isAsShown = lists.every((filePaths, i) =>
      sameFiles(parts[i].items.map((row) => row.file_path), filePaths)
    );
    if (!isAsShown) {
      await listOnScreen.reread(manifestPath);
      return { ok: false, reason: "group_changed" };
    }
    // The screen leaves such a group out: nobody has been asked about the lock.
    if (parts.some((one) => one.wanted && lockedThatWouldChange(one.items, one.wanted).length > 0)) {
      return { ok: false, reason: "failed", isLast: true, isLocked: true };
    }
    const before = parts.flatMap(({ items }) => items.map(rowState));
    const decision: GroupDecision = {
      id: nextId(),
      manifestPath,
      grouping,
      groupNumber: null,
      groups: parts.map(({ items }) => items.map((row) => row.file_path)),
      source: wanted === null ? "rest" : "page",
      before,
      after: parts.flatMap((one) => (one.wanted ? rowsAfter(one.items, one.wanted) : one.items.map(rowState))),
      handledBefore: false,
      opens: before.map(pathOf),
      lockedLeft: 0,
      undoing: false,
    };
    const result = await sendDecision(get, listOnScreen, presses, {
      decision,
      parts,
      pressed: (state) => {
        state.groupDecision = decision;
        if (isGroupToast(state.toast)) state.toast = null;
      },
      post: async (deletePaths) => {
        const answer = await postDecideGroups({
          manifest_path: manifestPath,
          as_marked: wanted === null,
          groups: parts.map((one, i) => ({
            file_paths: one.items.map((row) => row.file_path),
            ...(one.wanted && { delete_paths: deletePaths[i], lock_paths: [...one.wanted.lockPaths] }),
          })),
        });
        return answer.groups;
      },
    });
    // A lock this window did not know: with it, the group is not one of the page's.
    if (!result.ok && result.isLocked && listOnScreen.isOpen(manifestPath)) {
      await listOnScreen.reread(manifestPath);
    }
    return result;
  }

  return {
    decidePage: (manifestPath, choices) =>
      savePage(manifestPath, choices.map(({ filePaths }) => filePaths), choices),
    keepRestAsMarked: (manifestPath, groups) => savePage(manifestPath, groups, null),
  };
}
