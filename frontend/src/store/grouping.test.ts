// Another way of grouping on the screen. What the window shows has to be what the list
// file holds in that way, however the answers come; and no mark may get lost on the way.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Group } from "../api/types";
import { FakeReviewServer, SavedList, type SavedRow, type Trouble } from "../test/fakeReviewServer";
import { useOtherWays } from "./otherWays";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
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

let server: FakeReviewServer;
let list: SavedList;

const read = (groups: readonly Group[]) =>
  groups.map(
    (g) =>
      `${g.group_number}${g.handled ? " handled" : ""}: ` +
      g.items
        .map((r) => `${r.file_path.slice(1)}${r.is_locked ? "L" : ""}${r.user_decision && "!"}${r.suggestion?.[0] ?? "?"}`)
        .join(" ")
  );
// A file in no group whose mark was cleared here counts nowhere (lib/listState.ts).
const shown = () =>
  read(
    store().manifest.groups.filter((g) => g.group_number > 0 || g.items[0].user_decision !== "")
  );
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));
async function step(trouble: Trouble = null) {
  server.travelling[0].step(trouble);
  await settle();
}
async function answerAll() {
  await settle();
  while (server.travelling.length > 0) await step();
}
/** The panel was open for a moment. */
async function readAhead() {
  void store().readOtherWays([STRICT, WIDE]);
  await answerAll();
}

beforeEach(async () => {
  useAppStore.setState(start, true);
  useOtherWays.setState({ ready: {} });
  // One burst with two look-alike pairs and a photo like no other, between two other groups.
  list = new SavedList(
    [
      file("a1", "a"),
      file("a2", "a"),
      ...["b1", "b2"].map((path) => file(path, "burst", "b")),
      ...["c1", "c2"].map((path) => file(path, "burst", "c")),
      file("alone1", "burst", "alone"),
      file("z1", "z"),
      file("z2", "z"),
    ],
    WIDE
  );
  server = new FakeReviewServer(new Map([[LIST, list]]));
  vi.spyOn(globalThis, "fetch").mockImplementation((...args) => server.fetch(...args));
  const loaded = store().loadManifest(LIST);
  await answerAll();
  await loaded;
});
afterEach(async () => {
  await answerAll();
  vi.restoreAllMocks();
});

const readLoaded = async () => {
  void store().loadManifest(LIST);
  await answerAll();
};

const expectSaved = () => {
  expect(shown()).toEqual(read(list.view()));
  expect(store().manifest.grouping).toBe(list.way);
  const listed = list.view().filter((g) => g.group_number > 0);
  expect(store().manifest.totalGroups).toBe(listed.length);
};

