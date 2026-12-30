// How many groups are on a page, and in which rows. A page never scrolls, so what is on
// it is all in front of the user; a larger window makes the pictures larger, not the page
// longer. Pure.

import { fitInto, type Size } from "@/lib/decide/arrange";
import type { ManyGroup } from "./candidates";

/** The user looks over so many groups with care, and no more. */
export const MOST_GROUPS = 12;
/** The least long side of a picture, in px. */
const LEAST_SIDE = 150;

/** Heights and gaps in px, as drawn on the design boards. */
const PAGE = {
  bars: 52 + 60,
  padding: { x: 12, y: 8 },
  /** Between two rows, and between two groups of a row. */
  gap: 10,
  /** Name, bands and facts of a group, with its border. */
  text: 32 + 24 + 38 + 2,
  between: 2,
} as const;

type Shaped = Pick<ManyGroup, "pictures">;

const placesOf = ({ pictures }: Shaped) => pictures.length;

/** Rows of whole groups, each with at most `columns` pictures. */
function inRows<G extends Shaped>(groups: readonly G[], columns: number): G[][] {
  const rows: G[][] = [];
  let left = 0;
  for (const group of groups) {
    if (rows.length === 0 || placesOf(group) > left) {
      rows.push([]);
      left = columns;
    }
    rows[rows.length - 1].push(group);
    left -= placesOf(group);
  }
  return rows;
}

/** The long side of the smallest picture when the page is laid out in these rows. */
function leastSide(rows: readonly (readonly Shaped[])[], window: Size): number {
  const { bars, padding, gap, text, between } = PAGE;
  const free = window.height - bars - 2 * padding.y - gap * (rows.length - 1);
  const height = free / rows.length - text;
  if (height <= 0) return 0;
  const sides = rows.flatMap((row) => {
    const places = row.reduce((sum, group) => sum + placesOf(group), 0);
    // A group is as wide as its pictures are many. Its border takes from them as much as
    // one more space between two pictures.
    const all = window.width - 2 * padding.x - gap * (row.length - 1);
    const box = { width: Math.max(1, all / places - between), height };
    return row.flatMap(({ pictures }) =>
      pictures.map(({ pixel_width: width, pixel_height: high }) => {
        const shown = fitInto(width && high ? { width, height: high } : null, box);
        return Math.max(shown.width, shown.height);
      })
    );
  });
  return Math.min(...sides);
}

/** The rows in which the smallest picture of these groups is largest. */
function bestRows<G extends Shaped>(
  groups: readonly G[],
  window: Size
): { rows: G[][]; side: number } {
  const widest = Math.max(...groups.map(placesOf));
  const all = groups.reduce((sum, group) => sum + placesOf(group), 0);
  let best = { rows: [[...groups]], side: -1 };
  for (let columns = widest; columns <= all; columns += 1) {
    const rows = inRows(groups, columns);
    const side = leastSide(rows, window);
    if (side > best.side) best = { rows, side };
  }
  return best;
}

/** The rows of a page: what is on it is settled, only its places are not. */
export const rowsOfPage = <G extends Shaped>(groups: readonly G[], window: Size): G[][] =>
  groups.length === 0 ? [] : bestRows(groups, window).rows;

/** The groups in pages: each has as many as fit, and always one. */
export function pagesOf<G extends Shaped>(groups: readonly G[], window: Size): G[][] {
  const pages: G[][] = [];
  for (let at = 0; at < groups.length; at += pages[pages.length - 1].length) {
    let count = Math.min(MOST_GROUPS, groups.length - at);
    while (count > 1 && bestRows(groups.slice(at, at + count), window).side < LEAST_SIDE) {
      count -= 1;
    }
    pages.push(groups.slice(at, at + count));
  }
  return pages;
}
