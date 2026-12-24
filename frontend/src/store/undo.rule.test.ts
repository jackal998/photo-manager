// What an Undo, and the answer to a question, may send. An Undo touches only the
// files that its action really changed, and only while they hold what it set
// (lib/undoRows.ts). An answer does what its question said, to the list it was about.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { undoOf } from "../lib/undoRows";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const LIST_CHANGED = "409 Conflict: list_changed";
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
const mark = (path: string, decision: "" | "delete" | "ignore") =>
  void store().setDecisions([path], decision);
const bulkMark = (...paths: string[]) => {
  store().setSelection(paths);
  void store().applyBulkDecision("delete");
};
const setAction = (action: string, pattern = "dup") => {
  useAppStore.setState((s) => {
    Object.assign(s.action, { field: "File Name", pattern, action });
  });
  void store().applyBulkDecide();
};
const keepAll = () =>
  void store().decideGroup({ groupNumber: 1, deletePaths: [], lockPaths: [], source: "keep-all" });
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));

async function step(trouble: "refused" | "answer-lost" | null = null) {
  await settle();
  server.travelling[0].step(trouble);
  await settle();
}
async function answerAll() {
  await settle();
  while (server.travelling.length > 0) await step();
}
async function openList() {
  void store().loadManifest(LIST);
  await answerAll();
}
/** Each press is answered before the next one. */
async function slowly(...presses: (() => unknown)[]) {
  for (const press of presses) {
    void press();
    await answerAll();
  }
}

beforeEach(async () => {
  server = new FakeReviewServer(new Map([[LIST, new SavedList(["1", "2", "3"].flatMap(rows))]]));
  vi.stubGlobal("fetch", server.fetch);
  await openList();
});
afterEach(async () => {
  await answerAll();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
});

