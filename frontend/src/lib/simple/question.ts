// What the question before a clearing says: which files go now, and where, drive by drive.

import { addPair, bytesOf, type Sum } from "./numbers";
import type { BinKind, Overview, Pair, StuckKind } from "./types";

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
  /** What the rows are about. Execute knows its files itself: none. */
  pairs: Pair[];
  /** No room in the Recycle Bin: these stay for now. */
  waiting: Row[];
  /** Nobody can say how much room there is: these stay as well. */
  unknown: Row[];
  /** Larger than the whole bin: these stay too. The simple way does not offer them at all. */
  large: Row[];
  /** Their drive does not answer: these stay too, and there is nothing to tick. */
  away: Row[];
  /** The Recycle Bin of their drive did not take a file before: the same. */
  missed: Row[];
}

const isStuck = (kind: BinKind): kind is StuckKind => kind === "away" || kind === "missed";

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
  const kindOf = (drive: string) => drives[drive]?.kind ?? "away";
  const open = pairs.filter((pair) => !pair.kept);
  const [now, later] = whatFits(open.filter((pair) => !isStuck(kindOf(pair.drive))), hasLimit, rooms);
  const isKnown = (row: Row) => typeof rooms[row.drives[0]] === "number";
  return {
    ...inKinds(rowsOf(now), kindOf),
    pairs: now,
    waiting: rowsOf(later).filter(isKnown),
    unknown: rowsOf(later).filter((row) => !isKnown(row)),
    large: [],
    away: rowsOf(open.filter((pair) => kindOf(pair.drive) === "away")),
    missed: rowsOf(open.filter((pair) => kindOf(pair.drive) === "missed")),
  };
}

/** What POST /api/execute/question says of one drive. */
export interface ExecuteDrive extends Sum {
  kind: BinKind;
  waiting_files: number;
  waiting_bytes: number;
  large_files: number;
  large_bytes: number;
  /** False: nobody can say how much room is in its Recycle Bin. */
  is_known: boolean;
}

/** Execute asks the same. The server has counted already what fits. */
export function questionOfExecute(found: Readonly<Record<string, ExecuteDrive>>): Question {
  const names = Object.keys(found).sort();
  const isThere = (row: Row) => row.files > 0;
  const waiting = (isKnown: boolean) =>
    names
      .filter((drive) => found[drive].is_known === isKnown)
      .map((drive) => ({ drives: [drive], files: found[drive].waiting_files, bytes: found[drive].waiting_bytes }))
      .filter(isThere);
  const large = names.map((drive) => ({
    drives: [drive],
    files: found[drive].large_files,
    bytes: found[drive].large_bytes,
  }));
  const kindOf = (drive: string) => found[drive].kind;
  const stuck = (kind: StuckKind) => now.filter((row) => kindOf(row.drives[0]) === kind);
  const now = names
    .map((drive) => ({ drives: [drive], files: found[drive].files, bytes: found[drive].bytes }))
    .filter(isThere);
  return {
    ...inKinds(now.filter((row) => !isStuck(kindOf(row.drives[0]))), kindOf),
    pairs: [],
    waiting: waiting(true),
    unknown: waiting(false),
    large: large.filter(isThere),
    away: stuck("away"),
    missed: stuck("missed"),
  };
}

/** All of it goes to the Recycle Bin of this computer, and has room there. */
export const isOnlyBin = (question: Question): boolean => question.mode === "bin" && !isShort(question);

/** Some files stay for now. Later there may be room, or a larger bin, or their drive answers. */
export const isShort = ({ waiting, unknown, large, away, missed }: Question): boolean =>
  waiting.length + unknown.length + large.length + away.length + missed.length > 0;

function inKinds(rows: Row[], kindOf: (drive: string) => BinKind) {
  const each = rows.filter((row) => kindOf(row.drives[0]) === "bin");
  const nas = rows.filter((row) => kindOf(row.drives[0]) === "nas_bin");
  const gone = rows.filter((row) => kindOf(row.drives[0]) === "gone");
  // The user sees one Recycle Bin, however many drives fill it.
  const bins = each.length > 1 ? [together(each)] : each;
  const isMixed = [bins, nas, gone].filter((part) => part.length > 0).length > 1;
  const mode: Question["mode"] = isMixed ? "multi" : nas.length > 0 ? "nas" : gone.length > 0 ? "gone" : "bin";
  const { files, bytes } = together(rows);
  return { mode, drives: rows.length, bins, nas, gone, files, bytes };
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
