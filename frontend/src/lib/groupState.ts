// What a decision about a whole group means for its rows. Pure: the store sends
// the state to POST /api/action/decide-group and shows it before the answer.
import type { DecisionValue, FileRow, Group, RowState } from "../api/types";

/** The complete wanted state of a group: every row not named here is kept. */
export interface GroupState {
  deletePaths: readonly string[];
  lockPaths: readonly string[];
}

/** What "Keep best" does. A mark on a row it has no opinion about stays. */
export function keepBestState(items: readonly FileRow[]): GroupState {
  const pathsWhere = (test: (row: FileRow) => boolean) =>
    items.filter(test).map((row) => row.file_path);
  return {
    deletePaths: pathsWhere(
      (row) =>
        row.suggestion === "delete" ||
        (row.suggestion == null && row.user_decision === "delete")
    ),
    lockPaths: pathsWhere((row) => row.suggestion === "keep"),
  };
}

/** The marks as they are now: "Done, as marked", and "Keep all" when there are none. */
export function asMarkedState(items: readonly FileRow[]): GroupState {
  return {
    deletePaths: items
      .filter((row) => row.user_decision === "delete")
      .map((row) => row.file_path),
    lockPaths: [],
  };
}

// Weakest first: what counts when a list holds one file in two rows.
const DECISIONS: readonly DecisionValue[] = ["", "ignore", "delete"];

/**
 * One row per file. Some lists hold a file in two rows; a mark or a lock on
 * either holds for the file, as on the server.
 */
export function onePerFile<Row extends Pick<FileRow, "file_path" | "user_decision" | "is_locked">>(
  items: readonly Row[]
): Row[] {
  const byPath = new Map<string, Row>();
  for (const row of items) {
    const other = byPath.get(row.file_path);
    const isStronger =
      other !== undefined &&
      DECISIONS.indexOf(other.user_decision) > DECISIONS.indexOf(row.user_decision);
    byPath.set(
      row.file_path,
      other === undefined
        ? row
        : {
            ...row,
            user_decision: isStronger ? other.user_decision : row.user_decision,
            is_locked: row.is_locked || other.is_locked,
          }
    );
  }
  return [...byPath.values()];
}

/**
 * The group a press is about. Its number is its place in the list and changes with
 * it, so what was opened earlier (a menu, a question) is found by its files.
 */
export function findGroup(
  groups: readonly Group[],
  groupNumber: number,
  filePaths?: readonly string[]
): Group | undefined {
  return groups.find((group) =>
    filePaths === undefined
      ? group.group_number === groupNumber
      : group.items.some((row) => row.file_path === filePaths[0])
  );
}

/**
 * For each list of files the first group with one of them. The groups are gone through once,
 * for a page can be some hundred groups. No file is in two of the lists.
 */
export function groupsHaving(
  groups: readonly Group[],
  lists: readonly (readonly string[])[]
): (Group | undefined)[] {
  const place = new Map(lists.flatMap((paths, at) => paths.map((path) => [path, at] as const)));
  const found = lists.map((): Group | undefined => undefined);
  for (const group of groups) {
    for (const row of group.items) {
      const at = place.get(row.file_path);
      if (at !== undefined) found[at] ??= group;
    }
  }
  return found;
}

/** The group of the first file of each list, as `findGroup` finds it. */
export const groupsOfFirst = (groups: readonly Group[], lists: readonly (readonly string[])[]) =>
  groupsHaving(groups, lists.map((paths) => paths.slice(0, 1)));

export function rowState(row: FileRow): RowState {
  return { file_path: row.file_path, decision: row.user_decision, locked: row.is_locked };
}

/**
 * The rows as the server will leave them. A Skip row that is not named stays
 * Skip. A locked row the user confirmed loses its lock when its mark changes.
 */
export function rowsAfter(
  items: readonly FileRow[],
  wanted: GroupState,
  confirmedLocked: readonly string[] = []
): RowState[] {
  const deletes = new Set(wanted.deletePaths);
  const locks = new Set(wanted.lockPaths);
  const confirmed = new Set(confirmedLocked);
  return items.map((row) => {
    const now = rowState(row);
    if (locks.has(row.file_path)) return { ...now, decision: "", locked: true };
    const decision = deletes.has(row.file_path)
      ? "delete"
      : now.decision === "delete"
        ? ""
        : now.decision;
    if (decision === now.decision) return now;
    return { ...now, decision, locked: now.locked && !confirmed.has(row.file_path) };
  });
}

/** Locked rows whose mark this state would change: the user is asked about these. */
export function lockedThatWouldChange(
  items: readonly FileRow[],
  wanted: GroupState
): string[] {
  const after = rowsAfter(items, wanted);
  return items
    .filter((row, i) => row.is_locked && after[i].decision !== row.user_decision)
    .map((row) => row.file_path);
}

/** The same state with the given locked rows left exactly as they are now. */
export function withoutLocked(
  items: readonly FileRow[],
  wanted: GroupState,
  lockedPaths: readonly string[]
): GroupState {
  const left = new Set(lockedPaths);
  const marked = items
    .filter((row) => left.has(row.file_path) && row.user_decision === "delete")
    .map((row) => row.file_path);
  return {
    deletePaths: [...wanted.deletePaths.filter((path) => !left.has(path)), ...marked],
    lockPaths: wanted.lockPaths.filter((path) => !left.has(path)),
  };
}

export function sameRow(a: RowState, b: RowState): boolean {
  return a.decision === b.decision && a.locked === b.locked;
}

/** `rows` with the rows of `changes` in place of the ones they name. */
export function mergeRows(
  rows: readonly RowState[],
  changes: readonly RowState[]
): RowState[] {
  const byPath = new Map(changes.map((row) => [row.file_path, row]));
  return rows.map((row) => byPath.get(row.file_path) ?? row);
}

/** The rows of `before` that are different in `after`. */
export function changedRows(
  before: readonly RowState[],
  after: readonly RowState[]
): RowState[] {
  const byPath = new Map(after.map((row) => [row.file_path, row]));
  return before.filter((row) => {
    const now = byPath.get(row.file_path);
    return now !== undefined && !sameRow(row, now);
  });
}
