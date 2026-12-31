import { undoneToast } from "../lib/bulkApplyToast";
import { isListed } from "../lib/listed";
import type { AppStore, UndoToast } from "./types";

/**
 * After an Undo: what there is to say about it, in place of the message that offered it.
 * The message about a change of the way of grouping stays, with its own Undo, and says no
 * more that no mark has changed.
 *
 * @param said null: the list shows it. When it does not, for the files are in no group in
 *   this way of grouping, that it worked is said after all.
 * @param files what the Undo has changed
 */
export function showUndone(
  state: AppStore,
  said: UndoToast | null,
  files: readonly string[],
  nextToastId: () => number
): void {
  const changed = new Set(files);
  const isSeen = state.manifest.groups.some(
    (group) => isListed(group) && group.items.some((row) => changed.has(row.file_path))
  );
  const regrouped = state.toast?.regrouped;
  if (regrouped !== undefined) regrouped.isBeforeUndo = true;
  const now = said ?? (isSeen ? null : undoneToast(nextToastId, { restored: 0, left: 0 }));
  if (now === null) {
    state.toast = regrouped ?? null;
    return;
  }
  state.toast = said === null ? { ...now, isReopened: true } : now;
  if (regrouped !== undefined) state.toast.regrouped = regrouped;
}
