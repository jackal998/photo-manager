// What the page of pairs shows, and in which order.

import type { TextKey } from "./english";
import { KINDS, type Kind, type Pair } from "./types";

export const KIND_TEXTS: Record<Kind, { name: TextKey; about: TextKey }> = {
  same_file: { name: "k1", about: "k1_d" },
  same_photo: { name: "k2", about: "k2_d" },
  smaller: { name: "k3", about: "k3_d" },
};

export const REASONS: Record<Kind, TextKey> = {
  same_file: "see_r1",
  same_photo: "see_r2",
  smaller: "see_r3",
};

export const PAGE = 6;
const OF_EACH_KIND = 2;

/** The same text gives the same numbers: "Previous" must show the same examples again. */
function randomFrom(text: string): () => number {
  let state = 2166136261;
  for (let at = 0; at < text.length; at += 1) {
    state = Math.imul(state ^ text.charCodeAt(at), 16777619);
  }
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed;
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffled<T>(items: readonly T[], random: () => number): T[] {
  const mixed = [...items];
  for (let at = mixed.length - 1; at > 0; at -= 1) {
    const other = Math.floor(random() * (at + 1));
    [mixed[at], mixed[other]] = [mixed[other], mixed[at]];
  }
  return mixed;
}

/** Pages of 6, two of each kind; when a kind runs out, the others fill up. `seed` is the
 * moment of the search. */
export function examples(pairs: readonly Pair[], seed: string): Pair[] {
  const random = randomFrom(seed);
  const waiting = KINDS.map((kind) => shuffled(pairs.filter((pair) => pair.why === kind), random));
  const at = KINDS.map(() => 0);
  const order: Pair[] = [];
  while (order.length < pairs.length) {
    const page: Pair[][] = KINDS.map(() => []);
    const take = (kind: number) => {
      const next = waiting[kind][at[kind]];
      if (next === undefined) return false;
      at[kind] += 1;
      page[kind].push(next);
      return true;
    };
    for (let round = 0; round < OF_EACH_KIND; round += 1) KINDS.forEach((_, kind) => take(kind));
    for (let isMore = true; isMore; ) {
      isMore = false;
      KINDS.forEach((_, kind) => {
        if (page.flat().length < PAGE && take(kind)) isMore = true;
      });
    }
    order.push(...page.flat());
  }
  return order;
}

const pixels = (file: Pair["copy"]): number => (file.width ?? 0) * (file.height ?? 0);

function shrinkOf(pair: Pair): number {
  const small = pixels(pair.copy);
  return small === 0 ? 0 : pixels(pair.stays) / small;
}

const BY_PATH = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Smaller copies: the largest difference first. The others by folder and name. */
export function ofKind(pairs: readonly Pair[], kind: Kind): Pair[] {
  const some = pairs.filter((pair) => pair.why === kind);
  const byPath = (a: Pair, b: Pair) => BY_PATH.compare(a.copy.path, b.copy.path);
  return kind === "smaller"
    ? some.sort((a, b) => shrinkOf(b) - shrinkOf(a) || byPath(a, b))
    : some.sort(byPath);
}
