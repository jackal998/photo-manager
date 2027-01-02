// A search goes over several rounds: a clue, then photos that are picked, then a better order. What was picked in this
// round waits in "changes" until the user asks to find again, whatever the next step is.

import type { Question } from "@/api/search";

/** "out": it was picked once, and is neither wanted nor unwanted any more. */
export type Choice = "right" | "wrong" | "out";
export type Changes = ReadonlyMap<number, Choice>;

export interface Clue extends Omit<Question, "said" | "start" | "year"> {
  /** What was typed first, and what was added to it. */
  text: string;
  more: string[];
  year: string;
}

export const clueOf = (text: string): Clue => ({
  text,
  more: [],
  year: "",
  right: [],
  wrong: [],
  let_go: [],
  colour: "",
  kind: "",
  places: {},
  days: [],
  is_loose: false,
});

export function questionOf({ text, more, year, ...others }: Clue, start = 0): Question {
  return { ...others, said: [text, ...more].filter((line) => line !== ""), year: Number(year), start };
}

/** So many lines can be added to what was typed. With it the server takes no more. */
export const MOST_LINES = 10;

export const withLine = (clue: Clue, line: string): string[] =>
  line === "" || clue.more.includes(line) || clue.more.length >= MOST_LINES ? clue.more : [...clue.more, line];

/** Is there anything to look for? */
export const isAsking = (clue: Clue): boolean =>
  questionOf(clue).said.length + clue.right.length + clue.wrong.length + clue.days.length > 0 ||
  clue.year !== "" ||
  clue.colour !== "" ||
  clue.kind !== "";

const chosenBefore = (clue: Clue, photo: number): Choice | undefined =>
  clue.right.some((group) => group.includes(photo))
    ? "right"
    : clue.wrong.some((group) => group.includes(photo))
      ? "wrong"
      : undefined;

/** What the user says about a photo now. One that is folded behind another follows it. */
export function choiceOf(photo: number, clue: Clue, changes: Changes, groups: readonly number[][]): Choice {
  const lead = groups.find((group) => group.includes(photo))?.[0] ?? photo;
  return changes.get(photo) ?? changes.get(lead) ?? chosenBefore(clue, photo) ?? "out";
}

export function choose(
  photo: number,
  choice: Choice,
  clue: Clue,
  changes: Changes,
  groups: readonly number[][]
): Changes {
  const next = new Map(changes);
  next.delete(photo);
  if (choiceOf(photo, clue, next, groups) !== choice) next.set(photo, choice);
  return next;
}

/** The photos that were picked in this round, each with those that are folded behind it. */
function pickedNow(changes: Changes, groups: readonly number[][], choice: Choice): number[][] {
  return [...changes]
    .filter(([, one]) => one === choice)
    .map(([photo]) => {
      const folded = groups.find((group) => group[0] === photo) ?? [];
      return [photo, ...folded.filter((one) => one !== photo && !changes.has(one))];
    });
}

export const countOf = (changes: Changes, groups: readonly number[][], choice: Choice): number =>
  pickedNow(changes, groups, choice).reduce((sum, group) => sum + group.length, 0);

/** The clue with everything that was picked and changed in this round. */
export function settle(clue: Clue, changes: Changes, groups: readonly number[][]): Clue {
  const right = pickedNow(changes, groups, "right");
  const wrong = pickedNow(changes, groups, "wrong");
  const isSaid = new Set([...right, ...wrong].flat());
  const kept = (before: readonly number[][]) =>
    before.map((group) => group.filter((one) => !isSaid.has(one) && !changes.has(one))).filter((group) => group.length > 0);
  const letGo = [...changes].filter(([one, choice]) => choice === "out" && chosenBefore(clue, one) !== undefined);
  return {
    ...clue,
    right: [...kept(clue.right), ...right],
    wrong: [...kept(clue.wrong), ...wrong],
    let_go: [...new Set([...clue.let_go, ...letGo.map(([one]) => one)])].filter((one) => !isSaid.has(one)),
  };
}

/** So many in front are compared with those before, and have the mark when they are new. */
const IN_FRONT = 24;

/** What counts as seen before this round: those in front, and as many more as left for the strip, whose places are only filled. */
export function seenBefore(groups: readonly number[][], now: Clue): Set<number> {
  const left = new Set([...now.right, ...now.wrong].flat());
  const stay = groups.filter(([lead]) => !left.has(lead));
  return new Set(stay.slice(0, IN_FRONT).map(([lead]) => lead));
}

/** The photos that the round brought to the front. */
export const newInFront = (groups: readonly number[][], seen: ReadonlySet<number>): Set<number> =>
  new Set(groups.slice(0, IN_FRONT).flatMap(([lead]) => (seen.has(lead) ? [] : [lead])));

/** The photo stands alone from now on, and so does each that was folded behind it. */
export const unfold = (groups: readonly number[][], lead: number): number[][] =>
  groups.flatMap((group) => (group[0] === lead ? group.map((one) => [one]) : [[...group]]));

/** What was said of a photo goes for each that was folded behind it, now that they stand alone. */
export function unfoldChanges(changes: Changes, groups: readonly number[][], lead: number): Changes {
  const said = changes.get(lead);
  const group = groups.find(([first]) => first === lead);
  return said === undefined || group === undefined ? changes : new Map([...group.map((one) => [one, said] as const), ...changes]);
}
