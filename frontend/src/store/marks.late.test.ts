// Answers that come when the user has pressed on. One rule (presses.ts): a lock the
// window had not read is asked about only when nothing was pressed since. Otherwise
// nothing is asked, nothing is sent again, and what was not saved is told, unless a
// later press that was saved has set the same files.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const OTHER = "/data/other.db";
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
const marks = (...paths: string[]) => paths.map((path) => saved(path).decision);
/** In another window: this one has not read it. */
const lockElsewhere = (path: string, locked = true) => {
  saved(path).locked = locked;
};
const mark = (paths: string | string[], decision: "" | "delete" = "delete") =>
  void store().setDecisions([paths].flat(), decision);
const keepAll = (groupNumber: number) =>
  void store().decideGroup({ groupNumber, deletePaths: [], lockPaths: [], source: "keep-all" });
const bulkMark = (paths: string[], decision: "" | "delete") => {
  store().setSelection(paths);
  void store().applyBulkDecision(decision);
};
const setAction = (pattern: string, action: string) => {
  useAppStore.setState((s) => ({
    ...s,
    action: { ...s.action, field: "File Name", pattern, action },
  }));
  void store().applyBulkDecide();
};
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));

async function answer(trouble: "refused" | null = null) {
  await settle(); // An Undo is sent one step after it is asked for.
  server.travelling[0].step(trouble);
  await settle();
  if (trouble === null) server.travelling[0]?.step();
  await settle();
}
async function answerAll() {
  await settle();
  while (server.travelling.length > 0) await answer();
}
async function openList(path = LIST) {
  void store().loadManifest(path);
  await answerAll();
}
const closeQuestion = () =>
  useAppStore.setState((s) => ({ ...s, execute: { ...s.execute, lockConflict: null } }));

beforeEach(async () => {
  server = new FakeReviewServer(
    new Map([
      [LIST, new SavedList(["1", "2", "3"].flatMap(rows))],
      [OTHER, new SavedList(rows("9"))],
    ])
  );
  vi.stubGlobal("fetch", server.fetch);
  await openList();
});
afterEach(async () => {
  await answerAll();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
});

describe("ways to a wrong delete mark", () => {
  it("an Undo is never asked about over the message of a newer bulk mark", async () => {
    saved("/best3").decision = saved("/dup3").decision = "delete";
    await openList();
    bulkMark(["/dup1", "/dup2"], "delete");
    await answerAll();
    lockElsewhere("/dup1");
    void store().undoBulk();
    bulkMark(["/best3", "/dup3"], "");
    await answerAll();

    expect(question()).toBeNull();
    expect(store().toast?.snapshot.map((row) => row.file_path)).toEqual(["/best3", "/dup3"]);
    expect(error()).toBe("Undo not saved: 409 Conflict: locked_paths");
    expect(marks("/dup1", "/dup2", "/best3", "/dup3")).toEqual(["delete", "delete", "", ""]);
  });

  it("a delete mark that could not be cleared is told, also after an Undo of its group", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    void store().keepAsMarked(1);
    await answerAll();
    mark("/dup1", "");
    void store().undoGroupDecision();
    await answer("refused");
    await answerAll();

    expect(marks("/dup1")).toEqual(["delete"]);
    expect(error()).toBe("1 file not saved: HTTP 500: database is locked");
    expect(list().handled.has("1")).toBe(false);
  });

  it("an Undo brings back no delete mark that the user had cleared before the decision", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    mark("/dup1", "");
    void store().keepAsMarked(1);
    void store().undoGroupDecision();
    await answer("refused");
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
    expect(store().manifest.groups[0].items[1].user_decision).toBe("");
  });

  it("a refused bulk mark is not sent again over a newer Set Action", async () => {
    lockElsewhere("/dup2");
    mark(["/dup1", "/dup2"]);
    mark("/dup2", "");
    setAction("/dup1", "");
    await answer();
    lockElsewhere("/dup2", false);
    await answerAll();

    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
    expect(question()).toBeNull();
    expect(error()).toBe("1 file not saved: 409 Conflict: locked_paths");
  });
});

