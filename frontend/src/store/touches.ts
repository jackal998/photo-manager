// Which files the user has pressed something on, in the order of the presses.
//
// An Undo leaves a file alone when he pressed something on it after the action
// (lib/undoRows.ts). That holds as well for a press that changed nothing, because
// the file was like that already, and for one that could not be saved. So it cannot
// be read from the list, and is kept here.
//
// store/presses.ts writes down every press that it sends or asks about. An Undo is
// no press on a file here, and neither is a prune that follows a Skip by itself.

import { UNTOUCHED, type Touched } from "../lib/undoRows";

interface Touch {
  list: string;
  /** null: the server has not said which files yet, or it never will. */
  files: readonly string[] | null;
  /** The message whose Undo takes this press back. */
  undoId?: number;
  /** It is a decision for the whole group of these files. */
  isDecision?: boolean;
}

/** Only ever gets longer: a press costs the same after an hour as at the start. */
const touches: Touch[] = [];
/** By message: where its action is in `touches`. */
const actions = new Map<number, number>();
let version = 0;
let last: { version: number; list: string; undoId: number; since: Touched } | null = null;

/** @returns to name the files as soon as they are known */
export function touch(
  list: string,
  files: readonly string[] | null,
  { undoId, isDecision }: Pick<Touch, "undoId" | "isDecision"> = {}
): (files: readonly string[]) => void {
  const place = touches.length;
  const write = (known: readonly string[] | null) => {
    touches[place] = { list, files: known, undoId, isDecision };
    version += 1;
  };
  write(files);
  if (undoId !== undefined && !actions.has(undoId)) actions.set(undoId, place);
  return write;
}

/**
 * What was pressed after the action of this message, in its list. The same decision
 * pressed once more is the action itself. While nothing is pressed the answer stays
 * the same object.
 */
export function touchedSince(list: string, undoId: number): Touched {
  if (last?.version !== version || last.list !== list || last.undoId !== undoId) {
    last = { version, list, undoId, since: since(list, undoId) };
  }
  return last.since;
}

function since(list: string, undoId: number): Touched {
  const action = actions.get(undoId);
  if (action === undefined) return UNTOUCHED;
  const later = touches
    .slice(action)
    .filter((one) => one.list === list && one.undoId !== undoId);
  if (later.length === 0) return UNTOUCHED;
  const filesOf = (some: readonly Touch[]) => new Set(some.flatMap((one) => one.files ?? []));
  const byName = filesOf(later.filter((one) => one.isDecision !== true));
  const files = filesOf(later);
  return {
    files,
    decided: new Set([...files].filter((path) => !byName.has(path))),
    hasUnknown: later.some((one) => one.files === null),
  };
}
