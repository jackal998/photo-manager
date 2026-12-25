import { describe, expect, it } from "vitest";

import { groupBands } from "./bands";
import { initialChoice, orderFiles } from "./choice";
import { clipMarks, lockedClipsLeftAlone, splitClips } from "./clips";
import { group, names, photo, video } from "./testFixtures";
import type { Choice, DecideRow, Mark } from "./types";

const live = (capture: string, folder = "/fake", over = {}) =>
  photo(`${capture}.heic`, { live_capture: capture, folder, ...over });
const clip = (capture: string, folder = "/fake", over = {}) =>
  video(`${capture}.mov`, { live_capture: capture, folder, ...over });

const choiceOf = (marks: Record<string, Mark>): Choice =>
  new Map(Object.entries(marks));

/** The marks of the clips, and the photo whose band names each clip. */
function outcome(items: DecideRow[], choice: Choice) {
  return {
    marks: Object.fromEntries(clipMarks(splitClips(items), choice)),
    named: groupBands(group(items), choice)
      .filter((band) => band.clip)
      .map((band) => band.path),
  };
}

describe("which rows are clips without a picture", () => {
  it("shows a normal video, and a clip whose photo is not in the group", () => {
    const items = [
      photo("a.jpg"),
      video("holiday.mp4"),
      clip("lonely", "/other"),
      live("lonely"),
    ];
    expect(names(splitClips(items).pictures)).toHaveLength(4);
  });

  it("shows a clip in another folder than its photo", () => {
    const items = [live("x", "/a"), clip("x", "/a"), clip("x", "/b")];
    const { pictures, clips } = splitClips(items);
    expect(pictures.map((row) => row.file_path)).toEqual([
      "/a/x.heic",
      "/b/x.mov",
    ]);
    expect(clips.map(({ row }) => row.file_path)).toEqual(["/a/x.mov"]);
  });
});

describe("which of two clips is spared for a copy that is kept", () => {
  const marksWith = (first: Partial<DecideRow>, second: Partial<DecideRow>) => {
    const items = [
      live("x", "/a"),
      clip("x", "/a", first),
      live("x", "/b"),
      clip("x", "/b", second),
      live("x", "/c"),
    ];
    const choice = choiceOf({ "/a/x.heic": "delete", "/b/x.heic": "delete", "/c/x.heic": "keep" });
    return Object.fromEntries(clipMarks(splitClips(items), choice, () => false));
  };
  const marked = { user_decision: "delete" as const };
  const FIRST = { "/a/x.mov": "keep", "/b/x.mov": "delete" };
  const SECOND = { "/a/x.mov": "delete", "/b/x.mov": "keep" };

  it("the one that is not marked yet, before the first by path", () => {
    expect(marksWith(marked, {})).toEqual(SECOND);
    expect(marksWith({}, marked)).toEqual(FIRST);
    expect(marksWith({}, {})).toEqual(FIRST);
  });

  it("a locked one that is not marked first, a locked one that is marked last", () => {
    expect(marksWith({}, { is_locked: true })).toEqual(SECOND);
    expect(marksWith({ ...marked, is_locked: true }, marked)).toEqual(SECOND);
  });
});

describe("a clip follows its photos", () => {
  it("two Live Photos, the first one kept: one clip on each band", () => {
    const items = [
      live("one", "/fake", { suggestion: "keep" }),
      clip("one"),
      live("two", "/fake", { suggestion: "delete" }),
      clip("two"),
    ];
    expect(outcome(items, initialChoice(group(items)))).toEqual({
      marks: { "/fake/one.mov": "keep", "/fake/two.mov": "delete" },
      named: ["/fake/one.heic", "/fake/two.heic"],
    });
  });

  it("two photos share a clip: it goes only when both go", () => {
    const heic = live("x");
    const jpg = photo("x.jpg", { live_capture: "x" });
    const items = [heic, jpg, clip("x")];
    const outcomes = (a: Mark, b: Mark) =>
      outcome(items, choiceOf({ "/fake/x.heic": a, "/fake/x.jpg": b }));

    expect(outcomes("delete", "keep")).toEqual({
      marks: { "/fake/x.mov": "keep" },
      named: ["/fake/x.jpg"],
    });
    expect(outcomes("delete", "delete")).toEqual({
      marks: { "/fake/x.mov": "delete" },
      named: ["/fake/x.heic"],
    });
    expect(outcomes("keep", "keep").named).toEqual(["/fake/x.heic"]);
  });

  it("a photo of it that was skipped stays, although the list does not show it", () => {
    const items = [live("x"), clip("x", "/fake", { photo_skipped: true })];
    const { marks } = outcome(items, choiceOf({ "/fake/x.heic": "delete" }));
    expect(marks).toEqual({ "/fake/x.mov": "keep" });
  });

  it("names the clip on the lowest number, not on the first row", () => {
    const items = [
      photo("x.jpg", { live_capture: "x" }),
      live("x", "/fake", { suggestion: "keep" }),
      clip("x"),
    ];
    expect(names(orderFiles(items))).toEqual(["x.heic", "x.jpg"]);
    expect(outcome(items, new Map()).named).toEqual(["/fake/x.heic"]);
  });
});

