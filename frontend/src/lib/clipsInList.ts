// The clips of Live Photos when photos are marked in the list. What a clip does is one
// rule for the whole app (lib/decide/clips.ts). In the list the user can mark a clip by
// itself too, so a press moves only the clips that it has something to do with, and only
// its own way: a delete mark never frees a clip, and no other mark ever marks one.
//
// A clip on Skip stays on Skip.

import type { DecisionValue, FileRow, Group } from "../api/types";
import { clipMarks, isVideo, splitClips, type ClipRow } from "./decide/clips";
import { savedMark } from "./decide/types";
import { onePerFile, rowsAfter, withoutLocked, type GroupState } from "./groupState";

interface Paths {
  has(path: string): boolean;
}

const isMarked = (row: ClipRow) => row.user_decision === "delete";
const isLivePhoto = (row: ClipRow) => Boolean(row.live_capture) && !isVideo(row);
const NONE: ReadonlySet<string> = new Set();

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

const marksOf = (rows: readonly ClipRow[]) =>
  new Map(rows.map((row) => [row.file_path, savedMark(row)]));

/**
 * What the user has chosen, for a mark or a Skip. Only a clip that is chosen without its
 * photo is chosen by itself. One that is chosen together with a photo beside it goes where
 * the photo goes: it is left when that photo is left for its lock, and a delete mark
 * reaches it only as a follower (`clipsAlong`).
 * @param left files that he has chosen too, and that are left for their lock
 * @returns `live`: the groups with a Live Photo among the chosen files
 */
export function chosenFiles(
  groups: readonly Group[],
  chosen: readonly string[],
  left: ReadonlySet<string>,
  decision: DecisionValue
): { own: readonly string[]; followers: ReadonlySet<string>; live: Group[] } {
  const all = new Set(chosen);
  const followers = new Set<string>();
  const leftToo = new Set<string>();
  const live = groupsWithLive(groups, left.size === 0 ? all : new Set([...chosen, ...left]));
  for (const { items } of live) {
    if (!items.some((row) => row.live_capture && isVideo(row) && all.has(row.file_path))) continue;
    for (const { row, photoPaths } of splitClips(items).clips) {
      if (!all.has(row.file_path)) continue;
      if (photoPaths.some((path) => left.has(path))) leftToo.add(row.file_path);
      else if (photoPaths.some((path) => all.has(path))) followers.add(row.file_path);
    }
  }
  if (decision !== "delete") followers.clear();
  if (leftToo.size === 0 && followers.size === 0) return { own: chosen, followers, live };
  return {
    own: chosen.filter((path) => !leftToo.has(path) && !followers.has(path)),
    followers,
    live,
  };
}

/**
 * The clips that go along when `named` files of a group get this mark. A clip that is
 * named itself gets the mark anyway.
 * @param stays clips that must not move
 * @param followers clips that were chosen together with a photo, see `chosenFiles`
 */
