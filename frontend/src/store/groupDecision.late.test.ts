// A decision made in the list whose answer comes late: it may only ask while nothing
// was pressed since, and it is told unless a later one that was saved replaced it.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const start = useAppStore.getState();
const store = () => useAppStore.getState();
const question = () => store().execute.lockConflict;

const rows = (name: string): SavedRow[] =>
  (["best", "dup"] as const).map((part) => ({
    path: `/${part}${name}`,
    group: name,
    decision: "",
    locked: false,
    suggestion: part === "best" ? "keep" : "delete",
    outcome: "",
  }));

let server: FakeReviewServer;
const list = () => server.lists.get(LIST)!;
const saved = (path: string) => list().rows.find((row) => row.path === path)!;
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));

async function answer(trouble: "refused" | null = null) {
  server.travelling[0].step(trouble);
  await settle();
  if (trouble === null) server.travelling[0]?.step();
  await settle();
}
async function answerAll() {
  await settle(); // An Undo is sent one step after it is asked for.
  while (server.travelling.length > 0) await answer();
}

beforeEach(async () => {
  server = new FakeReviewServer(new Map([[LIST, new SavedList([...rows("1"), ...rows("2")])]]));
  vi.stubGlobal("fetch", server.fetch);
  void store().loadManifest(LIST);
  await settle();
  await answerAll();
});
afterEach(async () => {
  await answerAll();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
});

describe("Keep best that meets a lock this window has not read", () => {
  beforeEach(() => {
    saved("/dup1").locked = true;
  });

  it("asks when it is the last decision for its group", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    await answer();
    expect(question()?.paths).toEqual(["/dup1"]);
  });

  it("asks nothing when the group was decided again", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    void store().decideGroup({ groupNumber: 1, deletePaths: [], lockPaths: [], source: "keep-all" });
    await answerAll();
    expect(question()).toBeNull();
    expect([saved("/dup1").decision, saved("/dup1").locked]).toEqual(["", true]);
    expect(list().isHandled("1")).toBe(true);
  });

  it("asks nothing after its Undo, and is told as not saved", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    void store().undoGroupDecision();
    await answerAll();
    expect(question()).toBeNull();
    expect(store().manifest.error).toBe(
      "Group 1 not saved, still left: 409 Conflict: locked_paths"
    );
    expect(list().isHandled("1")).toBe(false);
  });

  it("still asks when the same button was pressed twice", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    void store().keepBest(1, { askAboutLocks: false }); // Changes nothing, sends nothing.
    await answerAll();
    expect(question()?.paths).toEqual(["/dup1"]);
  });

  it("is reported, not asked about, while a newer choice for the group is asked about", async () => {
    void store().keepBest(1, { askAboutLocks: false }); // Locks /best1.
    void store().decideGroup({
      groupNumber: 1,
      deletePaths: ["/best1"],
      lockPaths: [],
      source: "as-marked",
    });
    expect(question()?.paths).toEqual(["/best1"]);
    await answer();
    expect(question()?.paths).toEqual(["/best1"]);
    expect(store().manifest.error).toContain("Group 1 not saved");
  });

  it.each([1, 2])("is told, not asked about, once group %s is decided", async (next) => {
    void store().keepBest(1, { askAboutLocks: false });
    await answer();
    expect(question()).not.toBeNull();
    void store().keepAsMarked(next);
    expect(question()).toBeNull();
    expect(store().manifest.error).toContain("Group 1 not saved");
  });
});

it("a failed decision with a newer one is not reported as not saved", async () => {
  void store().keepBest(1, { askAboutLocks: false });
  void store().decideGroup({ groupNumber: 1, deletePaths: [], lockPaths: [], source: "keep-all" });
  await answer("refused");
  await answerAll();
  expect(store().manifest.error).toBeNull();
  expect(list().isHandled("1")).toBe(true);
});

it("a late Undo never takes back the decision of another group", async () => {
  void store().keepBest(1, { askAboutLocks: false });
  await answerAll();
  saved("/dup1").locked = true;
  void store().undoGroupDecision();
  void store().keepBest(2, { askAboutLocks: false });
  await answerAll();
  expect(question()).toBeNull();
  expect(store().manifest.error).toContain("locked_paths");
  expect(["1", "2"].map(list().isHandled)).toEqual([true, true]);
});
