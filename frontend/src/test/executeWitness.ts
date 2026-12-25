// Watches what Execute would delete at any moment (R-REVIEW-7), for pressWitness.ts:
//
//   No clip of a Live Photo is marked for delete while a photo of it in its folder stays
//   on the disk, nor the last clip, whose own photos are all marked, while a copy in the
//   review stays in another folder. A photo stays when it is not marked, when it was
//   skipped, and when Execute leaves it out. Only a reason of the user's own excuses such
//   a clip:
//     - he has marked the clip itself, without its photo, and has not kept or skipped
//       that photo since,
//     - it was locked, and he has left it as it was,
//     - another window has marked it.
//
//   An Undo that lets a photo stay is like Keep on that photo. Only a clip that was marked
//   although that photo stayed, just before the press that is taken back, can stay as it
//   was then, while he has pressed nothing on the photo since.
//
//   And after an Execute, whatever the user has done before:
//     - a photo that it was to delete, and that is still there, has kept the clip next to it,
//     - of a clip that went along with its photo, now or by an Execute before, one clip is
//       left as long as any photo is: one that failed, was skipped or kept, or is away
//       with its folder. A clip that he has marked by itself is his own choice.

import type { TakenBack } from "./clipWitness";
import type { SavedList, SavedRow } from "./fakeReviewServer";

/** A clip that Execute would delete, and a photo of it that it would leave. */
interface Left {
  clip: SavedRow;
  still: SavedRow;
}

const keyOf = ({ clip, still }: Left) => `${clip.path} ${still.path}`;
const isBeside = ({ clip, still }: Left) => clip.folder === still.folder;

const captureOf = (rows: readonly SavedRow[], clip: SavedRow) =>
  rows.filter((row) => row.capture === clip.capture && row.group === clip.group);

function photosLeft({ rows }: SavedList, isDeleted: (row: SavedRow) => boolean): Left[] {
  return rows
    .filter((clip) => clip.isVideo && clip.capture !== undefined && isDeleted(clip))
    .flatMap((clip) => {
      const files = captureOf(rows, clip);
      const staying = files
        .filter((row) => !row.isVideo && row.outcome !== "deleted" && !isDeleted(row))
        .map((still) => ({ clip, still }));
      const beside = staying.filter(isBeside);
      const isLast = files.every((row) => !row.isVideo || row.outcome !== "" || isDeleted(row));
      if (beside.length > 0 || !isLast) return beside;
      // A copy whose own clip is marked too, for whatever reason, is a pair of its own.
      const hasOwn = (still: SavedRow) =>
        files.some((row) => row.isVideo && row.outcome === "" && row.folder === still.folder);
      return staying.filter(({ still }) => still.outcome === "" && !hasOwn(still));
    });
}

const isInFile = (row: SavedRow) => row.outcome === "" && row.decision === "delete";

/** What a saved request was about. */
export interface SavedPress {
  /** Of an Undo: the presses that it may have taken back. */
  takesBack?: readonly TakenBack[];
  isGroup: boolean;
  /** The files that the user chose by themselves; without the clips that go along. */
  chosen: readonly string[];
  /** The photos it keeps or skips. */
  kept: readonly string[];
  /** Of a decision for a group: the window showed this file as marked when it was pressed. */
  wasShownMarked?: (path: string) => boolean;
}

/** The list just before the request. */
export interface ListBefore {
  locked: ReadonlySet<string>;
  /** In the review, and marked for delete. */
  marked: ReadonlySet<string>;
}

/** Any of these presses may be the one, so any of them excuses the clip. */
function wasLikeThat({ clip, still }: Left, presses: readonly TakenBack[]): boolean {
  if (presses.length === 0) return true;
  return presses.some(({ shownBefore, isSurelyPressed }) => {
    // What the window did not show it cannot know.
    if (!shownBefore.has(clip.path)) return true;
    const isAlone = shownBefore.get(clip.path) === "delete" && shownBefore.get(still.path) !== "delete";
    return isAlone && !isSurelyPressed(still.path);
  });
}

export class ExecuteWitness {
  /** By list: the clips that are marked for a reason of the user's own. */
  private readonly excused = new Map<string, ReadonlySet<string>>();

