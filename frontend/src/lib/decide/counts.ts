// How many pictures and clips are kept and marked, and which text says so.
//
// The numbers count pictures. Clips stand behind them, only when there are any
// and only in the part they belong to: "Keep 1 file + 1 clip, mark 1 for
// delete". Pictures plus clips is always the number of rows in the list.

import { formatBytes } from "@/lib/format";
import { isAsSaved, isUnchanged, keepAll, noneKept, savedChoice } from "./choice";
import { clipMarks, lockedClipsLeftAlone, splitClips } from "./clips";
import { text, type Text } from "./text";
import type { Choice, DecideGroup, DecideRow, Mark } from "./types";
import { markOf, savedMark } from "./types";

/** One part of a text: pictures, and the clips behind them. */
export interface Part {
  files: number;
  clips: number;
}

export interface Tally {
  kept: Part;
  marked: Part;
}

export function tally(items: readonly DecideRow[], choice: Choice): Tally {
  const split = splitClips(items);
  const clips = clipMarks(split, choice);
  const part = (mark: Mark): Part => ({
    files: split.pictures.filter(
      (row) => markOf(choice, row.file_path) === mark
    ).length,
    clips: [...clips.values()].filter((value) => value === mark).length,
  });
  return { kept: part("keep"), marked: part("delete") };
}

const plural = (n: number) => (n === 1 ? "singular" : "plural");
const pictureText = (n: number) => text(`files_${plural(n)}`, { n });
const clipsText = (n: number) => text(`clips_${plural(n)}`, { n });

const withClips = (items: Text, clips: number): Text =>
  clips === 0 ? items : text("with_clips", { items, clips: clipsText(clips) });

/** "2 files + 1 clip" */
export const filesText = (part: Part) => withClips(pictureText(part.files), part.clips);
/** "2 + 1 clip" */
export const countText = (part: Part) =>
  withClips(text("count", { n: part.files }), part.clips);

/** What the Enter button says. `armed`: the first Enter of "none kept" is done. */
export function enterText(
  group: DecideGroup,
  choice: Choice,
  armed = false
): Text {
  if (isUnchanged(group, choice)) return text("enter.leave");
  const { kept, marked } = tally(group.items, choice);
  if (kept.files === 0) {
    return text(armed ? "enter.none_again" : "enter.none", {
      count: countText(marked),
    });
  }
  // A locked clip can stay marked while every picture is kept. "Keep all"
  // would hide that mark, so both parts are named then.
  return marked.files + marked.clips === 0
    ? text("keep_all", { count: countText(kept) })
    : text("enter.split", { kept: filesText(kept), marked: countText(marked) });
}

/** What the A button says. */
export function keepAllText(items: readonly DecideRow[]): Text {
  const all: Choice = new Map();
  return text("keep_all", { count: countText(tally(items, all).kept) });
}

/** How many marks "Keep all" takes off. A locked clip keeps its own, unless its marked
 *  photo brings up the question about locked files. */
function marksTakenOff(items: readonly DecideRow[]): number {
  const split = splitClips(items);
  const marked = new Set(
    items.filter((row) => row.user_decision === "delete").map((row) => row.file_path)
  );
  const follows = new Set(
    split.clips
      .filter(({ photoPaths }) => photoPaths.some((path) => marked.has(path)))
      .map(({ row }) => row.file_path)
  );
  const clips = clipMarks(split, keepAll(items), (row) => row.is_locked && !follows.has(row.file_path));
  return [...marked].filter((path) => (clips.get(path) ?? "keep") === "keep").length;
}

/**
 * The two buttons of a group of similar photos that holds marks, in the words of the
 * list. Null: it holds none, and the buttons say what they always say.
 */
export function markedTexts(
  group: DecideGroup,
  choice: Choice
): { enter: Text | null; keepAll: Text | null } | null {
  if (group.handled || group.items.every((row) => row.user_decision !== "delete")) return null;
  const n = marksTakenOff(group.items);
  return {
    enter:
      isAsSaved(group, choice) && !noneKept(choice)
        ? { key: "web.tree.done_as_marked", params: {} }
        : null,
    keepAll: n === 0 ? null : { key: "web.tree.keep_all_unmark", params: { n } },
  };
}

