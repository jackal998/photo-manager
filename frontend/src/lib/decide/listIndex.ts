// The whole list as the view needs it: the groups by number, their order, and
// how many are left. A key press may ask several times, so the last answer is
// kept, and so is what was found out about each group: the store replaces a group
// that changes and leaves the other objects as they are.

import type { ConfirmBelow, Group } from "@/api/types";
import { onePerFile } from "@/lib/groupState";
import { groupLook } from "@/lib/needsLook";
import type { DecideGroup } from "./types";

export type Look = ReturnType<typeof groupLook>;

export interface ListIndex {
  /** The group numbers in the order of the list. */
  order: readonly number[];
  left: number;
  handled: number;
  find(groupNumber: number): Group | undefined;
  lookOf(groupNumber: number): Look;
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

function build(groups: readonly Group[], below: ConfirmBelow): ListIndex {
  const byNumber = new Map<number, Group>();
  const count = { left: 0, handled: 0, none: 0 };
  for (const group of groups) {
    byNumber.set(group.group_number, group);
    count[lookAt(group, below)] += 1;
  }
  const lookOf = (groupNumber: number): Look => {
    const group = byNumber.get(groupNumber);
    return group === undefined ? "none" : lookAt(group, below);
  };
  return {
    order: [...byNumber.keys()],
    left: count.left,
    handled: count.handled,
    find: (groupNumber) => byNumber.get(groupNumber),
    lookOf,
    isLeft: (groupNumber) => lookOf(groupNumber) === "left",
  };
}

let last: { groups: readonly Group[]; below: ConfirmBelow; index: ListIndex } | null =
  null;

export function listIndex(groups: readonly Group[], below: ConfirmBelow): ListIndex {
  if (last === null || last.groups !== groups || last.below !== below) {
    last = { groups, below, index: build(groups, below) };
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