  /** @param isMarkedAlone the user has pressed delete on the clip after his last press on
   *    the photo. A decision for the group saves that mark when its own request was not. */
  constructor(
    lists: ReadonlyMap<string, SavedList>,
    private readonly isElsewhere: (list: string, path: string) => boolean,
    private readonly isMarkedAlone: (list: string, clip: string, still: string) => boolean
  ) {
    lists.forEach((list, name) => {
      this.excused.set(name, new Set(photosLeft(list, isInFile).map(keyOf)));
    });
  }

  saved(name: string, list: SavedList, was: ListBefore, press: SavedPress): void {
    const before = this.excused.get(name)!;
    const isExcused = (left: Left) => {
      const { clip, still } = left;
      const isKept = press.kept.includes(still.path);
      const wasMarked = was.marked.has(clip.path) || press.wasShownMarked?.(clip.path) === true;
      if (press.takesBack !== undefined && (isKept || !was.marked.has(clip.path))) {
        return clip.locked || wasLikeThat(left, press.takesBack);
      }
      return (
        press.chosen.includes(clip.path) ||
        was.locked.has(clip.path) ||
        (press.isGroup && this.isMarkedAlone(name, clip.path, still.path)) ||
        (before.has(keyOf(left)) && !isKept) ||
        // Another clip went, or its own photo: Execute leaves this one for the copy.
        (!isBeside(left) && wasMarked && !isKept)
      );
    };
    const now = photosLeft(list, isInFile).filter(isExcused);
    this.excused.set(name, new Set(now.map(keyOf)));
  }

  /**
   * What would be wrong with an Execute at this moment.
   * @param scope the files that it may touch; null: all
   */
  executing(name: string, list: SavedList, scope: readonly string[] | null): string[] {
    const isDeleted = (row: SavedRow) => isInFile(row) && (scope?.includes(row.path) ?? true);
    const isOthers = ({ clip, still }: Left) => {
      const files = clip.folder === still.folder ? [clip, still] : captureOf(list.rows, clip);
      return files.some((row) => this.isElsewhere(name, row.path));
    };
    const isExcused = (left: Left) => this.excused.get(name)!.has(keyOf(left));
    const wouldLeave = photosLeft(list, isDeleted);
    const isAlone = new Set(
      wouldLeave.filter((left) => isBeside(left) && isExcused(left)).map(({ clip }) => clip.path)
    );
    // A photo that is marked too, and left for its lock, keeps no clip that he had marked
    // by itself, next to another photo that stays.
    const isLeftForLock = ({ clip, still }: Left) => isInFile(still) && isAlone.has(clip.path);
    return wouldLeave
      .filter((left) => scope === null || isBeside(left))
      .filter((left) => !isExcused(left) && !isLeftForLock(left) && !isOthers(left))
      .map(({ clip, still }) => `Execute is to delete ${clip.path}, but its photo ${still.path} stays`);
  }

  /**
   * What an Execute has done wrong.
   * @param planned the files that it was to delete
   * @param deletedBefore the files that an Execute before has deleted
   */
  executed(
    list: SavedList,
    planned: ReadonlySet<string>,
    deletedBefore: ReadonlySet<string>
  ): string[] {
    const isDeleted = (row: SavedRow) => row.outcome === "deleted";
    const wasToGo = (row: SavedRow) => planned.has(row.path) || deletedBefore.has(row.path);
    // Of a file whose folder is away nobody knows.
    const isLeft = (row: SavedRow) =>
      !isDeleted(row) && (list.isThere(row) || list.isAway(row.folder ?? "/"));
    return list.rows
      .filter((clip) => clip.isVideo && planned.has(clip.path) && isDeleted(clip))
      .flatMap((clip) => {
        const files = captureOf(list.rows, clip);
        const photos = files.filter((row) => !row.isVideo);
        const beside = photos.filter((row) => row.folder === clip.folder);
        const isAlong = beside.length > 0 && beside.every(wasToGo);
        const isLast = !files.some((row) => row.isVideo && list.isThere(row));
        const mayNotStay = isAlong && isLast ? photos : beside.filter((row) => planned.has(row.path));
        return mayNotStay
          .filter(isLeft)
          .map((still) => `${clip.path} was deleted, but its photo ${still.path} was not`);
      });
  }
}
