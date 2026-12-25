// Watches the clips of Live Photos (R-REVIEW-7), for pressWitness.ts. It knows the rule
// in its own words and nothing of the code that follows it:
//
//   - No press on a photo, and no decision for a group, marks a clip while a still of it
//     in its folder stays, a skipped one included, nor the last clip while a copy of the
//     photo stays anywhere in the group. That holds on the screen and in the file.
//   - When a press marks the last still of a clip, the clip is marked too: by the same
//     press on the screen, and by the same request in the file. A clip that is locked,
//     on Skip, or the last one of a photo that stays is as it was.
//   - When a press takes a still back from its delete mark, its clip does not stay marked.
//   - A clip that stays although all its own stills are marked has been kept by the user,
//     or for a copy of its photo. A mark on such a copy does not take it, unless it was
//     the only clip that stayed.
//   - After an Undo no clip that it has marked, or brought back marked, belongs to a photo
//     that stays on the disk. Only a photo that stayed already before the press that is
//     taken back does not count, until the user presses something on it.

import type { DecisionValue, Group } from "../api/types";
import type { SavedList, SavedRow } from "./fakeReviewServer";

/** The marks that the window shows. A file that it does not show is not in here. */
export type MarksShown = ReadonlyMap<string, DecisionValue>;

export const marksShown = (groups: readonly Group[]): MarksShown =>
  new Map(groups.flatMap((g) => g.items.map((row) => [row.file_path, row.user_decision])));

/** A press that an Undo may have taken back. */
export interface TakenBack {
  shownBefore: MarksShown;
  /** The user has pressed something on this file since. */
  isPressed(path: string): boolean;
  /** The same without what the window could not know when the Undo was pressed: whether a
   *  Set Action has found the file. If it was saved it has freed the clip itself. */
  isSurelyPressed(path: string): boolean;
}

/** The files that a mark is about. */
export interface Chosen {
  /** All that the user has chosen. */
  named: readonly string[];
  /** Those of them that he has left as they are, for their lock. Of a decision for a whole
   *  group: the files that the window showed as marked, for it can save them as they are. */
  left: readonly string[];
  isGroup?: boolean;
}

/** The stills that stay and would lose their clip with this one. */
function leftAlone(clip: SavedRow, capture: readonly SavedRow[], isMarkedRow: (row: SavedRow) => boolean) {
  const staying = capture.filter((row) => !isMarkedRow(row));
  const isLast = !staying.some((row) => row.isVideo && row !== clip);
  return staying.filter((row) => !row.isVideo && (isLast || row.folder === clip.folder));
}

interface File {
  path: string;
  folder: string;
  isVideo: boolean;
  capture: string | null;
  decision: DecisionValue;
  isLocked: boolean;
  /** Of a clip: a still of it in its folder was skipped, so it is on the disk. */
  isPhotoSkipped: boolean;
}

const filesOf = (groups: readonly Group[]): File[][] =>
  groups.map((g) =>
    g.items.map((row) => ({
      path: row.file_path,
      folder: row.folder,
      isVideo: row.media_type === "video",
      capture: row.live_capture ?? null,
      decision: row.user_decision,
      isLocked: row.is_locked,
      isPhotoSkipped: row.photo_skipped === true,
    }))
  );

const isMarked = (file: File) => file.decision === "delete";

/** The clips of a group, each with its own stills and with all files of its capture. */
function clipsIn(files: readonly File[]) {
  return files
    .filter((file) => file.isVideo && file.capture !== null)
    .map((clip) => {
      const capture = files.filter((file) => file.capture === clip.capture);
      const stills = capture.filter((file) => !file.isVideo);
      return {
        clip,
        capture,
        own: stills.filter((still) => still.folder === clip.folder),
        /** A photo stays, and this would be its last clip that stays. */
        isNeeded:
          stills.some((still) => !isMarked(still)) &&
          capture.every((file) => !file.isVideo || file === clip || isMarked(file)),
      };
    })
    .filter(({ own }) => own.length > 0);
}

export class ClipWitness {
  constructor(
    private readonly wrong: string[],
    private readonly lists: ReadonlyMap<string, SavedList>
  ) {}

  isClip = (list: string, path: string): boolean =>
    this.lists.get(list)!.rows.some((r) => r.path === path && r.isVideo && r.capture !== undefined);

  /** The other files of the Live Photos that `path` belongs to, as far as they are clips. */
  clipsOf(list: string, path: string): string[] {
    const rows = this.lists.get(list)?.rows ?? [];
    const still = rows.find((row) => row.path === path && !row.isVideo);
    if (still?.capture === undefined) return [];
    return rows
      .filter((row) => row.isVideo && row.capture === still.capture && row.group === still.group)
      .map((row) => row.path);
  }

  /** Those of `chosen` that go where a photo beside them goes, as it was chosen as well. */
  followers(list: string, chosen: readonly string[], photos: readonly string[] = chosen): string[] {
    const rows = this.lists.get(list)?.rows ?? [];
    const own = rows.filter((row) => !row.isVideo && photos.includes(row.path));
    const isWith = (clip: SavedRow) =>
      own.some(
        (still) =>
          still.capture === clip.capture &&
          still.group === clip.group &&
          still.folder === clip.folder
      );
    return rows
      .filter((row) => row.isVideo && row.capture !== undefined && chosen.includes(row.path))
      .filter(isWith)
      .map((row) => row.path);
  }

