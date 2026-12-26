// "Decide many at once": which groups are offered there, in which order, and what one of
// them looks like. Pure. A group that is left out here is decided one by one, as before.

import type { ConfirmBelow, Group } from "@/api/types";
import { orderFiles, suggestedChoice } from "@/lib/decide/choice";
import { splitClips } from "@/lib/decide/clips";
import { toDecideGroup } from "@/lib/decide/listIndex";
import { isVideo } from "@/lib/decide/pictures";
import { lockedThatWouldChange } from "@/lib/decide/request";
import type { Choice, DecideGroup, DecideRow } from "@/lib/decide/types";
import { markOf } from "@/lib/decide/types";
import { listedGroups } from "@/lib/listed";
import { groupLook } from "@/lib/needsLook";

/** More pictures than this cannot be judged at the size they have on a page. */
const MOST_FILES = 6;
/** Copies are nearly always this alike, in percent. Below it, the group gets a sign. */
const USUAL_PERCENT = 99;
/** Two pictures of one shape differ by less than this: they are saved in whole pixels. */
const SHAPE_TOLERANCE = 0.01;
/** With fewer, the screen saves nothing over "Decide one by one". */
export const FEWEST_GROUPS = 2;

/** Why the group deserves a second look. One at most: the badge shows the similarity. */
export type OddSign = "shape" | "alike";

export interface ManyGroup {
  /** Finds the group also when the list has given it another number. */
  key: string;
  group: DecideGroup;
  /** What stays first, then what goes; each in the order of "Decide one by one". */
  pictures: readonly DecideRow[];
  /** The suggestion. */
  choice: Choice;
  sign: OddSign | null;
  /** The least similarity of a file that goes, in percent. Null: not known for all of them. */
  percent: number | null;
}

/** Long side over short side: the list has some sizes from before the photo was turned. */
function shapeOf({ pixel_width: width, pixel_height: height }: DecideRow): number | null {
  return width && height ? Math.max(width, height) / Math.min(width, height) : null;
}

/**
 * How alike a file that goes and its original are. The list knows it against the Ref only:
 * in a burst of which several shots stay, a low number says that the file is a copy of
 * another shot, and how alike those two are is not known.
 */
function percentOf({ similarity }: DecideRow, kept: readonly DecideRow[]): number | null {
  const { percent } = similarity;
  return percent !== null && percent < USUAL_PERCENT && kept.length > 1 ? null : percent;
}

function ownSign(row: DecideRow, kept: readonly DecideRow[]): OddSign | null {
  const own = shapeOf(row);
  const isOther = (one: DecideRow) => {
    const shape = shapeOf(one);
    return shape !== null && own !== null && Math.abs(own / shape - 1) > SHAPE_TOLERANCE;
  };
  if (kept.every(isOther)) return "shape";
  const percent = percentOf(row, kept);
  return percent !== null && percent < USUAL_PERCENT ? "alike" : null;
}

const keptOf = (pictures: readonly DecideRow[], choice: Choice) =>
  pictures.filter((row) => markOf(choice, row.file_path) === "keep");

/** This file is the reason for the sign of its group. */
export const hasSign = ({ sign, pictures, choice }: ManyGroup, row: DecideRow): boolean =>
  sign !== null &&
  markOf(choice, row.file_path) === "delete" &&
  ownSign(row, keptOf(pictures, choice)) === sign;

const keyOf = (group: DecideGroup) =>
  group.items.reduce((least, row) => (row.file_path < least ? row.file_path : least), group.items[0].file_path);

function candidateOf(listed: Group): ManyGroup | null {
  if (listed.suggestion_settles !== true || listed.isSuggestionOld === true) return null;
  const group = toDecideGroup(listed);
  const { items } = group;
  if (items.some((row) => row.user_decision === "delete")) return null;
  const { pictures } = splitClips(items);
  if (pictures.length > MOST_FILES || pictures.some(isVideo)) return null;
  const choice = suggestedChoice(items);
  if (lockedThatWouldChange(items, choice).length > 0) return null;
  const ordered = orderFiles(items);
  const kept = keptOf(ordered, choice);
  const going = ordered.filter((row) => markOf(choice, row.file_path) === "delete");
  if (kept.length === 0 || going.length === 0) return null;
  const percents = going.map((row) => percentOf(row, kept));
  const known = percents.filter((percent) => percent !== null);
  const signs = going.map((row) => ownSign(row, kept));
  return {
    key: keyOf(group),
    group,
    pictures: [...kept, ...going],
    choice,
    sign: signs.includes("shape") ? "shape" : signs.includes("alike") ? "alike" : null,
    // One that is not known counts for the group, unless another is known to be low.
    percent:
      known.length === percents.length || signs.includes("alike") ? Math.min(...known) : null,
  };
}

// The store replaces a group that changes and leaves the other objects as they are.
const known = new WeakMap<Group, { candidate: ManyGroup | null }>();

function candidateAt(group: Group, below: ConfirmBelow): ManyGroup | null {
  if (groupLook(group, below) !== "left") return null;
  let found = known.get(group);
  if (found === undefined) known.set(group, (found = { candidate: candidateOf(group) }));
  return found.candidate;
}

/** Signs first and the least alike on top, then those nobody has measured. */
function rank({ sign, percent }: ManyGroup): number {
  if (sign !== null) return percent ?? USUAL_PERCENT;
  return percent === null ? USUAL_PERCENT + 1 : USUAL_PERCENT + 2;
}

/**
 * The groups of the screen in its order; within one rank the order of the list.
 * @param isChosen the user has made another choice for this group in "Decide one by one"
 */
export function manyGroups(
  groups: readonly Group[],
  below: ConfirmBelow,
  isChosen: (group: DecideGroup) => boolean = () => false
): ManyGroup[] {
  return listedGroups(groups)
    .flatMap((group) => candidateAt(group, below) ?? [])
    .filter(({ group }) => !isChosen(group))
    .sort((a, b) => rank(a) - rank(b));
}
