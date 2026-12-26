// The undo toast of a Set Action bulk apply (#1009): the prior decision and lock
// of every row the write touched, so its Undo is the same PATCH the toolbar's
// bulk verbs use.
import type { BulkDecideResult, DecisionValue, Group } from "../api/types";
import type { KeepBestSnapshotRow, UndoToast } from "../store/types";

/**
 * The message after an Undo, when there is something to say: fewer files went back than
 * the action's message had named, or there was nothing to take back any more.
 *
 * @param left files that stay as they are, because they were touched since
 * @param groupNumber the group that is open again, when it was a decision about one
 */
export function undoneToast(
  nextId: () => number,
  { restored, left, named = restored }: { restored: number; left: number; named?: number },
  groupNumber: number | null = null
): UndoToast | null {
  const isWhole = left === 0 && restored >= named;
  if (isWhole && (restored > 0 || groupNumber !== null)) return null;
  return {
    id: nextId(),
    kind: "undone",
    groupNumber,
    decision: null,
    affectedCount: restored,
    leftCount: left,
    lockedCount: 0,
    snapshot: [],
    undoing: false,
  };
}

const DECISION_BY_ACTION: Record<string, DecisionValue> = {
  "": "",
  delete: "delete",
  __ignore__: "ignore",
};

/**
 * @param before       The groups as they were before the write.
 * @param confirmed    Locked rows the lock dialog named; the write unlocked them,
 *                     even when this screen had not read that lock yet.
 * @param lockedCount  Locked rows "Unlocked only" left out.
 * @returns null when the write changed nothing, so there is nothing to undo.
 */
export function bulkApplyToast(
  before: readonly Group[],
  result: BulkDecideResult,
  action: string,
  confirmed: readonly string[],
  lockedCount: number
): Omit<UndoToast, "id"> | null {
  const freed = new Set(result.freed_clips);
  const written = new Set([...result.affected_paths, ...freed]);
  const named = new Set(confirmed);
  let snapshot: KeepBestSnapshotRow[] = [];
  for (const group of before) {
    for (const row of group.items) {
      if (!written.has(row.file_path)) continue;
      snapshot.push({
        file_path: row.file_path,
        decision: row.user_decision,
        locked: row.is_locked || named.has(row.file_path),
        ...(freed.has(row.file_path) ? { made: "" } : {}),
      });
    }
  }

  const base = { groupNumber: null, lockedCount, undoing: false };
  if (result.action_applied === "decision") {
    const decision = DECISION_BY_ACTION[action] ?? "";
    // A row that already had this decision did not change, unless the write
    // cleared its lock. Counting it would also let the same apply, run twice,
    // replace the first one's Undo with one that restores nothing.
    snapshot = snapshot.filter((row) => row.decision !== decision || row.locked);
    if (snapshot.length === 0) return null;
    return {
      ...base,
      kind: "bulk-decision",
      decision,
      affectedCount: snapshot.length,
      snapshot,
    };
  }

  // A lock verb: a row that already had that lock did not change.
  const locks = result.action_applied === "lock";
  snapshot = snapshot.filter((row) => row.locked !== locks);
  if (snapshot.length === 0) return null;
  return {
    ...base,
    kind: locks ? "bulk-lock" : "bulk-unlock",
    decision: null,
    affectedCount: snapshot.length,
    snapshot,
  };
}