describe("another way of grouping", () => {
  it("is on the screen before any answer, when the panel has read it", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);

    expect(list.way).toBe(WIDE);
    expect(shown()).toEqual(read(list.view(STRICT))); // with what Keep best would do
    expect(store().manifest).toMatchObject({ grouping: STRICT, totalGroups: 4, totalFiles: 8 });
    expect(store().toast).toMatchObject({ kind: "regrouped", affectedCount: 0 });
    await answerAll();
    expect(list.way).toBe(STRICT);
    expectSaved();
  });

  it("comes with its answer when it was not read before", async () => {
    void store().changeGrouping(STRICT);
    await settle();
    expect(shown()).toEqual(read(list.view(WIDE)));
    expect(store().toast).toBeNull();
    await answerAll();
    expectSaved();
    expect(store().toast?.kind).toBe("regrouped");
  });

  it("goes back at once with Undo, which offers no Undo itself", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    await answerAll();
    void store().changeGrouping(WIDE, true);
    expect(shown()).toEqual(read(list.view(WIDE)));
    expect(store().toast?.kind).toBe("regrouped-back");
    await answerAll();
    expectSaved();
  });

  it("knows the way back without a question, but not when a mark was made meanwhile", async () => {
    await readAhead();
    const before = read(list.view());
    void store().changeGrouping(STRICT);
    await settle();
    await step();
    await step();
    expect(server.travelling).toEqual([]);
    void store().changeGrouping(WIDE, true);
    expect(shown()).toEqual(before);
    await answerAll();
    expectSaved();

    void store().changeGrouping(STRICT);
    void store().setDecisions(["/c2"], "delete");
    await answerAll();
    void store().changeGrouping(WIDE, true);
    expect(shown().join()).toContain("c2!");
    await answerAll();
    expectSaved();
  });

  it("says how many marked files are in no group of the list, and keeps them", async () => {
    void store().setDecisions(["/alone1", "/a2"], "delete");
    await answerAll();
    await readAhead();
    void store().changeGrouping(STRICT);
    expect(store().toast).toMatchObject({ affectedCount: 2, notInListCount: 1 });
    expect(shown().at(-1)).toMatch(/^-\d+: alone1!/);
    await answerAll();
    expectSaved();
  });

  it("does not show an older reading of the way over a newer mark", async () => {
    await readAhead();
    void store().setDecisions(["/b2"], "delete");
    void store().changeGrouping(STRICT);
    await answerAll();
    expect(shown().join()).toContain("b2!");
    expectSaved();
  });

  it("keeps a mark that is made while the change is on its way", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    void store().setDecisions(["/c2"], "delete");
    await answerAll();
    expect(shown().join()).toContain("c2!");
    expectSaved();
  });

  it("shows a mark on a file that the change takes off the screen, made while it waits", async () => {
    void store().changeGrouping(STRICT);
    void store().setDecisions(["/alone1"], "delete");
    await answerAll();
    expect(shown().join()).toContain("alone1!");
    expectSaved();
  });

  it("keeps the Undo of a later press, with the new number of its group", async () => {
    list.rows.find(({ path }) => path === "/z2")!.locked = true;
    await readLoaded();
    void store().changeGrouping(STRICT);
    void store().decideGroup({ groupNumber: 3, deletePaths: ["/z1"], lockPaths: [], source: "keep-best" });
    await answerAll();
    expect(store().groupDecision).toMatchObject({ groupNumber: 4 });
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 4 });
    expectSaved();
    void store().undoGroupDecision();
    await answerAll();
    expect(list.rows.some(({ decision }) => decision !== "")).toBe(false);
    expectSaved();
  });

  const decidePage = (...groups: [string, string][]) =>
    store().decidePage(
      LIST,
      groups.map(([kept, goes]) => ({
        filePaths: [kept, goes],
        deletePaths: [goes],
        lockPaths: [kept],
      }))
    );

  it("keeps the Undo of a page accepted while it waits, when its groups stay the same", async () => {
    void store().changeGrouping(STRICT);
    void decidePage(["/a1", "/a2"], ["/z1", "/z2"]);
    await answerAll();
    const marked = () =>
      list.rows.filter(({ decision }) => decision === "delete").map(({ path }) => path);
    expect(marked()).toEqual(["/a2", "/z2"]);
    void store().undoGroupDecision();
    await answerAll();
    expect(marked()).toEqual([]);
    expect(list.rows.some(({ locked }) => locked)).toBe(false);
    expectSaved();
  });

  it("has the number of its group again when the change before it fails", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    void store().keepBest(4, { askAboutLocks: false });
    await settle();
    await step("refused");
    await answerAll();
    expect(list.way).toBe(WIDE);
    expect(store().groupDecision).toMatchObject({ groupNumber: 3 });
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 3 });
    expectSaved();
  });

  it.each<[Trouble, object | null]>([
    ["answer-lost", { groupNumber: 2 }],
    ["refused", null],
  ])("offers the Undo of a decision about a part when that was saved: %s", async (trouble, undo) => {
    await readAhead();
    void store().changeGrouping(STRICT);
    void store().keepBest(2, { askAboutLocks: false });
    await settle();
    await step(trouble);
    await answerAll();
    if (undo === null) expect(store().groupDecision).toBeNull();
    else expect(store().groupDecision).toMatchObject(undo);
    expect(store().toast?.kind).toBe(undo === null ? undefined : "keep-best");
    expect(list.rows.some(({ decision }) => decision === "delete")).toBe(undo !== null);
    expectSaved();
  });

  it("marks nothing from a menu that was opened before the file left the list", async () => {
    void store().changeGrouping(STRICT);
    await answerAll();
    expect(shown().join()).not.toContain("alone1");
    void store().setDecisions(["/alone1"], "delete");
    await answerAll();
    expect(list.rows.find(({ path }) => path === "/alone1")!.decision).toBe("");
    expectSaved();
  });

  it("does not go back to a file that was skipped in another window", async () => {
    await readAhead();
    list.rows.find(({ path }) => path === "/alone1")!.outcome = "ignored";
    void store().changeGrouping(STRICT);
    await answerAll();
    void store().changeGrouping(WIDE, true);
    expect(shown().join()).not.toContain("alone1");
    await answerAll();
    expectSaved();
  });

  it("keeps the error of a later press", async () => {
    void store().changeGrouping(STRICT);
    await settle();
    useAppStore.setState((s) => void (s.manifest.error = "Group 1 not saved"));
    await answerAll();
    expect(store().manifest.error).toBe("Group 1 not saved");
  });

  it("does not go back to a list that another window has changed", async () => {
    await readAhead();
    list.rows.find(({ path }) => path === "/c2")!.decision = "delete";
    void store().changeGrouping(STRICT);
    await answerAll();
    void store().changeGrouping(WIDE, true);
    expect(shown().join()).toContain("c2!");
    await answerAll();
    expectSaved();
  });

  it("takes the groups and the name of the way back in one step", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    await settle();
    const seen = new Set<string>();
    const stop = useAppStore.subscribe(({ manifest: { grouping, groups } }) =>
      seen.add(`${grouping} ${groups.filter((g) => g.group_number > 0).length}`)
    );
    await step("refused");
    await answerAll();
    stop();
    expect([...seen]).toEqual([`${WIDE} 3`]);
    expect(store().toast).toBeNull();
    expect(store().manifest.error).toMatch(/^Grouping not saved/);
    expectSaved();
  });

  it("offers the Undo when the change was saved and only its answer is lost", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    await settle();
    await step("answer-lost");
    await answerAll();
    expect(list.way).toBe(STRICT);
    expect(store().manifest.error).toBeNull();
    expect(store().toast).toMatchObject({ kind: "regrouped", wayBefore: WIDE });
    expectSaved();
  });

  it("does not say 'not changed' when nobody can tell, and names the way of the groups", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    void store().changeGrouping(WIDE);
    await settle();
    while (server.travelling.length > 0) await step("refused");
    expect(store().manifest.error).toMatch(/^Grouping not known/);
    expectSaved();
  });

  it("reads the whole list when files have left it elsewhere", async () => {
    await readAhead();
    void store().changeGrouping(STRICT);
    for (const row of list.rows.filter(({ group }) => group === "z")) row.outcome = "ignored";
    await answerAll();
    expect(shown().join()).not.toContain("z1");
    expectSaved();
  });
});

