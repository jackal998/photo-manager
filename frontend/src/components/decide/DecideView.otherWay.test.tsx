// The way of grouping was changed after a decision: what the view says about the decision
// then, and where its Undo leads. The real view and stores, and a server that groups its
// list in both ways.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { Toast } from "@/components/Toast";
import { DecideManyView } from "@/components/decideMany/DecideManyView";
import { useDecideMany } from "@/store/decideMany";
import { useDecideView } from "@/store/decideView";
import { useOtherWays } from "@/store/otherWays";
import { useAppStore } from "@/store/useAppStore";
import { FakeReviewServer, SavedList, type SavedRow, type Trouble } from "@/test/fakeReviewServer";
import {
  DECIDE_MESSAGE,
  DECIDE_MESSAGE_UNDO,
  DECIDE_SUMMARY,
  DECIDE_SUMMARY_GO_ON,
  DECIDE_UNDO,
  MAIN_TOAST,
} from "@/testids";
import { DecideView } from "./DecideView";
import { LIST, look, openGroup, press, setUp, tearDown, wait } from "./viewFixture";

const WIDE = "look_alikes_and_bursts";
const STRICT = "look_alikes";
const start = useAppStore.getState();
const store = () => useAppStore.getState();

const file = (path: string, group: string, part?: string): SavedRow => ({
  path: `/${path}`,
  group,
  part,
  decision: "",
  locked: false,
  suggestion: path.endsWith("2") ? "delete" : "keep",
  outcome: "",
});
const BURST = [
  file("b1", "burst", "b"),
  file("b2", "burst", "b"),
  file("c1", "burst", "c"),
  file("c2", "burst", "c"),
];

let server: FakeReviewServer;
let list: SavedList;

/** Everything that is on its way arrives. */
async function go(...troubles: Trouble[]): Promise<void> {
  await wait();
  while (server.travelling.length > 0) {
    act(() => server.travelling[0].step(troubles.shift() ?? null));
    await wait();
  }
}
async function openList(way: string, rows: SavedRow[]): Promise<void> {
  list = new SavedList(rows.map((row) => ({ ...row })), way);
  server = new FakeReviewServer(new Map([[LIST, list]]));
  const others = globalThis.fetch;
  vi.stubGlobal("fetch", (...[input, init]: Parameters<typeof fetch>) =>
    String(input).includes("/api/i18n") ? others(input, init) : server.fetch(input, init)
  );
  void store().loadManifest(LIST);
  await go();
  render(
    <>
      <DecideView />
      <DecideManyView />
      <Toast />
    </>
  );
}
const openView = async () => {
  act(() => useDecideView.getState().open(null));
  await look();
};
const enter = async () => {
  press("Enter");
  await go();
};
/** In the list, with the button of the strip. */
const changeInList = async (way: typeof WIDE | typeof STRICT) => {
  act(() => useDecideView.getState().close());
  void act(() => void store().changeGrouping(way));
  await go();
};
const undo = async (...troubles: Trouble[]) => {
  press("u");
  await go(...troubles);
};
const message = () => screen.getByTestId(DECIDE_MESSAGE).textContent;
const marks = () => list.rows.filter((row) => row.decision === "delete").map((row) => row.path);
const answered = (way: string) => list.view(way).map((group) => group.handled);

beforeEach(() => {
  useAppStore.setState(start, true);
  useOtherWays.setState({ ready: {} });
  setUp();
});
afterEach(async () => {
  await go();
  await tearDown();
});

const LAST = "Your last decision: 1 of 2 files marked for delete.";
const DONE = "Undone. The files of your last decision are as they were before.";

it("from a pair to the burst around it: the message names no group, Undo opens the burst", async () => {
  await openList(STRICT, [file("a1", "a"), file("a2", "a"), ...BURST]);
  await openView();
  await enter(); // a
  await look();
  await enter(); // b
  expect(message()).toContain("Group 2: 1 file kept, 1 marked for delete.");
  await changeInList(WIDE);
  await openView();
  expect(message()).toBe(`${LAST}UndoU`);
  await undo();
  expect(message()).toBe(DONE);
  expect(openGroup()).toBe("2");
  expect(marks()).toEqual(["/a2"]);
  expect(answered(STRICT)).toEqual([true, false, false]);
});

it("from the burst to its pairs: Undo opens the pair whose marks it changes", async () => {
  await openList(WIDE, [...BURST, file("z1", "z"), file("z2", "z")]);
  await openView();
  press("3"); // b2 stays, so only c2 is marked
  await wait();
  await enter();
  const [gone] = marks();
  expect(marks()).toHaveLength(1);
  await changeInList(STRICT);
  await openView();
  expect(message()).toContain("Your last decision: 1 of 4 files marked for delete.");
  await undo();
  expect(message()).toBe(DONE);
  const open = store().manifest.groups.find((group) => String(group.group_number) === openGroup());
  expect(open?.items.map((row) => row.file_path)).toContain(gone);
  expect(marks()).toEqual([]);
  expect(answered(STRICT)).toEqual([false, false, false]);
});

it("a group that is there in both ways keeps its name, also with another number", async () => {
  await openList(WIDE, [...BURST, file("z1", "z"), file("z2", "z")]);
  act(() => useDecideView.getState().open(2));
  await look();
  await enter();
  await changeInList(STRICT);
  await openView();
  expect(message()).toContain("Group 3: 1 file kept, 1 marked for delete.");
  await undo();
  expect(message()).toBe("Undone. Group 3 is open again, as it was.");
  expect(openGroup()).toBe("3");
});

