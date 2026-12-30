// The groups that free the most come first, and the ones that are left can all be kept in
// one step when they are not worth a look.

import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Group } from "@/api/types";
import {
  DECIDE_FREED,
  DECIDE_KEEP_REST,
  DECIDE_LEFT,
  DECIDE_MESSAGE,
  DECIDE_MESSAGE_UNDO,
  DECIDE_SUMMARY,
} from "@/testids";
import { useDecideView } from "@/store/decideView";
import {
  broken,
  group,
  look,
  openGroup,
  press,
  savedMarks,
  savedRow,
  server,
  setUp,
  show,
  tearDown,
  wait,
} from "./viewFixture";

beforeEach(setUp);
afterEach(tearDown);

const byId = (id: string) => screen.getByTestId(id);
const click = async (id: string) => {
  fireEvent.click(byId(id));
  await look();
};
/** Two files of this size. */
const sized = (n: number, size: number, marked: readonly number[] = []): Group => {
  const made = group(n);
  made.items.forEach((item, at) => {
    item.file_size_bytes = size;
    if (marked.includes(at)) item.user_decision = "delete";
  });
  return made;
};
const MB = 1024 * 1024;

describe("the largest first", () => {
  it("opens the groups by what they free, and says how much", async () => {
    await show([sized(1, MB), sized(2, 5 * MB), sized(3, 3 * MB)]);
    const seen: (string | null | undefined)[] = [];
    for (const size of ["5.0 MB", "3.0 MB", "1.0 MB"]) {
      expect(byId(DECIDE_FREED)).toHaveTextContent(size);
      seen.push(openGroup());
      press("Enter");
      await look();
    }
    expect(seen).toEqual(["2", "3", "1"]);
  });

  it("goes on with a smaller one after a decision, not back to one that was passed over", async () => {
    await show([sized(1, 9 * MB), sized(2, 5 * MB), sized(3, 3 * MB)]);
    press("n");
    await look();
    press("Enter");
    await look();
    expect(openGroup()).toBe("3");
  });
});

describe("keep the rest", () => {
  it("decides them in one step, and changes no mark", async () => {
    await show([sized(1, 5 * MB), sized(2, MB, [1]), group(3, 2, true), sized(4, 2 * MB)]);
    press("Enter");
    await look();
    await click(DECIDE_KEEP_REST);
    expect(server.pages).toHaveLength(1);
    expect([1, 2, 4].map(savedMarks)).toEqual(["kd", "kd", "kk"]);
    expect(savedRow("4-1.jpg").is_locked).toBe(false);
    expect(byId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("The 2 groups that were left are kept.");
  });

  it.each([
    ["with the button", () => click(DECIDE_MESSAGE_UNDO)],
    ["with U", async () => (press("u"), await look())],
    ["after a while in the list", async () => {
      press("Escape");
      await wait();
      useDecideView.getState().open(null);
      await look();
      await click(DECIDE_MESSAGE_UNDO);
    }],
  ])("Undo opens them all again, %s", async (_, undo) => {
    await show([sized(1, MB), sized(2, 5 * MB, [1]), sized(3, 3 * MB)]);
    await click(DECIDE_KEEP_REST);
    await undo();
    expect([1, 2, 3].map(savedMarks)).toEqual(["?", "?", "?"]);
    expect(savedRow("2-2.jpg").user_decision).toBe("delete");
    expect(openGroup()).toBe("3");
    expect(byId(DECIDE_LEFT)).toHaveTextContent("3 left to look at");
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Undone. The 3 groups are open again, as they were.");
  });

  it("goes on asking about a group in which no file would stay", async () => {
    await show([sized(1, MB), sized(2, MB, [0, 1]), sized(3, MB)]);
    await click(DECIDE_KEEP_REST);
    expect([1, 2, 3].map(savedMarks)).toEqual(["kk", "?", "kk"]);
    expect(openGroup()).toBe("2");
  });

  it("says so when it could not be saved, and opens the largest again", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    server.refuseNext = broken();
    await click(DECIDE_KEEP_REST);
    expect([1, 2].map(savedMarks)).toEqual(["?", "?"]);
    expect(openGroup()).toBe("2");
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("could not be saved");
    expect(screen.queryByTestId(DECIDE_MESSAGE_UNDO)).toBeNull();
  });

  it("tells it when the answer got lost and the list shows that it was saved", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    server.loseNext = true;
    await click(DECIDE_KEEP_REST);
    await wait(2000);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "kk"]);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("The 2 groups that were left are kept.");
    await click(DECIDE_MESSAGE_UNDO);
    expect([1, 2].map(savedMarks)).toEqual(["?", "?"]);
  });

  // Two seconds here, and twelve when every group was looked up in the whole list. The clock
  // of the fixture stands still, so this one takes the real one.
  it("answers at once in a long list", async () => {
    const list = Array.from({ length: 7600 }, (_, at) => group(at + 1, 3));
    await show(list);
    let started = vi.getRealSystemTime();
    fireEvent.click(byId(DECIDE_KEEP_REST));
    expect(byId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(vi.getRealSystemTime() - started).toBeLessThan(6000);
    await look();
    started = vi.getRealSystemTime();
    fireEvent.click(byId(DECIDE_MESSAGE_UNDO));
    expect(byId(DECIDE_LEFT)).toHaveTextContent("7600 left to look at");
    expect(vi.getRealSystemTime() - started).toBeLessThan(6000);
  }, 30_000);

  it("is not there for the last group: A keeps that one", async () => {
    await show([sized(1, MB)]);
    expect(screen.queryByTestId(DECIDE_KEEP_REST)).toBeNull();
  });
});
