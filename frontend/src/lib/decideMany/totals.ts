// The numbers and the sentences of "Decide many at once". A sentence is data, as in
// lib/decide/text.ts: the caller turns it into words.

import { countText, filesText, markedBytesIn, tally, type Part } from "@/lib/decide/counts";
import { text, type Text } from "@/lib/decide/text";
import type { DecideRow } from "@/lib/decide/types";
import type { GroupUndo } from "@/store/types";
import type { ManyGroup } from "./candidates";

/** What accepting a page does, and what it did. */
export interface Totals {
  groups: number;
  takenOut: number;
  kept: Part;
  marked: Part;
  /** Size of everything marked, clips included. */
  bytes: number;
}

const NOTHING: Part = { files: 0, clips: 0 };
export const NO_TOTALS: Totals = { groups: 0, takenOut: 0, kept: NOTHING, marked: NOTHING, bytes: 0 };

const addParts = (a: Part, b: Part): Part => ({
  files: a.files + b.files,
  clips: a.clips + b.clips,
});

export const addTotals = (a: Totals, b: Totals): Totals => ({
  groups: a.groups + b.groups,
  takenOut: a.takenOut + b.takenOut,
  kept: addParts(a.kept, b.kept),
  marked: addParts(a.marked, b.marked),
  bytes: a.bytes + b.bytes,
});

export const totalsOf = (accepted: readonly ManyGroup[], takenOut: number): Totals =>
  accepted.reduce<Totals>(
    (sum, { group, choice }) =>
      addTotals(sum, {
        groups: 1,
        takenOut: 0,
        ...tally(group.items, choice),
        bytes: markedBytesIn(group.items, choice),
      }),
    { ...NO_TOTALS, takenOut }
  );

export interface PageMessage {
  kind: "decided" | "undone" | "failed";
  texts: readonly Text[];
  /** Its Undo stands beside it. */
  hasUndo: boolean;
}

const plural = (n: number) => (n === 1 ? "singular" : "plural");
export const manyText = (key: string, params: Text["params"] = {}): Text =>
  text(`many.${key}`, params);
/** "1 group" / "3 groups" */
const groupsText = (n: number) => manyText(`groups_${plural(n)}`, { n });

/** What the Enter button says. */
export const acceptText = ({ groups, kept, marked }: Totals): Text =>
  groups === 0
    ? manyText("accept_none")
    : manyText("accept", {
        groups: groupsText(groups),
        kept: filesText(kept),
        marked: countText(marked),
      });

export function acceptedMessage({ groups, takenOut, kept, marked }: Totals): PageMessage {
  const out = manyText("message.taken_out", { n: takenOut });
  if (groups === 0) {
    return {
      kind: "decided",
      texts: [manyText("message.accepted_none", { n: takenOut })],
      hasUndo: true,
    };
  }
  const accepted = manyText("message.accepted", {
    groups: groupsText(groups),
    kept: filesText(kept),
    marked: countText(marked),
  });
  return { kind: "decided", texts: takenOut > 0 ? [accepted, out] : [accepted], hasUndo: true };
}

/**
 * @param n All groups of the page. Null: the list is grouped in another way now, and has no
 *          such groups. `left`: files that were touched since.
 */
export function undoneMessage(
  n: number | null,
  { restored, left, isReopened }: GroupUndo
): PageMessage {
  const undone = () => {
    if (left === 0 && n === null) return text("message.undone_files");
    if (left === 0 && n !== null) return manyText(`message.undone_${plural(n)}`, { n });
    return restored > 0 || isReopened
      ? manyText("message.undone_part", { n: left })
      : manyText("message.undone_none");
  };
  return { kind: "undone", texts: [undone()], hasUndo: false };
}

const FAILURES = {
  save: "message.save_failed",
  save_locked: "message.save_failed_locked",
  save_not_known: "message.save_not_known",
  saved_after_all: "message.saved_after_all",
  undo: "message.undo_failed",
  undo_locked: "message.undo_failed_locked",
  undo_not_known: "message.undo_not_known",
} as const;

export const failure = (what: keyof typeof FAILURES): PageMessage => ({
  kind: "failed",
  texts: [manyText(FAILURES[what])],
  // Its page may be saved: then Undo is still the way back.
  hasUndo: what === "save_not_known" || what === "saved_after_all",
});

const area = ({ pixel_width: width, pixel_height: height }: DecideRow) =>
  width && height ? width * height : null;

/**
 * One short reason under a file in the closer look. It names only what the list knows;
 * that two files are the same picture is never said.
 */
export function reasonText(row: DecideRow, { pictures, choice }: ManyGroup): Text {
  const isKept = choice.get(row.file_path) !== "delete";
  const others = pictures.filter(
    (other) => (choice.get(other.file_path) !== "delete") !== isKept
  );
  // The kept file is compared with all that go, one that goes with the first kept.
  const against = isKept ? others : others.slice(0, 1);
  const compare = (value: (row: DecideRow) => number | null): boolean => {
    const own = value(row);
    return (
      own !== null &&
      against.length > 0 &&
      against.every((other) => {
        const theirs = value(other);
        return theirs !== null && (isKept ? own > theirs : own < theirs);
      })
    );
  };
  const isDated = (one: DecideRow) => (one.shot_date ? 1 : 0);
  const size = compare(area);
  const date = compare(isDated);
  const side = isKept ? "kept" : "going";
  if (size && date) return manyText(`reason.${side}_size_and_date`);
  if (size) return manyText(`reason.${side}_size`);
  if (date) return manyText(`reason.${side}_date`);
  if (compare((one) => one.file_size_bytes)) return manyText(`reason.${side}_bytes`);
  return manyText(`reason.${side}`);
}
