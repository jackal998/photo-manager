// What the question before a clearing says: which files go now, and where, drive by drive.

import { addPair, bytesOf, type Sum } from "./numbers";
import type { Overview, Pair } from "./types";

export interface Row extends Sum {
  drives: string[];
}

/** The bytes that still fit in the Recycle Bins, by drive; null where nobody can say. */
export type Rooms = Readonly<Record<string, number | null>>;

export interface Question extends Sum {
  /** One place asks a short question of its own. */
  mode: "bin" | "nas" | "gone" | "multi";
  drives: number;
  bins: Row[];
  nas: Row[];
  /** Without a bin: these go only when the user ticks them. */
  gone: Row[];
  /** What the rows are about. */
  pairs: Pair[];
  /** No room in the Recycle Bin: these stay for now. */
  waiting: Row[];
  /** Nobody can say how much room there is: these stay as well. */
  unknown: Row[];
  /** Their drive does not answer: these stay too, and there is nothing to tick. */
  away: Row[];
}

const together = (rows: Row[]): Row => ({
  drives: rows.flatMap((row) => row.drives),
  files: rows.reduce((sum, row) => sum + row.files, 0),
  bytes: rows.reduce((sum, row) => sum + row.bytes, 0),
});

const rowsOf = (pairs: Pair[]): Row[] => {
  const sums: Record<string, Sum> = {};
  for (const pair of pairs) sums[pair.drive] = addPair(sums[pair.drive], pair);
  return Object.keys(sums)
    .sort()
    .map((drive) => ({ drives: [drive], ...sums[drive] }));
};

/** Windows may delete for good what is in a bin longest when more goes in than fits. */
function whatFits(pairs: Pair[], hasLimit: (drive: string) => boolean, rooms: Rooms): [Pair[], Pair[]] {
  const units = new Map<string | number, Pair[]>();
  for (const pair of pairs) {
    const key = pair.unit ?? pair.copy.path;
    units.set(key, [...(units.get(key) ?? []), pair]);
  }
  const left: Record<string, number> = {};
  const now: Pair[] = [];
  const later: Pair[] = [];
  for (const unit of units.values()) {
    const { drive } = unit[0];
    left[drive] ??= hasLimit(drive) ? (rooms[drive] ?? 0) : Infinity;
    const needs = unit.reduce((sum, pair) => sum + bytesOf(pair), 0);
    const isIn = needs <= left[drive];
    if (isIn) left[drive] -= needs;
    (isIn ? now : later).push(...unit);
  }
  return [now, later];
}

export function questionOf({ pairs, drives }: Pick<Overview, "pairs" | "drives">, rooms: Rooms = {}): Question {
  const hasLimit = (drive: string) => drives[drive]?.kind === "bin" && drives[drive].size !== null;
  const isAway = (pair: Pair) => (drives[pair.drive]?.kind ?? "away") === "away";
  const open = pairs.filter((pair) => !pair.kept);
  const [now, later] = whatFits(open.filter((pair) => !isAway(pair)), hasLimit, rooms);
  const isKnown = (row: Row) => typeof rooms[row.drives[0]] === "number";
  const kindOf = (row: Row) => drives[row.drives[0]].kind;
  const rows = rowsOf(now);
  const each = rows.filter((row) => kindOf(row) === "bin");
  const nas = rows.filter((row) => kindOf(row) === "nas_bin");
  const gone = rows.filter((row) => kindOf(row) === "gone");
  // The user sees one Recycle Bin, however many drives fill it.
  const bins = each.length > 1 ? [together(each)] : each;
  const isMixed = [bins, nas, gone].filter((part) => part.length > 0).length > 1;
  const mode = isMixed ? "multi" : nas.length > 0 ? "nas" : gone.length > 0 ? "gone" : "bin";
  const { files, bytes } = together(rows);
  return {
    mode,
    drives: rows.length,
    bins,
    nas,
    gone,
    files,
    bytes,
    pairs: now,
    waiting: rowsOf(later).filter(isKnown),
    unknown: rowsOf(later).filter((row) => !isKnown(row)),
    away: rowsOf(open.filter(isAway)),
  };
}

export interface Agreed {
  files: number;
  /** The copies, without the clips of Live Photos. */
  paths: string[];
  /** Of these, how many are deleted for good. */
  forGood: number;
  /** The drives without a bin that were ticked. */
  goneDrives: string[];
  /** The drives that did not answer: why their files stay. */
  awayDrives: string[];
}

/** What goes when the user presses the red button. */
export function agreed(question: Question, ticked: ReadonlySet<string>): Agreed {
  const isTicked = (row: Row) => ticked.has(row.drives[0]);
  const ticks = question.gone.filter(isTicked);
  const forGood = ticks.reduce((sum, row) => sum + row.files, 0);
  const left = question.gone.filter((row) => !isTicked(row));
  const leaveDrives = left.flatMap((row) => row.drives);
  return {
    files: question.files - left.reduce((sum, row) => sum + row.files, 0),
    paths: question.pairs.filter((pair) => !leaveDrives.includes(pair.drive)).map((pair) => pair.copy.path),
    forGood,
    goneDrives: ticks.flatMap((row) => row.drives),
    awayDrives: question.away.flatMap((row) => row.drives),
  };
}
