// What the question before a clearing says: which files go now, and where, drive by drive.

import { addPair, bytesOf, type Sum } from "./numbers";
import type { Overview, Pair } from "./types";

export interface Row extends Sum {
  drives: string[];
}

/** The bytes that still fit in the Recycle Bins, by drive, as far as they are known. */
export type Rooms = Readonly<Record<string, number>>;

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

/** Windows deletes for good what is in a bin longest when more goes in than fits. */
function whatFits(pairs: Pair[], drives: Overview["drives"], rooms: Rooms): [Pair[], Pair[]] {
  const left: Record<string, number> = {};
  const now: Pair[] = [];
  const later: Pair[] = [];
  for (const pair of pairs) {
    const { drive } = pair;
    const bin = drives[drive];
    left[drive] ??= bin?.kind === "bin" ? (rooms[drive] ?? bin.size ?? Infinity) : Infinity;
    const isIn = bytesOf(pair) <= left[drive];
    if (isIn) left[drive] -= bytesOf(pair);
    (isIn ? now : later).push(pair);
  }
  return [now, later];
}

export function questionOf({ pairs, drives }: Pick<Overview, "pairs" | "drives">, rooms: Rooms = {}): Question {
  const [now, later] = whatFits(pairs.filter((pair) => !pair.kept), drives, rooms);
  const kindOf = (row: Row) => drives[row.drives[0]]?.kind ?? "gone";
  const rows = rowsOf(now);
  const each = rows.filter((row) => kindOf(row) === "bin");
  const nas = rows.filter((row) => kindOf(row) === "nas_bin");
  const gone = rows.filter((row) => kindOf(row) === "gone");
  // The user sees one Recycle Bin, however many drives fill it.
  const bins = each.length > 1 ? [together(each)] : each;
  const isMixed = [bins, nas, gone].filter((part) => part.length > 0).length > 1;
  const mode = isMixed ? "multi" : nas.length > 0 ? "nas" : gone.length > 0 ? "gone" : "bin";
  const { files, bytes } = together(rows);
  return { mode, drives: rows.length, bins, nas, gone, files, bytes, pairs: now, waiting: rowsOf(later) };
}

export interface Agreed {
  files: number;
  /** The copies, without the clips of Live Photos. */
  paths: string[];
  /** Of these, how many are deleted for good. */
  forGood: number;
  /** The drives without a bin that were ticked. */
  goneDrives: string[];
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
  };
}
