// A press whose answer got lost while the list cannot be read either: nobody knows
// whether it was saved. That is told, its Undo stays, and the next read of the list
// says how it was. No delete mark may come up then without a message or an Undo.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const OTHER = "/data/other.db";
const GROUP_1 = "Group 1 not known: Failed to fetch";
const start = useAppStore.getState();
const store = () => useAppStore.getState();
const error = () => store().manifest.error;
const shown = (path: string) =>
  store()
    .manifest.groups.flatMap((g) => g.items)
    .find((row) => row.file_path === path)?.user_decision;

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
const inFile = (path: string) => list().rows.find((row) => row.path === path)!;
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));
const keepBest = (n: number) => void store().keepBest(n, { askAboutLocks: false });
const setAction = (action: string) => {
  useAppStore.setState((s) => {
    Object.assign(s.action, { field: "File Name", pattern: "dup1", action });
  });
  void store().applyBulkDecide();
};
/** Any press about something else: the list is read again after it. */
const pressElsewhere = () => void store().setLocks(["/best3"], true);

async function step(trouble: "refused" | "answer-lost" | null = null) {
  await settle();
  server.travelling[0].step(trouble);
  await settle();
}
async function answerAll() {
  await settle();
  while (server.travelling.length > 0) await step();
}
/** The request goes wrong, and then the list cannot be read, however often it is tried. */
async function lose(how: "refused" | "answer-lost" = "answer-lost") {
  await step(how);
  while (server.travelling.length > 0) {
    expect(server.travelling[0].route).toBe("/api/manifest");
    await step("answer-lost");
  }
}

beforeEach(async () => {
  const lists = new Map([
    [LIST, new SavedList(["1", "2", "3"].flatMap(rows))],
    [OTHER, new SavedList(rows("9"))],
  ]);
  server = new FakeReviewServer(lists);
  vi.stubGlobal("fetch", server.fetch);
  void store().loadManifest(LIST);
  await answerAll();
});
afterEach(async () => {
  await answerAll();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
});

