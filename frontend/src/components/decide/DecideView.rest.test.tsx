// The groups that free the most come first, and the ones that are left can all be kept in
// one step when they are not worth a look.

import { cpuUsage } from "node:process";
import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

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
import { useAppStore } from "@/store/useAppStore";
import {
  broken,
  changeServer,
  group,
  look,
  openGroup,
  press,
  readAgain,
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

describe("the largest first, with marks from before", () => {
  // Such a group counts for more once it is decided, and moved up in the order.
  it("goes on with a smaller one, and not back to one that was passed over", async () => {
    const third = group(3, 4);
    third.items.forEach((item) => (item.file_size_bytes = 3 * MB));
    third.items[3].user_decision = "delete";
    await show([sized(1, 8 * MB), sized(2, 7 * MB), third, sized(4, MB)]);
    press("n");
    await look();
    press("n");
    await look();
    expect(openGroup()).toBe("3");
    press("a");
    await look();
    expect(openGroup()).toBe("4");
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
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("2 groups left as they are.");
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
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("2 groups left as they are.");
    expect(openGroup()).toBe("2");
  });

  // A review found it: what this window showed was written over the list file.
  it("changes no mark that another window has changed, and neither does its Undo", async () => {
    const list = [sized(1, 5 * MB, [1]), sized(2, MB)];
    await show(list);
    const [cleared, marked] = [sized(1, 5 * MB), sized(2, MB, [0])];
    changeServer([cleared, marked]);
    const marks = () => ["1-1", "1-2", "2-1", "2-2"].map((name) => savedRow(`${name}.jpg`).user_decision);
    await click(DECIDE_KEEP_REST);
    expect(marks()).toEqual(["", "", "delete", ""]);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "dk"]);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Still marked for delete: 1 file.");
    await click(DECIDE_MESSAGE_UNDO);
    expect(marks()).toEqual(["", "", "delete", ""]);
    expect([1, 2].map(savedMarks)).toEqual(["?", "?"]);
  });

  it("does not mark a file again whose mark was taken away while nobody could read the list", async () => {
    await show([sized(1, 5 * MB, [1]), sized(2, MB)]);
    server.loseNext = true;
    server.isUnreadable = true;
    void useAppStore.getState().setDecisions(["/p/1-2.jpg"], "");
    await wait(2000);
    changeServer([sized(1, 5 * MB), sized(2, MB)]);
    server.isUnreadable = false;
    await click(DECIDE_KEEP_REST);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "kk"]);
  });

  it("leaves a group alone in which another window has marked every file, and says why", async () => {
    await show([sized(1, 5 * MB), sized(2, MB)]);
    changeServer([sized(1, 5 * MB), sized(2, MB, [0, 1])]);
    await click(DECIDE_KEEP_REST);
    await wait(100);
    expect([1, 2].map(savedMarks)).toEqual(["?", "?"]);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("The list has changed meanwhile, so nothing was saved.");
    await click(DECIDE_KEEP_REST);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "?"]);
  });

  it("does not say that no group is left while nobody knows whether it was saved", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    server.loseNext = true;
    server.isUnreadable = true;
    await click(DECIDE_KEEP_REST);
    await wait(2000);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("It is not known whether the groups that were left were saved.");
    expect(openGroup()).toBe("2");
    server.isUnreadable = false;
    await readAgain();
    await wait(2000);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("2 groups left as they are.");
    expect(byId(DECIDE_SUMMARY)).toBeInTheDocument();
  });

  it("tells it when its Undo could not be saved", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    await click(DECIDE_KEEP_REST);
    server.refuseNext = broken();
    await click(DECIDE_MESSAGE_UNDO);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "kk"]);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Your last decision could not be undone. It still holds.");
  });

  // "Keep" would promise that none of them is deleted.
  it("says before and after how many files are marked for delete and stay so", async () => {
    await show([sized(1, 5 * MB, [1]), group(2, 4), sized(3, MB, [0, 1])]);
    expect(byId(DECIDE_KEEP_REST).title).toContain("Still marked for delete: 1 file.");
    expect(byId(DECIDE_KEEP_REST)).not.toHaveTextContent(/keep/i);
    await click(DECIDE_KEEP_REST);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("2 groups left as they are. Still marked for delete: 1 file.");
  });

  it("says nothing about marks when there are none", async () => {
    await show([sized(1, MB), sized(2, MB)]);
    expect(byId(DECIDE_KEEP_REST).title).not.toContain("Still marked");
    await click(DECIDE_KEEP_REST);
    expect(byId(DECIDE_MESSAGE)).not.toHaveTextContent("marked");
  });

  it("is not there when every file of all groups left is marked", async () => {
    await show([sized(1, MB, [0, 1]), sized(2, MB, [0, 1])]);
    expect(screen.queryByTestId(DECIDE_KEEP_REST)).toBeNull();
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

  it("goes back to the largest also when a group with every file marked was opened", async () => {
    await show([sized(1, MB), sized(2, 5 * MB), sized(3, 100, [0, 1])]);
    server.gates = [];
    server.refuseNext = broken();
    await click(DECIDE_KEEP_REST);
    expect(openGroup()).toBe("3");
    server.gates.shift()!();
    server.gates = null;
    await look();
    expect(openGroup()).toBe("2");
  });

  it("shows every mark as it was while the answer is on its way", async () => {
    await show([sized(1, MB, [1]), sized(2, 5 * MB)]);
    server.gates = [];
    await click(DECIDE_KEEP_REST);
    const rows = useAppStore.getState().manifest.groups.flatMap(({ items }) => items);
    expect(rows.map((row) => row.user_decision)).toEqual(["", "delete", "", ""]);
  });

  it("does not take away that a mark of before could not be saved", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    server.loseNext = true;
    server.isUnreadable = true;
    void useAppStore.getState().setDecisions(["/p/1-2.jpg"], "delete");
    await wait(2000);
    changeServer([sized(1, MB), sized(2, 5 * MB)]);
    server.isUnreadable = false;
    await click(DECIDE_KEEP_REST);
    expect(savedRow("1-2.jpg").user_decision).toBe("");
    expect(JSON.stringify(useAppStore.getState().manifest.error)).toContain("not saved");
  });

  it("counts files, not groups, when the list says that it is not known", async () => {
    await show([sized(1, MB), sized(2, 5 * MB), sized(3, MB)]);
    server.loseNext = true;
    server.isUnreadable = true;
    await click(DECIDE_KEEP_REST);
    await wait(2000);
    expect(JSON.stringify(useAppStore.getState().manifest.error)).toContain("6");
  });

  it("tells it when the answer got lost and the list shows that it was saved", async () => {
    await show([sized(1, MB), sized(2, 5 * MB)]);
    server.loseNext = true;
    await click(DECIDE_KEEP_REST);
    await wait(2000);
    expect([1, 2].map(savedMarks)).toEqual(["kk", "kk"]);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("2 groups left as they are.");
    await click(DECIDE_MESSAGE_UNDO);
    expect([1, 2].map(savedMarks)).toEqual(["?", "?"]);
  });

  // Two seconds here, and twelve when every group was looked up in the whole list. Counted is the work of
  // this process and not the clock, which runs on while the tests beside it have the processor.
  it("answers at once in a long list", async () => {
    const list = Array.from({ length: 7600 }, (_, at) => group(at + 1, 3));
    await show(list);
    const workSince = (start: ReturnType<typeof cpuUsage>) => cpuUsage(start).user / 1000;
    let started = cpuUsage();
    fireEvent.click(byId(DECIDE_KEEP_REST));
    expect(byId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(workSince(started)).toBeLessThan(6000);
    await look();
    started = cpuUsage();
    fireEvent.click(byId(DECIDE_MESSAGE_UNDO));
    expect(byId(DECIDE_LEFT)).toHaveTextContent("7600 left to look at");
    expect(workSince(started)).toBeLessThan(6000);
  }, 30_000);

  it("is not there for the last group: A keeps that one", async () => {
    await show([sized(1, MB)]);
    expect(screen.queryByTestId(DECIDE_KEEP_REST)).toBeNull();
  });
});
