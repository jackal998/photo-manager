// The clips of Live Photos: which rows they are, and what happens to them.
//
// A clip has no picture in the view only when its photo is in the same group
// and the same folder. Every other video is shown and decided like a photo.
// The user never marks a clip here: it follows its photos.
//
// The marks of the list go by the same rule: lib/clipsInList.ts.

import type { FileRow } from "@/api/types";
import type { Choice, DecideRow, Mark } from "./types";
import { markOf, savedMark } from "./types";

/** What the rule reads of a file. */
export type ClipRow = Pick<
  FileRow,
  | "file_path"
  | "folder"
  | "media_type"
  | "user_decision"
  | "is_locked"
  | "live_capture"
  | "photo_skipped"
>;

export interface Clip<Row extends ClipRow = DecideRow> {
  row: Row;
  /** The stills it belongs to: same capture, same folder. Never empty. */
  photoPaths: readonly string[];
}

export interface SplitGroup<Row extends ClipRow = DecideRow> {
  /** Every row that has a picture, in list order. */
  pictures: readonly Row[];
  clips: readonly Clip<Row>[];
}

export const isVideo = (row: ClipRow) => row.media_type === "video";

export function splitClips<Row extends ClipRow>(items: readonly Row[]): SplitGroup<Row> {
  const pictures: Row[] = [];
  const clips: Clip<Row>[] = [];
  for (const row of items) {
    const photoPaths =
      isVideo(row) && row.live_capture
        ? items
            .filter(
              (still) =>
                !isVideo(still) &&
                still.live_capture === row.live_capture &&
                still.folder === row.folder
            )
            .map((still) => still.file_path)
        : [];
    if (photoPaths.length > 0) clips.push({ row, photoPaths });
    else pictures.push(row);
  }
  return { pictures, clips };
}

/** What a clip does when nothing but its own photos counts, a skipped one included. */
function followedMark(clip: Clip<ClipRow>, choice: Choice): Mark {
  if (clip.row.photo_skipped && clip.photoPaths.length > 0) return "keep";
  return clip.photoPaths.every((path) => markOf(choice, path) === "delete")
    ? "delete"
    : "keep";
}

/** The kept stills of a capture, in the order of `pictures`. */
function keptStills<Row extends ClipRow>(
  pictures: readonly Row[],
  capture: string | null | undefined,
  choice: Choice
): Row[] {
  return pictures.filter(
    (row) =>
      !isVideo(row) &&
      row.live_capture === capture &&
      markOf(choice, row.file_path) === "keep"
  );
}

/** Which clip is spared first: the one that takes the least change, and no lock. */
const changeToSpare = (row: ClipRow) =>
  savedMark(row) === "keep" ? (row.is_locked ? 0 : 1) : row.is_locked ? 3 : 2;

/**
 * The mark of every clip under `choice`, by path.
 *
 * A clip that `stays` (a locked one) is as it is. Any other clip is marked only when
 * all its photos are. One clip is spared when a copy of the photo in another folder is
 * kept and no other video of that capture stays: a kept Live Photo must not
 * lose its only clip.
 */
export function clipMarks<Row extends ClipRow>(
  { pictures, clips }: SplitGroup<Row>,
  choice: Choice,
  stays: (row: Row) => boolean = (row) => row.is_locked
): ReadonlyMap<string, Mark> {
  const marks = new Map<string, Mark>(
    clips.map((clip) => [
      clip.row.file_path,
      stays(clip.row) ? savedMark(clip.row) : followedMark(clip, choice),
    ])
  );

  // By what is saved and by path, not by list order: sorting the list must not change
  // which clip is spared, or a group the user handled would open as changed.
  const candidates = clips
    .filter(({ row }) => !stays(row) && marks.get(row.file_path) === "delete")
    .sort(
      (a, b) =>
        changeToSpare(a.row) - changeToSpare(b.row) ||
        (a.row.file_path < b.row.file_path ? -1 : 1)
    );

  for (const { row } of candidates) {
    const capture = row.live_capture;
    const clipStays =
      clips.some(
        (other) =>
          other.row.live_capture === capture &&
          marks.get(other.row.file_path) === "keep"
      ) ||
      pictures.some(
        (other) =>
          isVideo(other) &&
          other.live_capture === capture &&
          markOf(choice, other.file_path) === "keep"
      );
    if (!clipStays && keptStills(pictures, capture, choice).length > 0) {
      marks.set(row.file_path, "keep");
    }
  }
  return marks;
}

/** A locked clip that would have another mark if it followed its photos. */
export function lockedClipsLeftAlone(
  split: SplitGroup,
  choice: Choice
): number {
  const unlocked = clipMarks(
    {
      pictures: split.pictures,
      clips: split.clips.map((clip) => ({
        ...clip,
        row: { ...clip.row, is_locked: false },
      })),
    },
    choice
  );
  return split.clips.filter(
    ({ row }) =>
      row.is_locked && unlocked.get(row.file_path) !== savedMark(row)
  ).length;
}

/**
 * The one photo whose band names this clip: of its photos with the same result
 * as the clip, the one with the lowest number. A clip that stays for a copy in
 * another folder is named on that copy, if the copy has no clip of its own that
 * stays. Null when no photo has the clip's result (only a locked clip).
 *
 * @param pictures The pictures in the order of their numbers.
 */
export function bandForClip(
  clip: Clip,
  split: SplitGroup,
  pictures: readonly DecideRow[],
  choice: Choice,
  marks: ReadonlyMap<string, Mark>
): string | null {
  const mark = marks.get(clip.row.file_path);
  const own = pictures.find(
    (row) =>
      clip.photoPaths.includes(row.file_path) &&
      markOf(choice, row.file_path) === mark
  );
  if (own) return own.file_path;
  if (mark !== "keep") return null;

  const hasOwnClip = (path: string) =>
    split.clips.some(
      ({ row, photoPaths }) =>
        photoPaths.includes(path) && marks.get(row.file_path) === "keep"
    );
  const copy = keptStills(pictures, clip.row.live_capture, choice).find(
    (row) => !hasOwnClip(row.file_path)
  );
  return copy?.file_path ?? null;
}
