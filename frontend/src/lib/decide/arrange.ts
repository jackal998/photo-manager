// How the pictures of a group are placed. Up to four files: the one of two
// arrangements in which the smallest picture is largest. From five files: two
// large pictures above a strip with all files.

export interface Size {
  width: number;
  height: number;
}

export interface Arrangement {
  kind: "one-row" | "two-rows" | "pair-strip";
  columns: number;
  /** The most room one picture can take. */
  box: Size;
  /** Every picture in its own shape, in the order of `shapes`. For
   *  "pair-strip": the size each file has while it is one of the large two. */
  pictures: Size[];
}

/** Heights and gaps in px, as drawn on the design boards. */
export const LAYOUT = {
  topBar: 52,
  bottomBar: 60,
  gap: 8,
  tileBorder: 1,
  band: 32,
  caption: 46,
  strip: 118,
  /** Two rows: least width for the band and the text beside a picture. */
  textBeside: 236,
} as const;

/** The shape used until the real one is known. */
const DEFAULT_SHAPE: Size = { width: 4, height: 3 };

/** The largest size with the shape of `shape` that fits into `box`. */
export function fitInto(shape: Size | null, box: Size): Size {
  const known = shape && shape.width > 0 && shape.height > 0;
  const { width, height } = known ? shape : DEFAULT_SHAPE;
  const scale = Math.min(box.width / width, box.height / height);
  return { width: width * scale, height: height * scale };
}

const atLeastZero = (width: number, height: number): Size => ({
  width: Math.max(0, width),
  height: Math.max(0, height),
});

const { gap, tileBorder, band, caption } = LAYOUT;

/** Room for the picture in a tile with the text below it. */
const boxAboveText = (tile: Size): Size =>
  atLeastZero(
    tile.width - 2 * tileBorder,
    tile.height - 2 * tileBorder - band - caption
  );

const boxBesideText = (tile: Size): Size =>
  atLeastZero(
    tile.width - 2 * tileBorder - LAYOUT.textBeside,
    tile.height - 2 * tileBorder
  );

/** One tile of a grid that fills `area`. */
const tileIn = (area: Size, columns: number, rows: number): Size => ({
  width: (area.width - gap * (columns - 1)) / columns,
  height: (area.height - gap * (rows - 1)) / rows,
});

/**
 * @param window Inner size of the app window.
 * @param shapes Width and height of each picture AS SHOWN (a rotated photo is
 *               portrait), in the order of the numbers; null when unknown.
 */
export function arrangePictures(
  window: Size,
  shapes: readonly (Size | null)[]
): Arrangement {
  const area = atLeastZero(
    window.width - 2 * gap,
    window.height - LAYOUT.topBar - LAYOUT.bottomBar - 2 * gap
  );
  const place = (
    kind: Arrangement["kind"],
    columns: number,
    box: Size
  ): Arrangement => ({
    kind,
    columns,
    box,
    pictures: shapes.map((shape) => fitInto(shape, box)),
  });

  if (shapes.length >= 5) {
    // The strip brings its own padding, so the pictures have none below them.
    const above = { ...area, height: area.height + gap - LAYOUT.strip };
    return place("pair-strip", 2, boxAboveText(tileIn(above, 2, 1)));
  }

  const columns = Math.max(1, shapes.length);
  const oneRow = place(
    "one-row",
    columns,
    boxAboveText(tileIn(area, columns, 1))
  );
  if (shapes.length < 2) return oneRow;

  const half = Math.ceil(shapes.length / 2);
  const twoRows = place(
    "two-rows",
    half,
    boxBesideText(tileIn(area, half, 2))
  );
  const smallest = ({ pictures }: Arrangement) =>
    Math.min(...pictures.map((p) => p.width * p.height));
  return smallest(twoRows) > smallest(oneRow) ? twoRows : oneRow;
}