  /** The files of a mark without the clips that go along: how a press is known again. */
  chosen(list: string, paths: readonly string[]): string[] {
    const along = new Set(paths.flatMap((path) => this.clipsOf(list, path)));
    return paths.filter((path) => !along.has(path));
  }

  /**
   * @param chosen the files the user pressed on; null: he decided a whole group
   * @param mayBeLate this file may have been skipped for good, so its clip may stay
   */
  pressed(
    before: readonly Group[],
    after: readonly Group[],
    chosen: Chosen | null,
    mayBeLate: (path: string) => boolean
  ): void {
    const files = filesOf(before).flat();
    this.compare(files, filesOf(after), chosen ? [chosen] : [], "on the screen", mayBeLate);
  }

  /**
   * A request was saved.
   * @param chosen what the user chose, by each press that can have sent it
   * @param isExcused another window has pressed on this file
   * @param isPromised the press had shown this file as marked for delete. Where it had
   *   not, as for a clip whose Skip was not saved after all, the clip stays: that is told.
   */
  saved(
    list: string,
    before: ReadonlyMap<string, DecisionValue>,
    chosen: readonly Chosen[],
    isExcused: (path: string) => boolean,
    isPromised: (path: string) => boolean
  ): void {
    const now = this.filesIn(list);
    const old = now.flat().map((file) => ({ ...file, decision: before.get(file.path)! }));
    this.compare(old, now, chosen, "in the file", isExcused, isPromised);
  }

  /**
   * An Undo was saved.
   * @param marked the files it has marked, or brought back marked
   * @param presses the ones it may have taken back: it is wrong only if it is for all
   * @param isExcused another window has pressed on this file
   */
  undone(
    list: string,
    marked: readonly string[],
    presses: readonly TakenBack[],
    isExcused: (path: string) => boolean
  ): void {
    // Skipped files are on the disk like all others.
    const rows = this.lists.get(list)!.rows.filter((row) => row.outcome !== "deleted");
    for (const clip of rows) {
      if (!clip.isVideo || clip.capture === undefined || !marked.includes(clip.path)) continue;
      const capture = rows.filter(
        (row) => row.capture === clip.capture && row.group === clip.group
      );
      if (capture.some((row) => isExcused(row.path))) continue;
      const now = leftAlone(
        clip,
        capture,
        (row) => row.outcome === "" && row.decision === "delete"
      );
      const newlyLeft = presses.map(({ shownBefore, isPressed }) => {
        const own = capture.filter((row) => !row.isVideo && row.folder === clip.folder);
        // Without a still of its own on the screen it was a video like any other.
        if (!own.some((row) => shownBefore.has(row.path))) return undefined;
        const before = leftAlone(clip, capture, (row) => shownBefore.get(row.path) === "delete");
        // A copy that was skipped before is nowhere in the window. Execute looks after it.
        const isKnown = (still: SavedRow) => own.includes(still) || shownBefore.has(still.path);
        return now
          .filter(isKnown)
          .find((still) => !before.includes(still) || isPressed(still.path));
      });
      const [still] = newlyLeft;
      if (still === undefined || newlyLeft.includes(undefined)) continue;
      this.wrong.push(`an Undo left ${clip.path} marked, but ${still.path} stays`);
    }
  }

  private filesIn(list: string): File[][] {
    return filesOf(this.lists.get(list)!.view());
  }

  private compare(
    before: readonly File[],
    after: readonly File[][],
    chosen: readonly Chosen[],
    where: string,
    isExcused: (path: string) => boolean = () => false,
    isPromised: (path: string) => boolean = () => true
  ): void {
    const isGroup = chosen.every((one) => one.isGroup === true);
    const wasMarked = new Map(before.map((file) => [file.path, isMarked(file)]));
    const wasLocked = new Set(before.filter((file) => file.isLocked).map((file) => file.path));
    for (const { clip, capture, own, isNeeded } of after.flatMap(clipsIn)) {
      const isOthers = capture.some((file) => isExcused(file.path));
      // Only a clip that is chosen without its photo is the user's own business.
      const isChosen = chosen.some(({ named }) => named.includes(clip.path));
      const isHisOwn = chosen.some(
        ({ named, left }) =>
          left.includes(clip.path) ||
          (named.includes(clip.path) && !own.some((still) => named.includes(still.path)))
      );
      if (isHisOwn || isOthers || !wasMarked.has(clip.path)) continue;
      const tell = (what: string) => void this.wrong.push(`${clip.path} ${what} ${where}`);
      const isGone = own.every(isMarked) && !clip.isPhotoSkipped;
      const isPressGone = isGone && own.some((still) => wasMarked.get(still.path) === false);
      const othersStayed = capture.some(
        (file) => file.isVideo && file !== clip && wasMarked.get(file.path) === false
      );
      if (isMarked(clip)) {
        const isNew = wasMarked.get(clip.path) === false;
        if (isNew && !isGone) tell("is marked, but a still of it stays,");
        else if (isNew && isNeeded) tell("is marked, but it is the last clip of a photo that stays,");
        else if (isNew && !isGroup &&!isChosen && !isPressGone && othersStayed) {
          tell("was kept after its photo went, and is marked by a press on a copy");
        }
        const isBack = own.some((still) => !isMarked(still) && wasMarked.get(still.path));
        if (isBack && !wasLocked.has(clip.path)) tell("stays marked, but its photo is back");
        continue;
      }
      const mayStay = wasLocked.has(clip.path) || clip.decision === "ignore" || isNeeded;
      if (isPressGone && !mayStay && isPromised(clip.path)) tell("is left behind by its photo");
    }
  }
}
