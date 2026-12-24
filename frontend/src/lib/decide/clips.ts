// The clips of Live Photos: which rows they are, and what happens to them.
//
// A clip has no picture in the view only when its photo is in the same group
// and the same folder. Every other video is shown and decided like a photo.
// The user never marks a clip here: it follows its photos.

import type { Choice, DecideRow, Mark } from "./types";
import { markOf, savedMark } from "./types";

export interface Clip {
  row: DecideRow;
  /** The stills it belongs to: same capture, same folder. Never empty. */
  photoPaths: readonly string[];
}

export interface SplitGroup {
  /** Every row that has a picture, in list order. */
  pictures: readonly DecideRow[];
  clips: readonly Clip[];
}

const isVideo = (row: DecideRow) => row.media_type === "video";

export function splitClips(items: readonly DecideRow[]): SplitGroup {
  const pictures: DecideRow[] = [];
  const clips: Clip[] = [];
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

/** What a clip does when nothing but its own photos counts. */
function followedMark(clip: Clip, choice: Choice): Mark {
  return clip.photoPaths.every((path) => markOf(choice, path) === "delete")
    ? "delete"
    : "keep";
}

/** The kept stills of a capture, in the order of `pictures`. */
function keptStills(
  pictures: readonly DecideRow[],
  capture: string | null,
  choice: Choice
): DecideRow[] {
  return pictures.filter(
    (row) =>
      !isVideo(row) &&
      row.live_capture === capture &&
      markOf(choice, row.file_path) === "keep"
  );
}

/**
 * The mark of every clip under `choice`, by path.
 *
 * A locked clip stays as it is. Any other clip is marked only when all its
 * photos are. One clip is spared when a copy of the photo in another folder is
 * kept and no other video of that capture stays: a kept Live Photo must not
 * lose its only clip.
 */
export function clipMarks(
  { pictures, clips }: SplitGroup,
  choice: Choice
): ReadonlyMap<string, Mark> {
  const marks = new Map<string, Mark>(
    clips.map((clip) => [
      clip.row.file_path,
      clip.row.is_locked ? savedMark(clip.row) : followedMark(clip, choice),
    ])
  );

  // By path, not by list order: sorting the list must not change which clip is
  // spared, or a group the user handled would open as changed.
  const candidates = clips
    .filter(
      ({ row }) => !row.is_locked && marks.get(row.file_path) === "delete"
    )
    .sort((a, b) => (a.row.file_path < b.row.file_path ? -1 : 1));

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
