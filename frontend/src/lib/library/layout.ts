// Where every photo of the library stands, worked out from the sizes alone: the page knows its
// full height at once, and only the rows in view are built.

/** As the server sends it: number, width / height in hundredths, version, 1 for a video. */
export type PhotoLine = [number, number, string, 1?];

export interface PhotosAnswer {
  changes: number;
  days: [string, PhotoLine[]][];
  undated: PhotoLine[];
}

export interface Photo {
  number: number;
  ratio: number;
  version: string;
  isVideo: boolean;
  /** "2024-12-24", empty without a date. */
  day: string;
}

export interface Tile {
  photo: Photo;
  /** Its place among all photos. */
  at: number;
  width: number;
}

export type Row =
  | { kind: "day"; day: string; count: number; height: number }
  | { kind: "photos"; day: string; tiles: Tile[]; height: number };

export const TILE_HEIGHT = 190;
export const GAP = 8;
const DAY_HEIGHT = 56;
/** A panorama, or a tall screenshot, is cut at its sides: all of it is seen when it is opened. */
const NARROWEST = 110;
const WIDEST = 560;

export function photosOf(answer: PhotosAnswer): Photo[] {
  const photos: Photo[] = [];
  const add = (day: string, lines: PhotoLine[]) => {
    for (const [number, ratio, version, isVideo] of lines) {
      photos.push({ number, ratio: ratio / 100, version, isVideo: isVideo === 1, day });
    }
  };
  for (const [day, lines] of answer.days) add(day, lines);
  add("", answer.undated);
  return photos;
}

/** Day after day, as many in a row as fit. A full row is as wide as the page, the last of a day is not. */
export function rowsOf(photos: readonly Photo[], width: number): Row[] {
  const rows: Row[] = [];
  let tiles: Tile[] = [];
  let used = 0;
  const end = (isFull: boolean) => {
    if (tiles.length === 0) return;
    const extra = isFull ? (width - used) / tiles.length : 0;
    for (const tile of tiles) tile.width += extra;
    rows.push({ kind: "photos", day: tiles[0].photo.day, tiles, height: TILE_HEIGHT + GAP });
    tiles = [];
    used = 0;
  };
  photos.forEach((photo, at) => {
    if (at === 0 || photos[at - 1].day !== photo.day) {
      end(false);
      rows.push({ kind: "day", day: photo.day, count: 0, height: DAY_HEIGHT });
    }
    const wide = Math.min(Math.max(photo.ratio * TILE_HEIGHT, NARROWEST), WIDEST, width);
    const gap = tiles.length === 0 ? 0 : GAP;
    if (tiles.length > 0 && used + gap + wide > width) {
      end(true);
      used = wide;
    } else {
      used += gap + wide;
    }
    tiles.push({ photo, at, width: wide });
  });
  end(false);

  let day: Extract<Row, { kind: "day" }> | null = null;
  for (const row of rows) {
    if (row.kind === "day") day = row;
    else if (day !== null) day.count += row.tiles.length;
  }
  return rows;
}

/** The years with photos, the newest first, and the row at which each begins. The last is "" when there are photos
 *  without a date. */
export function yearsOf(rows: readonly Row[]): { year: string; row: number; count: number }[] {
  const years: { year: string; row: number; count: number }[] = [];
  rows.forEach((row, at) => {
    if (row.kind !== "day") return;
    const year = row.day.slice(0, 4);
    const last = years.at(-1);
    if (last?.year === year) last.count += row.count;
    else years.push({ year, row: at, count: row.count });
  });
  return years;
}
