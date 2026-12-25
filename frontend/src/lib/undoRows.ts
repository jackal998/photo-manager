// What an Undo writes. One rule for all of them:
//
//   It touches only the files its action really changed, that still hold what the
//   action set, and that the user has pressed nothing on since. All others stay as
//   they are.
//
// So a file the user has marked again since keeps that mark, and an Undo cannot
// bring back a delete mark on a file that he has chosen to keep himself.
//
// Nor on the clip of a Live Photo whose photo stays by now (`clipsThen.ts`). `Touched`
// says which files are clips, for every press that has an Undo (store/touches.ts).

import type { DecisionValue, FileRow, Group, RowState } from "../api/types";
import { mayBeMarkedAgain, type ClipsThen, type ClipThen } from "./clipsThen";

/** These files as they are in the list. */
export function rowsOf(groups: readonly Group[], paths: readonly string[]): RowState[] {
  const wanted = new Set(paths);
  const rows = new Map<string, RowState>();
  for (const { file_path, user_decision, is_locked } of groups.flatMap((g) => g.items)) {
    if (wanted.has(file_path)) {
      rows.set(file_path, { file_path, decision: user_decision, locked: is_locked });
    }
  }
  return [...rows.values()];
}

/** What the action made of a file. "gone": it left the review. No decision: only the lock. */
export type MadeOf = "gone" | { decision?: DecisionValue; locked: boolean };

export interface FileChange {
  before: RowState;
  after: MadeOf;
  /** The clip of a skipped photo: its group left the list when nothing else was in it.
   *  The clip itself is still in the review then, and holds what the action made of it. */
  mayBeHidden?: boolean;
}

export interface Undo {
  /** The files as they go back. */
  rows: RowState[];
  /** The files that stay as they are, because they were touched since. */
  left: string[];
  /** Those of `rows` that come back to the review without a delete mark, if there are
   *  any. Nobody else takes it off: a file that left the review has kept its mark. */
  unmark?: string[];
}

/** What the user has pressed since the action; see store/touches.ts. */
export interface Touched {
  files: ReadonlySet<string>;
  /** Those of them that only a decision for the whole group was about. */
  decided: ReadonlySet<string>;
  /** Some press was about files that nobody knows, so no delete mark comes back. */
  hasUnknown: boolean;
  /** The files of the action itself, and its clips as they were before it. */
  own: ReadonlySet<string>;
  clips: ClipsThen;
}

export const UNTOUCHED: Touched = {
  files: new Set(),
  decided: new Set(),
  hasUnknown: false,
  own: new Set(),
  clips: new Map(),
};

/**
 * What an Undo restores is what the server had. A clearing of a delete mark that
 * was on its way and failed is told, but the window had not shown that mark, so an
 * Undo must not bring it back.
 */
export function withoutUnseenDeletes(
  saved: readonly RowState[],
  seen: readonly RowState[]
): RowState[] {
  const seenAs = new Map(seen.map((row) => [row.file_path, row.decision]));
  return saved.map((row) =>
    row.decision === "delete"
      ? { ...row, decision: seenAs.get(row.file_path) ?? row.decision }
      : row
  );
}

const isMarkChanged = ({ before, after }: FileChange) =>
  after !== "gone" && after.decision !== undefined && after.decision !== before.decision;

const isChange = (change: FileChange) =>
  change.after === "gone" ||
  change.after.locked !== change.before.locked ||
  isMarkChanged(change);

function stillHolds(row: FileRow, after: Exclude<MadeOf, "gone">): boolean {
  if (after.decision === undefined) return row.is_locked === after.locked;
  // A lock set since does not count: the server refuses, and the user is asked.
  return row.user_decision === after.decision && (row.is_locked || !after.locked);
}

/**
 * @param leftThen looking again after the press: the files that were left alone
 *   then. One that has left the list since cannot be compared any more: it goes back,
 *   but never to a delete mark.
 * @param screen the list with all the presses that are not saved yet
 */
export function undoOf(
  groups: readonly Group[],
  changes: readonly FileChange[],
  touched: Touched,
  leftThen?: ReadonlySet<string>,
  screen: readonly Group[] = groups
): Undo {
  // Some lists have a file in two rows, and so has what was kept of them.
  const places = new Map<string, number>();
  let isOnePerFile = true;
  changes.forEach((change, i) => {
    if (!isChange(change)) return;
    const { size } = places;
    places.set(change.before.file_path, i);
    if (places.size === size) isOnePerFile = false;
  });
  /** By place: does the file hold it, in all its rows? */
  const holds: (boolean | undefined)[] = new Array(changes.length);
  for (const { items } of groups) {
    for (const row of items) {
      const place = places.get(row.file_path);
      if (place === undefined || holds[place] === false) continue;
      const { after } = changes[place];
      holds[place] = after !== "gone" && stillHolds(row, after);
    }
  }
  const undo: Undo = { rows: [], left: [] };
  /** The clips that would get their delete mark back. */
  const markedClips: { change: FileChange; then: ClipThen }[] = [];
  changes.forEach((change, i) => {
    if (!isChange(change)) return;
    const { before, after } = change;
    const place = isOnePerFile ? i : places.get(before.file_path)!;
    const isDelete = before.decision === "delete";
    const isOut = after === "gone" || change.mayBeHidden === true;
    const isHeld = holds[place] ?? (isOut || (leftThen !== undefined && !isDelete));
    // A delete mark comes back only when the press has shown it.
    const isUnseen =
      isDelete && (touched.hasUnknown || leftThen?.has(before.file_path) === true);
    // A decision for the group that came after the press of this Undo builds on what
    // the window showed then. Only a delete mark must not come back under it.
    const isBuiltOn = !isDelete && leftThen !== undefined && touched.decided.has(before.file_path);
    const isTouched =
      touched.files.has(before.file_path) &&
      (!isBuiltOn || leftThen.has(before.file_path));
    const then = touched.clips.get(before.file_path);
    // Of a file that left the review only the list file knows whether it is marked.
    const isMarking = after === "gone" || (isDelete && isMarkChanged(change));
    if (!isHeld || isUnseen || isTouched) undo.left.push(before.file_path);
    else if (then !== undefined && isMarking) markedClips.push({ change, then });
    else undo.rows.push(before);
  });
  if (markedClips.length === 0) return undo;
  return withClips(undo, markedClips, { groups, screen, touched });
}

