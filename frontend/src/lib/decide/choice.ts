// The choice of one group: what its pictures show before anything is saved.
// Every function returns a new choice; none of them marks a file.

import { clipMarks, splitClips } from "./clips";
import type { Choice, DecideGroup, DecideRow, Mark } from "./types";
import { markOf, savedMark } from "./types";

/**
 * The pictures in the order of their numbers: what "Keep best" would keep
 * first, then the list order. Clips without a picture are left out.
 */
export function orderFiles(items: readonly DecideRow[]): DecideRow[] {
  const { pictures } = splitClips(items);
  const isKeeper = (row: DecideRow) => row.suggestion === "keep";
  return [
    ...pictures.filter(isKeeper),
    ...pictures.filter((row) => !isKeeper(row)),
  ];
}

function choiceOf(
  items: readonly DecideRow[],
  mark: (row: DecideRow) => Mark
): Choice {
  return new Map(orderFiles(items).map((row) => [row.file_path, mark(row)]));
}

/** What "Keep best" would do. A row it leaves alone and a Skip row are kept. */
export function suggestedChoice(items: readonly DecideRow[]): Choice {
  return choiceOf(items, (row) =>
    row.suggestion === "delete" && row.user_decision !== "ignore"
      ? "delete"
      : "keep"
  );
}

/** What the manifest says now. */
export function savedChoice(items: readonly DecideRow[]): Choice {
  return choiceOf(items, savedMark);
}

export function keepAll(items: readonly DecideRow[]): Choice {
  return choiceOf(items, () => "keep");
}

/** True when the group opens with its saved state and not the suggestion. */
export function opensAsSaved(group: DecideGroup): boolean {
  return (
    group.handled || group.items.some((row) => row.user_decision === "delete")
  );
}

export function initialChoice(group: DecideGroup): Choice {
  return opensAsSaved(group)
    ? savedChoice(group.items)
    : suggestedChoice(group.items);
}

/** D and K. A path that is not a picture of the group changes nothing. */
export function withMark(choice: Choice, path: string, mark: Mark): Choice {
  if (!choice.has(path) || choice.get(path) === mark) return choice;
  return new Map(choice).set(path, mark);
}

/** 1 to 9 and a click on a band. */
export function toggle(choice: Choice, path: string): Choice {
  return withMark(
    choice,
    path,
    markOf(choice, path) === "keep" ? "delete" : "keep"
  );
}

/** Shift + 1 to 9. An unknown path must not mark the whole group. */
export function keepOnly(choice: Choice, path: string): Choice {
  if (!choice.has(path)) return choice;
  return new Map(
    [...choice.keys()].map((key) => [key, key === path ? "keep" : "delete"])
  );
}

export function sameAsSuggestion(
  items: readonly DecideRow[],
  choice: Choice
): boolean {
  return [...suggestedChoice(items)].every(
    ([path, mark]) => markOf(choice, path) === mark
  );
}

/**
 * "Leave as it is": a handled group in which saving would change no mark. A
 * clip that does not match its photo is a change, even when no key was pressed.
 */
export const isUnchanged = (group: DecideGroup, choice: Choice): boolean =>
  group.handled && isAsSaved(group, choice);

/** Saving would change no mark. */
export function isAsSaved(group: DecideGroup, choice: Choice): boolean {
  const split = splitClips(group.items);
  const clips = clipMarks(split, choice);
  return (
    split.pictures.every(
      (row) => markOf(choice, row.file_path) === savedMark(row)
    ) &&
    split.clips.every(({ row }) => clips.get(row.file_path) === savedMark(row))
  );
}

/** No picture would be kept. A locked clip that stays does not count. */
export function noneKept(choice: Choice): boolean {
  return choice.size > 0 && [...choice.values()].every((m) => m === "delete");
}

/** The first Enter only asks for a second one. */
export function needsSecondEnter(group: DecideGroup, choice: Choice): boolean {
  return noneKept(choice) && !isUnchanged(group, choice);
}