describe("a mark that meets a lock this window has not read", () => {
  beforeEach(() => lockElsewhere("/dup1"));

  it("asks when nothing was pressed since, about exactly these files", async () => {
    mark(["/dup1", "/dup2"]);
    await answerAll();
    expect(question()).toMatchObject({
      op: "decision",
      manifestPath: LIST,
      paths: ["/dup1"],
      originalPaths: ["/dup1", "/dup2"],
      pendingDecision: "delete",
    });
    expect(error()).toBeNull();
  });

  /** Everything that writes, and the opening of a list. */
  const newer: [string, () => unknown][] = [
    ["a mark on another file", () => mark("/dup2")],
    ["a bulk mark", () => bulkMark(["/dup2"], "delete")],
    ["a group decision", () => keepAll(2)],
    ["a lock", () => store().setLocks(["/dup2"], true)],
    ["a Skip", () => store().removeFromList(["/dup2"])],
    ["Set Action", () => setAction("/dup2", "delete")],
    ["a restore", () => store().restoreToReview(["/dup3"])],
    ["a prune", () => store().applyPrune(["/dup3"])],
    ["Execute", () => store().executeDecisions()],
    ["opening another list", () => store().loadManifest(OTHER)],
    ["the same list again", () => store().loadManifest(LIST)],
  ];
  it.each(newer)("asks nothing after %s, and tells it", async (_name, press) => {
    mark("/dup1");
    void press();
    await answerAll();
    expect(question()).toBeNull();
    expect(error()).toContain("1 file not saved: 409 Conflict: locked_paths");
    expect(marks("/dup1")).toEqual([""]);
  });

  it.each([
    ["an Undo of a bulk mark", () => bulkMark(["/dup2"], "delete"), () => store().undoBulk()],
    ["an Undo of a group", () => keepAll(2), () => store().undoGroupDecision()],
    [
      "an Undo of a Skip",
      () => store().removeFromList(["/dup2"], [], { undoable: true }),
      () => store().undoSkipNow(),
    ],
  ])("asks nothing after %s, and tells it", async (_name, before, undo) => {
    void before();
    await answerAll();
    mark("/dup1");
    void undo();
    await answerAll();
    expect(question()).toBeNull();
    expect(error()).toContain("1 file not saved: 409 Conflict: locked_paths");
  });

  it("the next press on that file asks before it sends anything", async () => {
    mark("/dup1");
    mark("/dup2");
    await answerAll();
    mark("/dup1");
    expect(question()).toMatchObject({ paths: ["/dup1"], pendingDecision: "delete" });
    await settle();
    expect(server.travelling).toEqual([]);
  });

  it("d and then k: only the newer one is asked about, and the older one is told", async () => {
    mark("/dup1");
    mark("/dup1", "");
    await answerAll();
    expect(question()).toMatchObject({ paths: ["/dup1"], pendingDecision: "" });
    expect(error()).toBe("1 file not saved: 409 Conflict: locked_paths");
  });

  it("says nothing when the newer mark of the same file was saved", async () => {
    mark("/dup1");
    mark("/dup1", "");
    await answer();
    lockElsewhere("/dup1", false);
    await answerAll();
    expect([question(), error(), ...marks("/dup1")]).toEqual([null, null, ""]);
  });

  it("says nothing when its group was decided and saved", async () => {
    mark("/dup1");
    keepAll(1);
    await answerAll();
    expect([question(), error(), ...marks("/dup1")]).toEqual([null, null, ""]);
    expect(list().handled.has("1")).toBe(true);
  });
});

it("an Undo whose message was closed meanwhile is told, not asked about", async () => {
  bulkMark(["/dup1"], "delete");
  await answerAll();
  lockElsewhere("/dup1");
  void store().undoBulk();
  store().dismissToast();
  await answerAll();
  expect(question()).toBeNull();
  expect(error()).toBe("Undo not saved: 409 Conflict: locked_paths");
});

