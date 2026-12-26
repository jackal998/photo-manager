// "Similar photos": the groups in which nothing has to be done have a list of their own,
// are not counted as work, and are kept without losing a mark unseen.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { FileRow, Group } from "@/api/types";
import { ResultTree } from "@/components/ResultTree";
import { StatusBar } from "@/components/StatusBar";
import { Toast } from "@/components/Toast";
import {
  group,
  look,
  openGroup,
  press,
  row,
  savedGroup,
  savedMarks,
  server,
  setUp,
  show,
  tearDown,
  wait,
} from "@/components/decide/viewFixture";
import { SimilarNote } from "@/components/result/SimilarNote";
import { countLook, groupLook } from "@/lib/needsLook";
import { filterGroups } from "@/lib/rowFilter";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  DECIDE_LEFT,
  DECIDE_MESSAGE,
  DECIDE_SUMMARY,
  groupDoneTestid,
  groupKeepBestTestid,
  groupSimilarTestid,
  groupUnmarkTestid,
  MAIN_RESULT_TREE,
  MAIN_SIMILAR_NOTE,
  MAIN_STATUS_DECIDE,
  MAIN_STATUS_HANDLED,
  MAIN_STATUS_NEEDS_LOOK,
  MAIN_STATUS_SIMILAR,
} from "@/testids";
import { GroupRow } from "./GroupRow";

const shot = (path: string, taken: string, over: Partial<FileRow> = {}) =>
  row(path, { suggestion: "keep", confidence_level: "medium", shot_date: taken, ...over });

/** Two photos of different moments: the scan was not sure, and nothing is open. */
const similar = (n: number, over: Partial<FileRow> = {}): Group => ({
  ...group(n, [
    shot(`/p/${n}a.jpg`, "2026-04-01T10:15:02"),
    shot(`/p/${n}b.jpg`, "2026-04-01T10:15:41", over),
  ]),
  question: null,
  other_moments: true,
});
const open = (n: number): Group => ({ ...group(n), question: "medium", other_moments: false });

beforeEach(async () => {
  setUp();
  act(() => useAppStore.getState().setSimilarOnly(false));
});
afterEach(tearDown);

describe("which switch a group is under", () => {
  it("asks only for what the server says is open", () => {
    expect(groupLook(similar(1), "high")).toBe("similar");
    expect(groupLook(open(2), "high")).toBe("left");
    // The user lets the app decide that level alone.
    expect(groupLook({ ...open(2), question: "medium" }, "medium")).toBe("none");
    expect(groupLook({ ...similar(1), handled: true }, "high")).toBe("handled");
  });

  it("does not call a group similar that the user only leaves to the app", () => {
    const undated = { ...similar(1), question: "medium" as const };
    expect(groupLook(undated, "high")).toBe("left");
    expect(groupLook(undated, "medium")).toBe("none");
  });

  it("does not ask any more when the window took the unsure file out", () => {
    const sure = { ...open(1), items: [row("/p/1a.jpg", { confidence_level: null })] };
    expect(groupLook(sure, "high")).toBe("none");
  });

  it("counts every group once, and never adds similar photos to the work", () => {
    const groups = [open(1), similar(2), similar(3), { ...open(4), handled: true }];
    expect(countLook(groups, "high")).toEqual({ left: 1, handled: 1, similar: 2, none: 0 });
    const under = (what: "left" | "handled" | "similar") =>
      filterGroups(groups, "", { show: what, below: "high" }).map((g) => g.group_number);
    expect([under("left"), under("similar"), under("handled")]).toEqual([[1], [2, 3], [4]]);
  });
});

