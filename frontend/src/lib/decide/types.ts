// Shared shapes of the "Decide one by one" logic.
//
// The two row fields and the group flag come from GET /api/manifest. They are
// declared here because api/types.ts does not carry them yet; once it does,
// DecideRow and DecideGroup can become plain aliases of FileRow and Group.

import type { FileRow, Group } from "@/api/types";

export interface DecideRow extends FileRow {
  /** What "Keep best" does to this row; null = it leaves the row alone. */
  suggestion: "keep" | "delete" | null;
  /** The same value on a still and a clip of one Live Photo capture. */
  live_capture: string | null;
}

export interface DecideGroup extends Omit<Group, "items"> {
  items: DecideRow[];
  /** The user decided this whole group. */
  handled: boolean;
}

export type Mark = "keep" | "delete";

/** What the pictures of a group show now, by file path. Never holds a clip. */
export type Choice = ReadonlyMap<string, Mark>;

/** The mark a file has in the manifest. Skip counts as kept. */
export function savedMark(row: Pick<FileRow, "user_decision">): Mark {
  return row.user_decision === "delete" ? "delete" : "keep";
}

/** A path the choice does not know is kept: never mark what was not shown. */
export function markOf(choice: Choice, path: string): Mark {
  return choice.get(path) ?? "keep";
}
