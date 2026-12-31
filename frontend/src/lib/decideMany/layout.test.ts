// How many groups are on a page, in which rows, and where an arrow key leads.

import { describe, expect, it } from "vitest";

import { photo } from "@/lib/decide/testFixtures";
import type { DecideRow } from "@/lib/decide/types";
import { MOST_GROUPS, pagesOf, rowsOfPage } from "./layout";
import { columnsFor, groupBeside } from "./places";

const LAPTOP = { width: 1440, height: 900 };
const SMALL = { width: 1280, height: 720 };

const groupOf = (key: string, files = 2, size: Partial<DecideRow> = {}) => ({
  key,
  pictures: Array.from({ length: files }, (_, i) =>
    photo(`${key}${i}.jpg`, { pixel_width: 4032, pixel_height: 3024, ...size })
  ),
});
const pairs = (count: number, size?: Partial<DecideRow>) =>
  Array.from({ length: count }, (_, i) => groupOf(`g${i}`, 2, size));
const shape = (rows: { pictures: readonly unknown[] }[][]) =>
  rows.map((row) => row.map(({ pictures }) => pictures.length));

describe("pagesOf", () => {
  it.each([
    ["1440x900: three rows of eight pictures", LAPTOP, [12, 12, 1], [4, 4, 4]],
    ["1280x720: two rows of eight", SMALL, [8, 8, 8, 1], [4, 4]],
    ["never more than twelve groups", { width: 3840, height: 2160 }, [12, 12, 1], null],
  ])("%s", (_, window, counts, rows) => {
    const pages = pagesOf(pairs(25), window);
    expect(pages.map((page) => page.length)).toEqual(counts);
    if (rows) expect(rowsOfPage(pages[0], window).map((row) => row.length)).toEqual(rows);
  });

  it("a larger group takes the place of a smaller one, and no group is split", () => {
    const [page] = pagesOf([groupOf("a", 3), ...pairs(12)], SMALL);
    expect(page).toHaveLength(7);
    const rows = rowsOfPage(page, SMALL);
    expect(shape(rows).flat().sort()).toEqual([2, 2, 2, 2, 2, 2, 3]);
    expect(rows.flat()).toEqual(page);
  });

  it("every group is on one page, in the order it came", () => {
    const groups = [groupOf("a", 6), ...pairs(20), groupOf("b", 5), groupOf("c", 4)];
    const pages = pagesOf(groups, SMALL);
    expect(pages.flat()).toEqual(groups);
    expect(Math.max(...pages.map((page) => page.length))).toBeLessThanOrEqual(MOST_GROUPS);
  });

  it("a window with no room still shows one group on a page", () => {
    expect(pagesOf(pairs(3), { width: 300, height: 200 }).map((page) => page.length)).toEqual([
      1, 1, 1,
    ]);
  });

  // Every page of the list is settled before the first one is shown.
  it("looks at few pictures to settle the pages of a long list", () => {
    let looks = 0;
    const tall = { pixel_width: 1080, pixel_height: 2400 };
    const counted = (one: DecideRow) =>
      new Proxy(one, {
        get: (row, name) => {
          if (name === "pixel_width") looks += 1;
          return Reflect.get(row, name);
        },
      });
    const groups = Array.from({ length: 1000 }, (_, i) => {
      const group = groupOf(`g${i}`, 2 + (i % 4), i % 3 === 0 ? tall : {});
      return { ...group, pictures: group.pictures.map(counted) };
    });
    pagesOf(groups, LAPTOP);
    expect(looks / 3500).toBeLessThan(40);
  });

  it("nothing to show is no page", () => {
    expect(pagesOf([], LAPTOP)).toEqual([]);
    expect(rowsOfPage([], LAPTOP)).toEqual([]);
  });

  it("a size that the list does not know counts as a square", () => {
    const pages = pagesOf(pairs(12, { pixel_width: null, pixel_height: null }), LAPTOP);
    expect(pages).toHaveLength(1);
  });
});

describe("groupBeside", () => {
  const [a, b, c, d, e] = [groupOf("a"), groupOf("b"), groupOf("c"), groupOf("d", 5), groupOf("e")];
  const rows = [
    [a, b, c],
    [d, e],
  ];
  it.each([
    ["a", "right", "b"],
    ["c", "right", "d"],
    ["e", "right", "e"],
    ["a", "left", "a"],
    ["d", "left", "c"],
    ["b", "down", "d"],
    ["c", "down", "e"],
    ["d", "up", "b"],
    ["a", "up", "a"],
    ["e", "down", "e"],
  ] as const)("from %s %s to %s", (from, to, wanted) => {
    expect(groupBeside(rows, from, to)).toBe(wanted);
  });
});

describe("columnsFor", () => {
  const wide = { width: 400, height: 300 };
  const high = { width: 300, height: 400 };
  it.each([
    ["two pictures side by side", [high, high], 2],
    ["two very wide ones above each other", [{ width: 900, height: 200 }, { width: 900, height: 200 }], 1],
    ["six in two rows", Array(6).fill(wide), 3],
    ["before the pictures are there", [null, null], 2],
  ])("%s", (_, shapes, columns) => {
    expect(columnsFor(shapes, LAPTOP)).toBe(columns);
  });
});