describe("a decision of which nobody knows whether it was saved", () => {
  it("is not called 'not saved' with an Undo pressed at once, and keeps its Undo until the list can be read", async () => {
    keepBest(1);
    void store().undoGroupDecision();
    await lose();
    expect(inFile("/dup1").decision).toBe("delete");
    expect(error()).not.toContain("Group 1 not saved");
    expect(store().groupDecision).toMatchObject({ groupNumber: 1, undoing: false });
    expect(store().toast).toMatchObject({ kind: "keep-best", undoing: false });

    pressElsewhere();
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 1 });
    void store().undoGroupDecision();
    await answerAll();
    expect([inFile("/dup1").decision, shown("/dup1")]).toEqual(["", ""]);
  });

  it("is told as not known, also after another press, as long as the list cannot be read", async () => {
    keepBest(1);
    await lose();
    expect(error()).toBe(GROUP_1);
    expect(store().toast).toMatchObject({ kind: "keep-best", isUnsure: true });
    pressElsewhere();
    await settle();
    expect(error()).toBe(GROUP_1);
    await lose("refused");
    expect(error()).toBe(`${GROUP_1}\nAlso: 1 file not known: HTTP 500: database is locked`);
    expect(store().groupDecision).toMatchObject({ groupNumber: 1 });
  });

  it("stands with its Undo and without the message when the list has its marks", async () => {
    keepBest(1);
    await lose();
    pressElsewhere();
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toBeNull();
    expect(store().toast).toMatchObject({ kind: "keep-best", isUnsure: false });
  });

  it("is told as not saved when the list does not have them", async () => {
    keepBest(1);
    await lose("refused");
    expect(error()).toContain("Group 1 not known");
    pressElsewhere();
    await answerAll();
    expect(error()).toBe("Group 1 not saved, still left: HTTP 500: database is locked");
    expect([store().toast, store().groupDecision, shown("/dup1")]).toEqual([null, null, ""]);
  });

  it("is told as saved after all when another decision has taken the place of its Undo", async () => {
    keepBest(1);
    await lose();
    keepBest(2);
    await answerAll();
    expect([shown("/dup1"), shown("/dup2")]).toEqual(["delete", "delete"]);
    expect(store().toast).toMatchObject({ groupNumber: 2 });
    expect(error()).toBe("Group 1 saved after all");
  });

  it("is told as saved after all in the list when its Undo is in the view", async () => {
    const decide = { groupNumber: 1, deletePaths: ["/dup1"], lockPaths: [] };
    const decided = store().decideGroup({ ...decide, source: "view" });
    await lose();
    const result = await decided;
    expect(result).toMatchObject({ ok: false, reason: "not_known" });
    pressElsewhere();
    await answerAll();
    expect(await (result as { later: Promise<unknown> }).later).toEqual({ ok: true });
    expect(error()).toBe("Group 1 saved after all");
    expect(store().groupDecision).toMatchObject({ groupNumber: 1 });
  });

  it("says nothing when the group is decided again and that is saved", async () => {
    keepBest(1);
    await lose();
    void store().keepAsMarked(1);
    await answerAll();
    expect(inFile("/dup1").decision).toBe("");
    expect(error()).toBeNull();
    expect(store().toast).toMatchObject({ kind: "group-done" });
  });

  it("counts as saved by the files that were not marked again since", async () => {
    keepBest(1);
    await lose();
    void store().setDecisions(["/best1"], "ignore", { confirmedLocked: ["/best1"] });
    await answerAll();
    expect([shown("/best1"), shown("/dup1")]).toEqual(["ignore", "delete"]);
    expect(error()).toBeNull();
    expect(store().toast).toMatchObject({ kind: "keep-best" });
  });

  it("is told when the user comes back to its list, with or without the marks", async () => {
    for (const [n, how] of [[1, "answer-lost"], [2, "refused"]] as const) {
      keepBest(n);
      await lose(how);
      void store().loadManifest(OTHER);
      await answerAll();
      void store().loadManifest(LIST);
      await answerAll();
      expect(shown(`/dup${n}`)).toBe(n === 1 ? "delete" : "");
      expect(error()).toContain(n === 1 ? "Group 1 saved after all" : "Group 2 not saved");
    }
  });
});

