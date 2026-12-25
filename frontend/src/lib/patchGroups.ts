// Changes to a few files of a long list. Pure: the groups that do not change stay
// the same objects, so nothing on the screen but the changed rows is drawn again.
import type { FileRow, Group, RowState } from "../api/types";
import { onePerFile, rowsAfter, type GroupState } from "./groupState";

/** Gives the list with one change in it. */
export type Change = (groups: Group[]) => Group[];

type RowPatch = Partial<Pick<FileRow, "user_decision" | "is_locked">>;

/**
 * Change the groups that hold one of `paths`. Looking through 25,000 files takes
 * a few milliseconds here; inside a store update it took about a hundred.
 */
function patchGroups(
  groups: Group[],
  paths: { has(path: string): boolean },
  patch: (group: Group) => Group
): Group[] {
  let isChanged = false;
  const next = groups.map((group) => {
    if (!group.items.some((row) => paths.has(row.file_path))) return group;
    const patched = patch(group);
    isChanged ||= patched !== group;
    return patched;
  });
  return isChanged ? next : groups;
}

function patchItems(group: Group, patches: ReadonlyMap<string, RowPatch>): Group {
  let isChanged = false;
  const items = group.items.map((row) => {
    const next = { ...row, ...patches.get(row.file_path) };
    if (next.user_decision === row.user_decision && next.is_locked === row.is_locked) return row;
    isChanged = true;
    return next;
  });
  return isChanged ? { ...group, items } : group;
}

/**
 * The answer to a mark asks for the change the press has made already: give the
 * same objects then, so 25,000 marked files are neither built nor compared twice.
 */
function remembered(change: Change): Change {
  let last: { from: Group[]; to: Group[] } | null = null;
  return (groups) => {
    if (last?.from !== groups) last = { from: groups, to: change(groups) };
    return last.to;
  };
}

const withHandled = (group: Group, handled: boolean): Group =>
  (group.handled ?? false) === handled ? group : { ...group, handled };

/** The same mark on every file. A locked file the user confirmed loses its lock. */
export function markFiles(
  paths: readonly string[],
  decision: FileRow["user_decision"],
  confirmedLocked: readonly string[] = []
): Change {
  const confirmed = new Set(confirmedLocked);
  const patches = new Map<string, RowPatch>(
    paths.map((path) => [
      path,
      confirmed.has(path)
        ? { user_decision: decision, is_locked: false }
        : { user_decision: decision },
    ])
  );
  return remembered((groups) =>
    patchGroups(groups, patches, (group) => patchItems(group, patches))
  );
}

export function lockFiles(paths: readonly string[], locked: boolean): Change {
  const patches = new Map(paths.map((path) => [path, { is_locked: locked }]));
  return remembered((groups) =>
    patchGroups(groups, patches, (group) => patchItems(group, patches))
  );
}

/** Mark and lock of each row as given; `handled` is for the groups of its files. */
export function setRows(
  rows: readonly RowState[],
  handled?: { filePaths: readonly string[]; value: boolean }
): Change {
  const patches = new Map(
    rows.map((row) => [row.file_path, { user_decision: row.decision, is_locked: row.locked }])
  );
  const decided = new Set(handled?.filePaths);
  return (groups) => {
    const next = patchGroups(groups, patches, (group) => patchItems(group, patches));
    if (handled === undefined) return next;
    return patchGroups(next, decided, (group) => withHandled(group, handled.value));
  };
}

/** Nothing in it is marked for delete any more. */
export function withoutDeletes(groups: Group[]): Group[] {
  const marked = groups
    .flatMap((group) => group.items)
    .filter((row) => row.user_decision === "delete")
    .map((row) => row.file_path);
  return markFiles(marked, "")(groups);
}

/** What POST /api/action/decide-group does to the group of `filePath`. */
export function decideGroupOf(
  filePath: string,
  wanted: GroupState,
  confirmedLocked: readonly string[]
): Change {
  return (groups) =>
    patchGroups(groups, new Set([filePath]), (group) => {
      const rows = rowsAfter(onePerFile(group.items), wanted, confirmedLocked);
      return withHandled(setRows(rows)([group])[0], true);
    });
}

/** `next`, with the objects of `shown` for every group that says the same. */
export function keepSameGroups(shown: Group[], next: Group[]): Group[] {
  if (shown === next) return shown;
  let isChanged = shown.length !== next.length;
  const kept = next.map((group, i) => {
    const old = shown[i];
    if (old === group || (old !== undefined && sameGroup(old, group))) return old;
    isChanged = true;
    return group;
  });
  return isChanged ? kept : shown;
}

function sameGroup(a: Group, b: Group): boolean {
  return (
    a.items.length === b.items.length &&
    a.items.every((row, i) => row === b.items[i] || sameFields(row, b.items[i])) &&
    sameFields({ ...a, items: null }, { ...b, items: null })
  );
}

function sameFields<T extends object>(a: T, b: T): boolean {
  const keys = Object.keys(a) as (keyof T)[];
  return keys.length === Object.keys(b).length && keys.every((key) => a[key] === b[key]);
}
