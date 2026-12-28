// Every number of the simple way comes from the pairs, so that "keep this one too"
// changes all of them at once.

import { KINDS, type Cleared, type Kind, type Overview, type Pair } from "./types";

export interface Sum {
  files: number;
  bytes: number;
}

export interface Totals extends Sum {
  videos: number;
  /** Files the user keeps too. */
  kept: number;
  /** Files of the search that stay on the disk. */
  stay: number;
  kinds: Record<Kind, Sum>;
}

/** A Live Photo is a photo and its clips. */
export const filesOf = (pair: Pair): number => 1 + pair.clips.length;

export const bytesOf = (pair: Pair): number =>
  pair.clips.reduce((sum, clip) => sum + clip, pair.copy.bytes);

export const addPair = (sum: Sum | undefined, pair: Pair): Sum => ({
  files: (sum?.files ?? 0) + filesOf(pair),
  bytes: (sum?.bytes ?? 0) + bytesOf(pair),
});

export function totalsOf(result: Pick<Overview, "pairs" | "looked_at" | "deleted">): Totals {
  const kinds = Object.fromEntries(
    KINDS.map((kind) => [kind, { files: 0, bytes: 0 }])
  ) as Record<Kind, Sum>;
  let all: Sum = { files: 0, bytes: 0 };
  let videos = 0;
  let kept = 0;
  for (const pair of result.pairs) {
    if (pair.kept) {
      kept += filesOf(pair);
      continue;
    }
    all = addPair(all, pair);
    kinds[pair.why] = addPair(kinds[pair.why], pair);
    videos += pair.clips.length + (pair.copy.video ? 1 : 0);
  }
  const stay = Math.max(0, result.looked_at - result.deleted - all.files);
  return { ...all, videos, kept, stay, kinds };
}

/** What can still be in the Recycle Bins: one that is too small keeps only what it holds. */
export const bytesInBins = (last: Cleared): number =>
  Object.values(last.places)
    .filter((place) => place.kind === "bin")
    .reduce((sum, place) => sum + Math.min(place.bytes, place.size ?? place.bytes), 0);

/** The step the app opens on. */
export function homeOf(result: Overview | null): "start" | "older" | "found" | "nothing" | "done" {
  if (result === null) return "start";
  if (result.is_older) return "older";
  if (result.pairs.some((pair) => !pair.kept)) return "found";
  return result.last === null ? "nothing" : "done";
}
