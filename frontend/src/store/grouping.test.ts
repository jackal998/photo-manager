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
      `${g.group_number}: ` +
      g.items.map((r) => `${r.file_path.slice(1)}${r.user_decision && "!"}${r.suggestion?.[0] ?? "?"}`).join(" ")
  );
const shown = () => read(store().manifest.groups);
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

  it.each<[Trouble, string]>([
    ["refused", WIDE],
    ["answer-lost", STRICT],
  ])("shows what the list has after trouble: %s", async (trouble, way) => {
    await readAhead();
    void store().changeGrouping(STRICT);
    await settle();
    await step(trouble);
    expect(store().toast).toBeNull();
    expect(store().manifest.error).toMatch(/^Grouping not saved/);
    await answerAll();
    expect(list.way).toBe(way);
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
