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

  it("ends an Undo that names a group by its old number", async () => {
    void store().keepBest(3, { askAboutLocks: false });
    await answerAll();
    expect(store().groupDecision).not.toBeNull();
    void store().changeGrouping(STRICT);
    await answerAll();
    expect(store().groupDecision).toBeNull();
    expectSaved();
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
    const decided = store().manifest.groups.find((g) => g.group_number === groupDecision?.groupNumber);
    const about = groupDecision?.after.map((r) => r.file_path);
    // A Skip of a whole group counts the numbers again, and the message keeps the old one.
    if (about !== undefined && !did.includes("skip")) {
      expect(decided?.items.map((r) => r.file_path), did.join()).toEqual(about);
      if (toast?.groupNumber != null) expect(toast.groupNumber).toBe(groupDecision?.groupNumber);
    }
    if (toast?.kind === "regrouped") expect(toast.wayBefore, did.join()).not.toBe(list.way);
  });
});