/** All that the list file knows: marks, locks and answers, in both ways of grouping. */
const fileHolds = () => [WIDE, STRICT].map((way) => read(list.view(way)));
/** The Undo that is on the screen in the list. */
const pressUndo = () => {
  const { toast, undoGroupDecision, undoBulk, undoSkipNow } = store();
  if (toast?.kind === "skip-now") return undoSkipNow();
  return toast?.kind === "keep-best" || toast?.kind === "group-done"
    ? undoGroupDecision()
    : undoBulk();
};
const change = async (way: typeof WIDE | typeof STRICT) => {
  void store().changeGrouping(way);
  await answerAll();
};

describe("Undo of what was decided before the change", () => {
  const BURST = ["/b1", "/b2", "/c1", "/c2", "/alone1"];
  const burst = (deletePaths: string[], lockPaths: string[] = []) =>
    store().decideGroup({ groupNumber: 2, deletePaths, lockPaths, source: "as-marked" });
  const onRows = (paths: string[], decision: "" | "delete") => {
    store().setSelection(paths);
    return store().applyBulkDecision(decision);
  };
  const setAction = (pattern: string, action: string) => {
    useAppStore.setState((s) => void Object.assign(s.action, { field: "File Name", pattern, action }));
    return store().applyBulkDecide();
  };
  const decisions: [string, typeof WIDE | typeof STRICT, () => unknown, "with marks"?][] = [
    ["Keep best on a part", STRICT, () => store().keepBest(2, { askAboutLocks: false })],
    ["Keep all on a part", STRICT, () => store().keepAllUnmarked(2)],
    ["Keep best on the whole burst", WIDE, () => store().keepBest(2, { askAboutLocks: false })],
    ["Keep all on the whole burst", WIDE, () => store().keepAllUnmarked(2)],
    ["a mark on a file that is alone in the other way", WIDE, () => burst(["/alone1", "/c2"])],
    ["a lock on a file that is alone in the other way", WIDE, () => burst(["/c2"], ["/alone1"])],
    ["a toolbar mark", WIDE, () => onRows(BURST, "delete")],
    ["a toolbar Keep", WIDE, () => onRows(BURST, ""), "with marks"],
    ["a toolbar mark in the stricter way", STRICT, () => onRows(["/b1", "/c1"], "delete")],
    ["Set Action", WIDE, () => setAction("1$", "delete")],
    ["Set Action's lock", WIDE, () => setAction("alone", "__lock__")],
    ["Skip now", WIDE, () => store().removeFromList(["/alone1", "/c1"], [], { undoable: true })],
  ];
  // Without marks, and with some that the decision changes. One part is answered already.
  const marked = () => {
    for (const row of list.rows) if (["/alone1", "/b2"].includes(row.path)) row.decision = "delete";
  };
  const answered = async () => {
    list.way = STRICT;
    await readLoaded();
    void store().keepAsMarked(3);
    await answerAll();
  };

  const cases = decisions.flatMap(([name, way, decide, only]) =>
    (["with marks", "without marks"] as const)
      .filter((marks) => only === undefined || marks === only)
      .flatMap((marks) =>
        (["one way", "there and back"] as const).map(
          (tour) => [name, marks, tour, way, decide] as const
        )
      )
  );
  it.each(cases)("%s, %s, %s: brings back all of it", async (_name, marks, tour, way, decide) => {
    if (marks === "with marks") marked();
    await answered();
    list.way = way;
    await readLoaded();
    const before = fileHolds();
    void decide();
    await answerAll();
    expect(fileHolds()).not.toEqual(before);
    const other = way === WIDE ? STRICT : WIDE;
    await change(other);
    if (tour === "there and back") await change(way);
    void pressUndo();
    await answerAll();
    expect(fileHolds()).toEqual(before);
    expectSaved();
    // A toolbar mark counts the files that had it already, so fewer go back than it named.
    expect(store().toast?.leftCount ?? 0).toBe(0);
    expect(store().manifest.error).toBeNull();
  });

  it.each(Array.from({ length: 80 }, (_, seed) => seed))(
    "in any order of answers, after several changes: seed %i",
    async (seed) => {
      let state = (seed + 1) * 2654435761;
      const pick = (n: number) => {
        state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
        return Math.floor((state / 2 ** 32) * n);
      };
      const some = async () => {
        for (let i = pick(4); i > 0 && server.travelling.length > 0; i -= 1) await step();
      };
      const [name, way, decide] = decisions[pick(decisions.length)];
      marked();
      await answered();
      list.way = way;
      await readLoaded();
      if (pick(2) === 0) await readAhead();
      const before = fileHolds();
      void decide();
      // The toolbar, Set Action and Skip offer their Undo with the answer.
      await (name.startsWith("Keep") ? some() : answerAll());
      for (let i = 1 + pick(3); i > 0; i -= 1) {
        void store().changeGrouping(pick(2) === 0 ? STRICT : WIDE);
        await some();
      }
      void pressUndo();
      await answerAll();
      expect(fileHolds(), name).toEqual(before);
      expectSaved();
    }
  );

  it("is pressed before the answer to the change, and before the other way was read", async () => {
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    const changed = fileHolds();
    void store().changeGrouping(STRICT);
    void store().undoGroupDecision();
    await answerAll();
    expect(fileHolds()).not.toEqual(changed);
    expect(list.rows.some(({ decision, locked }) => decision !== "" || locked)).toBe(false);
    expect(shown().join()).not.toContain("handled");
    expectSaved();
  });

  it("offers both: the change and the decision before it, each with its own Undo", async () => {
    void store().keepBest(3, { askAboutLocks: false });
    await answerAll();
    await change(STRICT);
    expect(store().toast).toMatchObject({
      kind: "keep-best",
      groupNumber: 4, // another number, the same files
      affectedCount: 1,
      regrouped: { kind: "regrouped", wayBefore: WIDE, affectedCount: 1 },
    });
    void store().changeGrouping(WIDE, true);
    await answerAll();
    expect(store().toast).toMatchObject({
      kind: "keep-best",
      groupNumber: 3,
      regrouped: { kind: "regrouped-back" },
    });
    void store().undoGroupDecision();
    await answerAll();
    expect(list.rows.some(({ decision }) => decision !== "")).toBe(false);
    expectSaved();
  });

  it("names no group when none has exactly these files, and the group again on the way back", async () => {
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    await change(STRICT);
    expect(store().groupDecision).toMatchObject({ groupNumber: null });
    expect(store().toast).toMatchObject({ groupNumber: null, affectedCount: 2, totalCount: 5 });
    await change(WIDE);
    expect(store().toast).toMatchObject({ groupNumber: 2 });
  });

  it("goes back to what it named when the change is not saved", async () => {
    await readAhead();
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    await readAhead();
    void store().changeGrouping(STRICT);
    expect(store().toast).toMatchObject({ groupNumber: null });
    await settle();
    await step("refused");
    await answerAll();
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 2 });
    expect(store().toast?.regrouped).toBeUndefined();
  });

  it("leaves a file alone that was marked again since", async () => {
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    await change(STRICT);
    void store().setDecisions(["/b2"], "ignore");
    await answerAll();
    void store().undoGroupDecision();
    await answerAll();
    const marks = list.rows.filter(({ decision }) => decision !== "");
    expect(marks.map(({ path, decision }) => `${path} ${decision}`)).toEqual(["/b2 ignore"]);
    expect(store().toast).toMatchObject({ kind: "undone", leftCount: 1 });
    expectSaved();
  });

  it("brings no delete mark back on a file that was skipped in another window", async () => {
    marked();
    await readLoaded();
    void store().keepAllUnmarked(2);
    await answerAll();
    await change(STRICT);
    list.rows.find(({ path }) => path === "/alone1")!.outcome = "ignored";
    void store().undoGroupDecision();
    await answerAll();
    const marks = list.rows.filter(({ decision }) => decision !== "").map(({ path }) => path);
    expect(marks).toEqual(["/b2"]);
    expectSaved();
  });

  it("keeps the decision and its Undo when the files that are alone cannot be read", async () => {
    marked();
    await readLoaded();
    void store().keepAllUnmarked(2);
    await answerAll();
    await change(STRICT);
    const decided = fileHolds();
    void store().undoGroupDecision();
    await settle();
    expect(server.travelling[0].route).toBe("/api/grouping");
    await step("refused");
    await answerAll();
    expect(fileHolds()).toEqual(decided);
    expect(store().manifest.error).toMatch(/^Undo not/);
    void store().undoGroupDecision();
    await answerAll();
    expect(list.rows.filter(({ decision }) => decision !== "")).toHaveLength(2);
    expectSaved();
  });

  it("a second decision about the wider group is not the first one pressed again", async () => {
    list.way = STRICT;
    await readLoaded();
    void store().keepAllUnmarked(2);
    await answerAll();
    void store().keepAllUnmarked(3);
    await answerAll();
    await change(WIDE);
    expect(store().groupDecision?.groupNumber).toBeNull();
    void store().keepAllUnmarked(2);
    await answerAll();
    expect(store().groupDecision).toMatchObject({ groupNumber: 2 });
    void store().undoGroupDecision();
    await answerAll();
    // The two answers of before the last decision stay.
    expect(read(list.view(STRICT)).filter((text) => text.includes("handled"))).toHaveLength(2);
  });

  const ends: [string, () => unknown][] = [
    ["the list is loaded again, as after a scan", () => store().loadManifest(LIST)],
    ["another list is opened", () => store().loadManifest("/lists/other.db")],
    ["the marked files are deleted", () => store().executeDecisions()],
  ];
  it.each(ends)("is not offered any more when %s", async (_name, end) => {
    server = new FakeReviewServer(
      new Map([
        [LIST, list],
        ["/lists/other.db", new SavedList([file("/n1", "n", "n"), file("/n2", "n", "n")], WIDE)],
      ])
    );
    await readLoaded();
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    await change(STRICT);
    expect(store().groupDecision).not.toBeNull();
    void end();
    await answerAll();
    expect(store().groupDecision).toBeNull();
    expect(store().toast).toBeNull();
  });
});