describe("what was not known is told once, and stays until the user presses again", () => {
  it.each([
    ["while another list was open", 1, GROUP_1, "Group 1 saved after all"],
    ["just before another list was opened", 0, "Group 1 saved after all", null],
  ])("when the answer got lost %s", async (_when, first, said, later) => {
    keepBest(1);
    void store().loadManifest(OTHER);
    await settle();
    for (const at of first === 1 ? [1, 1, 0] : [0]) {
      server.travelling[at].step(server.travelling[at].list === LIST ? "answer-lost" : null);
      await settle();
    }
    if (first === 0) {
      expect(server.travelling.map((one) => one.route)).toEqual(["/api/manifest", "/api/manifest"]);
      for (let i = 0; i < 2; i++) {
        server.travelling.find((one) => one.list === OTHER)!.step(null);
        await settle();
      }
    }
    await answerAll();
    expect([store().manifest.path, error()]).toEqual([OTHER, `Other list: ${said}`]);
    void store().loadManifest(LIST);
    await answerAll();
    expect([shown("/dup1"), error()]).toEqual(["delete", later]);
    pressElsewhere();
    await answerAll();
    expect(error()).toBeNull();
  });

  it("when the next decision is refused because its group has other files by now", async () => {
    keepBest(1);
    await lose();
    pressElsewhere();
    await step();
    await step();
    expect(server.travelling[0].route).toBe("/api/manifest");
    keepBest(2);
    // In another window.
    list().rows.push({ ...rows("2")[0], path: "/more2" });
    const told: (string | null)[] = [];
    const stop = useAppStore.subscribe(({ manifest }) => {
      if (shown("/dup1") === "delete") told.push(manifest.error);
    });
    await answerAll();
    stop();
    expect(told).not.toContain(null);
    expect(shown("/more2")).toBe("");
    expect(error()).toContain("Group 1 saved after all");
    expect(error()).toMatch(/Group 2 not saved.*409 Conflict: group_changed/);
  });

  it("when an older mark comes back, because the one pressed after it was not saved", async () => {
    void store().setDecisions(["/dup1"], "delete");
    void store().setDecisions(["/dup1"], "ignore");
    await step("answer-lost");
    await step("refused");
    await answerAll();
    expect([shown("/dup1"), inFile("/dup1").decision]).toEqual(["delete", "delete"]);
    expect(error()).toContain("1 file saved after all");
    expect(error()).toContain("1 file not saved");
  });

  it("when only a part of it is in the list: nobody knows who has changed the rest", async () => {
    void store().setDecisions(["/dup1", "/dup2"], "delete");
    await lose();
    inFile("/dup2").decision = "ignore"; // In another window.
    pressElsewhere();
    await answerAll();
    expect([shown("/dup1"), shown("/dup2")]).toEqual(["delete", "ignore"]);
    expect(error()).toBe("2 files not known: Failed to fetch");
  });

  it("when only a part of a decision is in the list, and a later press on that part was not saved", async () => {
    list().handled.add("1"); // Or that would tell that it was saved.
    void store().loadManifest(LIST);
    await answerAll();
    keepBest(1);
    void store().setDecisions(["/dup1"], "ignore");
    await step("answer-lost");
    Object.assign(inFile("/best1"), { decision: "delete", locked: false }); // In another window.
    while (server.travelling[0].route === "/api/manifest") await step("answer-lost");
    await step("refused");
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toContain("Group 1 not known");
    expect(error()).not.toContain("Group 1 not saved");
  });

  it("when an older mark is back, because the list could not be read before the press after it", async () => {
    // Of a Live Photo, so the list has to be known before the next press goes out.
    Object.assign(inFile("/dup1"), { decision: "delete", capture: "one" });
    const clip = { path: "/clip1", capture: "one", isVideo: true, suggestion: null };
    list().rows.push({ ...rows("1")[1], ...clip });
    void store().loadManifest(LIST);
    await answerAll();
    void store().setDecisions(["/dup1", "/dup2"], "delete");
    void store().setDecisions(["/dup1"], "");
    await step("answer-lost");
    expect(shown("/dup1")).toBe("");
    expect(server.travelling[0].route).toBe("/api/manifest");
    await step("answer-lost");
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toBe("1 file not known: Failed to fetch");
  });

  it("when the list is opened again at the same time, and that fails", async () => {
    inFile("/dup3").locked = true; // In another window.
    void store().setDecisions(["/dup3"], "delete");
    void store().loadManifest(LIST);
    await step();
    await step();
    expect(error()).toContain("1 file not saved: 409 Conflict: locked_paths");
    await step("refused");
    expect(error()).toMatch(/1 file not saved: 409 Conflict: locked_paths\nAlso: .*locked$/);
  });

  it("when Set Action tells it in its dialog, which was closed before", async () => {
    setAction("delete");
    await lose();
    expect(error()).toContain("Set Action not known");
    useAppStore.setState((s) => void (s.action.actionDialogOpen = true));
    pressElsewhere();
    await answerAll();
    expect([store().action.actionError, error()]).toEqual([
      "Set Action not known: Failed to fetch",
      null,
    ]);
  });
});

