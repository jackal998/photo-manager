import { describe, expect, it } from "vitest";

import { arrangePictures, type Size } from "./arrange";

const WINDOW: Size = { width: 1280, height: 720 };
const LANDSCAPE: Size = { width: 4032, height: 3024 };
const PORTRAIT: Size = { width: 3024, height: 4032 };

const of = (count: number, shape: Size) =>
  arrangePictures(WINDOW, Array.from({ length: count }, () => shape));

describe("arrangePictures", () => {
  // The table of the design, section 3, at 1280 x 720.
  it.each([
    [2, "landscape", LANDSCAPE, "one-row", 626, 470],
    [2, "portrait", PORTRAIT, "one-row", 385, 513],
    [3, "landscape", LANDSCAPE, "one-row", 414, 310],
    [3, "portrait", PORTRAIT, "one-row", 385, 513],
    [4, "landscape", LANDSCAPE, "two-rows", 387, 290],
    [4, "portrait", PORTRAIT, "one-row", 308, 410],
    [5, "landscape", LANDSCAPE, "pair-strip", 536, 402],
    [12, "portrait", PORTRAIT, "pair-strip", 301, 402],
  ])("%i files, %s", (count, _, shape, kind, width, height) => {
    const result = of(count, shape);
    expect(result.kind).toBe(kind);
    expect(result.pictures).toHaveLength(count);
    for (const picture of result.pictures) {
      expect(Math.abs(picture.width - width)).toBeLessThanOrEqual(2);
      expect(Math.abs(picture.height - height)).toBeLessThanOrEqual(2);
    }
  });

  it("keeps each picture's own shape in a mixed group", () => {
    const { pictures } = arrangePictures(WINDOW, [LANDSCAPE, PORTRAIT]);
    expect(pictures[0]!.width / pictures[0]!.height).toBeCloseTo(4 / 3);
    expect(pictures[1]!.width / pictures[1]!.height).toBeCloseTo(3 / 4);
  });

  it("puts two wide panoramas under each other", () => {
    expect(of(2, { width: 9000, height: 2000 }).kind).toBe("two-rows");
  });

  it("four files stay in view when one shape is not known yet", () => {
    const shapes = [LANDSCAPE, null, { width: 0, height: 0 }, LANDSCAPE];
    const { kind, pictures } = arrangePictures(WINDOW, shapes);
    expect(kind).toBe("two-rows");
    expect(pictures[1]).toEqual(pictures[2]);
    expect(pictures[1]!.width).toBeGreaterThan(380);
  });
});