/** Groups change their numbers with the way, and that can also arrive with a read. */
describe("the last decision when the other way comes with a read of the list", () => {
  const arrivals: [string, () => Promise<void>][] = [
    [
      "after a change whose answer was lost",
      async () => {
        void store().changeGrouping(STRICT);
        await settle();
        await step("answer-lost");
        await step("refused");
        void store().setLocks(["/a1"], true);
        await answerAll();
      },
    ],
    [
      "after such a change that was on the screen already",
      async () => {
        await readAhead();
        void store().changeGrouping(STRICT);
        await settle();
        await step("answer-lost");
        await step("refused");
        void store().setLocks(["/a1"], true);
        await answerAll();
      },
    ],
    [
      "after a change in another window",
      async () => {
        list.way = STRICT;
        void store().readSuggestions();
        await answerAll();
      },
    ],
  ];

  it.each(arrivals)("%s: a part that is kept since gets no delete mark back", async (_, arrive) => {
    list.rows.find(({ path }) => path === "/b2")!.decision = "delete";
    list.rows.find(({ path }) => path === "/c1")!.decision = "delete";
    await readLoaded();
    void store().keepAllUnmarked(2);
    await answerAll();
    await arrive();
    expect(store().manifest.grouping).toBe(STRICT);
    // Another group has the number 2 now.
    expect(store().groupDecision?.groupNumber).toBeNull();
    if (store().toast !== null) expect(store().toast?.groupNumber).toBeNull();
    void store().keepAllUnmarked(2); // b1 and b2
    await answerAll();
    void store().undoGroupDecision();
    await answerAll();
    const marked = list.rows.filter(({ decision }) => decision === "delete");
    expect(marked.map(({ path }) => path)).toEqual(["/c1"]);
    expectSaved();
  });
});

