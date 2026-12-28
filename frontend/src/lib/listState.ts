// What the list on the screen says, in one number. A write sends it, so that the
// server can tell whether this window still shows what the manifest holds: only
// then may it answer with the changed files alone. Mirrors `list_state` in
// core/app_service/review_view.py.
import type { Group } from "../api/types";
import { isListed } from "./listed";

const TABLE = Uint32Array.from({ length: 256 }, (_, byte) => {
  let value = byte;
  for (let bit = 0; bit < 8; bit++) {
    value = value & 1 ? (value >>> 1) ^ 0xedb88320 : value >>> 1;
  }
  return value;
});

/** Without a group that was marked and is no more: the server leaves it out then. */
const shownBoth = (groups: readonly Group[]) =>
  groups.filter((group) => isListed(group) || group.items.some((row) => row.user_decision !== ""));

const stateOf = (group: Group) => (group.handled ? 1 : 0);
const linesOf = (group: Group) =>
  group.items.map((row) => `${row.file_path}\t${row.user_decision}\t${row.is_locked ? 1 : 0}`);

/** Whether both show the same groups of files with the same marks and locks. Only the numbers
 *  of the groups may differ: these change when a group before them goes. */
export function hasSameGroups(one: readonly Group[], other: readonly Group[]): boolean {
  if (one === other) return true;
  const [texts, others] = [one, other].map((groups) =>
    shownBoth(groups).map((group) => [stateOf(group), ...linesOf(group).sort()].join("\n")).sort()
  );
  return texts.length === others.length && texts.every((text, i) => text === others[i]);
}

export function listState(groups: readonly Group[]): number {
  const lines = shownBoth(groups).flatMap((group) => [`${group.group_number}\t${stateOf(group)}`, ...linesOf(group)]);
  const bytes = new TextEncoder().encode(lines.join("\n"));
  let crc = 0xffffffff;
  // By index: `for…of` takes five times as long over the 2 MB of a long list.
  for (let i = 0; i < bytes.length; i++) {
    crc = TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}
