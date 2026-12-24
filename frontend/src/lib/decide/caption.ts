// The facts under a picture. A value that differs inside the group is shown
// strong, so the eye finds what sets the files apart; an equal one is not.

import { formatBytes, formatDims } from "@/lib/format";
import type { DecideRow } from "./types";

export interface Fact {
  text: string;
  strong: boolean;
}

export interface Facts {
  pixels: Fact;
  bytes: Fact;
  /** Null when no date is known, or left out because all have the same one. */
  date: Fact | null;
  time: Fact | null;
}

const pixels = (row: DecideRow) => formatDims(row.pixel_width, row.pixel_height);
const bytes = (row: DecideRow) => formatBytes(row.file_size_bytes);
/** "2026-03-01T10:15:02" as the camera wrote it: never moved to a time zone. */
const date = (row: DecideRow) => row.shot_date?.slice(0, 10) ?? null;
const time = (row: DecideRow) => row.shot_date?.slice(11, 19) || null;

/** @param pictures All pictures of the group, clips left out. */
export function factsOf(
  row: DecideRow,
  pictures: readonly DecideRow[],
  options: { withoutSameDate?: boolean } = {}
): Facts {
  const fact = (value: (row: DecideRow) => string | null): Fact | null => {
    const text = value(row);
    if (text === null) return null;
    return { text, strong: pictures.some((other) => value(other) !== text) };
  };
  const day = fact(date);
  return {
    pixels: fact(pixels) as Fact,
    bytes: fact(bytes) as Fact,
    date: options.withoutSameDate && day?.strong === false && time(row) ? null : day,
    time: fact(time),
  };
}