describe("a group before the decided one leaves the list", () => {
  const leaves: [string, () => void][] = [
    [
      "in another window",
      () => {
        for (const row of list.rows) if (row.group === "a") row.outcome = "ignored";
        void store().readSuggestions();
      },
    ],
    ["here, by a Skip that has no message", () => void store().removeFromList(["/a1", "/a2"])],
  ];
  it.each(leaves)("%s: the message names the decided group by its new number", async (_, leave) => {
    void store().keepBest(3, { askAboutLocks: false }); // z1 and z2
    await answerAll();
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 3 });
    leave();
    await answerAll();
    expect(store().groupDecision?.groupNumber).toBe(2);
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 2 });
  });
});

describe("Undo and a file that is alone here, and was changed in another window", () => {
  const alone = () => list.rows.find(({ path }) => path === "/alone1")!;
  const changes: [string, () => void][] = [
    ["set to Skip", () => (alone().decision = "ignore")],
    ["skipped", () => (alone().outcome = "ignored")],
  ];
  const undos: [string, () => unknown, () => unknown][] = [
    ["a group", () => store().keepAllUnmarked(2), () => store().undoGroupDecision()],
    [
      "the toolbar",
      () => {
        store().setSelection(["/b2", "/alone1"]);
        return store().applyBulkDecision("");
      },
      () => store().undoBulk(),
    ],
  ];
  const cases = undos.flatMap(([of, decide, undo]) =>
    changes.map(([is, change]) => [of, is, decide, undo, change] as const)
  );
  it.each(cases)("of %s: the file that was %s stays as it is", async (...args) => {
    const [, , decide, undo, changeThere] = args;
    for (const row of list.rows) if (["/alone1", "/b2"].includes(row.path)) row.decision = "delete";
    await readLoaded();
    void decide();
    await answerAll();
    await change(STRICT);
    changeThere();
    const left = { ...alone() };
    void undo();
    await answerAll();
    expect(alone()).toEqual(left);
    expect(list.rows.find(({ path }) => path === "/b2")?.decision).toBe("delete");
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });
});

