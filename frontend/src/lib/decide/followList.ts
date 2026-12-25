// A group's number is its place in the list: when a group leaves the list, every
// group after it gets another one. The view holds numbers over a long time (the
// open group, the groups seen, the unsaved choices, the message). So whenever the
// list changes, each of them is changed to the number its files have now, and no
// other code of the view has to think about it.

import type { Group } from "@/api/types";
import { toDecideGroup, type ListIndex } from "./listIndex";
import type { SeenHistory } from "./navigation";
import {
  basisOf,
  openOrSummary,
  withoutGroup,
  withoutOldFailure,
  type Session,
} from "./session";
import type { Text } from "./text";

export interface Moves {
  /** The number the files of this group have now; null when they left the list. */
  to(groupNumber: number): number | null;
  /** That number, or when it is gone the next group that will do, or one before. */
  near(groupNumber: number, willDo: (groupNumber: number) => boolean): number | null;
}

/** The group that holds any of these files. */
export function groupWith(
  groups: readonly Group[],
  filePaths: readonly string[]
): Group | undefined {
  const wanted = new Set(filePaths);
  return groups.find((group) => group.items.some((row) => wanted.has(row.file_path)));
}

const isSamePlace = (a: Group, b: Group | undefined) =>
  a === b ||
  (b !== undefined &&
    a.group_number === b.group_number &&
    a.items[0]?.file_path === b.items[0]?.file_path);

/** Null when every group is where it was, as after every mark. */
export function movesBetween(
  before: readonly Group[],
  after: readonly Group[]
): Moves | null {
  if (before.length === after.length && before.every((g, at) => isSamePlace(g, after[at]))) {
    return null;
  }
  const numberOfFile = new Map<string, number>();
  for (const group of after) {
    for (const row of group.items) numberOfFile.set(row.file_path, group.group_number);
  }
  const newNumber = (group: Group): number | null => {
    const row = group.items.find((item) => numberOfFile.has(item.file_path));
    return row === undefined ? null : numberOfFile.get(row.file_path)!;
  };
  const placeBefore = new Map(before.map((group, at) => [group.group_number, at]));
  const to = (groupNumber: number) => {
    const at = placeBefore.get(groupNumber);
    return at === undefined ? null : newNumber(before[at]);
  };
  return {
    to,
    near(groupNumber, willDo) {
      const own = to(groupNumber);
      if (own !== null) return own;
      const at = placeBefore.get(groupNumber) ?? 0;
      for (const group of [...before.slice(at + 1), ...before.slice(0, at).reverse()]) {
        const number = newNumber(group);
        if (number !== null && willDo(number)) return number;
      }
      return null;
    },
  };
}

function followHistory(history: SeenHistory, moves: Moves): SeenHistory {
  const seen: number[] = [];
  let at = -1;
  history.seen.forEach((old, place) => {
    const number = moves.to(old);
    if (number !== null && !seen.includes(number)) seen.push(number);
    // The open group, or the last one before it that is still there.
    if (place <= history.at) at = number === null ? at : seen.indexOf(number);
  });
  return { seen, at };
}

/** The sentence with the group's number of now; null when the group has gone. */
function followText(value: Text, moves: Moves): Text | null {
  const { g } = value.params;
  if (typeof g !== "number") return value;
  const number = moves.to(g);
  return number === null ? null : { ...value, params: { ...value.params, g: number } };
}

function followMessage(message: Session["message"], moves: Moves): Session["message"] {
  if (message === null) return null;
  const isFailure = message.kind === "failed";
  const texts = message.texts
    .map((value) => followText(value, moves) ?? (isFailure ? withoutGroup(value) : null))
    .filter((value) => value !== null);
  const isWhole = texts.length === message.texts.length;
  return isWhole || (isFailure && texts.length > 0) ? { ...message, texts } : null;
}

function withNewNumbers(session: Session, moves: Moves): Session {
  const remembered = new Map<number, NonNullable<ReturnType<Session["remembered"]["get"]>>>();
  session.remembered.forEach((choice, old) => {
    const number = moves.to(old);
    if (number !== null) remembered.set(number, choice);
  });
  return {
    ...session,
    group: session.group === null ? null : moves.to(session.group),
    history: session.history && followHistory(session.history, moves),
    remembered,
    message: followMessage(session.message, moves),
  };
}

// The suggestion too: it changes what the pictures show, and Enter saves that.
const looksSame = (a: Group | undefined, b: Group | undefined) =>
  a === b ||
  (a !== undefined &&
    b !== undefined &&
    basisOf(toDecideGroup(a)) === basisOf(toDecideGroup(b)) &&
    a.items.every((row, i) => (row.suggestion ?? null) === (b.items[i]?.suggestion ?? null)));

/**
 * The session after the list has changed. The open group stays on the screen as it
 * is when nothing about it changed but its number. Otherwise it opens again, so the
 * user has the time to see it; when it is gone, the next one left opens.
 */
export function followList(
  session: Session,
  before: readonly Group[],
  after: readonly Group[],
  index: ListIndex,
  moves: Moves | null = movesBetween(before, after)
): Session {
  const now = withoutOldFailure(
    moves === null ? session : withNewNumbers(session, moves),
    index
  );
  if (!session.isOpen || session.group === null) return now;
  if (now.group === null) {
    return openOrSummary(now, index, moves!.near(session.group, index.isLeft));
  }
  const shown = before.find((group) => group.group_number === session.group);
  return looksSame(shown, index.find(now.group))
    ? now
    : openOrSummary(now, index, now.group);
}
