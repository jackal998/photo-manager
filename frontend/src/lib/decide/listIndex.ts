// The whole list as the view needs it: the groups by number, their order, and
// how many are left. A key press may ask several times, so the last answer is
// kept, and so is what was found out about each group: the store replaces a group
// that changes and leaves the other objects as they are.

import type { ConfirmBelow, Group } from "@/api/types";
import { onePerFile } from "@/lib/groupState";
import { listedGroups } from "@/lib/listed";
import { groupLook, type Look } from "@/lib/needsLook";
import { noneKept, savedChoice } from "./choice";
import { mostFreed } from "./freed";
import type { DecideGroup } from "./types";

/** What the view goes through: the groups that need a look, or the similar photos. */
export type Round = "left" | "similar";

export interface ListIndex {
  /** The group numbers. Those that need a look: what frees the most comes first. The
   *  similar photos: the order of the list. */
  order: readonly number[];
  /** How many groups of this round are left. */
  left: number;
  /** Those in which some file stays as they are marked now: "Leave the rest as is" is about these. */
  rest: readonly number[];
  /** How many files of the `rest` are marked for delete, and stay so. */
  restMarked: number;
  /** How many bytes the groups left can free at most. */
  freed: number;
  handled: number;
  find(groupNumber: number): Group | undefined;
  lookOf(groupNumber: number): Look;
  /** It is one of this round. */
  isLeft(groupNumber: number): boolean;
}

const looks: Record<ConfirmBelow, WeakMap<Group, Look>> = {
  high: new WeakMap(),
  medium: new WeakMap(),
};

function lookAt(group: Group, below: ConfirmBelow): Look {
  const known = looks[below].get(group);
  if (known !== undefined) return known;
  const look = groupLook(group, below);
  looks[below].set(group, look);
  return look;
}

const freed = new WeakMap<Group, number>();

export function freedBy(group: Group): number {
  const known = freed.get(group);
  if (known !== undefined) return known;
  const most = mostFreed(group);
  freed.set(group, most);
  return most;
}

const markedIn = (group: Group) =>
  toDecideGroup(group).items.filter((row) => row.user_decision === "delete").length;

/** The pictures decide: a clip that stays without its photo is no file kept. */
const keepsAFile = (group: Group) => !noneKept(savedChoice(toDecideGroup(group).items));

function build(groups: readonly Group[], below: ConfirmBelow, round: Round): ListIndex {
  const byNumber = new Map<number, Group>();
  const count = { left: 0, handled: 0, similar: 0, none: 0 };
  for (const group of listedGroups(groups)) {
    byNumber.set(group.group_number, group);
    count[lookAt(group, below)] += 1;
  }
  const listed = [...byNumber.values()];
  const inOrder =
    round === "left" ? [...listed].sort((a, b) => freedBy(b) - freedBy(a)) : listed;
  const open = inOrder.filter((group) => lookAt(group, below) === round);
  const lookOf = (groupNumber: number): Look => {
    const group = byNumber.get(groupNumber);
    return group === undefined ? "none" : lookAt(group, below);
  };
  const rest = open.filter(keepsAFile);
  return {
    order: inOrder.map((group) => group.group_number),
    left: count[round],
    rest: rest.map((group) => group.group_number),
    restMarked: rest.reduce((sum, group) => sum + markedIn(group), 0),
    freed: open.reduce((sum, group) => sum + freedBy(group), 0),
    handled: count.handled,
    find: (groupNumber) => byNumber.get(groupNumber),
    lookOf,
    isLeft: (groupNumber) => lookOf(groupNumber) === round,
  };
}

let last: {
  groups: readonly Group[];
  below: ConfirmBelow;
  round: Round;
  index: ListIndex;
} | null = null;

export function listIndex(
  groups: readonly Group[],
  below: ConfirmBelow,
  round: Round = "left"
): ListIndex {
  if (
    last === null ||
    last.groups !== groups ||
    last.below !== below ||
    last.round !== round
  ) {
    last = { groups, below, round, index: build(groups, below, round) };
  }
  return last.index;
}

const adapted = new WeakMap<Group, DecideGroup>();

/** The group with one row per file, and without the gaps of an older server. */
export function toDecideGroup(group: Group): DecideGroup {
  const known = adapted.get(group);
  if (known !== undefined) return known;
  const decided: DecideGroup = {
    ...group,
    handled: group.handled ?? false,
    items: onePerFile(group.items).map((row) => ({
      ...row,
      suggestion: row.suggestion ?? null,
      live_capture: row.live_capture ?? null,
    })),
  };
  adapted.set(group, decided);
  return decided;
}
