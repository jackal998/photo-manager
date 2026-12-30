// Which group the last decision is about. A group's number is its place in the list and
// belongs to another group after a change of the way of grouping (R-REVIEW-11), so a decision
// is known by its files. The number is only for what the messages say.

import { current, isDraft } from "immer";

import type { Group } from "../api/types";
import { groupsOfFirst, onePerFile } from "../lib/groupState";
import type { AppStore, GroupDecision, UndoToast } from "./types";

/** The message on the screen is about the last group decision, and so is its Undo. */
export function isGroupToast(toast: UndoToast | null): boolean {
  return toast?.kind === "keep-best" || toast?.kind === "group-done";
}

/** The files of each group it is about. */
export const groupsOf = ({ groups, after }: GroupDecision): readonly (readonly string[])[] =>
  groups ?? [after.map((row) => row.file_path)];

export function sameFiles(a: readonly string[], b: readonly string[]): boolean {
  const paths = new Set(a);
  return a.length === b.length && b.every((path) => paths.has(path));
}

/** The decision is about the group with exactly these files. A page is about no group. */
export const isAboutGroup = (
  decision: GroupDecision | null,
  filePaths: readonly string[]
): decision is GroupDecision =>
  decision !== null &&
  decision.groups === undefined &&
  sameFiles(groupsOf(decision)[0], filePaths);

/** Gives the last decision the number of its group in `groups`, or none when no group has
 *  exactly its files. True when it is there, and every group of a page is. */
export function renumberDecision(state: AppStore, groups: readonly Group[]): boolean {
  const decision = state.groupDecision;
  if (decision === null) return true;
  // Not through the draft: reading some hundred groups there takes seconds.
  const lists = groupsOf(isDraft(decision) ? current(decision) : decision);
  const found = groupsOfFirst(groups, lists);
  const now = lists.map((paths, at) => {
    const group = found[at];
    const has = onePerFile(group?.items ?? []).map((row) => row.file_path);
    return sameFiles(has, paths) ? group : undefined;
  });
  const isThere = !now.includes(undefined);
  // A page has no number of its own, and its message is on its own screen.
  if (decision.groups === undefined) {
    decision.groupNumber = now[0]?.group_number ?? null;
    if (state.toast !== null && isGroupToast(state.toast)) {
      state.toast.groupNumber = decision.groupNumber;
    }
  }
  return isThere;
}
