// What the view knows while it is open: the group, the cursor, the messages, the
// groups seen, and the choices that were not saved. Pure steps from one state to
// the next; store/decideView.ts adds saving and the outside world.

import type { Point } from "./closeUp";
import { initialChoice, orderFiles } from "./choice";
import type { ListIndex } from "./listIndex";
import { toDecideGroup } from "./listIndex";
import type { SeenHistory } from "./navigation";
import { startHistory, visit } from "./navigation";
import { firstCursor } from "./pictures";
import type { Text } from "./text";
import { text } from "./text";
import type { Choice, DecideGroup, DecideRow, Mark } from "./types";

export interface Message {
  /** "before": this group was decided earlier. "note": there is nothing to go to. */
  kind: "decided" | "undone" | "failed" | "before" | "note";
  texts: readonly Text[];
  /** What was kept and marked, for the small pictures. */
  pictures: readonly { row: DecideRow; mark: Mark }[];
}

interface Remembered {
  choice: Choice;
  /** What the list said about the group then. Something else now: forget it. */
  basis: string;
}

export interface Session {
  isOpen: boolean;
  /** The list all of this is about. */
  listPath: string | null;
  /** The open group; null: no group is left, the summary is shown. */
  group: number | null;
  /** Another number each time a group opens, also the same group again. */
  opening: number;
  cursor: string;
  isArmed: boolean;
  /** The place the close-up opened at; null: whole pictures. */
  closeUp: Point | null;
  history: SeenHistory | null;
  remembered: ReadonlyMap<number, Remembered>;
  /** About the last decision. Stays until the next one. */
  message: Message | null;
  /** About where the user is; gone with the next group. */
  note: Message | null;
}

export const CLOSED: Session = {
  isOpen: false,
  listPath: null,
  group: null,
  opening: 0,
  cursor: "",
  isArmed: false,
  closeUp: null,
  history: null,
  remembered: new Map(),
  message: null,
  note: null,
};

export const messageOf = (
  kind: Message["kind"],
  texts: readonly Text[],
  pictures: Message["pictures"] = []
): Message => ({ kind, texts, pictures });

export const noteOf = (key: string): Message => messageOf("note", [text(key)]);

/** @param groupNumber Null: the group has left the list. */
export const saveFailed = (groupNumber: number | null): Message =>
  messageOf("failed", [
    groupNumber === null
      ? text("message.save_failed_gone")
      : text("message.save_failed", { g: groupNumber }),
  ]);

/** What the list says about a group, without its number. */
export const basisOf = (group: DecideGroup) =>
  [
    group.handled,
    ...group.items.map((row) => `${row.user_decision}|${row.file_path}`),
  ].join("\n");

/** What the pictures of the group show: a choice from before, or how it opens. */
export function choiceIn(session: Pick<Session, "remembered">, group: DecideGroup): Choice {
  const known = session.remembered.get(group.group_number);
  return known !== undefined && known.basis === basisOf(group)
    ? known.choice
    : initialChoice(group);
}

export function remember(session: Session, group: DecideGroup, choice: Choice): Session {
  const remembered = new Map(session.remembered);
  remembered.set(group.group_number, { choice, basis: basisOf(group) });
  return { ...session, remembered };
}

export function forget(session: Session, groupNumber: number): Session {
  if (!session.remembered.has(groupNumber)) return session;
  const remembered = new Map(session.remembered);
  remembered.delete(groupNumber);
  return { ...session, remembered };
}

export function openGroup(
  session: Session,
  index: ListIndex,
  groupNumber: number,
  history: SeenHistory = session.history
    ? visit(session.history, groupNumber)
    : startHistory(groupNumber)
): Session {
  const group = index.find(groupNumber);
  if (group === undefined) return openSummary(session);
  return {
    ...session,
    group: groupNumber,
    opening: session.opening + 1,
    cursor: firstCursor(orderFiles(toDecideGroup(group).items)),
    isArmed: false,
    closeUp: null,
    history,
    note: group.handled
      ? messageOf("before", [text("message.decided_before")])
      : null,
  };
}

export function openSummary(session: Session): Session {
  return {
    ...session,
    group: null,
    opening: session.opening + 1,
    cursor: "",
    isArmed: false,
    closeUp: null,
    note: null,
  };
}

/** A group by number, or the summary when there is none. */
export function openOrSummary(
  session: Session,
  index: ListIndex,
  groupNumber: number | null
): Session {
  return groupNumber === null
    ? openSummary(session)
    : openGroup(session, index, groupNumber);
}

/**
 * Close the view. What was not saved, and the groups seen, stay known. A failure
 * told by now is not: one that is there at the next opening came in between.
 */
export function closed(session: Session): Session {
  const message = session.message?.kind === "failed" ? null : session.message;
  return { ...session, isOpen: false, isArmed: false, closeUp: null, note: null, message };
}

/** The group the list goes to: the open one, or the last one before the summary. */
export function lastShown(session: Session): number | null {
  if (session.group !== null) return session.group;
  return session.history ? (session.history.seen[session.history.at] ?? null) : null;
}