/**
 * The message after a decision: one or two sentences.
 *
 * @param saved       The choice as it was saved, so after "Unlocked only".
 * @param leftAlone   Locked pictures the user left alone in the lock question.
 */
export function decidedMessage(
  group: DecideGroup,
  saved: Choice,
  leftAlone = 0
): Text[] {
  const g = group.group_number;
  const { kept, marked } = tally(group.items, saved);
  const locked =
    leftAlone + lockedClipsLeftAlone(splitClips(group.items), saved);
  return [
    decidedSentence(g, kept, marked),
    ...(locked === 0
      ? []
      : [text(`message.locked_${plural(locked)}`, { n: locked })]),
  ];
}

function decidedSentence(g: number, kept: Part, marked: Part): Text {
  if (kept.files === 0) {
    return text("message.none_kept", { g, marked: countText(marked) });
  }
  return marked.files + marked.clips === 0
    ? text("message.all_kept", { g, kept: filesText(kept) })
    : text("message.split", { g, kept: filesText(kept), marked: countText(marked) });
}

/** The size of all its files, clips included. */
export const groupSizeText = (items: readonly DecideRow[]): string => formatBytes(bytesOf(items));

/** Top bar: "2 files · 8.2 MB", or "2 files + 2 clips" when there are clips. */
export function filesInGroupText(
  items: readonly DecideRow[],
  size: string
): Text {
  const { pictures, clips } = splitClips(items);
  const shown = pictureText(pictures.length);
  return clips.length === 0
    ? text("top.files", { files: shown, size })
    : text("top.files_with_clips", {
        files: shown,
        clips: text(`top.clips_${plural(clips.length)}`, { n: clips.length }),
      });
}

export interface Summary {
  groups: number;
  kept: Part;
  marked: Part;
  /** Size of everything marked, clips included. */
  markedBytes: number;
}

/** The numbers of "No group is left", from the saved marks. */
export function summarize(handled: readonly DecideGroup[]): Summary {
  const add = (a: Part, b: Part): Part => ({
    files: a.files + b.files,
    clips: a.clips + b.clips,
  });
  const none: Part = { files: 0, clips: 0 };
  return handled.reduce<Summary>(
    (sum, { items }) => {
      const saved = savedTally(items);
      return {
        groups: sum.groups + 1,
        kept: add(sum.kept, saved.kept),
        marked: add(sum.marked, saved.marked),
        markedBytes: sum.markedBytes + markedBytes(items),
      };
    },
    { groups: 0, kept: none, marked: none, markedBytes: 0 }
  );
}

/** As in the manifest: a clip the user marked alone in the list counts so. */
function savedTally(items: readonly DecideRow[]): Tally {
  const { clips } = splitClips(items);
  const pictures = [...savedChoice(items).values()];
  const part = (mark: Mark): Part => ({
    files: pictures.filter((value) => value === mark).length,
    clips: clips.filter(({ row }) => savedMark(row) === mark).length,
  });
  return { kept: part("keep"), marked: part("delete") };
}

const markedBytes = (items: readonly DecideRow[]): number =>
  bytesOf(items.filter((row) => row.user_decision === "delete"));

/** The same before it is saved: the pictures this choice marks, and their clips. */
export function markedBytesIn(items: readonly DecideRow[], choice: Choice): number {
  const split = splitClips(items);
  const clips = clipMarks(split, choice);
  return bytesOf([
    ...split.pictures.filter((row) => markOf(choice, row.file_path) === "delete"),
    ...split.clips.map(({ row }) => row).filter((row) => clips.get(row.file_path) === "delete"),
  ]);
}

function bytesOf(rows: readonly DecideRow[]): number {
  return rows.reduce(
      (sum, { file_size_bytes: size }) =>
        // A missing size must not blank the whole figure.
        sum + (Number.isFinite(size) ? size : 0),
      0
    );
}

/** Rows 2 and 3 of the summary: "331", or "331 + 2 clips". */
export function summaryValueText(part: Part): Text {
  return part.clips === 0
    ? text("summary.number", { n: part.files })
    : countText(part);
}
