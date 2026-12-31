// What the view knows while it is open: the group, the cursor, the messages, the
// groups seen, and the choices that were not saved. Pure steps from one state to
// the next; store/decideView.ts adds saving and the outside world.

import type { GroupingWay } from "@/lib/regroup";
import type { GroupDecision, GroupUndo } from "@/store/types";
import type { Point } from "./closeUp";
import { initialChoice, opensAsSaved, orderFiles } from "./choice";
import type { ListIndex, Round } from "./listIndex";
import { toDecideGroup } from "./listIndex";
import type { SeenHistory } from "./navigation";
import { startHistory, visit } from "./navigation";
import { firstCursor } from "./pictures";
import type { Text } from "./text";
import { text } from "./text";
import type { Choice, DecideGroup, DecideRow, Mark } from "./types";

export interface Message {
  /** "before": this group was decided earlier. "note": there is nothing to go to.
   *  "regrouped": the list is grouped in another way now. */
  kind: "decided" | "undone" | "failed" | "before" | "note" | "regrouped";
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
  round: Round;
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
  round: "left",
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

/** A page of groups is taken back where it was decided: the view shows one group. */
export const canTakeBack = (last: GroupDecision | null): last is GroupDecision =>
  last !== null && !last.undoing && last.source !== "page";

export const messageOf = (
  kind: Message["kind"],
  texts: readonly Text[],
  pictures: Message["pictures"] = []
): Message => ({ kind, texts, pictures });

export const noteOf = (key: string): Message => messageOf("note", [text(key)]);

/** In the words of the list: LIST_ENGLISH in ./english. */
/** @param isDone Nothing has to be done in the group that is open now. */
export const regroupedMessage = (way: GroupingWay, isDone: boolean): Message =>
  messageOf("regrouped", [
    {
      key: isDone ? "web.decide.message.regrouped_similar" : "web.toast.regrouped",
      params: { w: { key: `web.grouping.${way}_in_text`, params: {} } },
    },
  ]);

/** The last decision when no group of the list has exactly its files, as after a change of
 *  the way of grouping. The list says it in the same words. */
export function lastDecisionText({ after }: Pick<GroupDecision, "after">): Text {
  const d = after.filter((row) => row.decision === "delete").length;
  const isKept = after.every((row) => row.decision === "");
  return {
    key: isKept ? "web.toast.last_decision_kept" : "web.toast.last_decision",
    params: { d, m: after.length },
  };
}

/** It is about the first group after the change, and leaves with it. */
const withoutRegrouped = (message: Message | null): Message | null =>
  message?.kind === "regrouped" ? null : message;

export const notRegroupedMessage = (isKnown: boolean): Message =>
  messageOf("failed", [
    { key: `web.error.grouping_${isKnown ? "not_saved" : "not_known"}`, params: {} },
  ]);

/** What was not saved. The first two also say why, when it was a lock. */
const FAILED = {
  left: ["message.save_failed", "message.save_failed_locked"],
  handled: ["message.save_failed_handled", "message.save_failed_handled_locked"],
  undo: ["message.undo_failed", "message.undo_failed_locked"],
  undo_files: ["message.undo_failed_files", "message.undo_failed_files_locked"],
} as const;

/** "left": the group still needs a look. "handled": its earlier decision holds. */
export const failedText = (what: keyof typeof FAILED, g: number, isLocked = false): Text =>
  text(FAILED[what][isLocked ? 1 : 0], { g });

const NOT_KNOWN = {
  save: "message.save_not_known",
  undo: "message.undo_not_known",
  undo_files: "message.undo_not_known_files",
  rest: "message.rest_not_known",
} as const;

/** The answer got lost, and the list could not be read either. */
export const notKnownText = (what: "save" | "undo", g: number): Text =>
  text(NOT_KNOWN[what], { g });

/** An Undo that did not work. @param g Null: no group has exactly the files it is about. */
export const undoFailedText = (g: number | null, isLocked = false): Text =>
  g === null ? text(FAILED.undo_files[isLocked ? 1 : 0]) : failedText("undo", g, isLocked);

export const undoNotKnownText = (g: number | null): Text =>
  g === null ? text(NOT_KNOWN.undo_files) : notKnownText("undo", g);

/** "Keep all that are left". */
export const REST_NOT_KNOWN = text(NOT_KNOWN.rest);
export const REST_FAILED = text("message.rest_failed");
export const REST_CHANGED = text("message.rest_changed");
/** @param marked How many files of these groups are marked for delete, and stay so. */
export const restMarkedText = (marked: number): Text =>
  text(`message.rest_marked_${marked === 1 ? "singular" : "plural"}`, { n: marked });
export const restLeftText = (n: number, marked: number): Text[] => [
  text(`message.rest_left_${n === 1 ? "singular" : "plural"}`, { n }),
  ...(marked > 0 ? [restMarkedText(marked)] : []),
];

/** Then it was found in the list. */
export const afterAllText = (g: number): Text => text("message.saved_after_all", { g });

type Unknown = readonly (keyof typeof NOT_KNOWN)[];

export const isNotKnown = (value: Text, what: Unknown = ["save", "undo", "undo_files", "rest"]): boolean =>
  what.some((one) => value.key === text(NOT_KNOWN[one]).key);

/**
 * What an Undo did.
 *
 * @param g Null: no group has exactly the files it is about.
 * @param locked files that the user left out, for their lock
 */
export function undoneText(g: number | null, does: GroupUndo, locked: number): Text {
  const n = does.left + locked;
  if (g === null) {
    if (n === 0) return text("message.undone_files");
    return does.restored > 0 || does.isReopened
      ? text("many.message.undone_part", { n })
      : { key: "web.toast.undone_none", params: {} };
  }
  if (n === 0) return text("message.undone", { g });
  return does.restored > 0 || does.isReopened
    ? text("message.undone_part", { g, n })
    : text("message.undone_none", { g });
}

/** The group has left the list. */
export const GONE = text("message.save_failed_gone");
export const NOT_KNOWN_GONE = text("message.save_not_known_gone");

/** Several can fail before the user presses again: each one is told. */
export function withFailure(session: Session, failed: Text): Session {
  const { message } = session;
  const others = message?.kind === "failed" ? message.texts : [];
  const texts = [...others.filter(({ params }) => params.g !== failed.params.g), failed];
  return { ...session, note: null, message: messageOf("failed", texts) };
}

const isOfGroup = ({ params }: Text, g: number | null) => (params.g ?? null) === g;

export const saysNotKnown = (
  { message }: Session,
  g: number | null,
  what?: Unknown
): boolean =>
  message?.texts.some((value) => isNotKnown(value, what) && isOfGroup(value, g)) ?? false;

/** Now it is known about this group. */
export function withoutNotKnown(
  session: Session,
  g: number | null,
  what?: Unknown
): Session {
  const { message } = session;
  if (message === null || !saysNotKnown(session, g, what)) return session;
  const texts = message.texts.filter(
    (value) => !isNotKnown(value, what) || !isOfGroup(value, g)
  );
  return { ...session, message: texts.length > 0 ? { ...message, texts } : null };
}

const isAbout = (value: Text, what: keyof typeof FAILED) =>
  FAILED[what].some((key) => value.key === text(key).key);

/** Its group has gone: a choice that was not saved is not forgotten with it. */
export function withoutGroup(value: Text): Text | null {
  if (isNotKnown(value, ["save"])) return NOT_KNOWN_GONE;
  return isAbout(value, "left") || isAbout(value, "handled") ? GONE : null;
}

/** What a failure says about its group ends when the group is decided or undone. */
export function withoutOldFailure(session: Session, index: ListIndex): Session {
  const { message } = session;
  if (message?.kind !== "failed") return session;
  const texts = message.texts.filter((value) => {
    if (isNotKnown(value)) return true;
    const { g } = value.params;
    const group = typeof g === "number" ? index.find(g) : undefined;
    return group === undefined || isAbout(value, "left") !== (group.handled ?? false);
  });
  if (texts.length === message.texts.length) return session;
  return { ...session, message: texts.length > 0 ? { ...message, texts } : null };
}

/** What the list says about a group, without its number. */
export const basisOf = (group: DecideGroup) =>
  [
    group.handled,
    ...group.items.map((row) => `${row.user_decision}|${row.file_path}`),
  ].join("\n");

/** What the pictures of the group show: a choice from before, or how it opens. */
export function choiceIn(session: Pick<Session, "remembered">, group: DecideGroup): Choice {
  return choiceBefore(session, group) ?? initialChoice(group);
}

function choiceBefore(
  { remembered }: Pick<Session, "remembered">,
  group: DecideGroup
): Choice | null {
  const known = remembered.get(group.group_number);
  return known !== undefined && known.basis === basisOf(group) ? known.choice : null;
}

/** The pictures should show a suggestion, and there is none for the files it has now. */
export const lacksSuggestion = (session: Session, group: DecideGroup): boolean =>
  group.isSuggestionOld === true && !opensAsSaved(group) && choiceBefore(session, group) === null;

/** A choice made for other files than the group has now is no choice for it. */
export function remember(session: Session, group: DecideGroup, choice: Choice): Session {
  const files = orderFiles(group.items);
  if (choice.size !== files.length || !files.every((row) => choice.has(row.file_path))) {
    return forget(session, group.group_number);
  }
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
    message: withoutRegrouped(session.message),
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
    message: withoutRegrouped(session.message),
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