describe("what an Undo says when its files are in no group", () => {
  beforeEach(async () => {
    list.rows.find(({ path }) => path === "/alone1")!.decision = "delete";
    await readLoaded();
  });
  const cases: [string, () => unknown, () => unknown][] = [
    ["a group", () => store().keepAllUnmarked(2), () => store().undoGroupDecision()],
    [
      "the toolbar",
      () => {
        store().setSelection(["/alone1"]);
        return store().applyBulkDecision("");
      },
      () => store().undoBulk(),
    ],
  ];
  it.each(cases)("of %s: it says that it worked, beside the change", async (_, decide, undo) => {
    void decide();
    await answerAll();
    await change(STRICT);
    void undo();
    await answerAll();
    expect(list.rows.find(({ path }) => path === "/alone1")?.decision).toBe("delete");
    expect(store().toast).toMatchObject({
      kind: "undone",
      isReopened: true,
      leftCount: 0,
      regrouped: { kind: "regrouped", wayBefore: WIDE },
    });
  });

  it("only the change stays when the files can be seen", async () => {
    void store().keepBest(3, { askAboutLocks: false }); // z1 and z2
    await answerAll();
    await change(STRICT);
    void store().undoGroupDecision();
    await answerAll();
    expect(store().toast).toMatchObject({ kind: "regrouped", wayBefore: WIDE });
  });
});

