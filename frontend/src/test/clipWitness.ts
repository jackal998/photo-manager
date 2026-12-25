// Watches the clips of Live Photos (R-REVIEW-7), for pressWitness.ts. It knows the rule
// in its own words and nothing of the code that follows it:
//
//   - No press on a photo, and no decision for a group, marks a clip while a still of it
//     in its folder stays, nor the last clip while a copy of the photo stays anywhere in
//     the group. That holds on the screen and in the file.
//   - When a press marks the last still of a clip, the clip is marked too: by the same
//     press on the screen, and by the same request in the file. A clip that is locked,
//     on Skip, or the last one of a photo that stays is as it was.
//   - When a press takes a still back from its delete mark, its clip does not stay marked.
//   - An Undo does not mark a clip again whose photo stays because the user pressed on it.

import type { DecisionValue, Group } from "../api/types";
import type { SavedList } from "./fakeReviewServer";

interface File {
  path: string;
  folder: string;
  isVideo: boolean;
  capture: string | null;
  decision: DecisionValue;
  isLocked: boolean;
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

  /** The other files of the Live Photos that `path` belongs to, as far as they are clips. */
  clipsOf(list: string, path: string): string[] {
    const rows = this.lists.get(list)?.rows ?? [];
    const still = rows.find((row) => row.path === path && !row.isVideo);
    if (still?.capture === undefined) return [];
    return rows
      .filter((row) => row.isVideo && row.capture === still.capture && row.group === still.group)
      .map((row) => row.path);
  }

  /** The files of a mark without the clips that go along: how a press is known again. */
  chosen(list: string, paths: readonly string[]): string[] {
    const along = new Set(paths.flatMap((path) => this.clipsOf(list, path)));
    return paths.filter((path) => !along.has(path));
  }

  /** @param named the files the user pressed on; of a decision for a group, none */
  pressed(before: readonly Group[], after: readonly Group[], named: readonly string[]): void {
    this.compare(filesOf(before).flat(), filesOf(after), named, "on the screen");
  }

  /**
   * A request was saved.
   * @param isExcused another window has pressed on this file
   * @param isPromised the press had shown this file as marked for delete. Where it had
   *   not, as for a clip whose Skip was not saved after all, the clip stays: that is told.
   */
  saved(
    list: string,
    before: ReadonlyMap<string, DecisionValue>,
    named: readonly string[],
    isExcused: (path: string) => boolean,
    isPromised: (path: string) => boolean
  ): void {
    const now = this.filesIn(list);
    const old = now.flat().map((file) => ({ ...file, decision: before.get(file.path)! }));
    this.compare(old, now, named, "in the file", isExcused, isPromised);
  }

  /** An Undo was saved. `isPressed`: the user has pressed on this file since its action. */
  undone(
    list: string,
    before: ReadonlyMap<string, DecisionValue>,
    isPressed: (path: string) => boolean
  ): void {
    for (const { clip, own } of this.filesIn(list).flatMap(clipsIn)) {
      if (!isMarked(clip) || before.get(clip.path) === "delete") continue;
      const stays = own.find((still) => !isMarked(still) && isPressed(still.path));
      if (stays) this.wrong.push(`an Undo marked ${clip.path}, but ${stays.path} stays`);
    }
  }

  private filesIn(list: string): File[][] {
    return filesOf(this.lists.get(list)!.view());
  }

  private compare(
    before: readonly File[],
    after: readonly File[][],
    named: readonly string[],
    where: string,
    isExcused: (path: string) => boolean = () => false,
    isPromised: (path: string) => boolean = () => true
  ): void {
    const wasMarked = new Map(before.map((file) => [file.path, isMarked(file)]));
    const wasLocked = new Set(before.filter((file) => file.isLocked).map((file) => file.path));
    for (const { clip, capture, own, isNeeded } of after.flatMap(clipsIn)) {
      const isOthers = capture.some((file) => isExcused(file.path));
      if (named.includes(clip.path) || isOthers || !wasMarked.has(clip.path)) continue;
      const tell = (what: string) => void this.wrong.push(`${clip.path} ${what} ${where}`);
      const isGone = own.every(isMarked);
      if (isMarked(clip)) {
        const isNew = wasMarked.get(clip.path) === false;
        if (isNew && !isGone) tell("is marked, but a still of it stays,");
        else if (isNew && isNeeded) tell("is marked, but it is the last clip of a photo that stays,");
        const isBack = own.some((still) => !isMarked(still) && wasMarked.get(still.path));
        if (isBack && !wasLocked.has(clip.path)) tell("stays marked, but its photo is back");
        continue;
      }
      const isPressGone = isGone && own.some((still) => wasMarked.get(still.path) === false);
      const mayStay = wasLocked.has(clip.path) || clip.decision === "ignore" || isNeeded;
      if (isPressGone && !mayStay && isPromised(clip.path)) tell("is left behind by its photo");
    }
  }
}
