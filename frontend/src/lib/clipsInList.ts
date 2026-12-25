// The clips of Live Photos when photos are marked in the list. What a clip does is one
// rule for the whole app (lib/decide/clips.ts). In the list the user can mark a clip by
// itself too, so a press moves only the clips that it has something to do with, and only
// its own way: a delete mark never frees a clip, and no other mark ever marks one.
//
// A clip on Skip stays on Skip.

import type { DecisionValue, FileRow, Group } from "../api/types";
import { clipMarks, isVideo, splitClips } from "./decide/clips";
import { savedMark } from "./decide/types";
import { onePerFile, rowsAfter, withoutLocked, type GroupState } from "./groupState";

interface Paths {
  has(path: string): boolean;
}

const isMarked = (row: FileRow) => row.user_decision === "delete";
const isLivePhoto = (row: FileRow) => Boolean(row.live_capture) && !isVideo(row);

/** The groups where one of `named` has a clip. Plain loops: each mark looks at every file. */
export function groupsWithLive(groups: readonly Group[], named: Paths): Group[] {
  const found: Group[] = [];
  for (const group of groups) {
    for (const row of group.items) {
      if (!row.live_capture || !named.has(row.file_path) || isVideo(row)) continue;
      found.push(group);
      break;
    }
  }
  return found;
}

const marksOf = (rows: readonly FileRow[]) =>
  new Map(rows.map((row) => [row.file_path, savedMark(row)]));

/**
 * The clips that go along when `named` files of a group get this mark. A clip that is
 * named itself gets the mark anyway.
 * @param stays clips that must not move
 */
export function clipsAlong(
  items: readonly FileRow[],
  named: Paths,
  decision: DecisionValue,
  stays: (row: FileRow) => boolean
): FileRow[] {
  const toDelete = decision === "delete";
  const changed = items.filter(
    (row) => isLivePhoto(row) && named.has(row.file_path) && isMarked(row) !== toDelete
  );
  if (changed.length === 0) return [];
  const captures = new Set(changed.map((row) => row.live_capture));
  const changedPaths = new Set(changed.map((row) => row.file_path));
  // A capture never says anything about another one.
  const before = onePerFile(
    items.filter((row) => row.live_capture && captures.has(row.live_capture))
  );
  const stayedBefore = before.filter((row) => isVideo(row) && !isMarked(row));
  const split = splitClips(
    before.map((row) => (named.has(row.file_path) ? { ...row, user_decision: decision } : row))
  );
  const choice = marksOf(split.pictures);
  const capturesLeft = new Set(
    split.pictures
      .filter((row) => !isVideo(row) && !isMarked(row))
      .map((row) => row.live_capture)
  );
  const movable = new Set(
    split.clips
      .filter(({ row, photoPaths }) => {
        if (named.has(row.file_path) || stays(row) || row.user_decision === "ignore") return false;
        // Where it is already it stays: a clip that is marked does not count as one that
        // another photo keeps, for a delete mark frees none.
        if (isMarked(row) === toDelete) return false;
        if (photoPaths.some((path) => changedPaths.has(path))) return true;
        // Its own photos went before. It is the clip that a copy which comes back needs,
        // or it was left as the last one of copies that are all gone now. When another
        // clip was there as well, it is the user who has kept it.
        const isAlone = photoPaths.every((path) => choice.get(path) === "delete");
        if (!isAlone || !toDelete) return isAlone;
        const isLeftOver = !stayedBefore.some(
          (other) => other.live_capture === row.live_capture && other.file_path !== row.file_path
        );
        return isLeftOver && !capturesLeft.has(row.live_capture);
      })
      .map(({ row }) => row.file_path)
  );
  const marks = clipMarks(split, choice, (row) => !movable.has(row.file_path));
  return split.clips
    .map(({ row }) => row)
    .filter(
      ({ file_path }) =>
        movable.has(file_path) && (marks.get(file_path) === "delete") === toDelete
    );
}

/**
 * A decision for the whole group, with the clips where their photos go: as in "Decide
 * one by one", a clip has no say of its own. Only its lock counts, and a Skip.
 * @param stays clips that must not move
 */
export function withClips(
  items: readonly FileRow[],
  wanted: GroupState,
  stays: (row: FileRow) => boolean = () => false
): GroupState {
  if (!items.some((row) => row.live_capture)) return wanted;
  const clips = new Set(splitClips(items).clips.map(({ row }) => row.file_path));
  if (clips.size === 0) return wanted;
  const locks = new Set(wanted.lockPaths);
  const after = rowsAfter(items, wanted);
  const split = splitClips(
    items.map((row, i) =>
      clips.has(row.file_path) && !locks.has(row.file_path)
        ? row
        : { ...row, user_decision: after[i].decision }
    )
  );
  const marks = clipMarks(
    split,
    marksOf(split.pictures),
    (row) => locks.has(row.file_path) || row.user_decision === "ignore" || stays(row)
  );
  return {
    ...wanted,
    deletePaths: [
      ...wanted.deletePaths.filter((path) => !clips.has(path)),
      ...[...clips].filter((path) => marks.get(path) === "delete"),
    ],
  };
}

/** The same decision with these locked files left as they are, and the clips after that. */
export function withLockedLeft(
  items: readonly FileRow[],
  wanted: GroupState,
  lockedPaths: readonly string[]
): GroupState {
  if (lockedPaths.length === 0) return wanted;
  return withClips(items, withoutLocked(items, wanted, lockedPaths), (row) => row.is_locked);
}

/** What a press makes of the clips that go along with its photos. */
export const clipMarkOf = (decision: DecisionValue): DecisionValue =>
  decision === "delete" ? "delete" : "";
