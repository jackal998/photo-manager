// What an Undo writes. One rule for all of them:
//
//   It touches only the files its action really changed, that still hold what the
//   action set, and that the user has pressed nothing on since. All others stay as
//   they are.
//
// So a file the user has marked again since keeps that mark, and an Undo cannot
// bring back a delete mark on a file that he has chosen to keep himself.

import type { DecisionValue, FileRow, Group, RowState } from "../api/types";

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
  /** Of a clip: the photos it belongs to. Its delete mark comes back only when nothing
   *  was pressed on them since either: it must not go without a photo that stays. */
  photos?: readonly string[];
}

export interface Undo {
  /** The files as they go back. */
  rows: RowState[];
  /** The files that stay as they are, because they were touched since. */
  left: string[];
}

/** What the user has pressed since the action; see store/touches.ts. */
export interface Touched {
  files: ReadonlySet<string>;
  /** Those of them that only a decision for the whole group was about. */
  decided: ReadonlySet<string>;
  /** Some press was about files that nobody knows, so no delete mark comes back. */
  hasUnknown: boolean;
}

export const UNTOUCHED: Touched = {
  files: new Set(),
  decided: new Set(),
  hasUnknown: false,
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
 */
export function undoOf(
  groups: readonly Group[],
  changes: readonly FileChange[],
  touched: Touched,
  leftThen?: ReadonlySet<string>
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
  const markedClips: FileChange[] = [];
  changes.forEach((change, i) => {
    if (!isChange(change)) return;
    const { before, after, photos } = change;
    const place = isOnePerFile ? i : places.get(before.file_path)!;
    const isDelete = before.decision === "delete";
    const isHeld = holds[place] ?? (after === "gone" || (leftThen !== undefined && !isDelete));
    // A delete mark comes back only when the press has shown it.
    const isUnseen =
      isDelete && (touched.hasUnknown || leftThen?.has(before.file_path) === true);
    // A decision for the group that came after the press of this Undo builds on what
    // the window showed then. Only a delete mark must not come back under it.
    const isBuiltOn = !isDelete && leftThen !== undefined && touched.decided.has(before.file_path);
    const isTouched =
      touched.files.has(before.file_path) &&
      (!isBuiltOn || leftThen.has(before.file_path));
    if (!isHeld || isUnseen || isTouched) undo.left.push(before.file_path);
    else if (isDelete && photos !== undefined && isMarkChanged(change)) markedClips.push(change);
    else undo.rows.push(before);
  });
  if (markedClips.length === 0) return undo;
  const leftPhotos = new Set(undo.left);
  for (const { before, photos = [] } of markedClips) {
    const isLeft = photos.some((path) => leftPhotos.has(path) || touched.files.has(path));
    if (isLeft) undo.left.push(before.file_path);
    else undo.rows.push(before);
  }
  return undo;
}

/**
 * An Undo from the press until it is sent. What it touches is settled when it is
 * sent; a file that the user saw with another mark at the press gets no delete mark.
 *
 * @param changes read again each time: the server's answer can say more
 * @param touched read again each time: the user can press on until it is sent
 */
export function undoOnItsWay(
  shown: readonly Group[],
  changes: () => readonly FileChange[],
  touched: () => Touched
) {
  const [atPress, before] = [changes(), touched()];
  // The last answer is kept: the same list is asked about several times.
  let last = { groups: shown, made: atPress, since: before, undo: undoOf(shown, atPress, before) };
  const first = last.undo;
  const leftThen = new Set(first.left);
  let sent: Undo | null = null;
  const undoFor = (groups: readonly Group[]): Undo => {
    const [made, since] = [changes(), touched()];
    if (groups !== last.groups || made !== last.made || since !== last.since) {
      last = { groups, made, since, undo: undoOf(groups, made, since, leftThen) };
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
