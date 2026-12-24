// The list after a write, when the server sent only the groups the write touched.
import type { BulkDecideResult, Group } from "../api/types";

/**
 * @returns the whole new list, or null when the sent groups do not fit the list
 *          shown: another window or a new scan changed the groups since it was
 *          loaded, so their numbers may mean other files now. Load it again then.
 */
export function mergeGroups(
  shown: Group[],
  result: Pick<BulkDecideResult, "groups" | "groups_partial">
): Group[] | null {
  if (!result.groups_partial) return result.groups;
  const sent = new Map(result.groups.map((group) => [group.group_number, group]));
  let fitting = 0;
  const merged = shown.map((group) => {
    const fresh = sent.get(group.group_number);
    if (fresh === undefined || !sameFiles(group, fresh)) return group;
    fitting += 1;
    return fresh;
  });
  return fitting === sent.size ? merged : null;
}

function sameFiles(a: Group, b: Group): boolean {
  if (a.items.length !== b.items.length) return false;
  const paths = new Set(a.items.map((row) => row.file_path));
  return b.items.every((row) => paths.has(row.file_path));
}
