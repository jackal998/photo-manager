// From a choice to what the server is asked to save. The request is always the
// complete wanted state of the group, clips included.

import { orderFiles, sameAsSuggestion } from "./choice";
import { clipMarks, splitClips } from "./clips";
import type { Choice, DecideRow } from "./types";
import { markOf, savedMark } from "./types";

export interface DecideRequest {
  delete_paths: string[];
  lock_paths: string[];
}

export interface RequestOptions {
  /** A saves "keep all" and never sets a lock, also when it equals the suggestion. */
  key: "enter" | "keep-all";
  /** The lock question was answered with "Unlocked only". */
  unlockedOnly?: boolean;
}

const wouldChange = (row: DecideRow, choice: Choice) =>
  markOf(choice, row.file_path) !== savedMark(row);

/**
 * The locked pictures this choice would change. When there are any, the lock
 * question opens before anything is saved. A locked clip never opens it.
 */
export function lockedThatWouldChange(
  items: readonly DecideRow[],
  choice: Choice
): DecideRow[] {
  return orderFiles(items).filter(
    (row) => row.is_locked && wouldChange(row, choice)
  );
}

/** The choice after "Unlocked only": locked pictures stay as they are. */
export function withoutLocked(
  items: readonly DecideRow[],
  choice: Choice
): Choice {
  const locked = lockedThatWouldChange(items, choice);
  return new Map([
    ...choice,
    ...locked.map((row) => [row.file_path, savedMark(row)] as const),
  ]);
}

/**
 * The files "Keep best" locks. It does so when the user chose the suggestion,
 * so this looks at the choice before "Unlocked only" is applied. A Skip row
 * stays on Skip and is not locked.
 */
function lockPaths(
  items: readonly DecideRow[],
  choice: Choice,
  options: RequestOptions
): string[] {
  if (options.key !== "enter" || !sameAsSuggestion(items, choice)) return [];
  return orderFiles(items)
    .filter(
      (row) =>
        row.suggestion === "keep" &&
        row.user_decision !== "ignore" &&
        !(options.unlockedOnly && row.is_locked)
    )
    .map((row) => row.file_path);
}

export function buildRequest(
  items: readonly DecideRow[],
  choice: Choice,
  options: RequestOptions
): DecideRequest {
  const saved = options.unlockedOnly ? withoutLocked(items, choice) : choice;
  const clips = clipMarks(splitClips(items), saved);
  return {
    // In list order. A clip's own mark decides for it, so a locked clip is
    // listed exactly when it is marked now, and the server changes nothing.
    delete_paths: items
      .map((row) => row.file_path)
      .filter(
        (path) => (clips.get(path) ?? markOf(saved, path)) === "delete"
      ),
    lock_paths: lockPaths(items, choice, options),
  };
}
