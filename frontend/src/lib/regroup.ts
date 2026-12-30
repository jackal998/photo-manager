// The list in another way of grouping (GET and POST /api/grouping).
//
// The answer holds only the groups that are not the same in every way: a tenth of a long
// list. tests/test_grouping_way.py does the same merge and compares it with a new read.
import type { ConfirmBelow, FileRow, Group, RegroupedResponse } from "../api/types";
import { isListed, listedGroups } from "./listed";
import { groupLook } from "./needsLook";

/** From strict to wide, as in infrastructure/list_settings.py. */
export const GROUPING_WAYS = ["look_alikes", "look_alikes_and_bursts"] as const;
export type GroupingWay = (typeof GROUPING_WAYS)[number];

/** Every file of the review that belongs to a group is in one here. */
export const WIDEST_WAY = GROUPING_WAYS[GROUPING_WAYS.length - 1];

/** The ways that are wider than this one, the nearest first. */
export const widerWays = (way: string | undefined): readonly GroupingWay[] =>
  isKnownWay(way) ? GROUPING_WAYS.slice(GROUPING_WAYS.indexOf(way) + 1) : [];

export const isKnownWay = (way: string | undefined): way is GroupingWay =>
  GROUPING_WAYS.some((known) => known === way);

/**
 * The groups of similar photos that only `wider` brings together: they hold files of more
 * than one group of `now`, or files that are in no group there.
 */
export function newSimilar(
  now: readonly Group[],
  wider: readonly Group[],
  below: ConfirmBelow
): Group[] {
  const groupOf = new Map<string, number>();
  for (const group of listedGroups(now)) {
    for (const { file_path } of group.items) groupOf.set(file_path, group.group_number);
  }
  const isNew = ({ items }: Group) => {
    const first = groupOf.get(items[0].file_path);
    return first === undefined || items.some((row) => groupOf.get(row.file_path) !== first);
  };
  return listedGroups(wider).filter(
    (group) => groupLook(group, below) === "similar" && isNew(group)
  );
}

/**
 * `groups` in the way of the answer. Null when the two do not fit: files have left the
 * list or come back since, so the whole list has to be read.
 */
export function inOtherWay(groups: readonly Group[], answer: RegroupedResponse): Group[] | null {
  const replaced = new Set(answer.replaced);
  const stays = groups.filter(
    (group) => isListed(group) && !group.items.some((row) => replaced.has(row.file_path))
  );
  const news = answer.groups.filter(isListed);
  if (stays.length + news.length !== answer.total_groups) return null;

  const newByNumber = new Map(news.map((group) => [group.group_number, group]));
  if (newByNumber.size !== news.length) return null;
  const rest = stays[Symbol.iterator]();
  const listed: Group[] = [];
  for (let number = 1; number <= answer.total_groups; number += 1) {
    const group = newByNumber.get(number) ?? rest.next().value;
    if (group === undefined) return null;
    listed.push(group.group_number === number ? group : { ...group, group_number: number });
  }
  const files = listed.reduce((count, group) => count + group.items.length, 0);
  if (files !== answer.total_files) return null;
  return [...listed, ...answer.groups.filter((group) => !isListed(group))];
}

/** The answer that leads from the way of `after` back to `before`, without asking for it. */
export function wayBack(
  before: readonly Group[],
  way: GroupingWay,
  after: RegroupedResponse
): RegroupedResponse {
  const replaced = new Set(after.replaced);
  const listed = before.filter(isListed);
  return {
    grouping: way,
    groups: before.filter(
      (group) => !isListed(group) || group.items.some((row) => replaced.has(row.file_path))
    ),
    replaced: after.replaced,
    total_groups: listed.length,
    total_files: listed.reduce((count, group) => count + group.items.length, 0),
  };
}

const pathOf = (row: FileRow) => row.file_path;
const pathsOf = (groups: readonly Group[]) => groups.flatMap((group) => group.items.map(pathOf));

/** A group is closed only when all its files were in closed groups. */
export function closedAfter(
  before: readonly Group[],
  closed: ReadonlySet<number>,
  after: readonly Group[]
): Set<number> {
  if (closed.size === 0) return new Set();
  const hidden = new Set(pathsOf(before.filter((group) => closed.has(group.group_number))));
  return new Set(
    after
      .filter((group) => group.items.every((row) => hidden.has(row.file_path)))
      .map((group) => group.group_number)
  );
}

/**
 * The file that the user would look for: `path` itself when a group on the screen has it,
 * or else the next file of the old order that is in one, or the last one before it. Null
 * when `path` was not on the screen (`before`) either: nobody is looking at it.
 */
export function fileAfter(
  before: readonly Group[],
  path: string,
  after: readonly Group[]
): string | null {
  const shown = new Set(pathsOf(after));
  if (shown.has(path)) return path;
  const order = pathsOf(before);
  const at = order.indexOf(path);
  if (at < 0) return null;
  return (
    order.slice(at).find((other) => shown.has(other)) ??
    order.slice(0, at).reverse().find((other) => shown.has(other)) ??
    null
  );
}
