import { describe, expect, it } from "vitest";

import { keepAll, suggestedChoice, toggle } from "./choice";
import {
  buildRequest,
  lockedThatWouldChange,
  withoutLocked,
} from "./request";
import { choose, names, photo, video } from "./testFixtures";

const A = photo("a.jpg", { suggestion: "keep" });
const B = photo("b.jpg", { suggestion: "delete" });
const LOW = photo("low.jpg");
const enter = { key: "enter" } as const;
const marked = { user_decision: "delete" } as const;

describe("buildRequest", () => {
  it("the suggestion marks the rest and locks the keeper, like Keep best", () => {
    const items = [LOW, B, A];
    expect(buildRequest(items, suggestedChoice(items), enter)).toEqual({
      delete_paths: ["/fake/b.jpg"],
      lock_paths: ["/fake/a.jpg"],
    });
  });

  it("any other choice sets no lock", () => {
    const choice = toggle(suggestedChoice([A, B, LOW]), "/fake/low.jpg");
    expect(buildRequest([A, B, LOW], choice, enter)).toEqual({
      delete_paths: ["/fake/b.jpg", "/fake/low.jpg"],
      lock_paths: [],
    });
  });

  it("A sets no lock, also where the suggestion is to keep all", () => {
    const items = [A, LOW];
    const all = keepAll(items);
    expect(buildRequest(items, all, { key: "keep-all" }).lock_paths).toEqual([]);
    expect(buildRequest(items, all, enter).lock_paths).toEqual(["/fake/a.jpg"]);
  });

  it("the clip follows into the request, and gets no lock with its photo", () => {
    const items = [
      photo("x.heic", { live_capture: "x", suggestion: "keep" }),
      video("x.mov", { live_capture: "x", suggestion: "keep" }),
      photo("y.heic", { live_capture: "y", suggestion: "delete" }),
      video("y.mov", { live_capture: "y" }),
    ];
    expect(buildRequest(items, suggestedChoice(items), enter)).toEqual({
      delete_paths: ["/fake/y.heic", "/fake/y.mov"],
      lock_paths: ["/fake/x.heic"],
    });
  });

  it("a locked clip is listed exactly when it is marked now", () => {
    const still = photo("x.heic", { live_capture: "x" });
    const locked = video("x.mov", { live_capture: "x", is_locked: true });
    const request = (clip: typeof locked, mark: "keep" | "delete") =>
      buildRequest([A, still, clip], choose({ "x.heic": mark }), enter)
        .delete_paths;
    expect(request(locked, "delete")).toEqual(["/fake/x.heic"]);
    expect(request({ ...locked, ...marked }, "keep")).toEqual(["/fake/x.mov"]);
  });

  it("a Skip keeper is not locked, so it stays on Skip", () => {
    const items = [{ ...A, user_decision: "ignore" as const }, B];
    expect(buildRequest(items, suggestedChoice(items), enter)).toEqual({
      delete_paths: ["/fake/b.jpg"],
      lock_paths: [],
    });
  });
});

describe("the lock question", () => {
  const lockedB = { ...B, is_locked: true };

  it("names only the locked pictures whose mark changes", () => {
    const items = [
      { ...A, is_locked: true },
      lockedB,
      photo("c.jpg", { is_locked: true, suggestion: "delete", ...marked }),
      photo("x.heic", { live_capture: "x", suggestion: "delete" }),
      video("x.mov", { live_capture: "x", is_locked: true }),
    ];
    const asked = lockedThatWouldChange(items, suggestedChoice(items));
    expect(names(asked)).toEqual(["b.jpg"]);
  });

  it("asks when A would clear the mark of a locked picture", () => {
    const items = [A, { ...lockedB, ...marked }];
    expect(names(lockedThatWouldChange(items, keepAll(items)))).toEqual([
      "b.jpg",
    ]);
  });

  it("does not ask for a locked Skip row that is kept", () => {
    const skip = photo("s.jpg", { is_locked: true, user_decision: "ignore" });
    expect(lockedThatWouldChange([A, skip], keepAll([A, skip]))).toEqual([]);
  });

  it("Unlocked only: locked pictures stay, the rest and the lock are saved", () => {
    const items = [A, lockedB, photo("c.jpg", { suggestion: "delete" })];
    const choice = suggestedChoice(items);
    expect(withoutLocked(items, choice)).toEqual(
      choose({ "a.jpg": "keep", "b.jpg": "keep", "c.jpg": "delete" })
    );
    expect(
      buildRequest(items, choice, { key: "enter", unlockedOnly: true })
    ).toEqual({
      delete_paths: ["/fake/c.jpg"],
      lock_paths: ["/fake/a.jpg"],
    });
  });

  it("Unlocked only: a locked keeper keeps its mark and is not named for a lock", () => {
    const items = [{ ...A, is_locked: true, ...marked }, B];
    expect(
      buildRequest(items, suggestedChoice(items), {
        key: "enter",
        unlockedOnly: true,
      })
    ).toEqual({ delete_paths: ["/fake/a.jpg", "/fake/b.jpg"], lock_paths: [] });
  });

  it("Unlocked only: the clip follows its photo as it is then saved", () => {
    const items = [
      A,
      photo("x.heic", {
        live_capture: "x",
        suggestion: "delete",
        is_locked: true,
      }),
      video("x.mov", { live_capture: "x" }),
    ];
    const choice = suggestedChoice(items);
    expect(buildRequest(items, choice, enter).delete_paths).toHaveLength(2);
    expect(
      buildRequest(items, choice, { key: "enter", unlockedOnly: true })
        .delete_paths
    ).toEqual([]);
  });
});
