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

/** All ways to put the groups in rows, from the narrowest rows to one row. */
function* waysOf<G extends Shaped>(groups: readonly G[]): Generator<G[][]> {
  const widest = Math.max(...groups.map(placesOf));
  const all = groups.reduce((sum, group) => sum + placesOf(group), 0);
  for (let columns = widest; columns <= all; columns += 1) yield inRows(groups, columns);
}

/** True when the long side of every picture passes, with the page laid out in these rows.
 *  The first one that does not ends the search. */
function everySide(
  rows: readonly (readonly Shaped[])[],
  window: Size,
  passes: (side: number) => boolean
): boolean {
  const { bars, padding, gap, text, between } = PAGE;
  const free = window.height - bars - 2 * padding.y - gap * (rows.length - 1);
  const height = free / rows.length - text;
  if (height <= 0) return passes(0);
  return rows.every((row) => {
    const places = row.reduce((sum, group) => sum + placesOf(group), 0);
    // A group is as wide as its pictures are many. Its border takes from them as much as
    // one more space between two pictures.
    const all = window.width - 2 * padding.x - gap * (row.length - 1);
    const box = { width: Math.max(1, all / places - between), height };
    return row.every(({ pictures }) =>
      pictures.every(({ pixel_width: width, pixel_height: high }) => {
        const shown = fitInto(width && high ? { width, height: high } : null, box);
        return passes(Math.max(shown.width, shown.height));
      })
    );
  });
}

/** The groups have room on one page. Asked for every page of a long list. */
function haveRoom(groups: readonly Shaped[], window: Size): boolean {
  for (const rows of waysOf(groups)) {
    if (everySide(rows, window, (side) => side >= LEAST_SIDE)) return true;
  }
  return false;
}

/** The rows in which the smallest picture of these groups is largest. */
function bestRows<G extends Shaped>(groups: readonly G[], window: Size): G[][] {
  let best = { rows: [[...groups]], side: -1 };
  for (const rows of waysOf(groups)) {
    let least = Infinity;
    const isBetter = everySide(rows, window, (side) => {
      least = Math.min(least, side);
      return least > best.side;
    });
    if (isBetter) best = { rows, side: least };
  }
  return best.rows;
}

/** The rows of a page: what is on it is settled, only its places are not. */
export const rowsOfPage = <G extends Shaped>(groups: readonly G[], window: Size): G[][] =>
  groups.length === 0 ? [] : bestRows(groups, window);

/** The groups in pages: each has as many as fit, and always one. */
export function pagesOf<G extends Shaped>(groups: readonly G[], window: Size): G[][] {
  const pages: G[][] = [];
  for (let at = 0; at < groups.length; at += pages[pages.length - 1].length) {
    let count = Math.min(MOST_GROUPS, groups.length - at);
    while (count > 1 && !haveRoom(groups.slice(at, at + count), window)) count -= 1;
    pages.push(groups.slice(at, at + count));
  }
  return pages;
}
