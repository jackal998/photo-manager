// No group is left in one way of grouping: what the list and "Decide one by one" say then,
// and the button to the next wider way. The real view, list and stores; a small server.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Group } from "@/api/types";
import {
  changeServer,
  group,
  LIST,
  loadList,
  look,
  openGroup,
  press,
  row,
  server,
  setUp,
  tearDown,
  wait,
} from "@/components/decide/viewFixture";
import { DecideView } from "@/components/decide/DecideView";
import { ResultTree } from "@/components/ResultTree";
import { useDecideView } from "@/store/decideView";
import { useOtherWays } from "@/store/otherWays";
import { useAppStore } from "@/store/useAppStore";
import {
  DECIDE_ENTER,
  DECIDE_KEEP_ALL,
  DECIDE_MESSAGE,
  DECIDE_SIMILAR_NOT_COUNTED,
  DECIDE_SUMMARY,
  DECIDE_SUMMARY_GO_ON,
  DECIDE_VIEW,
  MAIN_GO_ON,
  MAIN_GROUP_WIDER,
  MAIN_LIST_EMPTY,
  MAIN_RESULT_TREE,
  MAIN_SIMILAR_NOT_COUNTED,
} from "@/testids";

const STRICT = "look_alikes";
const WIDE = "look_alikes_and_bursts";
const start = useAppStore.getState();
const store = () => useAppStore.getState();

const similar = (n: number, name: string): Group => ({
  ...group(n, [row(`${name}-1.jpg`, { suggestion: "keep" }), row(`${name}-2.jpg`, { suggestion: "keep" })]),
  question: null,
  other_moments: true,
});
const pair = (n: number, handled: boolean) => group(n, 2, handled);
/** Pair 2 with one more photo of the same burst: together they were never decided. */
const burst = group(2, [...group(2).items, row("lone.jpg")]);

let lists: Record<string, Group[]>;
/** The next change gets this answer in place of its own. */
let refusal: Response | null;

function serveGrouping(): void {
  const others = globalThis.fetch;
  vi.stubGlobal("fetch", async (...[input, init]: Parameters<typeof fetch>) => {
    const url = new URL(String(input), "http://localhost");
    if (url.pathname.endsWith("/api/manifest")) {
      // Read again after a change that was not saved.
      const list = { manifest_path: LIST, groups: lists[STRICT], grouping: STRICT };
      return new Response(JSON.stringify(list));
    }
    if (!url.pathname.endsWith("/api/grouping")) return others(input, init);
    if (init?.method === "POST" && refusal !== null) return refusal;
    const way =
      init?.body == null
        ? url.searchParams.get("grouping")!
        : JSON.parse(String(init.body)).grouping;
    const groups = lists[way];
    return new Response(
      JSON.stringify({
        grouping: way,
        groups,
        replaced: Object.values(lists).flatMap((all) =>
          all.flatMap((g) => g.items.map((item) => item.file_path))
        ),
        total_groups: groups.length,
        total_files: groups.reduce((n, g) => n + g.items.length, 0),
      })
    );
  });
}

/** The list in `way`, with nothing else on the page than what the tests are about. */
function load(way: string): void {
  loadList(lists[way]);
  act(() =>
    useAppStore.setState((s) => {
      s.manifest.grouping = way;
    })
  );
}
async function showList(way: string, turnOn: () => void): Promise<void> {
  load(way);
  act(turnOn);
  render(<ResultTree />);
  await wait();
}
async function showView(way: string): Promise<void> {
  load(way);
  render(<DecideView />);
  act(() => useDecideView.getState().open(null));
  await wait();
}
const click = async (testid: string) => {
  fireEvent.click(screen.getByTestId(testid));
  await wait();
};
const text = (testid: string) => screen.getByTestId(testid).textContent;

beforeEach(() => {
  useAppStore.setState(start, true);
  useOtherWays.setState({ ready: {} });
  setUp();
  serveGrouping();
  refusal = null;
  lists = {
    [STRICT]: [pair(1, true), pair(2, true), similar(3, "sea")],
    [WIDE]: [pair(1, true), burst, similar(3, "sea"), similar(4, "sky")],
  };
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(2000);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1000);
});
afterEach(async () => {
  await tearDown();
  vi.restoreAllMocks();
});