const marksIn = (groups: readonly Group[]) =>
  new Map(groups.flatMap(({ items }) => items.map((row) => [row.file_path, row.user_decision])));

/** Decides about the clips when it is known what becomes of all the other files. */
function withClips(
  { rows, left }: Undo,
  clips: readonly { change: FileChange; then: ClipThen }[],
  now: { groups: readonly Group[]; screen: readonly Group[]; touched: Touched }
): Undo {
  const { groups, screen, touched } = now;
  const undo = { rows: [...rows], left: [...left], unmark: [] as string[] };
  const listed = marksIn(groups);
  const shown = screen === groups ? listed : marksIn(screen);
  /** The marks as the Undo leaves them. */
  const goesTo = new Map(rows.map((row) => [row.file_path, row.decision]));
  const isBack = new Set<string>();
  for (const { file_path } of rows) if (!listed.has(file_path)) isBack.add(file_path);
  const stays = (file: { path: string; wasMarked: boolean }) => {
    // The user has kept it by a press that is still on its way.
    const mark = touched.files.has(file.path) ? shown.get(file.path) : undefined;
    if (mark !== undefined && mark !== "delete") return true;
    const then = isBack.has(file.path) ? undefined : (goesTo.get(file.path) ?? listed.get(file.path));
    if (then !== undefined) return then !== "delete";
    // A file that is in no list stays when a press took it out. It has its mark of then
    // when it comes back now, and when it is only the last one of its group.
    const wasTaken = touched.files.has(file.path) || touched.own.has(file.path);
    return !file.wasMarked || (wasTaken && !isBack.has(file.path));
  };
  // One after the other: of two clips the last one is spared for a photo that stays.
  for (const { change, then } of clips) {
    const { before, after } = change;
    if (mayBeMarkedAgain(then, stays, touched.files)) {
      undo.rows.push(before);
      goesTo.set(before.file_path, "delete");
    } else if (after === "gone") {
      undo.rows.push(before);
      undo.unmark.push(before.file_path);
      goesTo.set(before.file_path, "");
    } else {
      undo.left.push(before.file_path);
    }
  }
  return undo.unmark.length > 0 ? undo : { rows: undo.rows, left: undo.left };
}

/**
 * An Undo from the press until it is sent. What it touches is settled when it is
 * sent; a file that the user saw with another mark at the press gets no delete mark.
 *
 * @param changes read again each time: the server's answer can say more
 * @param touched read again each time: the user can press on until it is sent
 * @param screen the list on the screen, with all that is not saved yet
 */
export function undoOnItsWay(
  changes: () => readonly FileChange[],
  touched: () => Touched,
  screen: () => readonly Group[]
) {
  const [shown, atPress, before] = [screen(), changes(), touched()];
  // The last answer is kept: the same list is asked about several times.
  let last = {
    groups: shown,
    made: atPress,
    since: before,
    seen: shown,
    undo: undoOf(shown, atPress, before),
  };
  const first = last.undo;
  const leftThen = new Set(first.left);
  let sent: Undo | null = null;
  const undoFor = (groups: readonly Group[]): Undo => {
    const [made, since] = [changes(), touched()];
    // Only the clips depend on what else is on the screen.
    const seen = since.clips.size === 0 ? shown : screen();
    const isSame = groups === last.groups && made === last.made && since === last.since;
    if (!isSame || seen !== last.seen) {
      last = { groups, made, since, seen, undo: undoOf(groups, made, since, leftThen, seen) };
    }
    return last.undo;
  };
  return {
    /** For the list as it is now; once it is sent, exactly that. */
    of: (groups: readonly Group[]): Undo => sent ?? undoFor(groups),
    send: (groups: readonly Group[]): Undo => (sent = undoFor(groups)),
    /** The files it brings back: until it is sent, as the user saw them come back. */
    paths: (): string[] => (sent ?? first).rows.map((row) => row.file_path),
    sent: (): Undo => sent ?? { rows: [], left: [] },
  };
}
