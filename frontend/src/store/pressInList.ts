// Is a press that got no answer in the list? Only the list can tell, and only of what it
// would have changed.

import type { Group } from "../api/types";
import type { Change } from "../lib/patchGroups";

/** "no need": it never left, and the list is as it would have made it. */
export type Found = "here" | "not here" | "cannot tell" | "no need";

interface WhatItDoes {
  change?: Change;
  files: readonly string[];
  /** Without it nobody can say which of the files it sets. */
  sets?: unknown;
}

/** What a group decision sets besides the marks. */
export const lookAt = (filePaths: readonly string[]) => `look at ${filePaths[0]}`;

export function areIn(groups: readonly Group[], files: readonly string[]): boolean {
  const inList = new Set(groups.flatMap((group) => group.items.map((row) => row.file_path)));
  return files.every((path) => inList.has(path));
}

type State = ReadonlyMap<string, string | boolean>;

/** The marks, and whether each group is handled, by file and by the word for its group. */
const stateOf = (groups: readonly Group[]): State =>
  new Map(
    groups.flatMap((group) =>
      group.items.flatMap((row): [string, string | boolean][] => [
        [row.file_path, row.user_decision],
        [lookAt([row.file_path]), group.handled ?? false],
      ])
    )
  );

/** What the press makes of these groups, where that is something else, among `only`. */
function changedIn(groups: Group[], change: Change, only: readonly string[]) {
  const [before, after] = [stateOf(groups), stateOf(change(groups))];
  return only
    .filter((one) => before.get(one) !== after.get(one))
    .map((one) => [one, after.get(one)] as const);
}

/**
 * Is it in the list? Only what no later press has set (`left`) can tell.
 * @param unsure also what a later one has set that nobody knows about either: when that is
 *   as this press would have made it, it can be from here
 */
export function foundIn(
  groups: Group[],
  { change, files, sets }: WhatItDoes,
  left: readonly string[],
  sentTo: Group[] = groups,
  unsure: readonly string[] = left
): Found {
  if (change === undefined || !areIn(groups, files)) return "cannot tell";
  if (change(groups) === groups) return "here";
  if (sets === undefined) return "not here";
  if (changedIn(groups, change, left).length === 0) return "here";
  // A press is saved as a whole. When a part of it has come, it was saved and something
  // else has changed the rest, or something else has made that part.
  const now = stateOf(groups);
  const hasCome = changedIn(sentTo, change, unsure).some(([one, value]) => now.get(one) === value);
  return hasCome ? "cannot tell" : "not here";
}
