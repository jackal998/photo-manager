// What the question before a clearing says: where the files go, drive by drive.

import type { Sum } from "./numbers";
import type { Drive } from "./types";

export interface Row extends Sum {
  drives: string[];
  /** What the bin holds, when it cannot hold all of these files. */
  holds: number | null;
}

export interface Question extends Sum {
  /** One place asks a short question of its own. */
  mode: "bin" | "nas" | "gone" | "multi";
  drives: number;
  bins: Row[];
  nas: Row[];
  /** Without a bin: these go only when the user ticks them. */
  gone: Row[];
}

const together = (rows: Row[]): Row => ({
  drives: rows.flatMap((row) => row.drives),
  files: rows.reduce((sum, row) => sum + row.files, 0),
  bytes: rows.reduce((sum, row) => sum + row.bytes, 0),
  holds: rows.length === 1 ? rows[0].holds : null,
});

export function questionOf(
  sums: Readonly<Record<string, Sum>>,
  drives: Readonly<Record<string, Drive>>
): Question {
  const rowsOf = (kind: Drive["kind"]): Row[] =>
    Object.keys(sums)
      .filter((drive) => (drives[drive]?.kind ?? "gone") === kind)
      .sort()
      .map((drive) => {
        const size = drives[drive]?.size ?? null;
        const isTooSmall = kind === "bin" && size !== null && size < sums[drive].bytes;
        return { drives: [drive], ...sums[drive], holds: isTooSmall ? size : null };
      });
  const each = rowsOf("bin");
  const nas = rowsOf("nas_bin");
  const gone = rowsOf("gone");
  // The user sees one Recycle Bin, however many drives fill it.
  const bins = each.length > 1 && each.every((row) => row.holds === null) ? [together(each)] : each;
  const kinds = [bins.length > 0, nas.length > 0, gone.length > 0];
  const isMixed = kinds.filter(Boolean).length > 1 || bins.length > 1;
  const mode = isMixed ? "multi" : nas.length > 0 ? "nas" : gone.length > 0 ? "gone" : "bin";
  const { files, bytes } = together([...bins, ...nas, ...gone]);
  return { mode, drives: each.length + nas.length + gone.length, bins, nas, gone, files, bytes };
}

export interface Agreed {
  files: number;
  /** Of these, how many are deleted for good. */
  forGood: number;
  /** The drives without a bin that were ticked, and those that were not. */
  goneDrives: string[];
  leaveDrives: string[];
}

/** What goes when the user presses the red button. */
export function agreed(question: Question, ticked: ReadonlySet<string>): Agreed {
  const isTicked = (row: Row) => ticked.has(row.drives[0]);
  const ticks = question.gone.filter(isTicked);
  const forGood = ticks.reduce((sum, row) => sum + row.files, 0);
  const left = question.gone.filter((row) => !isTicked(row));
  return {
    files: question.files - left.reduce((sum, row) => sum + row.files, 0),
    forGood,
    goneDrives: ticks.flatMap((row) => row.drives),
    leaveDrives: left.flatMap((row) => row.drives),
  };
}
