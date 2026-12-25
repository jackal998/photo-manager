// The clips of Live Photos when a press is taken back. One rule, the one of Keep:
//
//   An Undo that lets a photo stay frees its marked clips as Keep on that photo does
//   (`clipsAlong`), whoever has marked them. So it also gives no clip its delete mark
//   back whose photo stays by now. Nor one that the window had not shown as marked.
//
//   Only a clip that was marked although its photo stayed, just before the press that is
//   taken back, is left as it was then: the user had marked it by itself.
//
// For this the files of each Live Photo are kept as the press found them. A file that was
// skipped is in no list any more, and nobody else knows its mark.

import type { DecisionValue, FileRow, Group } from "../api/types";
import { clipsAlong } from "./clipsInList";
import { isVideo, type ClipRow } from "./decide/clips";

/** A file of a Live Photo, marked or not as the window showed it just before the press. */
type FileThen = ClipRow;

/** All files of one Live Photo in one group. */
type CaptureThen = readonly FileThen[];

/** By path, for every file of a Live Photo. */
export type ClipsThen = ReadonlyMap<string, CaptureThen>;

interface Paths {
  has(path: string): boolean;
}

export interface UndoNow {
  groups: readonly Group[];
  /** The list with all the presses that are not saved yet. */
  screen: readonly Group[];
  then: ClipsThen;
  /** The user has pressed something on these since the action, or while it was undone. */
  pressed: Paths;
  /** The files of the action itself. */
  own: Paths;
  /** Clips that the user has left out, by his answer to a question about locks. */
  left: Paths;
}

const isMarked = (row: ClipRow) => row.user_decision === "delete";
const stays = (row: ClipRow) => !isMarked(row);

/** A clip that is left alone in its group, as its photo was skipped before, has no id. */
const isOfLivePhoto = (row: ClipRow) => Boolean(row.live_capture) || row.photo_skipped === true;

/** The groups with a file of a Live Photo that the press is about; null: about any. */
export function liveGroupsOf(
  groups: readonly Group[],
  files: readonly string[] | null
): readonly Group[] {
  const named = files && new Set(files);
  return groups.filter(({ items }) => {
    for (const row of items) {
      if (isOfLivePhoto(row) && (named === null || named.has(row.file_path))) return true;
    }
    return false;
  });
}

export function clipsThen(groups: readonly Group[]): ClipsThen {
  const found = new Map<string, CaptureThen>();
  for (const { items } of groups) {
    const captures = new Map<string, FileRow[]>();
    for (const row of items) {
      if (!isOfLivePhoto(row)) continue;
      const id = row.live_capture;
      const files = (id && captures.get(id)) || [];
      if (id && files.length === 0) captures.set(id, files);
      files.push(row);
      found.set(row.file_path, files);
    }
  }
  return found;
}

/** The photos that a delete mark on this clip leaves without it. */
function photosLeftAlone(clip: ClipRow, capture: readonly ClipRow[]): string[] {
  const isLast = !capture.some(
    (row) => isVideo(row) && row.file_path !== clip.file_path && stays(row)
  );
  return capture
    .filter((row) => !isVideo(row) && stays(row) && (isLast || row.folder === clip.folder))
    .map((row) => row.file_path);
}

/** The clip had no mark, as the window showed it. Without a photo beside it, it is a video
 *  like any other. */
function wasNotMarked(clip: ClipRow, then: CaptureThen): boolean {
  const before = then.find((row) => row.file_path === clip.file_path);
  const isClip =
    clip.photo_skipped === true ||
    then.some((row) => !isVideo(row) && row.folder === clip.folder);
  return isClip && before !== undefined && !isMarked(before);
}

/** The user had marked it by itself, and has pressed nothing since on a photo of it that stays. */
function wasMarkedAlone(
  clip: ClipRow,
  then: CaptureThen | undefined,
  now: readonly ClipRow[],
  pressed: Paths
): boolean {
  const before = then?.find((row) => row.file_path === clip.file_path);
  if (then === undefined || before === undefined || !isMarked(before)) return false;
  const stayed = photosLeftAlone(before, then);
  return photosLeftAlone(clip, now).every((path) => stayed.includes(path) && !pressed.has(path));
}

interface Capture {
  then?: CaptureThen;
  /** The id in the list. A capture of which only the clip or the photo is left has none. */
  id?: string | null;
  listed: FileRow[];
}

/** The Live Photos that these files belong to, with all their files in the list. */
function capturesOf(files: Paths & Iterable<readonly [string, unknown]>, now: UndoNow): Capture[] {
  const found = new Map<CaptureThen, Capture>();
  for (const [path] of files) {
    const then = now.then.get(path);
    if (then !== undefined && !found.has(then)) found.set(then, { then, listed: [] });
  }
  const captures = [...found.values()];
  for (const { items } of now.groups) {
    const thens = items.map((row) => now.then.get(row.file_path));
    // An Undo looks at every file of the list. Nearly every group has one Live Photo at
    // most, with the files that it had: no need to look for the others.
    const only = thens.find((then) => then !== undefined);
    if (items.every((row, i) => thens[i] === only || (!thens[i] && !row.live_capture))) {
      const capture = only && found.get(only);
      if (capture === undefined) continue;
      items.forEach((row, i) => {
        if (thens[i] !== only) return;
        capture.id ??= row.live_capture;
        capture.listed.push(row);
      });
      continue;
    }
    let own: Capture[] | undefined;
    items.forEach((row, i) => {
      const then = thens[i];
      let capture = then && found.get(then);
      if (capture === undefined && row.live_capture && files.has(row.file_path)) {
        // It has come to the list since.
        capture = own?.find(({ id }) => id === row.live_capture);
        if (capture === undefined) captures.push((capture = { listed: [] }));
      }
      if (capture === undefined) return;
      capture.id ??= row.live_capture;
      if (own === undefined) own = [capture];
      else if (!own.includes(capture)) own.push(capture);
    });
    for (const { id, then, listed } of own ?? []) {
      items.forEach((row, i) => {
        const isSame = Boolean(row.live_capture) && row.live_capture === id;
        if (isSame || (then !== undefined && thens[i] === then)) listed.push(row);
      });
    }
  }
  return captures;
}