describe("an Undo brings back no mark that the user has changed since", () => {
  it("a toolbar mark: a file that was marked already, and cleared since, stays clear", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    await slowly(
      () => bulkMark("/dup1", "/dup2"),
      () => mark("/dup1", ""),
      () => store().undoBulk()
    );
    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 0 });
  });

  it("also when the newer mark is still on its way", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    await slowly(() => bulkMark("/dup1", "/dup2"));
    mark("/dup1", "");
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
  });

  it("a toolbar mark: only the files that still hold it go back, and they are counted", async () => {
    await slowly(
      () => bulkMark("/dup1", "/dup2"),
      () => mark("/dup1", "ignore"),
      () => store().undoBulk()
    );
    expect(marks("/dup1", "/dup2")).toEqual(["ignore", ""]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });

  it("a mark of another window that is read before the Undo is sent stays", async () => {
    await slowly(() => bulkMark("/dup1", "/dup2"));
    void store().setLocks(["/best3"], true);
    await step("answer-lost"); // so the list is read again
    saved("/dup1").decision = "ignore";
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup1", "/dup2")).toEqual(["ignore", ""]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });

  it("a mark whose answer got lost while the Undo was waiting stays", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    store().setSelection(["/dup1", "/dup2"]);
    await slowly(() => store().applyBulkDecision("ignore"));
    setAction("", "dup1");
    void store().undoBulk();
    await step("answer-lost"); // it is in the file, and only that can tell
    await answerAll();
    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
  });

  it("is not sent when the list cannot be read after a lost answer", async () => {
    store().setSelection(["/dup1", "/dup2"]);
    await slowly(() => store().applyBulkDecision("ignore"));
    setAction("", "dup1");
    void store().undoBulk();
    await step("answer-lost");
    await step("refused");
    await answerAll();
    expect(marks("/dup1", "/dup2")).toEqual(["", "ignore"]);
    expect(error()).toContain("Undo not saved");
  });

  it("takes back what was hidden under another decision at the press", async () => {
    setAction("__ignore__", "dup2");
    void store().keepBest(2, { askAboutLocks: false });
    void store().undoGroupDecision(); // the window shows no Skip: it has no answer yet
    await step();
    await step();
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup2")).toEqual([""]);
  });

  it("a mark that was never saved does not come back", async () => {
    void store().keepBest(1, { askAboutLocks: false }); // marks dup1 on the screen
    store().setSelection(["/dup1", "/dup2"]);
    void store().applyBulkDecision("");
    await step("refused");
    await answerAll();
    await slowly(() => store().undoBulk());
    expect(marks("/dup1")).toEqual([""]);
    expect(store().manifest.groups[0].items[1].user_decision).toBe("");
  });

  it("a file that leaves the list after the press still goes back", async () => {
    await slowly(() => bulkMark("/dup1"));
    void store().removeFromList(["/best1"]); // dup1 is alone then
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
  });

  it("but not to a delete mark: what it holds now cannot be seen", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    await slowly(() => {
      store().setSelection(["/dup1"]);
      return store().applyBulkDecision("");
    });
    void store().removeFromList(["/best1"]);
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 0, leftCount: 1 });
  });

  it("sends nothing and says so when no file is left", async () => {
    await slowly(() => bulkMark("/dup1"), () => mark("/dup1", ""));
    void store().undoBulk();
    await settle();
    expect(server.travelling).toEqual([]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 0 });
  });

  it("Set Action", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    await slowly(
      () => setAction("__ignore__"),
      () => mark("/dup1", ""),
      () => store().undoBulk()
    );
    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
  });

  it("Set Action's lock: a file unlocked since stays unlocked, and keeps its mark", async () => {
    saved("/dup1").locked = true;
    await openList();
    await slowly(
      () => setAction("__unlock__"),
      () => mark("/dup1", "delete"),
      () => store().undoBulk()
    );
    expect(saved("/dup1")).toMatchObject({ decision: "delete", locked: true });
    await slowly(
      () => store().setLocks(["/dup1"], false),
      () => setAction("__lock__", "dup1"),
      () => store().setLocks(["/dup1"], false),
      () => store().undoBulk()
    );
    expect(saved("/dup1")).toMatchObject({ decision: "delete", locked: false });
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 0, leftCount: 1 });
  });

  it("a decision about a group: the group opens again, the file keeps the newer mark", async () => {
    saved("/dup1").decision = "delete";
    await openList();
    await slowly(keepAll, () => mark("/dup1", "ignore"));
    const undo = store().undoGroupDecision();
    await answerAll();
    expect(await undo).toEqual({ ok: true, undo: { restored: 0, left: 1, isReopened: true } });
    expect(marks("/dup1")).toEqual(["ignore"]);
    expect(list().handled.has("1")).toBe(false);
    expect(store().toast).toMatchObject({ kind: "undone", groupNumber: 1, leftCount: 1 });
  });

  it("a decision about a group that was handled already, which the window had not read", async () => {
    list().handled.add("1");
    await slowly(keepAll, () => store().undoGroupDecision());
    expect(list().handled.has("1")).toBe(false);
    expect(store().manifest.groups[0].handled).toBe(false);
  });

  it("a Skip: a file that is back already is not counted", async () => {
    await slowly(() => store().removeFromList(["/dup1", "/dup2"], [], { undoable: true }));
    saved("/dup1").outcome = ""; // brought back in another window
    await slowly(() => store().undoSkipNow());
    expect(list().rows.every((row) => row.outcome === "")).toBe(true);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });

  it("a file that the list has in two rows goes back when both still hold the mark", () => {
    const groups = store().manifest.groups.slice(0, 2);
    const withMarks = (one: "delete" | "", two: "delete" | "") =>
      groups.map((group, i) => ({
        ...group,
        items: [{ ...group.items[1], file_path: "/twice", user_decision: i === 0 ? one : two }],
      }));
    const before = { file_path: "/twice", decision: "" as const, locked: false };
    const change = { before, after: { decision: "delete" as const, locked: false } };
    const undone = (...held: Parameters<typeof withMarks>) =>
      undoOf(withMarks(...held), [change, change]);
    expect(undone("delete", "delete")).toEqual({ rows: [before, before], left: [] });
    expect(undone("", "delete").rows).toEqual([]);
    expect(undone("delete", "").rows).toEqual([]);
  });

  it("says nothing more when everything went back", async () => {
    await slowly(() => bulkMark("/dup1", "/dup2"), () => store().undoBulk());
    expect(marks("/dup1", "/dup2")).toEqual(["", ""]);
    expect([store().toast, error()]).toEqual([null, null]);
  });
});

