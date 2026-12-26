// "Needs your look" (PR-3) — which rows and groups sit below the confirm
// threshold the user chose in the scan dialog.
//
// The backend computes each row's level (`confidence_level`); this module only
// compares it with the threshold. It never copies an English label. A row with
// no level (null / absent: a Ref-tier passenger or an old shape) is ignored, so
// it never flags its group. An unknown level flags the row, so a value the
// client does not recognise stays visible rather than hiding a decision.

import type { ConfirmBelow, FileRow, Group } from "@/api/types";
import { listedGroups } from "@/lib/listed";

const LEVEL_RANK: Readonly<Record<"low" | "medium" | "high", number>> = {
  low: 0,
  medium: 1,
  high: 2,
};

/** True when the row's level ranks under `below`; see the module header. */
export function rowNeedsLook(
  row: Pick<FileRow, "confidence_level">,
  below: ConfirmBelow
): boolean {
  const level: string | null | undefined = row.confidence_level;
  if (level === undefined || level === null) return false;
  if (!Object.prototype.hasOwnProperty.call(LEVEL_RANK, level)) return true;
  return LEVEL_RANK[level as "low" | "medium" | "high"] < LEVEL_RANK[below];
}

/**
 * True when something in the group is open under `below` (R-REVIEW-10). The server says
 * so in `question`; the rows count too, because the window may have taken the file it
 * was about out of the group since.
 */
export function groupNeedsLook(group: Group, below: ConfirmBelow): boolean {
  const { question } = group;
  if (question === null) return false;
  if (question !== undefined && LEVEL_RANK[question] >= LEVEL_RANK[below]) return false;
  return group.items.some((row) => rowNeedsLook(row, below));
}

/** A copy that Keep best would mark and that nobody has marked yet. */
export function hasCopyToMark(rows: readonly FileRow[]): boolean {
  return rows.some((row) => row.suggestion === "delete" && row.user_decision !== "delete");
}

/** True when the group holds photos of different moments, and nothing is left to do. */
export function hasNothingToDo(group: Group): boolean {
  return group.question == null && group.other_moments === true && !hasCopyToMark(group.items);
}

/** What a group is to the user: still to look at, decided, photos of different moments
 *  with nothing to do, or never in question. "Handled" on the last says nothing. */
export type Look = "left" | "handled" | "similar" | "none";

export function groupLook(group: Group, below: ConfirmBelow): Look {
  const open = groupNeedsLook(group, below)
    ? "left"
    : // A question that the user leaves to the app is still none that the photos answer.
      group.other_moments && group.question == null
      ? "similar"
      : "none";
  return open !== "none" && group.handled ? "handled" : open;
}

/** The number of GROUPS (not rows) under each of the three switches. */
export function countLook(
  groups: readonly Group[],
  below: ConfirmBelow
): Record<Look, number> {
  const count = { left: 0, handled: 0, similar: 0, none: 0 };
  for (const group of listedGroups(groups)) count[groupLook(group, below)] += 1;
  return count;
}