/** What the rule reads of a file, with another mark. */
const withMark = (row: ClipRow, id: string | null | undefined, mark: DecisionValue): ClipRow => ({
  file_path: row.file_path,
  folder: row.folder,
  media_type: row.media_type,
  user_decision: mark,
  is_locked: row.is_locked,
  live_capture: id ?? null,
  photo_skipped: row.photo_skipped,
});

/**
 * The clips that lose their delete mark, or do not get it back.
 * @param back the files whose mark the Undo changes, and those it brings back to the
 *   review, with the marks that they had before the action
 */
export function clipsFreedByUndo(
  back: ReadonlyMap<string, DecisionValue>,
  now: UndoNow
): Set<string> {
  const freed = new Set<string>();
  if (back.size === 0) return freed;
  let onScreen: ReadonlyMap<string, DecisionValue> | undefined;
  /** A photo that is kept by a press which is still on its way. */
  const isKeptSince = (path: string) => {
    if (now.screen === now.groups || !now.pressed.has(path)) return false;
    onScreen ??= new Map(
      now.screen.flatMap(({ items }) => items.map((row) => [row.file_path, row.user_decision]))
    );
    const mark = onScreen.get(path);
    return mark !== undefined && mark !== "delete";
  };
  // Of a clip the screen says nothing: there it is as this Undo has left it.
  const markOf = (row: ClipRow, held: DecisionValue): DecisionValue =>
    !isVideo(row) && isKeptSince(row.file_path) ? "" : (back.get(row.file_path) ?? held);

  // A file that is in no list stays when a press took it out, or when it was not marked.
  // Else it is only the last one of its group.
  const wasTaken = (path: string) => now.pressed.has(path) || now.own.has(path);
  const markInList = (row: ClipRow) => markOf(row, row.user_decision);
  // A clip that he has pressed something on since may have a mark now that no list shows.
  const markOutside = (row: ClipRow) => {
    if (isVideo(row) && now.pressed.has(row.file_path)) return markOf(row, "delete");
    return markOf(row, wasTaken(row.file_path) ? "" : row.user_decision);
  };

  for (const { then = [], id: idNow, listed } of capturesOf(back, now)) {
    const id = idNow ?? then[0]?.live_capture;
    const mayBeMarked =
      listed.some((row) => isVideo(row) && markInList(row) === "delete") ||
      then.some((row) => isVideo(row) && markOutside(row) === "delete");
    if (!mayBeMarked) continue;
    // All is again as the press found it: there is no photo that it lets stay.
    const isAsThen = (row: ClipRow) =>
      then.some((old) => old.file_path === row.file_path && old.user_decision === markInList(row));
    const isPressed = then.some((row) => now.pressed.has(row.file_path));
    if (!isPressed && listed.length === then.length && listed.every(isAsThen)) continue;
    const files = listed.map((row) => withMark(row, id, markInList(row)));
    for (const row of then) {
      if (listed.some(({ file_path }) => file_path === row.file_path)) continue;
      files.push(withMark(row, id, markOutside(row)));
    }
    const isMarkedAgain = (row: ClipRow) => isVideo(row) && back.get(row.file_path) === "delete";
    for (const row of files) {
      if (isMarkedAgain(row) && wasNotMarked(row, then)) freed.add(row.file_path);
    }
    const photos = files.filter((row) => !isVideo(row) && stays(row));
    if (photos.length === 0) continue;
    const isLeft = (row: ClipRow) =>
      now.left.has(row.file_path) || wasMarkedAlone(row, then, files, now.pressed);
    const movable = new Set(
      files
        .filter((row) => isVideo(row) && isMarked(row) && !isLeft(row))
        .map((row) => row.file_path)
    );
    if (movable.size === 0) continue;
    const free = (named: readonly ClipRow[], mayBeFreed: (row: ClipRow) => boolean) => {
      const paths = new Set(named.map((row) => row.file_path));
      const current = files.map((row) =>
        freed.has(row.file_path) ? { ...row, user_decision: "" as const } : row
      );
      const isStaying = (row: ClipRow) => !movable.has(row.file_path) || !mayBeFreed(row);
      clipsAlong(current, paths, "", isStaying).forEach((row) => freed.add(row.file_path));
    };
    // The photos that this Undo lets stay, as Keep on them.
    free(photos.filter((row) => back.has(row.file_path)), () => true);
    // The clips that it marks again: any photo of them counts.
    if (files.some(isMarkedAgain)) free(photos, isMarkedAgain);
  }
  return freed;
}
