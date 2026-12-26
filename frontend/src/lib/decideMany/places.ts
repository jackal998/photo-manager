// Where things stand on the screen: the group an arrow key leads to, and the pictures of
// one group in the closer look. Pure.

import { fitInto, type Size } from "@/lib/decide/arrange";
import type { Arrow } from "@/lib/decide/keys";
import type { ManyGroup } from "./candidates";

type Placed = Pick<ManyGroup, "key" | "pictures">;

/** The middle of each group of a row, as a share of the width of the row. */
function middles(row: readonly Placed[]): { key: string; at: number }[] {
  const all = row.reduce((sum, { pictures }) => sum + pictures.length, 0);
  let before = 0;
  return row.map(({ key, pictures }) => {
    const at = (before + pictures.length / 2) / all;
    before += pictures.length;
    return { key, at };
  });
}

/** The group beside this one. At the edge of the page it is the same one. */
export function groupBeside(
  rows: readonly (readonly Placed[])[],
  key: string,
  to: Arrow
): string {
  if (to === "left" || to === "right") {
    const keys = rows.flat().map((group) => group.key);
    return keys[keys.indexOf(key) + (to === "left" ? -1 : 1)] ?? key;
  }
  const line = rows.findIndex((row) => row.some((group) => group.key === key));
  const other = rows[line + (to === "up" ? -1 : 1)];
  const from = middles(rows[line] ?? []).find((group) => group.key === key);
  if (other === undefined || from === undefined) return key;
  return middles(other).reduce((best, group) =>
    Math.abs(group.at - from.at) < Math.abs(best.at - from.at) ? group : best
  ).key;
}

/** The text below a picture in the closer look: band, name, facts, reason. */
const TEXT = 32 + 68;
const BARS = 52 + 60;
const GAP = 8;

/** In how many columns the smallest picture of the group is largest. */
export function columnsFor(shapes: readonly (Size | null)[], window: Size): number {
  let best = { columns: 1, side: -1 };
  for (let columns = 1; columns <= shapes.length; columns += 1) {
    const rows = Math.ceil(shapes.length / columns);
    const box = {
      width: Math.max(1, (window.width - GAP * (columns + 1)) / columns),
      height: Math.max(1, (window.height - BARS - GAP * (rows + 1)) / rows - TEXT),
    };
    const side = Math.min(
      ...shapes.map((shape) => {
        const { width, height } = fitInto(shape, box);
        return Math.max(width, height);
      })
    );
    if (side > best.side) best = { columns, side };
  }
  return best.columns;
}