export function clipsAlong<Row extends ClipRow>(
  items: readonly Row[],
  named: Paths,
  decision: DecisionValue,
  stays: (row: Row) => boolean,
  followers: Paths = NONE
): Row[] {
  const toDelete = decision === "delete";
  // A photo that is kept or skipped once more stays: that is the last word, also about a
  // clip that the user had marked by itself before.
  const changed = items.filter((row) =>
    isLivePhoto(row)
      ? named.has(row.file_path) && !(toDelete && isMarked(row))
      : followers.has(row.file_path)
  );
  if (changed.length === 0) return [];
  const captures = new Set(changed.map((row) => row.live_capture));
  const changedPaths = new Set(changed.map((row) => row.file_path));
  // A capture never says anything about another one.
  const before = onePerFile(
    items.filter((row) => row.live_capture && captures.has(row.live_capture))
  );
  if (!before.some((row) => isVideo(row) && isMarked(row) !== toDelete)) return [];
  const stayedBefore = before.filter((row) => isVideo(row) && !isMarked(row));
  const listed = splitClips(
    before.map((row) => (named.has(row.file_path) ? { ...row, user_decision: decision } : row))
  );
  // The photo of a marked clip can be deleted already, and only the clip was left, for a
  // copy in another folder. Keep on that copy is the last word about it too.
  const isLeftOver = (row: Row) =>
    !toDelete && isVideo(row) && isMarked(row) && !named.has(row.file_path);
  const split = {
    pictures: listed.pictures.filter((row) => !isLeftOver(row)),
    clips: [
      ...listed.clips,
      ...listed.pictures.filter(isLeftOver).map((row) => ({ row, photoPaths: [] as string[] })),
    ],
  };
  const choice = marksOf(split.pictures);
  const capturesLeft = new Set(
    split.pictures
      .filter((row) => !isVideo(row) && !isMarked(row))
      .map((row) => row.live_capture)
  );
  const movable = new Set(
    split.clips
      .filter(({ row, photoPaths }) => {
        // Where it is already it stays: a clip that is marked does not count as one that
        // another photo keeps, for a delete mark frees none.
        if (named.has(row.file_path) || stays(row) || isMarked(row) === toDelete) return false;
        if (followers.has(row.file_path)) return true;
        if (row.user_decision === "ignore") return false;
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

/**
 * The clips that are marked with photos that will stay after all: Execute leaves these
 * photos out for their lock. A clip that the user has marked by itself is not one.
 */
export function clipsLeftWith(groups: readonly Group[], left: Paths): string[] {
  return groupsWithLive(groups, left).flatMap(({ items }) => {
    const split = splitClips(onePerFile(items));
    const marks = marksOf(split.pictures);
    const follow = (choice: typeof marks) => clipMarks(split, choice, () => false);
    const [asMarked, asLeft] = [
      follow(marks),
      follow(new Map([...marks].map(([path, mark]) => [path, left.has(path) ? "keep" : mark]))),
    ];
    return split.clips
      .map(({ row }) => row)
      .filter(({ file_path }) => asMarked.get(file_path) === "delete" && asLeft.get(file_path) === "keep")
      .filter(isMarked)
      .map((row) => row.file_path);
  });
}

/**
 * The clips that a decision for the group leaves marked although a photo of them stays, as
 * the user has marked them by themselves, or because of their lock.
 */
export function clipsMarkedAlone(
  items: readonly FileRow[],
  deletePaths: readonly string[]
): FileRow[] {
  const deletes = new Set(deletePaths);
  const besideAPhoto = splitClips(items)
    .clips.filter(
      ({ row, photoPaths }) =>
        deletes.has(row.file_path) && photoPaths.some((path) => !deletes.has(path))
    )
    .map(({ row }) => row);
  const ofASkipped = items.filter(
    (row) => row.photo_skipped === true && isMarked(row) && deletes.has(row.file_path)
  );
  return [...besideAPhoto, ...ofASkipped];
}

/**
 * A press just before the decision, whose answer had not come yet, can have kept or
 * skipped a photo and freed its clip: the decision does not mark that clip again. Or that
 * press has marked the photo, and the decision takes it back: its clip goes back with it.
 * @param shown the group as the user saw it when he decided
 * @param now the group as the server has it when the decision is sent
 */
export function withoutFreedClips(
  shown: readonly FileRow[],
  now: readonly FileRow[],
  deletePaths: readonly string[]
): string[] {
  const alone = new Set(
    [shown, now].flatMap((items) =>
      clipsMarkedAlone(items, deletePaths).map((row) => row.file_path)
    )
  );
  if (alone.size === 0) return [...deletePaths];
  const deletes = new Set(deletePaths);
  const takenBack = new Set(
    now.filter((row) => isMarked(row) && !deletes.has(row.file_path)).map((row) => row.file_path)
  );
  const freed = new Set([
    ...now.filter((row) => !isMarked(row)).map((row) => row.file_path),
    ...clipsOf(now, takenBack),
  ]);
  return deletePaths.filter((path) => !(alone.has(path) && freed.has(path)));
}

/** The clips of these photos of a group, marked or not. */
export function clipsOf(items: readonly FileRow[], photos: Paths): string[] {
  return splitClips(items)
    .clips.filter(({ photoPaths }) => photoPaths.some((path) => photos.has(path)))
    .map(({ row }) => row.file_path);
}

/**
 * The clips whose photo is on Skip. While Execute runs it takes such a photo out of the
 * review for good, so a delete mark on the photo can come too late, and must not take its
 * clip along.
 */
export function clipsOnSkip(groups: readonly Group[], named: Paths): Set<string> {
  return new Set(
    groupsWithLive(groups, named).flatMap(({ items }) => {
      const skipped = new Set(
        items.filter((row) => row.user_decision === "ignore").map((row) => row.file_path)
      );
      return clipsOf(items, skipped);
    })
  );
}

/** What a press makes of the clips that go along with its photos. */
export const clipMarkOf = (decision: DecisionValue): DecisionValue =>
  decision === "delete" ? "delete" : "";