describe("a delete mark that was cleared, and only that answer got lost", () => {
  const presses: [string, () => unknown, () => unknown][] = [
    [
      "a toolbar mark",
      () => {
        store().setSelection(["/dup1"]);
        return store().applyBulkDecision("ignore");
      },
      () => store().undoBulk(),
    ],
    ["Set Action", () => setAction("__ignore__"), () => store().undoBulk()],
  ];
  beforeEach(async () => {
    void store().setDecisions(["/dup1"], "delete");
    await answerAll();
    void store().setDecisions(["/dup1"], "");
    await lose();
    // The window has not read that it is clear by now.
    expect([inFile("/dup1").decision, shown("/dup1")]).toEqual(["", "delete"]);
  });

  it.each(presses)("does not come back with the Undo of %s", async (_name, press, undo) => {
    void press();
    await answerAll();
    expect(inFile("/dup1").decision).toBe("ignore");
    void undo();
    await answerAll();
    expect(inFile("/dup1").decision).toBe("");
  });

  it("does not come back with the Undo of a decision whose answer got lost as well", async () => {
    void store().decideGroup({ groupNumber: 1, deletePaths: [], lockPaths: [], source: "keep-all" });
    await lose();
    pressElsewhere();
    await answerAll();
    void store().undoGroupDecision();
    await answerAll();
    expect([inFile("/dup1").decision, list().handled.has("1")]).toEqual(["", false]);
  });
});

describe("a lock of the user's own, of which nobody knows whether it was saved", () => {
  /** Saved; its answer gets lost, and the list cannot be read. */
  async function lockUnseen(path: string) {
    void store().setLocks([path], true);
    await lose();
    expect(inFile(path).locked).toBe(true);
  }
  const mark = async (path: string) => {
    void store().setDecisions([path], "delete");
    await answerAll();
  };

  it("is not opened by the Undo of Set Action, so Execute still asks about it", async () => {
    await mark("/dup1");
    await lockUnseen("/dup1");
    setAction("__lock__");
    await answerAll();
    const { toast } = store();
    void store().undoBulk();
    await answerAll();
    expect(inFile("/dup1").locked).toBe(true);
    void store().executeDecisions();
    await answerAll();
    expect(store().execute.lockConflict).toMatchObject({ op: "execute", paths: ["/dup1"] });
    expect(list().deleted).toEqual([]);
    expect(toast).toBeNull(); // It would offer to take back what stays as it is.
  });

  it("is not opened by the Undo of a decision whose answer got lost as well", async () => {
    await lockUnseen("/best1");
    keepBest(1);
    await lose();
    pressElsewhere();
    await answerAll();
    const undone = store().undoGroupDecision();
    await answerAll();
    expect(await undone).toMatchObject({ ok: true, undo: { restored: 1, left: 0 } });
    expect([inFile("/best1").locked, inFile("/dup1").decision]).toEqual([true, ""]);
  });

  it("is asked about before a Skip, and comes back with its Undo", async () => {
    await lockUnseen("/dup1");
    void store().removeFromList(["/dup1"], [], { undoable: true });
    await answerAll();
    expect(store().execute.lockConflict).toMatchObject({ op: "remove", paths: ["/dup1"] });
    void store().removeFromList(["/dup1"], ["/dup1"], { undoable: true });
    await answerAll();
    void store().undoSkipNow();
    await answerAll();
    expect(inFile("/dup1")).toMatchObject({ outcome: "", locked: true });
  });
});

it("a question left open and the next refusal are counted together, not said twice", async () => {
  ["/dup1", "/dup2", "/best1", "/best2"].forEach((path) => (inFile(path).locked = true)); // In another window.
  void store().setDecisions(["/dup1", "/dup2"], "delete");
  await answerAll();
  expect(store().execute.lockConflict).toMatchObject({ op: "decision" });
  void store().setDecisions(["/best1", "/best2"], "ignore");
  void store().setDecisions(["/dup1"], ""); // It asks at once, so the one before is only told.
  await answerAll();
  expect(error()).toBe("4 files not saved: 409 Conflict: locked_paths");
});

