// The band under each picture: kept or marked, saved or not, and its clip.

import { opensAsSaved, orderFiles } from "./choice";
import { bandForClip, clipMarks, splitClips } from "./clips";
import { text, type Text } from "./text";
import type { Choice, DecideGroup, Mark } from "./types";
import { markOf, savedMark } from "./types";

export interface Band {
  path: string;
  mark: Mark;
  /** The manifest says the same, for the picture and the clip it names. */
  saved: boolean;
  /** This band names a clip. Each clip is named on one band only. */
  clip: boolean;
}

/** The bands of a group, in the order of the picture numbers. */
export function groupBands(group: DecideGroup, choice: Choice): Band[] {
  const split = splitClips(group.items);
  const pictures = orderFiles(group.items);
  const marks = clipMarks(split, choice);
  const named = split.clips.map((clip) => ({
    path: bandForClip(clip, split, pictures, choice, marks),
    changed: marks.get(clip.row.file_path) !== savedMark(clip.row),
  }));
  // In a group that opens with the suggestion nothing is a decision yet.
  const hasSavedState = opensAsSaved(group);

  return pictures.map((row) => {
    const path = row.file_path;
    const mark = markOf(choice, path);
    const clips = named.filter((clip) => clip.path === path);
    return {
      path,
      mark,
      saved:
        hasSavedState &&
        mark === savedMark(row) &&
        !clips.some((clip) => clip.changed),
      clip: clips.length > 0,
    };
  });
}

export function bandText({ mark, saved, clip }: Band): Text {
  const state = saved ? "saved" : "unsaved";
  return text(`band.${state}_${mark}${clip ? "_clip" : ""}`);
}
