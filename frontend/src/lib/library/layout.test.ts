import { describe, expect, it } from "vitest";

import { GAP, photosOf, rowsOf, yearsOf, type PhotoLine, type PhotosAnswer } from "./layout";

const lines = (from: number, ...ratios: number[]): PhotoLine[] => ratios.map((ratio, at) => [from + at, ratio, "v"]);

const ANSWER: PhotosAnswer = {
  changes: 1,
  days: [
    ["2024-12-24", lines(1, 150, 75, 150, 150, 1000, 20)],
    ["2024-01-02", [[20, 178, "v", 1]]],
    ["2011-05-05", lines(30, 133)],
  ],
  undated: lines(40, 133, 133),
};

describe("the rows of the library", () => {
  const photos = photosOf(ANSWER);

  it.each([320, 900, 1216, 2400])("holds every photo once, in order, at a width of %i", (width) => {
    const rows = rowsOf(photos, width);
    const tiles = rows.flatMap((row) => (row.kind === "photos" ? row.tiles : []));
    expect(tiles.map((tile) => tile.photo.number)).toEqual(photos.map((photo) => photo.number));
    expect(tiles.map((tile) => tile.at)).toEqual(photos.map((_, at) => at));
    for (const row of rows) {
      if (row.kind !== "photos") continue;
      const used = row.tiles.reduce((sum, tile) => sum + tile.width, GAP * (row.tiles.length - 1));
      expect(used).toBeLessThanOrEqual(width + 0.01);
    }
  });

  it("fills a row that is followed by another one of the same day", () => {
    const rows = rowsOf(photos, 900);
    const first = rows[1];
    if (first.kind !== "photos") throw new Error("a day begins with its photos");
    expect(first.tiles.reduce((sum, tile) => sum + tile.width, GAP * (first.tiles.length - 1))).toBeCloseTo(900);
  });

  it("gives each day its own heading with its count", () => {
    const days = rowsOf(photos, 900).flatMap((row) => (row.kind === "day" ? [[row.day, row.count]] : []));
    expect(days).toEqual([["2024-12-24", 6], ["2024-01-02", 1], ["2011-05-05", 1], ["", 2]]);
  });

  it("knows where each year begins, and those without a date", () => {
    const rows = rowsOf(photos, 900);
    const years = yearsOf(rows);
    expect(years.map(({ year, count }) => [year, count])).toEqual([["2024", 7], ["2011", 1], ["", 2]]);
    expect(years.map(({ row }) => rows[row].day)).toEqual(["2024-12-24", "2011-05-05", ""]);
  });

  it("has nothing for an empty library", () => {
    expect(rowsOf([], 900)).toEqual([]);
    expect(yearsOf([])).toEqual([]);
  });
});
