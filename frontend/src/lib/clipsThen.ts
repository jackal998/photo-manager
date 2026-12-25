// The clips of Live Photos as a press found them. The Undo of the press needs them: it
// must not mark a clip for delete again whose photo stays by now (undoRows.ts). They
// are kept by the press, because a clip that was skipped is in no list any more.

import type { Group } from "../api/types";
import { splitClips } from "./decide/clips";

interface CaptureFile {
  path: string;
  folder: string;
  isVideo: boolean;
  /** Marked for delete, as the window showed it just before the press. */
  wasMarked: boolean;
}

export interface ClipThen {
  clip: CaptureFile;
  /** All files of its Live Photo in the group, itself included. */
  capture: readonly CaptureFile[];
}

/** By the path of the clip. */
export type ClipsThen = ReadonlyMap<string, ClipThen>;

/** The groups with a Live Photo, as far as the press is about them; null: about any. */
export function liveGroupsOf(
  groups: readonly Group[],
  files: readonly string[] | null
): readonly Group[] {
  const named = files && new Set(files);
  return groups.filter(
    ({ items }) =>
      items.some((row) => row.live_capture) &&
      (named === null || items.some((row) => named.has(row.file_path)))
  );
}

export function clipsThen(groups: readonly Group[]): ClipsThen {
  const found = new Map<string, ClipThen>();
  for (const { items } of groups) {
    const captures = new Map<string, CaptureFile[]>();
    for (const row of items) {
      if (!row.live_capture) continue;
      const file = {
        path: row.file_path,
        folder: row.folder,
        isVideo: row.media_type === "video",
        wasMarked: row.user_decision === "delete",
      };
      captures.set(row.live_capture, [...(captures.get(row.live_capture) ?? []), file]);
    }
    for (const { row } of splitClips(items).clips) {
      const capture = captures.get(row.live_capture!)!;
      const clip = capture.find((file) => file.path === row.file_path)!;
      found.set(clip.path, { clip, capture });
    }
  }
  return found;
}

/** The photos that a delete mark on this clip would leave without it. */
function photosLeftAlone(
  { clip, capture }: ClipThen,
  stays: (file: CaptureFile) => boolean
): string[] {
  const isLast = !capture.some((file) => file.isVideo && file.path !== clip.path && stays(file));
  return capture
    .filter((file) => !file.isVideo && stays(file) && (isLast || file.folder === clip.folder))
    .map((file) => file.path);
}

/**
 * May the Undo of a press give this clip its delete mark back? Only when it had one, and
 * no photo of it stays now. A photo that stayed already when the mark was there does not
 * count: the user had marked the clip by itself then, and an Undo takes back its own
 * press only. It does count when he has pressed something on that photo since.
 */
export function mayBeMarkedAgain(
  then: ClipThen,
  staysNow: (file: CaptureFile) => boolean,
  pressedSince: ReadonlySet<string>
): boolean {
  if (!then.clip.wasMarked) return false;
  const before = new Set(photosLeftAlone(then, (file) => !file.wasMarked));
  return photosLeftAlone(then, staysNow).every(
    (path) => before.has(path) && !pressedSince.has(path)
  );
}
