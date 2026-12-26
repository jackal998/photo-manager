// Which groups the list shows.
//
// A stricter way of grouping can leave a marked file alone that a wider one shows in a
// group. Execute deletes it, so it stays in `manifest.groups`, as a group with a number
// below zero (core/models.py, PhotoGroup.is_listed): one file, or a Live Photo and its clip. Everything that counts,
// names or sends files reads `manifest.groups`; only what draws or counts GROUPS leaves
// it out. So a place that forgets this shows one file too many, and never one too few.
import type { Group } from "@/api/types";

export const isListed = (group: Pick<Group, "group_number">): boolean => group.group_number >= 0;

const known = new WeakMap<readonly Group[], readonly Group[]>();

/** The groups of the list; the same array when it has no other ones, as nearly always. */
export function listedGroups(groups: readonly Group[]): readonly Group[] {
  const before = known.get(groups);
  if (before !== undefined) return before;
  const listed = groups.every(isListed) ? groups : groups.filter(isListed);
  known.set(groups, listed);
  return listed;
}
