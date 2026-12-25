// What an Undo, and the answer to a question, may send. An Undo touches only the
// files that its action really changed, only while they hold what it set, and only
// when the user has pressed nothing on them since (lib/undoRows.ts). An answer does what its question said, to the list it was about.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { undoOf, UNTOUCHED } from "../lib/undoRows";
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
const bulk = (decision: "" | "delete", ...paths: string[]) => {
  store().setSelection(paths);
  void store().applyBulkDecision(decision);
};
const bulkMark = (...paths: string[]) => bulk("delete", ...paths);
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

  it("reads the list first when the answer of an Execute can have missed its action", async () => {
    mark("/dup3", "delete");
    await answerAll();
    void store().executeDecisions({ scopePaths: ["/dup3"] });
    await step(); // It is done, and its answer is on the way.
    bulkMark("/dup1");
    await settle();
    const last = () => server.travelling.at(-1)!;
    last().step(null);
    await settle();
    last().step(null);
    await settle();
    expect(store().toast).toMatchObject({ kind: "bulk-decision" });
    void store().setLocks(["/best2"], true);
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup1")).toEqual([""]);
  });

  it("a decision pressed since counts, also when that one was taken back", async () => {
    setAction("__ignore__", "dup2");
    void store().keepBest(2, { askAboutLocks: false });
    void store().undoGroupDecision();
    await step();
    await step();
    void store().undoBulk();
    await answerAll();
    expect(marks("/dup2")).toEqual(["ignore"]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 0, leftCount: 1 });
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

  it("Set Action's lock: a file marked or unlocked since stays as it is", async () => {
    saved("/dup1").locked = true;
    await openList();
    await slowly(
      () => setAction("__unlock__"),
      () => mark("/dup1", "delete"),
      () => store().undoBulk()
    );
    expect(saved("/dup1")).toMatchObject({ decision: "delete", locked: false });
    await slowly(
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
      undoOf(withMarks(...held), [change, change], UNTOUCHED);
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

describe("an Undo leaves alone what the user has pressed something on since", () => {
  const TWO = ["/dup1", "/dup2"];
  beforeEach(async () => {
    TWO.forEach((path) => (saved(path).decision = "delete"));
    await openList();
  });
  const toolbarKeep = () => bulk("", ...TWO);
  const undoBulk = () => store().undoBulk();
  const lock = (path: string, locked = true) => void store().setLocks([path], locked);
  const skipOther = () => void store().setLocks(["/best3"], true);

  it("Keep on a file that the toolbar's Keep had cleared already", async () => {
    await slowly(toolbarKeep, () => mark("/dup1", ""), undoBulk);
    expect(marks(...TWO)).toEqual(["", "delete"]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });

  it("a press on another file changes nothing for this one", async () => {
    await slowly(toolbarKeep, () => mark("/best1", "delete"), skipOther, undoBulk);
    expect(marks(...TWO, "/best1")).toEqual(["delete", "delete", "delete"]);
    expect(store().toast).toBeNull();
  });

  it("a press before the action does not count", async () => {
    await slowly(() => mark("/dup1", "delete"), toolbarKeep, undoBulk);
    expect(marks(...TWO)).toEqual(["delete", "delete"]);
  });

  it("a lock, and nobody is asked about it", async () => {
    await slowly(toolbarKeep, () => lock("/dup1"), undoBulk);
    expect(marks(...TWO)).toEqual(["", "delete"]);
    expect(saved("/dup1").locked).toBe(true);
    expect(question()).toBeNull();
  });

  it("a lock of another window is still asked about", async () => {
    await slowly(toolbarKeep);
    saved("/dup1").locked = true;
    await slowly(undoBulk);
    expect(question()).toMatchObject({ op: "undo", paths: ["/dup1"] });
  });

  it("a lock that was there already", async () => {
    await slowly(() => setAction("__lock__"), () => lock("/dup1"), undoBulk);
    expect([saved("/dup1").locked, saved("/dup2").locked]).toEqual([true, false]);
  });

  it.each([
    ["a mark", () => mark("/dup1", "")],
    ["a lock", () => lock("/dup1")],
  ])("%s pressed after the Undo, before it is sent", async (_name, press) => {
    await slowly(toolbarKeep);
    skipOther(); // the Undo has to wait for it
    void undoBulk();
    press();
    await answerAll();
    expect(marks(...TWO)).toEqual(["", "delete"]);
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 1, leftCount: 1 });
  });

  it("a decision for the group pressed after the Undo: no delete mark comes back", async () => {
    await slowly(toolbarKeep);
    skipOther();
    void undoBulk();
    keepAll();
    await step();
    await step();
    while (server.travelling[0].route !== "/api/action/decide-group") await step();
    await step("refused");
    await answerAll();
    expect(marks(...TWO)).toEqual(["", "delete"]);
  });

  it("but a Skip does, for that decision builds on it", async () => {
    saved("/dup1").decision = "ignore";
    await openList();
    await slowly(() => bulkMark(...TWO));
    skipOther();
    void undoBulk();
    void store().keepAsMarked(1); // the window shows dup1 as Skip again
    await answerAll();
    expect(marks("/dup1")).toEqual(["ignore"]);
    expect(store().manifest.groups[0].items[1].user_decision).toBe("ignore");
  });

  it("a press that could not be saved", async () => {
    await slowly(toolbarKeep);
    mark("/dup1", "delete");
    await step("refused");
    await answerAll();
    await slowly(undoBulk);
    expect(marks(...TWO)).toEqual(["", "delete"]);
    expect(store().toast).toMatchObject({ affectedCount: 1, leftCount: 1 });
  });

  describe("a file that the action has locked", () => {
    const keepAndLock = () =>
      void store().decideGroup({
        groupNumber: 1,
        deletePaths: [],
        lockPaths: ["/dup1"],
        source: "keep-all",
      });

    it("a mark, when the question about the lock gets no answer", async () => {
      await slowly(keepAndLock, () => mark("/dup1", ""));
      expect(question()).toMatchObject({ op: "decision", paths: ["/dup1"] });
      await slowly(() => store().undoGroupDecision());
      expect(saved("/dup1")).toMatchObject({ decision: "", locked: true });
    });

    it("a toolbar mark, which leaves locked files as they are", async () => {
      await slowly(keepAndLock, () => bulk("", "/dup1"), () => store().undoGroupDecision());
      expect(saved("/dup1")).toMatchObject({ decision: "", locked: true });
    });

    it("goes back when nothing was pressed", async () => {
      await slowly(keepAndLock, () => store().undoGroupDecision());
      expect(saved("/dup1")).toMatchObject({ decision: "delete", locked: false });
    });
  });

  it("Set Action, when it finds the file and changes nothing", async () => {
    await slowly(toolbarKeep, () => setAction("", "dup1"), undoBulk);
    expect(marks(...TWO)).toEqual(["", "delete"]);
  });

  it("Set Action that fails: nobody knows its files, so no delete mark comes back", async () => {
    await slowly(toolbarKeep);
    setAction("", "dup1");
    await step("refused");
    await answerAll();
    await slowly(undoBulk);
    expect(marks(...TWO)).toEqual(["", ""]);
    expect(store().toast).toMatchObject({ affectedCount: 0, leftCount: 2 });
  });

  it("a decision for a group: the file stays, and the group opens again", async () => {
    await slowly(keepAll, () => mark("/dup1", ""));
    const undo = store().undoGroupDecision();
    await answerAll();
    expect(await undo).toEqual({ ok: true, undo: { restored: 0, left: 1, isReopened: true } });
    expect(marks("/dup1")).toEqual([""]);
    expect(list().handled.has("1")).toBe(false);
  });

  it("the same decision pressed twice keeps its Undo", async () => {
    await slowly(keepAll, keepAll, () => store().undoGroupDecision());
    expect(marks("/dup1")).toEqual(["delete"]);
  });

  it("but it is a press on the file for the Undo of another action", async () => {
    await slowly(keepAll);
    saved("/dup1").decision = "delete"; // in another window
    await openList(); // the group is handled, and its message is gone
    await slowly(() => bulk("", "/dup1"), keepAll, undoBulk);
    expect(marks("/dup1")).toEqual([""]);
  });

  it("a file of two rows, marked in either", () => {
    const before = { file_path: "/twice", decision: "delete" as const, locked: false };
    const change = { before, after: { decision: "" as const, locked: false } };
    const groups = store()
      .manifest.groups.slice(0, 2)
      .map((group) => ({
        ...group,
        items: [{ ...group.items[1], file_path: "/twice", user_decision: "" as const }],
      }));
    const touched = { ...UNTOUCHED, files: new Set(["/twice"]) };
    expect(undoOf(groups, [change, change], touched)).toEqual({ rows: [], left: ["/twice", "/twice"] });
    expect(undoOf(groups, [change, change], UNTOUCHED).left).toEqual([]);
  });

  it("a press in another list does not count, one in this list does", async () => {
    const other = new SavedList(["1", "2"].flatMap(rows));
    (server.lists as Map<string, SavedList>).set("/data/other.db", other);
    await slowly(toolbarKeep);
    skipOther();
    void undoBulk(); // it waits, for the list that it was pressed in
    const waiting = server.travelling[0];
    void store().loadManifest("/data/other.db");
    await settle();
    while (server.travelling.some((one) => one !== waiting)) {
      server.travelling.find((one) => one !== waiting)!.step();
      await settle();
    }
    mark("/dup1", ""); // the same path in the other list
    void store().loadManifest(LIST);
    await answerAll();
    expect(marks(...TWO)).toEqual(["delete", "delete"]);

    await slowly(toolbarKeep);
    skipOther();
    void undoBulk();
    void store().loadManifest("/data/other.db");
    void store().loadManifest(LIST);
    mark("/dup2", "");
    await answerAll();
    expect(marks(...TWO)).toEqual(["delete", ""]);
  });
});

describe("an Undo pressed before the decision it takes back is answered", () => {
  it("reads the list when that answer is lost, and takes back what it finds there", async () => {
    void store().keepBest(1, { askAboutLocks: false });
    const undo = store().undoGroupDecision();
    await step("answer-lost");
    await answerAll();

    expect(await undo).toMatchObject({ ok: true });
    expect(marks("/dup1")).toEqual([""]);
    expect(list().handled.has("1")).toBe(false);
    expect([error(), store().groupDecision]).toEqual([null, null]);
  });

  it("brings back no delete mark that the list never had, also when that answer is lost", async () => {
    mark("/best1", "delete");
    void store().keepBest(1, { askAboutLocks: false });
    void store().undoGroupDecision();
    await step("refused");
    await step("answer-lost");
    await answerAll();
    expect(marks("/best1", "/dup1")).toEqual(["", ""]);
    expect(error()).toContain("1 file not saved");
  });

  it("a mark pressed in between stays, also when the group is decided again right after", async () => {
    saved("/dup1").decision = "ignore";
    await openList();
    void store().keepBest(1, { askAboutLocks: false });
    mark("/dup1", "delete");
    await step("answer-lost");
    void store().undoGroupDecision();
    void store().keepAsMarked(1);
    await answerAll();
    expect(marks("/dup1")).toEqual(["delete"]);
    expect(store().manifest.groups[0]).toMatchObject({ handled: true });
    expect(store().manifest.groups[0].items[1].user_decision).toBe("delete");
    expect(error()).toBeNull();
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