it("one switch at a time, with the line that says there is nothing to do", async () => {
  await show([open(1), similar(2)]);
  act(() => useDecideView.getState().close());
  render(
    <>
      <SimilarNote />
      <StatusBar statusText="" />
    </>
  );
  expect(screen.queryByTestId(MAIN_SIMILAR_NOTE)).toBeNull();
  fireEvent.click(screen.getByTestId(MAIN_STATUS_NEEDS_LOOK));
  fireEvent.click(screen.getByTestId(MAIN_STATUS_SIMILAR));
  const isOn = (id: string) => screen.getByTestId(id).getAttribute("aria-pressed");
  expect([MAIN_STATUS_NEEDS_LOOK, MAIN_STATUS_HANDLED, MAIN_STATUS_SIMILAR].map(isOn)).toEqual([
    "false",
    "false",
    "true",
  ]);
  expect(screen.getByTestId(MAIN_SIMILAR_NOTE).textContent).toContain("Nothing to do here");
  fireEvent.click(screen.getByTestId(MAIN_STATUS_HANDLED));
  expect(screen.queryByTestId(MAIN_SIMILAR_NOTE)).toBeNull();
  // The button follows the switch that is on.
  fireEvent.click(screen.getByTestId(MAIN_STATUS_SIMILAR));
  fireEvent.click(screen.getByTestId(MAIN_STATUS_DECIDE));
  expect(openGroup()).toBe("2");
});

it("says so when a sure copy is not marked yet", async () => {
  const copy = shot("/p/2c.jpg", "2026-04-01T10:15:02", { suggestion: "delete", confidence_level: "high" });
  await show([open(1), { ...similar(2), items: [...similar(2).items, copy] }]);
  act(() => useDecideView.getState().close());
  act(() => useAppStore.getState().setSimilarOnly(true));
  render(<SimilarNote />);
  expect(screen.getByTestId(MAIN_SIMILAR_NOTE).textContent).toContain("copy not marked yet: 1");
  act(() => useDecideView.getState().open(2, "similar"));
  await look();
  expect(screen.getByTestId(DECIDE_MESSAGE).textContent).not.toContain("Nothing has to be done");
});

it("Keep all on similar photos without a mark can be undone too", async () => {
  await show([open(1), similar(2)]);
  act(() => useDecideView.getState().close());
  render(<Toast />);
  await act(() => useAppStore.getState().keepAsMarked(2));
  await wait();
  expect(savedGroup(2).handled).toBe(true);
  expect(document.body.textContent).toContain("Group 2: all 2 files kept, none marked.");
  await act(async () => void (await useAppStore.getState().undoGroupDecision()));
  await wait();
  expect(savedGroup(2).handled).toBe(false);
});

describe("the header", () => {
  const header = (items: FileRow[]) =>
    render(
      <GroupRow
        groupNumber={3}
        memberCount={items.length}
        items={items}
        expanded
        onToggle={() => undefined}
        onKeepBest={() => undefined}
        onDone={() => undefined}
        onUnmark={() => undefined}
        isSimilar
      />
    );
  const has = (testid: string) => screen.queryByTestId(testid) !== null;

  it("says when the photos were taken and offers no Keep best", () => {
    header(similar(3).items);
    expect(screen.getByTestId(groupSimilarTestid("3"))).toBeInTheDocument();
    expect(screen.getByText("10:15:02 to 10:15:41")).toBeInTheDocument();
    expect(has(groupKeepBestTestid("3"))).toBe(false);
    expect(screen.getByTestId(groupDoneTestid("3")).textContent).toBe("Keep all");
    expect(has(groupUnmarkTestid("3"))).toBe(false);
  });

  it("gives the date when the days differ", () => {
    header([shot("/p/a.jpg", "2026-04-02T09:00:00"), shot("/p/b.jpg", "2026-04-01T10:15:02")]);
    expect(screen.getByText("2026-04-01 10:15:02 to 2026-04-02 09:00:00")).toBeInTheDocument();
  });

  it("never clears a mark without saying it", () => {
    header(similar(3, { user_decision: "delete" }).items);
    expect(screen.getByTestId(groupDoneTestid("3")).textContent).toBe("Done, as marked");
    expect(screen.getByTestId(groupUnmarkTestid("3")).textContent).toBe("Keep all, unmark 1");
  });

  it("offers Keep best again for a copy that nobody has marked", () => {
    const copy = shot("/p/c.jpg", "2026-04-01T10:15:02", { suggestion: "delete" });
    header([...similar(3).items, copy]);
    expect(has(groupKeepBestTestid("3"))).toBe(true);
  });
});