describe("the view, when no group is left", () => {
  it("goes on in the wider way: its first group is open, and the message says how", async () => {
    await showView(STRICT);
    expect(text(DECIDE_SIMILAR_NOT_COUNTED)).toContain(
      "1 group of similar photos is not counted here. Nothing has to be done in it."
    );
    expect(text(DECIDE_SUMMARY_GO_ON)).toBe(
      "Go on with look-alikes and bursts: 1 more group to look at"
    );
    await click(DECIDE_SUMMARY_GO_ON);
    expect(store().manifest.grouping).toBe(WIDE);
    expect(openGroup()).toBe("2");
    expect(text(DECIDE_MESSAGE)).toBe(
      "Now grouping look-alikes and bursts. No mark changed.UndoU"
    );
    // The keys of the group work at once.
    expect(screen.getByTestId(DECIDE_VIEW)).toHaveFocus();
  });

  it("Enter alone does nothing there", async () => {
    await showView(STRICT);
    press("Enter");
    await wait();
    expect(store().manifest.grouping).toBe(STRICT);
    expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
  });

  it("has no such button in the widest way, or when a wider one leaves nothing", async () => {
    lists[WIDE] = [pair(1, true), pair(2, true), similar(3, "sea")];
    await showView(WIDE);
    expect(screen.queryByTestId(DECIDE_SUMMARY_GO_ON)).toBeNull();
    expect(text(DECIDE_SIMILAR_NOT_COUNTED)).toContain(
      "1 group of similar photos is not counted here. Nothing has to be done in it."
    );
    act(() => useDecideView.getState().close());
    load(STRICT);
    act(() => useDecideView.getState().open(null));
    await wait();
    expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(screen.queryByTestId(DECIDE_SUMMARY_GO_ON)).toBeNull();
  });

  it("stays on the page and says so when the change was not saved", async () => {
    await showView(STRICT);
    refusal = new Response(JSON.stringify({ detail: "locked" }), { status: 409 });
    await click(DECIDE_SUMMARY_GO_ON);
    expect(store().manifest.grouping).toBe(STRICT);
    expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(text(DECIDE_MESSAGE)).toContain("The grouping could not be changed.");
  });

  it("goes on also when the wider way has to be read first", async () => {
    await showView(STRICT);
    // Something else has changed the list since: what was read ahead no longer fits.
    act(() => useOtherWays.setState({ ready: {} }));
    await act(async () => useDecideView.getState().goOnWith(WIDE));
    await wait();
    expect(openGroup()).toBe("2");
  });
});

/** The two pairs were decided, each with a mark; the wider way puts them in one group of
 *  photos of different moments. The app asks nothing about it. */
const marked = (name: string) => row(name, { user_decision: "delete" });
const joined: Group = {
  ...group(2, [
    row("1-1.jpg", { suggestion: "keep" }),
    marked("1-2.jpg"),
    row("2-1.jpg", { suggestion: "keep" }),
    marked("2-2.jpg"),
  ]),
  question: null,
  other_moments: true,
};
const COMPARE = "Go on with look-alikes and bursts: 2 new groups of similar photos";

