// Which file of a picture is shown, and which ones are read ahead.
//
// Three sizes: the 512 px one the scan made (at once), a 1600 px one that takes
// its place when it is read, and the original for the close-up.

import { fullResUrl, thumbnailUrl } from "@/api/client";
import type { Size } from "./arrange";
import { initialChoice, orderFiles } from "./choice";
import { largePair } from "./pair";
import type { Picture } from "./pictureLoader";
import type { Choice, DecideGroup, DecideRow } from "./types";

const SHARP_SIDE = 1600;
/** Up to this many files, every picture is a large one. */
export const ALL_LARGE = 4;

export const isVideo = (row: DecideRow) => row.media_type === "video";
export const previewUrl = (row: DecideRow) => row.thumbnail_url;
export const sharpUrl = (row: DecideRow) => thumbnailUrl(row.file_path, SHARP_SIDE);
export const originalUrl = (row: DecideRow) => fullResUrl(row.file_path);

export type Shown =
  | { state: "loading" }
  | { state: "ready"; url: string; size: Size }
  | { state: "failed" };

type Get = (url: string) => Picture;

/**
 * The server answers with a small grey square of 64 x 64 when it cannot read a
 * file. Only a file that really has that size may look like that.
 */
function isStandIn({ width, height }: Size, row: DecideRow): boolean {
  return (
    width === 64 && height === 64 && !(row.pixel_width === 64 && row.pixel_height === 64)
  );
}

function read(url: string, row: DecideRow, get: Get): Shown {
  const picture = get(url);
  if (picture.state !== "ready") return picture;
  return isStandIn(picture.size, row)
    ? { state: "failed" }
    : { state: "ready", url: picture.url ?? url, size: picture.size };
}

/** The best of `urls` that is read. Failed only when none of them can be read. */
function best(urls: readonly string[], row: DecideRow, get: Get): Shown {
  const all = urls.map((url) => read(url, row, get));
  return (
    all.find((shown) => shown.state === "ready") ??
    all.find((shown) => shown.state === "loading") ?? { state: "failed" }
  );
}

export function smallPicture(row: DecideRow, get: Get): Shown {
  return best([previewUrl(row)], row, get);
}

export function largePicture(row: DecideRow, get: Get): Shown {
  // A video has only its first picture; the player shows the rest.
  return isVideo(row)
    ? smallPicture(row, get)
    : best([sharpUrl(row), previewUrl(row)], row, get);
}

/** For the close-up: the original, and until it is read what is there. */
export function closeUpPicture(
  row: DecideRow,
  get: Get
): { shown: Shown; isLoading: boolean } {
  return {
    shown: best([originalUrl(row), sharpUrl(row), previewUrl(row)], row, get),
    isLoading: get(originalUrl(row)).state === "loading",
  };
}

/**
 * The size of the original in pixels, before it is read. The numbers of the list
 * are from before the photo was turned upright, so they take the shape of the
 * picture that is shown.
 */
export function originalSize(row: Pick<DecideRow, "pixel_width" | "pixel_height">, shown: Size): Size {
  const { pixel_width: width, pixel_height: height } = row;
  if (!width || !height) return shown;
  const isTurned = width > height !== shown.width > shown.height && width !== height;
  return isTurned ? { width: height, height: width } : { width, height };
}

/** The pictures that are shown large, by path. */
export function largePaths(
  pictures: readonly DecideRow[],
  choice: Choice,
  cursor: string
): string[] {
  if (pictures.length <= ALL_LARGE) return pictures.map((row) => row.file_path);
  const pair = largePair(pictures, choice, cursor);
  return pair ? [pair.left, pair.right].filter((path) => path !== null) : [];
}

/** The cursor when a group opens: number 2, the first picture in question. */
export function firstCursor(pictures: readonly DecideRow[]): string {
  return (pictures[1] ?? pictures[0])?.file_path ?? "";
}

interface OpenGroup {
  pictures: readonly DecideRow[];
  large: readonly string[];
  /** The two of the close-up while it is open. */
  closeUp: readonly string[];
}

function asItOpens(group: DecideGroup): OpenGroup {
  const pictures = orderFiles(group.items);
  const large = largePaths(pictures, initialChoice(group), firstCursor(pictures));
  return { pictures, large, closeUp: [] };
}

/**
 * Everything worth reading now, the most urgent first: this group, then the next
 * ones, then the one before (Undo and P go back to it).
 */
export function wantedPictures(
  open: OpenGroup,
  next: readonly DecideGroup[],
  before: DecideGroup | null
): string[] {
  const ahead = next.map(asItOpens);
  const around = before ? [...ahead, asItOpens(before)] : ahead;
  const sharp = ({ pictures, large }: OpenGroup) =>
    pictures
      .filter((row) => large.includes(row.file_path) && !isVideo(row))
      .map(sharpUrl);
  const small = ({ pictures }: OpenGroup) => pictures.map(previewUrl);
  return [
    ...small(open),
    ...open.pictures
      .filter((row) => open.closeUp.includes(row.file_path))
      .map(originalUrl),
    ...sharp(open),
    ...around.flatMap(small),
    ...ahead.flatMap(sharp),
  ];
}