describe("any order of presses, answers and failures", () => {
  const presses: Record<string, (pick: (n: number) => number) => unknown> = {
    "read ahead": () => store().readOtherWays([STRICT, WIDE]),
    strict: () => store().changeGrouping(STRICT),
    wide: () => store().changeGrouping(WIDE),
    mark: (pick) => {
      // Also one that has left the screen: a menu can still be open.
      const { path } = list.rows[pick(list.rows.length)];
      return store().setDecisions([path], pick(2) === 0 ? "delete" : "");
    },
    lock: (pick) => store().setLocks([list.rows[pick(list.rows.length)].path], pick(2) === 0),
    skip: (pick) => pick(4) === 0 && store().removeFromList([list.rows[pick(list.rows.length)].path]),
    toolbar: (pick) => {
      store().setSelection([list.rows[pick(list.rows.length)].path]);
      return store().applyBulkDecision(pick(2) === 0 ? "delete" : "");
    },
    "undo the last": () => store().undoBulk(),
    "keep best": (pick) => store().keepBest(1 + pick(4), { askAboutLocks: false }),
    "undo a decision": () => store().undoGroupDecision(),
    "undo the grouping": () => {
      const { toast } = store();
      return toast?.kind === "regrouped" && store().changeGrouping(toast.wayBefore as typeof WIDE, true);
    },
  };

  // The last ones went wrong once, and few others do in the same way.
  const seeds = [...Array.from({ length: 300 }, (_, seed) => seed), 410, 517, 3936, 11902];
  it.each(seeds)("seed %i", async (seed) => {
    let state = (seed + 1) * 2654435761;
    const pick = (n: number) => {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return Math.floor((state / 2 ** 32) * n);
    };
    const names = Object.keys(presses);
    const did: string[] = [];
    for (let i = 0; i < 14; i += 1) {
      const next = server.travelling[0];
      if (next !== undefined && pick(2) === 0) {
        // The list can always be read: what nobody can know is tested above.
        const mayFail = next.isGoing && !next.route.includes("manifest") && pick(4) === 0;
        const trouble: Trouble = mayFail ? (["refused", "answer-lost"] as const)[pick(2)] : null;
        did.push(`${next.route} ${trouble ?? "goes on"}`);
        await step(trouble);
      } else {
        const name = names[pick(names.length)];
        did.push(name);
        void presses[name](pick);
        if (pick(3) > 0) await settle();
      }
    }
    await answerAll();
    const listed = list.view().filter((g) => g.group_number > 0);
    const { grouping, totalGroups, totalFiles } = store().manifest;
    expect({ did, shown: shown(), grouping, totalGroups, totalFiles }).toEqual({
      did,
      shown: read(list.view()),
      grouping: list.way,
      totalGroups: listed.length,
      totalFiles: listed.flatMap((g) => g.items).length,
    });
    const { groupDecision, toast } = store();
    const about = groupDecision?.after.map((r) => r.file_path);
    if (about !== undefined) {
      const itemsOf = (g: Group) => g.items.map((r) => r.file_path);
      const own = store().manifest.groups.find((g) => String(itemsOf(g)) === String(about));
      expect(groupDecision?.groupNumber, did.join()).toBe(own?.group_number ?? null);
      const isAbout = toast?.kind === "keep-best" || toast?.kind === "group-done";
      if (isAbout) expect(toast.groupNumber).toBe(groupDecision?.groupNumber);
    }
    if (toast?.kind === "regrouped") expect(toast.wayBefore, did.join()).not.toBe(list.way);
  });
});
