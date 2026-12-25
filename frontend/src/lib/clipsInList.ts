// The clips of Live Photos when photos are marked in the list. What a clip does is one
// rule for the whole app (lib/decide/clips.ts). In the list the user can mark a clip by
// itself too, so a press moves only the clips that it has something to do with, and only
// its own way: a delete mark never frees a clip, and no other mark ever marks one.
//
// A clip on Skip stays on Skip.

import type { DecisionValue, FileRow, Group } from "../api/types";
import type { KeepBestSnapshotRow } from "../store/types";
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
  // As they are after the press; a capture never says anything about another one.
  const split = splitClips(
    onePerFile(items.filter((row) => row.live_capture && captures.has(row.live_capture))).map(
      (row) => (named.has(row.file_path) ? { ...row, user_decision: decision } : row)
    )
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
        if (photoPaths.some((path) => changedPaths.has(path))) return true;
        // Its own photos went before. It was the last clip of a copy that goes now too,
        // or it is the one that a copy which comes back needs.
        const isAlone = photoPaths.every((path) => choice.get(path) === "delete");
        return isAlone && !(toDelete && capturesLeft.has(row.live_capture));
      })
      .map(({ row }) => row.file_path)
  );
  const marks = clipMarks(split, choice, (row) => !movable.has(row.file_path));
  return split.clips
    .map(({ row }) => row)
    .filter((row) => {
      const isDelete = marks.get(row.file_path) === "delete";
      return movable.has(row.file_path) && isDelete === toDelete && isMarked(row) !== toDelete;
    });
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

/**
 * The files of a message, with what its Undo has to know about the clips among them.
 * @param along the clips that only went along, and the mark they got
 */
export function withItsClips(
  groups: readonly Group[],
  snapshot: KeepBestSnapshotRow[],
  along: { clips: readonly string[]; made?: DecisionValue } = { clips: [] }
): KeepBestSnapshotRow[] {
  const marked = snapshot.filter((row) => row.decision === "delete").map((row) => row.file_path);
  const photos = marked.length > 0 ? photosOfClips(groups, new Set(marked)) : new Map();
  if (photos.size === 0 && along.clips.length === 0) return snapshot;
  const clips = new Set(along.clips);
  return snapshot.map((row) => ({
    ...row,
    ...(clips.has(row.file_path) ? { made: along.made } : {}),
    ...(photos.has(row.file_path) ? { photos: photos.get(row.file_path) } : {}),
  }));
}

/**
 * The photos of each clip among `paths`, in any folder of its group. An Undo needs them:
 * the delete mark of a clip comes back only together with theirs (undoRows.ts).
 */
export function photosOfClips(
  groups: readonly Pick<Group, "items">[],
  paths: Paths
): ReadonlyMap<string, string[]> {
  const photos = new Map<string, string[]>();
  for (const { items } of groups) {
    for (const row of items) {
      if (!row.live_capture || !isVideo(row) || !paths.has(row.file_path)) continue;
      const own = items.filter((one) => isLivePhoto(one) && one.live_capture === row.live_capture);
      photos.set(row.file_path, own.map((one) => one.file_path));
    }
  }
  return photos;
}