describe("a wider way that asks nothing, but brings photos together", () => {
  beforeEach(() => {
    lists = {
      [STRICT]: [
        group(1, [row("1-1.jpg"), marked("1-2.jpg")], true),
        group(2, [row("2-1.jpg"), marked("2-2.jpg")], true),
        similar(3, "sea"),
      ],
      [WIDE]: [{ ...similar(1, "sea") }, joined, similar(3, "sky")],
    };
  });
  const goOn = async () => {
    await showView(STRICT);
    await click(DECIDE_SUMMARY_GO_ON);
    changeServer(lists[WIDE]);
  };

  it("offers it after the work is done, and opens the first group that is new", async () => {
    await showView(STRICT);
    expect(text(DECIDE_SUMMARY)).toContain("You can stop here. If you like, go on:");
    expect(text(DECIDE_SUMMARY)).toContain("choose yourself. The app suggests to keep them all.");
    expect(text(DECIDE_SUMMARY_GO_ON)).toBe(COMPARE);
    await click(DECIDE_SUMMARY_GO_ON);
    expect(store().manifest.grouping).toBe(WIDE);
    expect(openGroup()).toBe("2");
    expect(text(DECIDE_MESSAGE)).toBe(
      "Now grouping look-alikes and bursts. No mark changed. Nothing to do here.UndoU"
    );
    expect(screen.getByTestId(DECIDE_VIEW)).toHaveFocus();
    // The list behind it shows the same groups when the view closes.
    expect(store().resultView).toMatchObject({ similarOnly: true, needsLookOnly: false });
    press("n");
    await wait();
    expect(openGroup()).toBe("3");
    expect(text(DECIDE_MESSAGE)).not.toContain("Now grouping");
  });

  it("Enter in a group with marks keeps them, and A says how many it takes away", async () => {
    await goOn();
    expect(text(DECIDE_ENTER)).toContain("Done, as marked");
    expect(text(DECIDE_KEEP_ALL)).toContain("Keep all, unmark 2");
    await look();
    press("Enter");
    await wait();
    const { decided } = server;
    expect(decided).toHaveLength(1);
    const marks = store()
      .manifest.groups.flatMap((g) => g.items)
      .filter((item) => item.user_decision === "delete")
      .map((item) => item.basename);
    expect(marks).toEqual(["1-2.jpg", "2-2.jpg"]);
  });

  it("the Enter button says what it does once the choice is changed", async () => {
    await goOn();
    await look();
    press("3"); // The kept files come first.
    await wait();
    expect(text(DECIDE_ENTER)).toContain("Keep 3 files, mark 1 for delete");
  });

  it("a group without marks is kept as a whole", async () => {
    await goOn();
    press("n");
    await wait();
    expect(text(DECIDE_ENTER)).toContain("Keep all 2");
    expect(text(DECIDE_KEEP_ALL)).toContain("Keep all 2");
  });

  it("Undo goes back to the page, also from a later group", async () => {
    await goOn();
    press("n");
    press("u");
    await wait();
    expect(store().manifest.grouping).toBe(STRICT);
    expect(text(DECIDE_SUMMARY_GO_ON)).toBe(COMPARE);
    expect(store().resultView.similarOnly).toBe(false);
  });

  it("Undo goes back also when the last group was decided just before", async () => {
    lists[STRICT][1] = { ...lists[STRICT][1], handled: false };
    await showView(STRICT);
    await look();
    press("Enter");
    await wait();
    await click(DECIDE_SUMMARY_GO_ON);
    expect(openGroup()).toBe("2");
    press("u");
    await wait();
    expect(store().manifest.grouping).toBe(STRICT);
    expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
  });

  it("Undo after a decision takes that decision back, and not the way", async () => {
    await goOn();
    press("n");
    await look();
    press("Enter");
    await wait();
    press("u");
    await wait();
    expect(store().manifest.grouping).toBe(WIDE);
    expect(openGroup()).toBe("3");
  });

  it("Undo twice after a decision does not change the way", async () => {
    await goOn();
    for (const number of ["2", "3"]) {
      expect(openGroup()).toBe(number);
      await look();
      press("Enter");
      await wait();
    }
    press("u");
    await wait();
    press("u");
    await wait();
    expect(store().manifest.grouping).toBe(WIDE);
  });

  it("closing the view forgets where it came from", async () => {
    await goOn();
    press("Escape");
    await wait();
    act(() => useDecideView.getState().open(2, "similar"));
    await wait();
    press("u");
    await wait();
    expect(store().manifest.grouping).toBe(WIDE);
    expect(openGroup()).toBe("2");
  });

  it("does not open again when the view was closed while the change was on its way", async () => {
    await showView(STRICT);
    act(() => useOtherWays.setState({ ready: {} }));
    await act(async () => {
      const going = useDecideView.getState().goOnWith(WIDE);
      useDecideView.getState().close();
      await going;
    });
    await wait();
    expect(store().manifest.grouping).toBe(WIDE);
    expect(screen.queryByTestId(DECIDE_VIEW)).toBeNull();
  });

  it("does not say that nothing is to do when a copy is not marked yet", async () => {
    lists[WIDE] = lists[WIDE].map((g) =>
      g === joined ? { ...g, items: [...g.items, row("copy.jpg", { suggestion: "delete" })] } : g
    );
    await showView(STRICT);
    expect(text(DECIDE_SUMMARY)).toContain("You can stop here.");
    expect(text(DECIDE_SUMMARY)).not.toContain("suggests to keep them all");
    await click(DECIDE_SUMMARY_GO_ON);
    expect(text(DECIDE_MESSAGE)).toBe("Now grouping look-alikes and bursts. No mark changed.UndoU");
  });

  it("a change that was not saved leads back to the page", async () => {
    await showView(STRICT);
    refusal = new Response(JSON.stringify({ detail: "locked" }), { status: 409 });
    await click(DECIDE_SUMMARY_GO_ON);
    expect(store().manifest.grouping).toBe(STRICT);
    expect(screen.getByTestId(DECIDE_SUMMARY)).toBeInTheDocument();
    expect(text(DECIDE_MESSAGE)).toContain("The grouping could not be changed.");
    expect(store().resultView.similarOnly).toBe(false);
  });

  it("opens the view from the list, and Undo closes it again", async () => {
    await showList(STRICT, () => store().setNeedsLookOnly(true));
    render(<DecideView />);
    expect(text(MAIN_GO_ON)).toBe(COMPARE);
    await click(MAIN_GO_ON);
    expect(openGroup()).toBe("2");
    press("u");
    await wait();
    expect(screen.queryByTestId(DECIDE_VIEW)).toBeNull();
    expect(store().manifest.grouping).toBe(STRICT);
    expect(store().resultView.needsLookOnly).toBe(true);
    expect(text(MAIN_GO_ON)).toBe(COMPARE);
  });

  it("offers nothing when the wider way has the same groups", async () => {
    lists[WIDE] = lists[STRICT];
    await showView(STRICT);
    expect(screen.queryByTestId(DECIDE_SUMMARY_GO_ON)).toBeNull();
    expect(text(DECIDE_SUMMARY)).not.toContain("You can stop here");
  });
});

