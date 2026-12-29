// What an Undo writes. One rule for all of them:
//
//   It touches only the files its action really changed, that still hold what the
//   action set, and that the user has pressed nothing on since. All others stay as
//   they are.
//
// So a file the user has marked again since keeps that mark, and an Undo cannot
// bring back a delete mark on a file that he has chosen to keep himself.
//
// The clips of Live Photos go by the rule of Keep instead (`clipsThen.ts`): a photo that
// the Undo lets stay frees its clip, also one that the action had not marked. `Touched`
// says which files are clips, for every press that has an Undo (store/touches.ts).

import type { DecisionValue, FileRow, Group, RowState } from "../api/types";
import { clipsFreedByUndo, type ClipsThen } from "./clipsThen";
import { isVideo } from "./decide/clips";

/** These files as they are in the list. */
export function rowsOf(groups: readonly Group[], paths: readonly string[]): RowState[] {
  const wanted = new Set(paths);
  const rows = new Map<string, RowState>();
  for (const { items } of groups) {
    for (const { file_path, user_decision, is_locked } of items) {
      if (wanted.has(file_path)) {
        rows.set(file_path, { file_path, decision: user_decision, locked: is_locked });
      }
    }
  }
  return [...rows.values()];
}

interface Paths {
  has(path: string): boolean;
}

/** What the action made of a file. "gone": it left the review. No decision: only the lock. */
export type MadeOf = "gone" | { decision?: DecisionValue; locked: boolean };

export interface FileChange {
  before: RowState;
  after: MadeOf;
  /** The list need not have it although it is still in the review, and then it holds what
   *  the action made of it: the clip of a skipped photo, whose group left the list when
   *  nothing else was in it; and a file that is alone in this way of grouping
   *  (store/filesAlone.ts). */
  mayBeHidden?: boolean;
}

export interface Undo {
  /** The files as they go back, and the clips of `freed`. */
  rows: RowState[];
  /** The files that stay as they are, because they were touched since. */
  left: string[];
  /** Those of `rows` that come back to the review without a delete mark, if there are
   *  any. Nobody else takes it off: a file that left the review has kept its mark. And
   *  clips that are alone in their group, so that no list shows their mark. */
  unmark?: string[];
  /** Clips in the review that the action had not changed, if there are any: they lose
   *  their delete mark, for the photo of them stays. */
  freed?: string[];
}

/** What the user has pressed since the action; see store/touches.ts. */
export interface Touched {
  files: ReadonlySet<string>;
  /** Those of them that only a decision for the whole group was about. */
  decided: ReadonlySet<string>;
  /** Some press was about files that nobody knows, so no delete mark comes back. */
  hasUnknown: boolean;
  /** The files of the action itself, and its clips as they were before it. */
  own: Paths;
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

const isSameFile =
  ({ file_path }: RowState) =>
  (row: { file_path: string }) =>
    row.file_path === file_path;

/** So many files it brings back, for its message. */
export const restoredBy = ({ rows, freed = [] }: Undo): number => rows.length - freed.length;

interface UndoOpts {
  /** Looking again after the press: the files that were left alone then. One that has
   *  left the list since cannot be compared any more: it goes back, but never to a
   *  delete mark. */
  leftThen?: ReadonlySet<string>;
  /** The list with all the presses that are not saved yet. */
  screen?: readonly Group[];
  /** Files that the user has left out, by his answer to a question about locks. */
  excluded?: ReadonlySet<string>;
}

const NONE: ReadonlySet<string> = new Set();

export function undoOf(
  groups: readonly Group[],
  changes: readonly FileChange[],
  touched: Touched,
  { leftThen, screen = groups, excluded = NONE }: UndoOpts = {}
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
  /** What goes back to another mark, or to the review, with that mark. */
  const back = new Map<string, DecisionValue>();
  const isGone = new Set<string>();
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
    if (!isHeld || isUnseen || isTouched) {
      undo.left.push(before.file_path);
      return;
    }
    undo.rows.push(before);
    if (after === "gone") {
      isGone.add(before.file_path);
      // The list file has kept its mark. After a question about locks `before` has none.
      const known = touched.clips.get(before.file_path)?.find(isSameFile(before));
      // Whether a clip is marked there, only the list file knows for sure.
      const isClip = known !== undefined && isVideo(known);
      back.set(before.file_path, isClip ? "delete" : (known?.user_decision ?? before.decision));
    } else if (isMarkChanged(change)) {
      back.set(before.file_path, before.decision);
    }
  });
  if (touched.clips.size === 0) return undo;
  const { clips: then, files: pressed, own } = touched;
  const freed = clipsFreedByUndo(back, { groups, screen, then, pressed, own, left: excluded });
  return freed.size === 0 ? undo : withFreed(undo, freed, { groups, back, isGone });
}

/** The same without a delete mark on these clips, whose photo stays. */
function withFreed(
  { rows, left }: Undo,
  freed: ReadonlySet<string>,
  { groups, back, isGone }: { groups: readonly Group[]; back: Paths; isGone: Paths }
): Undo {
  const isMarked = new Set(
    rowsOf(groups, [...freed])
      .filter((row) => row.decision === "delete")
      .map((row) => row.file_path)
  );
  const paths = [...freed];
  // It comes back with this Undo, or it is alone in its group and so in no list.
  const unmark = paths.filter(
    (path) => isGone.has(path) || (!back.has(path) && !isMarked.has(path))
  );
  // It would have got its mark back.
  const spared = paths.filter((path) => back.has(path) && !isGone.has(path) && !isMarked.has(path));
  const also = paths.filter((path) => isMarked.has(path) && !isGone.has(path));
  const isSettled = new Set([...spared, ...also]);
  return {
    rows: [
      ...rows.filter((row) => !isSettled.has(row.file_path)),
      // Unlocked, as after Keep: the server refuses while the user has not agreed.
      ...also.map((path): RowState => ({ file_path: path, decision: "", locked: false })),
    ],
    left: [...left.filter((path) => !isSettled.has(path)), ...spared],
    ...(unmark.length > 0 ? { unmark } : {}),
    ...(also.length > 0 ? { freed: also } : {}),
  };
}

/**
 * An Undo from the press until it is sent. What it touches is settled when it is
 * sent; a file that the user saw with another mark at the press gets no delete mark.
 *
 * @param changes read again each time: the server's answer can say more
 * @param touched read again each time: the user can press on until it is sent
 * @param screen the list on the screen, with all that is not saved yet
 * @param excluded files that the user has left out, for their lock
 */
export function undoOnItsWay(
  changes: () => readonly FileChange[],
  touched: () => Touched,
  screen: () => readonly Group[],
  excluded: ReadonlySet<string> = NONE
) {
  const [shown, atPress, before] = [screen(), changes(), touched()];
  // The last answer is kept: the same list is asked about several times.
  let last = {
    groups: shown,
    made: atPress,
    since: before,
    seen: shown,
    undo: undoOf(shown, atPress, before, { excluded }),
  };
  const first = last.undo;
  const leftThen = new Set(first.left);
  let sent: Undo | null = null;
  const undoFor = (groups: readonly Group[]): Undo => {
    const [made, since] = [changes(), touched()];
    // Only the clips depend on what else is on the screen, and only when he has pressed on.
    const seen = since.clips.size === 0 || since.files.size === 0 ? shown : screen();
    const isSame = groups === last.groups && made === last.made && since === last.since;
    if (!isSame || seen !== last.seen) {
      last = { groups, made, since, seen, undo: undoOf(groups, made, since, { leftThen, screen: seen, excluded }) };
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
