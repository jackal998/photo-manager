import { describe, expect, it } from "vitest";

import { closeUpPair, largePair } from "./pair";
import { choose, photo, video } from "./testFixtures";
import type { Mark } from "./types";

const ROWS = ["1.jpg", "2.jpg", "3.jpg", "4.jpg", "5.jpg"].map((n) => photo(n));
const NONE_KEPT: Record<string, Mark> = Object.fromEntries(
  ROWS.map((row) => [row.basename, "delete" as const])
);

describe("the two large pictures", () => {
  it.each<[string, Record<string, Mark>, string, string, string]>([
    ["cursor on another picture", {}, "4.jpg", "1.jpg", "4.jpg"],
    ["number 1 is marked", { "1.jpg": "delete" }, "4.jpg", "2.jpg", "4.jpg"],
    ["cursor on the left one", {}, "1.jpg", "1.jpg", "2.jpg"],
    ["none kept: number 1", NONE_KEPT, "3.jpg", "1.jpg", "3.jpg"],
    [
      "only the last is kept, cursor on it: number 1 follows",
      { ...NONE_KEPT, "5.jpg": "keep" },
      "5.jpg",
      "5.jpg",
      "1.jpg",
    ],
  ])("%s", (_, marks, cursor, left, right) => {
    expect(largePair(ROWS, choose(marks), `/fake/${cursor}`)).toEqual({
      left: `/fake/${left}`,
      right: `/fake/${right}`,
    });
  });

  it("one picture has no partner", () => {
    expect(largePair([photo("1.jpg")], new Map(), "/fake/1.jpg")).toEqual({
      left: "/fake/1.jpg",
      right: null,
    });
  });
});

describe("the close-up", () => {
  it("leaves videos out, also when the cursor is on one", () => {
    const rows = [video("1.mp4"), photo("2.jpg"), video("3.mp4"), photo("4.jpg")];
    expect(closeUpPair(rows, new Map(), "/fake/3.mp4")).toEqual({
      left: "/fake/2.jpg",
      right: "/fake/4.jpg",
    });
  });

  it("does not exist for videos only", () => {
    expect(closeUpPair([video("1.mp4")], new Map(), "/fake/1.mp4")).toBeNull();
  });
});