describe("the empty list", () => {
  it("Needs your look: goes on in the wider way, at its first group", async () => {
    await showList(STRICT, () => store().setNeedsLookOnly(true));
    expect(text(MAIN_LIST_EMPTY)).toContain("No group is left to look at.");
    expect(text(MAIN_SIMILAR_NOT_COUNTED)).toContain("1 group of similar photos");
    await click(MAIN_GO_ON);
    expect(store().manifest).toMatchObject({ grouping: WIDE, path: LIST });
    expect(screen.queryByTestId(MAIN_LIST_EMPTY)).toBeNull();
    expect(store().preview.selectedGroupId ?? store().preview.selectedFilePath).not.toBeNull();
    expect(screen.getByTestId(MAIN_RESULT_TREE)).toContainElement(
      document.activeElement as HTMLElement
    );
  });

  it("Similar photos: says how many a wider way has, and groups that way", async () => {
    lists[STRICT] = [pair(1, true), pair(2, true)];
    await showList(STRICT, () => store().setSimilarOnly(true));
    expect(text(MAIN_LIST_EMPTY)).toContain(
      "No similar photos in this grouping. With look-alikes and bursts there are 2 groups."
    );
    await click(MAIN_GROUP_WIDER);
    expect(store().manifest.grouping).toBe(WIDE);
    expect(screen.queryByTestId(MAIN_LIST_EMPTY)).toBeNull();
  });

  it("Similar photos: only the sentence when no wider way has any", async () => {
    lists[WIDE] = [pair(1, true), burst];
    lists[STRICT] = [pair(1, true), pair(2, true)];
    await showList(STRICT, () => store().setSimilarOnly(true));
    expect(text(MAIN_LIST_EMPTY)).toBe("No similar photos in this grouping.");
  });
});