describe("an Undo pressed before the decision it takes back is answered", () => {
  it("is told as not saved when that answer is lost, and stays offered", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    const undo = store().undoGroupDecision();
    await step("answer-lost");
    await answerAll();

    expect(marks("/dup1")).toEqual(["delete"]);
    expect(await undo).toMatchObject({ ok: false });
    expect(error()).toContain("Undo not saved");
    expect(store().toast).toMatchObject({ kind: "keep-best", undoing: false });

    await slowly(() => store().undoGroupDecision());
    expect(marks("/dup1")).toEqual([""]);
    expect(list().handled.has("1")).toBe(false);
  });

  it("is told as well when the group is decided again right after", async () => {
    saved("/dup1").decision = "ignore";
    await openList();
    void store().keepBest(1, { askAboutLocks: false });
    mark("/dup1", "delete");
    await step("answer-lost");
    void store().undoGroupDecision();
    void store().keepAsMarked(1); // the Undo has put the Skip back on the screen
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
    expect(error()).toContain("Undo not saved");
  });

  it("a mark that failed under the decision is told: its Undo cannot bring it back", async () => {
    mark("/dup1", "delete");
    keepAll();
    void store().undoGroupDecision(); // the window shows the delete mark again
    await step("refused");
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
    expect(error()).toContain("1 file not saved");
  });

  it("does nothing when the decision was refused, which is told", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    const undo = store().undoGroupDecision();
    await step("refused");
    await answerAll();
    expect(await undo).toMatchObject({ ok: false });
    expect(marks("/dup1")).toEqual([""]);
    expect(error()).toContain("Group 1 not saved");
    expect([store().toast, store().groupDecision]).toEqual([null, null]);
  });
});

describe("an Undo of a Skip while its own prune is on its way", () => {
  beforeEach(() => {
    server.settings["ui.prune_singletons"] = "always";
  });
  const outcomes = () => list().rows.slice(0, 2).map((row) => row.outcome);

  /** The Skip is saved, and the prune of the file left alone is about to be. */
  async function skipUntilPrune() {
    void store().removeFromList(["/dup1"], [], { undoable: true });
    await settle();
    while (server.travelling[0].route !== "/api/prune") await step();
  }

  it("brings back the file that the prune took as well", async () => {
    await skipUntilPrune();
    void store().undoSkipNow();
    await answerAll();
    expect(outcomes()).toEqual(["", ""]);
    expect(store().toast).toBeNull();
  });

  it("also when another message has come in between", async () => {
    await skipUntilPrune();
    void store().undoSkipNow();
    void store().keepBest(2, { askAboutLocks: false });
    await answerAll();
    expect(outcomes()).toEqual(["", ""]);
    expect(store().toast).toMatchObject({ kind: "keep-best" });
  });
});

describe("the answer to Execute's question covers only what the user agreed to", () => {
  beforeEach(async () => {
    saved("/dup1").decision = "delete";
    saved("/dup2").decision = "ignore";
    await openList();
    saved("/dup1").locked = true; // in another window
  });

  it("asks when only the locks are new, and the answer deletes these files", async () => {
    await slowly(() => store().executeDecisions());
    expect(question()).toMatchObject({ op: "execute", paths: ["/dup1"] });
    const { originalPaths, paths, agreed } = question()!;
    await slowly(() =>
      store().executeDecisions({ scopePaths: originalPaths!, confirmedLocked: paths, agreed })
    );
    expect(list().deleted).toEqual(["/dup1"]);
  });

  it("asks nothing when another mark has changed too", async () => {
    saved("/dup2").decision = "delete";
    await slowly(() => store().executeDecisions());
    expect(question()).toBeNull();
    expect(store().execute.executeError).toBe(LIST_CHANGED);
    expect(list().deleted).toEqual([]);
  });

  it("does nothing when the list has changed under the question", async () => {
    await slowly(() => store().executeDecisions());
    const { originalPaths, paths, agreed } = question()!;
    saved("/dup2").decision = "delete";
    await slowly(
      () => store().setLocks(["/best3"], false), // it was unlocked
      openList,
      () => store().executeDecisions({ scopePaths: originalPaths!, confirmedLocked: paths, agreed })
    );
    expect(store().execute.executeError).toBe(LIST_CHANGED);
    expect(list().deleted).toEqual([]);
  });

  it("asks nothing when the list could not be read again", async () => {
    void store().executeDecisions();
    await step();
    await step();
    await step("refused");
    await answerAll();
    expect(question()).toBeNull();
    expect(store().execute.executeError).toBe("409 Conflict: locked_paths");
  });
});