it("Execute that meets a lock after another press says so and asks nothing", async () => {
  mark("/dup1");
  await answerAll();
  lockElsewhere("/dup1");
  void store().executeDecisions();
  mark("/dup2");
  await answerAll();
  expect(question()).toBeNull();
  expect(store().execute.executeError).toBe("409 Conflict: locked_paths");
  expect(store().execute.executeRunning).toBe(false);
  expect(list().deleted).toEqual([]);
});

describe("what was not saved", () => {
  it("counts only the files that no later press has set", async () => {
    mark(["/dup1", "/dup2", "/dup3"]);
    mark("/dup1", "");
    await answer("refused");
    await answerAll();
    expect(error()).toBe("2 files not saved: HTTP 500: database is locked");
  });

  it("is told of every press, not of the last one alone", async () => {
    mark("/dup1");
    mark("/dup2");
    keepAll(3);
    await answer("refused");
    await answer("refused");
    await answer("refused");
    await answerAll();
    expect(error()).toContain("2 files not saved");
    expect(error()).toContain("Group 3 not saved, still left");
  });

  it("is told when the later press on the file was not saved either", async () => {
    mark("/dup1");
    mark("/dup1", "");
    await answer("refused");
    await answer("refused");
    await answerAll();
    expect(error()).toBe("1 file not saved: HTTP 500: database is locked");
  });

  it("is told when the later press on the file only locks it", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    mark("/dup1", "");
    void store().setLocks(["/dup1"], true);
    await answer("refused");
    await answerAll();
    expect(error()).toBe("1 file not saved: HTTP 500: database is locked");
  });

  it("does not still need a look when a decision holds: a group", async () => {
    keepAll(1);
    await answerAll();
    void store().keepBest(1, { askAboutLocks: false });
    await answer("refused");
    await answerAll();
    expect(error()).toBe("Group 1 not saved: HTTP 500: database is locked");
  });

  it("is not said of a press that was saved although its answer got lost", async () => {
    keepAll(1);
    server.travelling[0].step("answer-lost");
    await answerAll();
    expect(list().handled.has("1")).toBe(true);
    expect(store().manifest.groups[0].handled).toBe(true);
    expect(error()).toBeNull();
  });
});

describe("a question on the screen", () => {
  const askAboutGroup3 = () => void store().keepBest(3, { askAboutLocks: true });

  beforeEach(async () => {
    void store().setLocks(["/dup3"], true);
    await answerAll();
  });

  it.each([
    ["a mark", () => mark("/dup1")],
    ["a Skip", () => void store().removeFromList(["/dup1"])],
    ["Keep best", () => void store().keepBest(1, { askAboutLocks: false })],
  ])("stays, and %s from before it is told, not asked about later", async (_name, press) => {
    lockElsewhere("/dup1");
    press();
    askAboutGroup3();
    await answerAll();
    expect(question()?.groupNumber).toBe(3);
    expect(error()).toContain("not saved");
    closeQuestion();
    await answerAll();
    expect(question()).toBeNull();
  });

  it("is told as not saved when another list opens under it", async () => {
    lockElsewhere("/dup1");
    mark("/dup1");
    await answerAll();
    expect(question()).not.toBeNull();
    await openList(OTHER);
    expect(question()).toBeNull();
    expect(error()).toBe("Other list: 1 file not saved: 409 Conflict: locked_paths");
  });

  it("about locked files alone in their group does not cover a newer one", async () => {
    server.settings["ui.prune_singletons"] = "always";
    lockElsewhere("/best1");
    void store().removeFromList(["/dup1"]);
    await answer(); // The Skip. The search for files alone in their group is on its way.
    void store().keepBest(2, { askAboutLocks: true }); // Group 3 before the Skip.
    await answerAll();
    expect(question()).toMatchObject({ op: "decide-group", paths: ["/dup3"] });
  });
});
