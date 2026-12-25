import { describe, expect, it } from "vitest";

import {
  firstLeft,
  goNext,
  goPrevious,
  nextLeft,
  startHistory,
  visit,
} from "./navigation";

// 3 and 5 are handled or need no look.
const ORDER = [7, 3, 9, 5, 2];
const isLeft = (group: number) => ![3, 5].includes(group);

describe("the next group left", () => {
  it.each([
    ["skips a handled group", 7, 9],
    ["starts again at the top after the last one", 2, 7],
    ["goes on from a handled group", 5, 2],
    ["starts at the top when the group is gone from the list", 99, 7],
  ])("%s", (_, from, expected) => {
    expect(nextLeft(ORDER, isLeft, from)).toBe(expected);
  });

  it("is never the open group itself, also when only that one is left", () => {
    expect(nextLeft(ORDER, (group) => group === 9, 9)).toBeNull();
  });

  it("first left: list order, null when all are done", () => {
    expect(firstLeft([3, 9, 7], isLeft)).toBe(9);
    expect(firstLeft(ORDER, () => false)).toBeNull();
  });
});

describe("P and N", () => {
  it("P goes back to a handled group, N comes forward again before it goes on", () => {
    const handled = new Set([7]);
    const left = (group: number) => isLeft(group) && !handled.has(group);
    const history = visit(startHistory(7), 9);

    const back = goPrevious(history);
    expect(back?.group).toBe(7);
    const forward = goNext(back!.history, ORDER, left);
    expect(forward?.group).toBe(9);
    expect(goNext(forward!.history, ORDER, left)?.group).toBe(2);
  });

  it("N comes round to a skipped group", () => {
    let step = goNext(startHistory(7), ORDER, isLeft);
    step = goNext(step!.history, ORDER, isLeft);
    expect(step?.group).toBe(2);
    expect(goNext(step!.history, ORDER, isLeft)?.group).toBe(7);
  });

  it("nothing earlier, and nothing else left", () => {
    expect(goPrevious(startHistory(7))).toBeNull();
    expect(goNext(startHistory(9), ORDER, (group) => group === 9)).toBeNull();
  });

  it("after deciding an earlier group again, P returns to it, then to the others", () => {
    let history = visit(visit(startHistory(7), 9), 2);
    history = goPrevious(goPrevious(history)!.history)!.history;
    history = visit(history, 4); // Enter in group 7 opens group 4

    const back: number[] = [];
    for (let step = goPrevious(history); step; step = goPrevious(step.history)) {
      back.push(step.group);
    }
    expect(back).toEqual([7, 2, 9]);
  });
});
