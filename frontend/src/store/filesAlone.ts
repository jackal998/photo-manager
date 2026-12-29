// The files of an Undo that are in no group of the list now.
//
// A stricter way of grouping leaves a photo alone that a wider one shows in a group, and
// then the list has it only while it is marked (lib/listed.ts). An Undo pressed in that way
// is about such a file too. At the press it counts as the action left it, for a mark would
// have kept it in the list. Before anything is sent the widest way is read, which shows
// every file of the review that belongs to a group: a file that is not there either was
// skipped or deleted somewhere else, and gets no delete mark back (lib/undoRows.ts).

import { getGrouping } from "../api/client";
import type { Group } from "../api/types";
import { isKnownWay, WIDEST_WAY } from "../lib/regroup";
import type { FileChange } from "../lib/undoRows";
import type { ManifestState } from "./types";

const pathsIn = (groups: readonly Group[]) =>
  new Set(groups.flatMap((group) => group.items.map((row) => row.file_path)));

const canBeAlone = ({ after }: FileChange) => after !== "gone" && !after.decision;

export function filesAlone(manifest: () => Pick<ManifestState, "grouping">) {
  const leavesAlone = () => {
    const { grouping } = manifest();
    return isKnownWay(grouping) && grouping !== WIDEST_WAY;
  };
  /** Looked for in every way, and not found. */
  let gone: ReadonlySet<string> = new Set();
  let found: readonly Group[] = [];
  let last: { from: readonly FileChange[]; gone: object; to: readonly FileChange[] } | null = null;

  return {
    /** The same changes, and which of their files can be missing in the list. */
    in(changes: readonly FileChange[]): readonly FileChange[] {
      if (!leavesAlone()) return changes;
      // The same array for the same question: the Undo compares it (undoOnItsWay).
      if (last?.from !== changes || last.gone !== gone) {
        const to = changes.map((change) =>
          canBeAlone(change) && !gone.has(change.before.file_path)
            ? { ...change, mayBeHidden: true }
            : change
        );
        last = { from: changes, gone, to };
      }
      return last.to;
    },

    /** Looks for those of `paths` that `groups` of the list does not have. */
    async read(list: string, groups: readonly Group[], paths: readonly string[]): Promise<void> {
      found = [];
      const listed = pathsIn(groups);
      const missing = paths.filter((path) => !listed.has(path));
      if (missing.length === 0 || !leavesAlone()) return;
      const widest = await getGrouping(list, WIDEST_WAY);
      found = widest.groups
        .map((group) => ({
          ...group,
          items: group.items.filter((row) => !listed.has(row.file_path)),
        }))
        .filter((group) => group.items.length > 0);
      const alone = pathsIn(found);
      gone = new Set(missing.filter((path) => !alone.has(path)));
    },

    /** `groups` of the list, and what `read` has found. */
    withThem: (groups: readonly Group[]): readonly Group[] => [...groups, ...found],
  };
}
