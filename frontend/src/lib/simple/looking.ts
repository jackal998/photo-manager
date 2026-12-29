// What the page of pairs shows, and in which order.

import type { TextKey } from "./english";
import type { Cleared, Kind, Overview, Pair } from "./types";

export const KIND_TEXTS: Record<Kind, { name: TextKey; about: TextKey }> = {
  same_file: { name: "k1", about: "k1_d" },
  same_photo: { name: "k2", about: "k2_d" },
};

export const REASONS: Record<Kind, TextKey> = {
  same_file: "see_r1",
  same_photo: "see_r2",
};

export function doneHeading(last: Cleared): TextKey {
  if (last.interrupted) return "done_cut_h";
  if ((last.left.stopped ?? 0) > 0) return "done_stop_h";
  return last.files === 0 ? "done_zero_h" : "done_h";
}

export const PAGE = 6;

/** The pairs that may go, in the order of the examples. */
export const examplesOf = ({ pairs, examples }: Pick<Overview, "pairs" | "examples">): Pair[] =>
  examples.map((at) => pairs[at]).filter((pair) => !pair.kept);

const BY_PATH = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** By folder and name. */
export const ofKind = (pairs: readonly Pair[], kind: Kind): Pair[] =>
  pairs.filter((pair) => pair.why === kind).sort((a, b) => BY_PATH.compare(a.copy.path, b.copy.path));