it("Keep all, unmark: the marks go, the group is handled, and Undo brings both back", async () => {
  await show([similar(1, { user_decision: "delete" }), open(2)]);
  act(() => useDecideView.getState().close());
  render(<Toast />);
  await act(() => useAppStore.getState().keepAllUnmarked(1));
  await wait();
  expect(savedMarks(1)).toBe("kk");
  expect(savedGroup(1).handled).toBe(true);
  expect(document.body.textContent).toContain("Group 1: all 2 files kept, 1 mark taken back.");
  await act(async () => void (await useAppStore.getState().undoGroupDecision()));
  await wait();
  expect(savedGroup(1).items.map((item) => item.user_decision)).toEqual(["", "delete"]);
  expect(savedGroup(1).handled).toBe(false);
});

describe("decide one by one", () => {
  const byId = (testid: string) => screen.getByTestId(testid).textContent;

  it("leaves similar photos out, and does not count them as left", async () => {
    await show([similar(1), open(2), similar(3)]);
    expect(openGroup()).toBe("2");
    expect(byId(DECIDE_LEFT)).toBe("1 left to look at");
    press("n");
    await wait();
    expect(openGroup()).toBe("2");
    press("Enter");
    await wait();
    expect(byId(DECIDE_SUMMARY)).toContain("No group is left to look at");
  });

  it("goes through them when they are opened on purpose, and marks nothing", async () => {
    await show([open(1), similar(2), similar(3)]);
    act(() => useDecideView.getState().close());
    act(() => useDecideView.getState().open(3, "similar"));
    await look();
    expect(openGroup()).toBe("3");
    expect(byId(DECIDE_MESSAGE)).toContain("Nothing has to be done here");
    expect(byId(DECIDE_LEFT)).toBe("Similar photos: 2 left");
    press("a");
    await wait();
    expect(openGroup()).toBe("2");
    await look();
    press("a");
    await wait();
    expect(byId(DECIDE_SUMMARY)).toContain("No group of similar photos is left");
    expect(server.decided).toHaveLength(2);
    expect([savedMarks(2), savedMarks(3)]).toEqual(["kk", "kk"]);
  });

  it("U takes back the group on the message, not one from the round before", async () => {
    await show([open(1), similar(2), similar(3)]);
    press("Enter");
    await wait();
    const first = savedMarks(1);
    act(() => useDecideView.getState().close());
    act(() => useDecideView.getState().open(3, "similar"));
    await look();
    press("a");
    await wait();
    expect(byId(DECIDE_MESSAGE)).toContain("Group 3");
    press("u");
    await wait();
    expect(savedGroup(3).handled).toBe(false);
    expect(savedGroup(1).handled).toBe(true);
    expect(savedMarks(1)).toBe(first);
  });

  it("P does not lead from similar photos back into the other round", async () => {
    await show([open(1), similar(2)]);
    act(() => useDecideView.getState().close());
    act(() => useDecideView.getState().open(2, "similar"));
    await look();
    press("p");
    await wait();
    expect(openGroup()).toBe("2");
  });

  it("Enter on a header of similar photos opens that group", async () => {
    await show([open(1), similar(2)]);
    act(() => useDecideView.getState().close());
    render(<ResultTree />);
    act(() => useAppStore.getState().setSimilarOnly(true));
    const tree = screen.getByTestId(MAIN_RESULT_TREE);
    fireEvent.keyDown(tree, { key: "ArrowDown" });
    fireEvent.keyDown(tree, { key: "Enter" });
    await wait();
    expect(openGroup()).toBe("2");
    expect(byId(DECIDE_LEFT)).toBe("Similar photos: 1 left");
  });
});
