// Marks set in the list whose answer comes late. Each file has its own last press:
// a mark, a decision on its group or an Undo. An older one asks nothing about it.
// And there is room for one question: a late one waits until the open one is gone.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const start = useAppStore.getState();
const store = () => useAppStore.getState();
const question = () => store().execute.lockConflict;
const error = () => store().manifest.error;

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
const lock = (path: string, locked = true) => {
  saved(path).locked = locked;
};
const mark = (path: string, decision: "" | "delete" = "delete") =>
  void store().setDecisions([path], decision);
const keepBest = (group: number) => void store().keepBest(group, { askAboutLocks: false });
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
/** The user has answered the question on the screen, and the next one may come. */
async function questionGone() {
  useAppStore.setState((s) => ({ ...s, execute: { ...s.execute, lockConflict: null } }));
  await vi.advanceTimersByTimeAsync(400);
  await settle();
}

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const names = ["1", "2", "3"];
  server = new FakeReviewServer(new Map([[LIST, new SavedList(names.flatMap(rows))]]));
  vi.stubGlobal("fetch", server.fetch);
  void store().loadManifest(LIST);
  await settle();
  await answerAll();
});
afterEach(async () => {
  await answerAll();
  while (question() !== null) await questionGone();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("a mark that meets a lock this window has not read", () => {
  beforeEach(() => lock("/dup1"));

  it("asks when nothing newer has come for its file", async () => {
    mark("/dup1");
    mark("/dup2");
    await answerAll();
    expect(question()).toMatchObject({ paths: ["/dup1"], originalPaths: ["/dup1"] });
  });

  it("asks nothing when the file was marked again", async () => {
    mark("/dup1");
    mark("/dup1", "");
    await answer();
    lock("/dup1", false);
    await answerAll();
    expect([question(), error(), saved("/dup1").decision]).toEqual([null, null, ""]);
  });

  it("asks nothing when its group was decided", async () => {
    mark("/dup1");
    void store().decideGroup({ groupNumber: 1, deletePaths: [], lockPaths: [], source: "keep-all" });
    await answerAll();
    expect([question(), error(), saved("/dup1").decision]).toEqual([null, null, ""]);
    expect(list().handled.has("1")).toBe(true);
  });

  it("asks nothing after an Undo on its group", async () => {
    void store().keepAsMarked(1);
    await answerAll();
    mark("/dup1");
    void store().undoGroupDecision();
    await answerAll();
    expect([question(), error()]).toEqual([null, null]);
    expect(list().handled.has("1")).toBe(false);
  });

  it("takes its question back when its group is decided", async () => {
    mark("/dup1");
    await answer();
    expect(question()).not.toBeNull();
    void store().keepAsMarked(1);
    expect(question()).toBeNull();
  });

  it("asks nothing for a group decision that is older than a mark, and names the group", async () => {
    keepBest(1);
    mark("/best1");
    await answerAll();
    expect(question()).toBeNull();
    expect(error()).toContain("Group 1 not saved, still left");
    expect(saved("/best1").decision).toBe("delete");
  });

  it("asks nothing for the Undo of a bulk mark that is older than a mark", async () => {
    lock("/dup1", false);
    store().setSelection(["/dup1", "/dup2"]);
    void store().applyBulkDecision("delete");
    await answerAll();
    lock("/dup1");
    void store().undoBulk();
    mark("/dup2");
    await answerAll();
    expect(question()).toBeNull();
    expect(error()).toContain("Undo not saved");
    expect(saved("/dup2").decision).toBe("delete");
  });
});

it("a failed mark is not reported when its file was marked again", async () => {
  mark("/dup1");
  mark("/dup1", "");
  await answer("refused");
  await answerAll();
  expect(error()).toBeNull();
});

describe("a bulk mark that is refused after one of its files was marked again", () => {
  const press = () => {
    void store().setDecisions(["/dup1", "/dup2", "/dup3"], "delete");
    mark("/dup1", "");
  };

  it("asks for the other files only", async () => {
    lock("/dup2");
    press();
    await answerAll();
    expect(question()).toMatchObject({ paths: ["/dup2"], originalPaths: ["/dup2", "/dup3"] });
  });

  it("is saved for the others when the lock was on that file", async () => {
    lock("/dup1");
    press();
    await answer();
    lock("/dup1", false);
    await answerAll();
    expect([question(), error()]).toEqual([null, null]);
    expect(["/dup1", "/dup2", "/dup3"].map((path) => saved(path).decision)).toEqual([
      "",
      "delete",
      "delete",
    ]);
  });

  it("reports a failure, because the others are not saved", async () => {
    press();
    await answer("refused");
    await answerAll();
    expect(error()).toContain("database is locked");
  });
});

describe("a late question while another one is open", () => {
  /** The window knows this lock, so it asks at once. */
  async function askAboutGroup3() {
    void store().setLocks(["/dup3"], true);
    await answerAll();
  }
  const openGroup3 = () => void store().keepBest(3, { askAboutLocks: true });

  beforeEach(async () => {
    await askAboutGroup3();
    lock("/dup1");
    lock("/dup2");
  });

  it("of a mark waits, and is asked next", async () => {
    mark("/dup1");
    openGroup3();
    await answerAll();
    expect(question()?.groupNumber).toBe(3);
    await questionGone();
    expect(question()).toMatchObject({ op: "decision", paths: ["/dup1"] });
  });

  it("of a Skip waits, and is asked next", async () => {
    void store().removeFromList(["/dup1"]);
    openGroup3();
    await answerAll();
    expect(question()?.groupNumber).toBe(3);
    await questionGone();
    expect(question()).toMatchObject({ op: "remove", paths: ["/dup1"] });
  });

  it.each(["keep-best", "view"] as const)("of a group (%s) waits for one of a mark", async (source) => {
    mark("/dup1");
    void store().decideGroup({ groupNumber: 2, deletePaths: ["/dup2"], lockPaths: [], source });
    await answerAll();
    expect(question()?.paths).toEqual(["/dup1"]);
    await questionGone();
    expect(question()?.groupNumber).toBe(2);
  });

  it("is never asked when the answer to the first one decides its file", async () => {
    mark("/dup1");
    openGroup3();
    mark("/dup2");
    await answerAll();
    lock("/dup1", false);
    mark("/dup1", "");
    await questionGone();
    await answerAll();
    expect(question()).toBeNull();
    await vi.advanceTimersByTimeAsync(400);
    expect(question()?.paths).toEqual(["/dup2"]);
    expect(saved("/dup1").decision).toBe("");
  });

  it("of an Undo is reported when another group was decided first", async () => {
    lock("/dup1", false);
    keepBest(1);
    await answerAll();
    lock("/dup1");
    void store().undoGroupDecision();
    openGroup3();
    await answerAll();
    expect(question()?.groupNumber).toBe(3);
    void store().decideGroup({ groupNumber: 3, deletePaths: [], lockPaths: [], source: "keep-all" });
    await questionGone();
    await answerAll();
    expect(question()).toBeNull();
    expect(error()).toContain("Undo not saved");
  });

  it("says that nothing was saved when another list was opened meanwhile", async () => {
    server = new FakeReviewServer(new Map([...server.lists, ["/data/b.db", new SavedList(rows("9"))]]));
    vi.stubGlobal("fetch", server.fetch);
    mark("/dup1");
    openGroup3();
    await answerAll();
    void store().loadManifest("/data/b.db");
    await answerAll();
    await vi.advanceTimersByTimeAsync(400);
    await settle();
    expect(question()).toBeNull();
    expect(error()).toContain("Other list:");
  });
});