describe("Undo of a decision of which nobody knows whether it was saved", () => {
  const undo = () => store().undoGroupDecision();

  it("that was never sent is not told as saved", async () => {
    keepBest(1);
    await lose("refused");
    void undo();
    await lose("answer-lost"); // the read before it is sent
    expect(error()).toContain("Undo not known");
    pressElsewhere();
    await answerAll();
    expect(error()).toBe("Group 1 not saved, still left: HTTP 500: database is locked");
  });

  it("reads the list first and takes the marks back when they are there", async () => {
    keepBest(1);
    await lose();
    const undone = undo();
    await settle();
    expect(server.travelling.map(({ route }) => route)).toEqual(["/api/manifest"]);
    await answerAll();
    expect(await undone).toEqual({
      ok: true,
      undo: { restored: 2, left: 0, isReopened: true },
    });
    expect([inFile("/dup1").decision, list().handled.has("1")]).toEqual(["", false]);
    expect([error(), store().groupDecision]).toEqual([null, null]);
  });

  it("claims nothing when they are not there: the decision is told as not saved", async () => {
    keepBest(1);
    await lose("refused");
    const undone = undo();
    await answerAll();
    expect(await undone).toEqual({ ok: false, reason: "nothing" });
    expect(error()).toContain("Group 1 not saved");
    expect(store().toast).toBeNull();
  });

  it("claims nothing while the list still cannot be read, and stays offered", async () => {
    keepBest(1);
    await lose();
    const undone = undo();
    await lose("answer-lost"); // the read before it is sent
    expect(await undone).toMatchObject({ ok: false, reason: "not_known" });
    expect(error()).toContain("Undo not known");
    expect(error()).not.toContain("not saved");
    expect(store().toast).toMatchObject({ kind: "keep-best", undoing: false });
    void undo();
    await answerAll();
    expect(inFile("/dup1").decision).toBe("");
    expect(error()).toBeNull();
  });

  it("whose own answer got lost is told as done, or as not saved, by the next read", async () => {
    for (const how of ["answer-lost", "refused"] as const) {
      keepBest(1);
      await answerAll();
      void undo();
      await lose(how);
      expect(error()).toContain("Undo not known");
      expect(store().toast).toMatchObject({ kind: "keep-best", undoing: false });
      pressElsewhere();
      await answerAll();
      if (how === "refused") {
        expect(error()).toContain("Undo not saved");
        expect([store().toast?.kind, shown("/dup1")]).toEqual(["keep-best", "delete"]);
      } else {
        expect([store().groupDecision, shown("/dup1")]).toEqual([null, ""]);
        expect(error()).toBe("Undo saved after all");
      }
    }
  });
});

describe("other presses of which nobody knows whether they were saved", () => {
  it("a mark on a file is told as saved after all, for it has no Undo", async () => {
    void store().setDecisions(["/dup1"], "delete");
    await lose();
    expect(error()).toBe("1 file not known: Failed to fetch");
    pressElsewhere();
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toBe("1 file saved after all");
  });

  it("Set Action is not known for good: the list cannot say what it did", async () => {
    setAction("delete");
    await lose();
    expect(error()).toBe("Set Action not known: Failed to fetch");
    pressElsewhere();
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toBe("Set Action not known: Failed to fetch");
    await answerAll();
    pressElsewhere();
    expect(error()).toBeNull();
  });

  it("Set Action is told as well when the list can be read at once", async () => {
    setAction("delete");
    await step("answer-lost");
    await answerAll();
    expect(shown("/dup1")).toBe("delete");
    expect(error()).toBe("Set Action not known: Failed to fetch");
  });

  it("a Skip and its Undo are never called 'not saved'", async () => {
    void store().removeFromList(["/dup1"], [], { undoable: true });
    await lose();
    expect(error()).toBe("1 file not known: Failed to fetch");
    void store().removeFromList(["/dup2"], [], { undoable: true });
    await answerAll();
    void store().undoSkipNow();
    await lose();
    expect(error()).toBe("Undo not known: Failed to fetch");
    expect(store().toast).toMatchObject({ kind: "skip-now", undoing: false });
  });
});
