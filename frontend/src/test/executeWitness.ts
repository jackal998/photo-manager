// Watches what Execute would delete at any moment (R-REVIEW-7), for pressWitness.ts:
//
//   No clip of a Live Photo is marked for delete while a photo of it in its folder stays
//   on the disk. A photo stays when it is not marked, when it was skipped, and when
//   Execute leaves it out. Only a reason of the user's own excuses such a clip:
//     - he has marked the clip itself, and has not kept or skipped that photo since,
//     - it was locked, and he has left it as it was,
//     - another window has marked it,
//     - an Undo has brought back what was there before: clipWitness.ts looks at those.
//
//   And after an Execute: a photo that it was to delete and could not has kept its clip,
//   and one clip at least when it lies in another folder. Nothing excuses this one.

import type { SavedList, SavedRow } from "./fakeReviewServer";

/** A clip that Execute would delete, and a photo of it that it would leave. */
interface Left {
  clip: SavedRow;
  still: SavedRow;
}

const keyOf = ({ clip, still }: Left) => `${clip.path} ${still.path}`;

function photosLeft({ rows }: SavedList, isDeleted: (row: SavedRow) => boolean): Left[] {
  return rows
    .filter((clip) => clip.isVideo && clip.capture !== undefined && isDeleted(clip))
    .flatMap((clip) =>
      rows
        .filter(
          (row) =>
            !row.isVideo &&
            row.capture === clip.capture &&
            row.group === clip.group &&
            row.folder === clip.folder &&
            row.outcome !== "deleted" &&
            !isDeleted(row)
        )
        .map((still) => ({ clip, still }))
    );
}

const isInFile = (row: SavedRow) => row.outcome === "" && row.decision === "delete";

/** What a saved request was about. */
export interface SavedPress {
  isUndo: boolean;
  isGroup: boolean;
  /** The files that the user chose; without the clips that go along. */
  chosen: readonly string[];
  /** The photos it keeps or skips. */
  kept: readonly string[];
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

  saved(name: string, list: SavedList, wasLocked: ReadonlySet<string>, press: SavedPress): void {
    const before = this.excused.get(name)!;
    const isExcused = (left: Left) =>
      press.isUndo ||
      press.chosen.includes(left.clip.path) ||
      wasLocked.has(left.clip.path) ||
      (press.isGroup && this.isMarkedAlone(name, left.clip.path, left.still.path)) ||
      (before.has(keyOf(left)) && !press.kept.includes(left.still.path));
    const now = photosLeft(list, isInFile).filter(isExcused);
    this.excused.set(name, new Set(now.map(keyOf)));
  }

  /**
   * What would be wrong with an Execute at this moment.
   * @param scope the files that it may touch; null: all
   */
  executing(name: string, list: SavedList, scope: readonly string[] | null): string[] {
    const isDeleted = (row: SavedRow) => isInFile(row) && (scope?.includes(row.path) ?? true);
    return photosLeft(list, isDeleted)
      .filter((left) => !this.excused.get(name)!.has(keyOf(left)))
      .filter(({ clip, still }) => ![clip, still].some((row) => this.isElsewhere(name, row.path)))
      .map(({ clip, still }) => `Execute would delete ${clip.path}, but its photo ${still.path} stays`);
  }

  /**
   * What an Execute has done wrong.
   * @param planned the files that it was to delete
   */
  executed({ rows }: SavedList, planned: ReadonlySet<string>): string[] {
    const isGone = (row: SavedRow) => row.outcome === "deleted";
    const isLeft = (row: SavedRow) => planned.has(row.path) && !isGone(row);
    return rows
      .filter((clip) => clip.isVideo && planned.has(clip.path) && isGone(clip))
      .flatMap((clip) => {
        const files = rows.filter(
          (row) => row.capture === clip.capture && row.group === clip.group
        );
        const photos = files.filter((row) => !row.isVideo);
        const beside = photos.filter((row) => row.folder === clip.folder);
        const isLast = files.every((row) => !row.isVideo || isGone(row));
        const isAlone = !beside.some((row) => planned.has(row.path));
        return (isLast && !isAlone ? photos : beside)
          .filter(isLeft)
          .map((still) => `${clip.path} was deleted, but its photo ${still.path} was not`);
      });
  }
}
