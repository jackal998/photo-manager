// Which two pictures are shown large: from five files up, and in the close-up.

import type { Choice, DecideRow } from "./types";
import { markOf } from "./types";

export interface Pair {
  left: string;
  /** Null when there is only one picture. */
  right: string | null;
}

/**
 * Left: the kept picture with the lowest number, or number 1 if none is kept.
 * Right: the picture at the cursor. When that is the left one, the next number
 * (after the last one, number 1).
 *
 * @param pictures The pictures in the order of their numbers.
 */
export function largePair(
  pictures: readonly DecideRow[],
  choice: Choice,
  cursor: string
): Pair | null {
  const paths = pictures.map((row) => row.file_path);
  const left =
    paths.find((path) => markOf(choice, path) === "keep") ?? paths[0];
  if (left === undefined) return null;
  if (cursor !== left && paths.includes(cursor)) return { left, right: cursor };
  const next = paths[(paths.indexOf(left) + 1) % paths.length];
  return { left, right: next === undefined || next === left ? null : next };
}

/** The same rule without videos: a video has no close-up. */
export function closeUpPair(
  pictures: readonly DecideRow[],
  choice: Choice,
  cursor: string
): Pair | null {
  return largePair(
    pictures.filter((row) => row.media_type !== "video"),
    choice,
    cursor
  );
}
