// "Decide many at once": one decision about a page of groups. It is saved as a whole or
// not at all, and it is the last decision like any other: its Undo is `undoGroupDecision`.

import { decideGroups as postDecideGroups } from "../api/client";
import { groupsOfFirst, lockedThatWouldChange, onePerFile, rowsAfter, rowState } from "../lib/groupState";
import { isGroupToast, sameFiles } from "./decidedGroup";
import type { ListOnScreen } from "./listOnScreen";
import type { Presses } from "./presses";
import { pathOf, sendDecision } from "./sendDecision";
import type { AppActions, AppStore, GroupDecision } from "./types";

export function createPageDecision(
  get: () => AppStore,
  listOnScreen: ListOnScreen,
  presses: Presses,
  nextId: () => number
): Pick<AppActions, "decidePage"> {
  return {
    async decidePage(manifestPath, choices, source = "page") {
      const { path, groups, grouping } = get().manifest;
      if (path !== manifestPath || choices.length === 0) return { ok: false, reason: "no_list" };
      const found = groupsOfFirst(groups, choices.map(({ filePaths }) => filePaths));
      const parts = choices.map(({ deletePaths, lockPaths }, i) => ({
        items: onePerFile(found[i]?.items ?? []),
        wanted: { deletePaths, lockPaths },
      }));
      const isAsShown = choices.every(({ filePaths }, i) =>
        sameFiles(parts[i].items.map((row) => row.file_path), filePaths)
      );
      if (!isAsShown) {
        await listOnScreen.reread(manifestPath);
        return { ok: false, reason: "group_changed" };
      }
      // The screen leaves such a group out: nobody has been asked about the lock.
      if (parts.some(({ items, wanted }) => lockedThatWouldChange(items, wanted).length > 0)) {
        return { ok: false, reason: "failed", isLast: true, isLocked: true };
      }
      const before = parts.flatMap(({ items }) => items.map(rowState));
      const decision: GroupDecision = {
        id: nextId(),
        manifestPath,
        grouping,
        groupNumber: null,
        groups: parts.map(({ items }) => items.map((row) => row.file_path)),
        source,
        before,
        after: parts.flatMap(({ items, wanted }) => rowsAfter(items, wanted)),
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
            groups: parts.map(({ items, wanted }, i) => ({
              file_paths: items.map((row) => row.file_path),
              delete_paths: deletePaths[i],
              lock_paths: [...wanted.lockPaths],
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
    },
  };
}