describe("one capture in two folders", () => {
  const markA = choiceOf({ "/a/x.heic": "delete", "/b/x.heic": "keep" });

  it("one clip: it survives when its own photo is marked and the copy is kept", () => {
    const items = [live("x", "/a"), clip("x", "/a"), live("x", "/b")];
    expect(outcome(items, markA)).toEqual({
      marks: { "/a/x.mov": "keep" },
      named: ["/b/x.heic"],
    });
  });

  it("one clip: it goes when both photos go", () => {
    const items = [live("x", "/a"), clip("x", "/a"), live("x", "/b")];
    const none = choiceOf({ "/a/x.heic": "delete", "/b/x.heic": "delete" });
    expect(outcome(items, none).marks).toEqual({ "/a/x.mov": "delete" });
  });

  it("two clips: each follows the photo in its folder", () => {
    const items = [
      live("x", "/a"),
      clip("x", "/a"),
      live("x", "/b"),
      clip("x", "/b"),
    ];
    expect(outcome(items, markA)).toEqual({
      marks: { "/a/x.mov": "delete", "/b/x.mov": "keep" },
      named: ["/a/x.heic", "/b/x.heic"],
    });
  });

  it("two clips but the kept copy has none: exactly one is spared, in any list order", () => {
    const items = [
      live("x", "/a"),
      clip("x", "/a"),
      live("x", "/b"),
      clip("x", "/b"),
      live("x", "/c"),
    ];
    const keepC = choiceOf({
      "/a/x.heic": "delete",
      "/b/x.heic": "delete",
      "/c/x.heic": "keep",
    });
    const expected = {
      marks: { "/a/x.mov": "keep", "/b/x.mov": "delete" },
      named: ["/b/x.heic", "/c/x.heic"],
    };
    expect(outcome(items, keepC)).toEqual(expected);
    expect(outcome([...items].reverse(), keepC).marks).toEqual(expected.marks);
  });

  it("a kept copy of the clip that has its own picture is enough", () => {
    const items = [
      live("x", "/a"),
      clip("x", "/a"),
      live("x", "/b"),
      clip("x", "/c"),
    ];
    expect(outcome(items, markA).marks).toEqual({ "/a/x.mov": "delete" });
    const markC = new Map(markA).set("/c/x.mov", "delete");
    expect(outcome(items, markC).marks).toEqual({ "/a/x.mov": "keep" });
  });

  it("another capture's clip does not save this one from being the only clip", () => {
    const items = [
      live("x", "/a"),
      clip("x", "/a"),
      live("x", "/b"),
      live("y", "/a"),
      clip("y", "/a"),
    ];
    expect(outcome(items, markA).marks).toEqual({
      "/a/x.mov": "keep",
      "/a/y.mov": "keep",
    });
  });
});

describe("a locked clip stays as it is", () => {
  const cases: [string, "" | "delete", Mark, Mark, string[], number][] = [
    ["kept, photo kept", "", "keep", "keep", ["/fake/x.heic"], 0],
    ["kept, photo marked", "", "delete", "keep", [], 1],
    ["marked, photo kept", "delete", "keep", "delete", [], 1],
    ["marked, photo marked", "delete", "delete", "delete", ["/fake/x.heic"], 0],
  ];
  it.each(cases)("%s", (_, saved, photoMark, clipMark, named, leftAlone) => {
    const locked = clip("x", "/fake", { is_locked: true, user_decision: saved });
    const items = [live("x"), locked, photo("a.jpg")];
    const choice = choiceOf({ "/fake/x.heic": photoMark });
    expect(outcome(items, choice)).toEqual({
      marks: { "/fake/x.mov": clipMark },
      named,
    });
    expect(lockedClipsLeftAlone(splitClips(items), choice)).toBe(leftAlone);
  });

  it("a locked, marked clip does not count as the clip that stays", () => {
    const items = [
      live("x", "/a"),
      clip("x", "/a"),
      live("x", "/b"),
      clip("x", "/b", { is_locked: true, user_decision: "delete" }),
    ];
    const choice = choiceOf({ "/a/x.heic": "delete", "/b/x.heic": "keep" });
    expect(outcome(items, choice).marks).toEqual({
      "/a/x.mov": "keep",
      "/b/x.mov": "delete",
    });
  });
});

describe("saved bands", () => {
  const saved = (items: DecideRow[], handled = false) => {
    const opened = group(items, handled);
    return groupBands(opened, initialChoice(opened)).map((band) => band.saved);
  };

  it("nothing is saved while the group shows the suggestion", () => {
    expect(saved([photo("a.jpg"), photo("b.jpg")])).toEqual([false, false]);
  });

  it("a handled group shows its marks as saved", () => {
    const marked = photo("b.jpg", { user_decision: "delete" });
    expect(saved([photo("a.jpg"), marked], true)).toEqual([true, true]);
  });

  it("the photo marked alone in the list is not saved until its clip follows", () => {
    const items = [
      photo("a.jpg"),
      live("x", "/fake", { user_decision: "delete" }),
      clip("x"),
    ];
    expect(saved(items)).toEqual([true, false]);
  });
});
