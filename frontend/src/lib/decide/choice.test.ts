import { describe, expect, it } from "vitest";

import {
  initialChoice,
  isUnchanged,
  keepAll,
  keepOnly,
  needsSecondEnter,
  noneKept,
  orderFiles,
  sameAsSuggestion,
  suggestedChoice,
  toggle,
  withMark,
} from "./choice";
import { choose, group, names, photo, video } from "./testFixtures";

const A = photo("a.jpg", { suggestion: "keep" });
const B = photo("b.jpg", { suggestion: "delete" });
/** Low confidence: "Keep best" leaves it alone. */
const LOW = photo("low.jpg", { suggestion: null });

describe("orderFiles", () => {
  it("gives number 1 and 2 to the two files Keep best keeps, then list order", () => {
    const second = photo("second.jpg", { suggestion: "keep" });
    expect(names(orderFiles([LOW, B, A, second]))).toEqual([
      "a.jpg",
      "second.jpg",
      "low.jpg",
      "b.jpg",
    ]);
  });

  it("gives no number to the clip of a photo in the group", () => {
    const still = photo("x.heic", { live_capture: "x" });
    const clip = video("x.mov", { live_capture: "x" });
    expect(names(orderFiles([clip, still]))).toEqual(["x.heic"]);
  });
});

describe("the choice a group opens with", () => {
  it("shows the suggestion, and keeps the row Keep best leaves alone", () => {
    expect(initialChoice(group([A, B, LOW]))).toEqual(
      choose({ "a.jpg": "keep", "b.jpg": "delete", "low.jpg": "keep" })
    );
  });

  it("shows the saved marks as soon as one file is marked", () => {
    const marked = { ...LOW, user_decision: "delete" as const };
    expect(initialChoice(group([A, B, marked]))).toEqual(
      choose({ "a.jpg": "keep", "b.jpg": "keep", "low.jpg": "delete" })
    );
  });

  it("does not bring the suggestion back in a group decided as keep all", () => {
    expect(initialChoice(group([A, B], true))).toEqual(keepAll([A, B]));
  });

  it("keeps a Skip row, also when Keep best would mark it", () => {
    const skipped = { ...B, user_decision: "ignore" as const };
    expect(initialChoice(group([A, skipped])).get("/fake/b.jpg")).toBe("keep");
  });
});

describe("changing the choice", () => {
  const start = choose({ "a.jpg": "keep", "b.jpg": "delete" });

  it("a second press of the same key takes the first one back", () => {
    const once = toggle(start, "/fake/a.jpg");
    expect(once.get("/fake/a.jpg")).toBe("delete");
    expect(toggle(once, "/fake/a.jpg")).toEqual(start);
    expect(start.get("/fake/a.jpg")).toBe("keep");
  });

  it("D twice stays delete", () => {
    const once = withMark(start, "/fake/a.jpg", "delete");
    expect(withMark(once, "/fake/a.jpg", "delete").get("/fake/a.jpg")).toBe(
      "delete"
    );
  });

  it("keeps only the chosen picture", () => {
    expect(keepOnly(start, "/fake/b.jpg")).toEqual(
      choose({ "a.jpg": "delete", "b.jpg": "keep" })
    );
  });

  it("a number without a picture marks nothing", () => {
    expect(keepOnly(start, "/fake/gone.jpg")).toBe(start);
    expect(toggle(start, "/fake/gone.jpg")).toBe(start);
  });
});

describe("sameAsSuggestion", () => {
  it("is false once one picture differs", () => {
    const choice = suggestedChoice([A, B, LOW]);
    expect(sameAsSuggestion([A, B, LOW], choice)).toBe(true);
    expect(sameAsSuggestion([A, B, LOW], toggle(choice, "/fake/low.jpg"))).toBe(
      false
    );
  });
});

describe("isUnchanged", () => {
  const marked = { ...B, user_decision: "delete" as const };

  it("needs a handled group: single marks alone still have to be saved", () => {
    const choice = initialChoice(group([A, marked]));
    expect(isUnchanged(group([A, marked], true), choice)).toBe(true);
    expect(isUnchanged(group([A, marked]), choice)).toBe(false);
  });

  it("is false when a picture was switched, true when switched back", () => {
    const handled = group([A, marked], true);
    const changed = toggle(initialChoice(handled), "/fake/a.jpg");
    expect(isUnchanged(handled, changed)).toBe(false);
    expect(isUnchanged(handled, toggle(changed, "/fake/a.jpg"))).toBe(true);
  });

  it("is false when a clip was left behind by its marked photo", () => {
    const still = photo("x.heic", {
      live_capture: "x",
      user_decision: "delete",
    });
    const clip = video("x.mov", { live_capture: "x" });
    const handled = group([A, still, clip], true);
    expect(isUnchanged(handled, initialChoice(handled))).toBe(false);
  });

  it("is true when the clip that differs is locked and so stays", () => {
    const still = photo("x.heic", {
      live_capture: "x",
      user_decision: "delete",
    });
    const clip = video("x.mov", { live_capture: "x", is_locked: true });
    const handled = group([A, still, clip], true);
    expect(isUnchanged(handled, initialChoice(handled))).toBe(true);
  });
});

describe("none kept", () => {
  const bothMarked = choose({ "a.jpg": "delete", "b.jpg": "delete" });

  it("asks for a second Enter, also when a locked clip stays", () => {
    const still = photo("x.heic", { live_capture: "x" });
    const clip = video("x.mov", { live_capture: "x", is_locked: true });
    const choice = choose({ "x.heic": "delete" });
    expect(noneKept(choice)).toBe(true);
    expect(needsSecondEnter(group([still, clip]), choice)).toBe(true);
  });

  it("does not ask when one picture stays", () => {
    const choice = choose({ "a.jpg": "keep", "b.jpg": "delete" });
    expect(needsSecondEnter(group([A, B]), choice)).toBe(false);
  });

  it("does not ask again in a handled group that already is like that", () => {
    const rows = [A, B].map((row) => ({
      ...row,
      user_decision: "delete" as const,
    }));
    expect(needsSecondEnter(group(rows, true), bothMarked)).toBe(false);
  });
});