it("files that are in no group now: Undo is told, and the view stays where it is", async () => {
  await openList(WIDE, [file("p2", "p", "one"), file("q1", "p", "two"), file("z1", "z"), file("z2", "z")]);
  await openView();
  await enter();
  expect(marks()).toEqual(["/p2"]);
  await changeInList(STRICT);
  await openView();
  expect(openGroup()).toBe("1");
  await undo("refused");
  expect(message()).toContain("Your last decision could not be undone. It still holds.");
  expect(marks()).toEqual(["/p2"]);
  await undo();
  expect(message()).toBe(DONE);
  expect(openGroup()).toBe("1");
  expect(marks()).toEqual([]);
  expect(answered(WIDE)).toEqual([false, false]);
});

it("after 'Go on' the first Undo leads back, and the next one takes the decision back", async () => {
  await openList(STRICT, [file("a1", "a"), file("a2", "a"), file("p1", "p", "one"), file("q1", "p", "two")]);
  await openView();
  await enter();
  expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
  fireEvent.click(screen.getByTestId(DECIDE_SUMMARY_GO_ON));
  await go();
  expect(store().manifest.grouping).toBe(WIDE);
  await undo();
  expect(store().manifest.grouping).toBe(STRICT);
  expect(message()).toBe(`${LAST}UndoU`);
  fireEvent.click(screen.getByTestId(DECIDE_MESSAGE_UNDO));
  await go();
  expect(marks()).toEqual([]);
  expect(openGroup()).toBe("1");
  expect(message()).toBe("Undone. Group 1 is open again, as it was.");
  expect(screen.getByTestId(DECIDE_UNDO)).toBeDisabled();
});

it("a page of groups: its Undo is offered in the other way too, and says what is true there", async () => {
  await openList(STRICT, [file("a1", "a"), file("a2", "a"), ...BURST]);
  void act(
    () =>
      void store().decidePage(
        LIST,
        ["a", "b", "c"].map((name) => ({
          filePaths: [`/${name}1`, `/${name}2`],
          deletePaths: [`/${name}2`],
          lockPaths: [`/${name}1`],
        }))
      )
  );
  act(() =>
    useDecideMany.setState(({ session }) => ({
      session: {
        ...session,
        listPath: LIST,
        pages: [{ id: 1, groups: ["/a1", "/b1", "/c1"], done: null }],
        last: { page: 1, cursor: "/a1", decision: store().groupDecision!.id },
      },
    }))
  );
  await go();
  expect(marks()).toEqual(["/a2", "/b2", "/c2"]);
  await changeInList(WIDE);
  act(() => useDecideMany.getState().open());
  await wait();
  await undo();
  expect(message()).toBe(DONE);
  expect(marks()).toEqual([]);
  expect(list.rows.some((row) => row.locked)).toBe(false);
  expect(answered(STRICT)).toEqual([false, false, false]);
});

it("a pair that is kept again after another window changed the way gets no mark back", async () => {
  await openList(
    WIDE,
    BURST.map((row) => ({ ...row, decision: row.path.endsWith("2") ? "delete" : "" }))
  );
  await openView();
  press("a");
  await go();
  expect(marks()).toEqual([]);
  act(() => useDecideView.getState().close());
  list.way = STRICT;
  void act(() => void store().readSuggestions());
  await go();
  act(() => useDecideView.getState().open(1));
  await look();
  press("a"); // b1 and b2 are kept already: nothing is sent, and the user has said it again
  await go();
  await undo();
  expect(marks()).toEqual(["/c2"]);
});

/** The whole message in the list, without its buttons. */
const inList = () =>
  screen.getByTestId(MAIN_TOAST).textContent?.replace(/·Undo/g, "|").replace(/\|$/, "");
const pressed = async (action: () => unknown) => {
  void act(() => void action());
  await go();
};
const MARKED = BURST.map((row) =>
  row.path.endsWith("2") ? { ...row, decision: "delete" as const } : row
);

it("the change of grouping counts the marks again after the Undo of Keep best", async () => {
  await openList(WIDE, BURST);
  await pressed(() => store().keepBest(1, { askAboutLocks: false }));
  await changeInList(STRICT);
  expect(inList()).toBe(
    "Your last decision: 2 of 4 files marked for delete.|" +
      "Now grouping look-alikes. No mark changed: still 2 files to delete."
  );
  await pressed(() => store().undoGroupDecision());
  expect(inList()).toBe("Now grouping look-alikes. No file is marked for delete.");
});

it("and after the Undo of Keep all, also a marked file that is in no group now", async () => {
  await openList(WIDE, [...MARKED, { ...file("x2", "burst", "x"), decision: "delete" }]);
  await pressed(() => store().keepAllUnmarked(1));
  await changeInList(STRICT);
  await pressed(() => store().undoGroupDecision());
  expect(inList()).toBe("Now grouping look-alikes. 3 files to delete, 1 not in this list.");
});

it("and when the change was taken back before", async () => {
  await openList(WIDE, MARKED.slice(0, 3));
  await pressed(() => store().keepAllUnmarked(1));
  await changeInList(STRICT);
  await pressed(() => store().changeGrouping(WIDE, true));
  await pressed(() => store().undoGroupDecision());
  expect(inList()).toBe("Now grouping look-alikes and bursts. 1 file to delete.");
});

it("and after the Undo of a toolbar mark", async () => {
  await openList(WIDE, BURST);
  act(() => store().setSelection(["/b2", "/c2"]));
  await pressed(() => store().applyBulkDecision("delete"));
  await changeInList(STRICT);
  await pressed(() => store().undoBulk());
  expect(inList()).toBe("Now grouping look-alikes. No file is marked for delete.");
});
