// R-REVIEW-7: in the list, the clip of a Live Photo goes where its photos go: with every
// mark, with Keep best, and with their Undo. The clip is marked by the same request as
// its photo.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { describeApiError } from "../lib/apiErrorText";
import { clipMarks, splitClips } from "../lib/decide/clips";
import { savedMark } from "../lib/decide/types";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { answeredExecute, answeredMarks } from "./presses";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const start = useAppStore.getState();
const store = () => useAppStore.getState();
const question = () => store().execute.lockConflict;

/** `x.heic` and `x.mov` are the Live Photo x; a folder can come before: `/copy/x.mov`. */
function file(path: string, also: Partial<SavedRow> = {}): SavedRow {
  const [name, kind] = path.split("/").pop()!.split(".");
  const folder = path.slice(0, path.lastIndexOf("/") + 1);
  return {
    path,
    group: "1",
    decision: "",
    locked: false,
    suggestion: null,
    outcome: "",
    folder,
    isVideo: kind === "mov",
    capture: name,
    ...also,
  };
}
/** Two Live Photos of one scene; `best` is the one to keep. */
const pair = (): SavedRow[] => [
  file("/best.heic", { suggestion: "keep" }),
  file("/best.mov"),
  file("/dup.heic", { suggestion: "delete" }),
  file("/dup.mov"),
];
const edited = (rows: SavedRow[], path: string, also: Partial<SavedRow>) =>
  rows.map((row) => (row.path === path ? { ...row, ...also } : row));

let server: FakeReviewServer;
/** The bodies of the requests that write. */
let writes: { decisions?: { file_path: string; decision: string }[] }[];
const list = () => server.lists.get(LIST)!;
/** The files that are marked for delete, or skipped (`path:ignore`). */
const marked = () =>
  list()
    .rows.filter((row) => row.decision !== "")
    .map((row) => (row.decision === "delete" ? row.path : `${row.path}:${row.decision}`));
const markedOnScreen = () =>
  store()
    .manifest.groups.flatMap((g) => g.items)
    .filter((row) => row.user_decision === "delete")
    .map((row) => row.file_path);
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
async function open(rows: SavedRow[]) {
  useAppStore.setState(start, true);
  server = new FakeReviewServer(new Map([[LIST, new SavedList(rows)]]));
  vi.stubGlobal("fetch", server.fetch);
  void store().loadManifest(LIST);
  await answerAll();
  writes = [];
  server.onSent = (body) => {
    if ("manifest_path" in body) writes.push(body as (typeof writes)[0]);
  };
}
async function press(run: () => unknown) {
  void run();
  await answerAll();
}
const mark = (decision: "" | "delete" | "ignore", ...paths: string[]) =>
  press(() => store().setDecisions(paths, decision));
const toolbar = (decision: "" | "delete" | "ignore", ...paths: string[]) => {
  store().setSelection(paths);
  return press(() => store().applyBulkDecision(decision));
};
const keepBest = (askAboutLocks = false) => press(() => store().keepBest(1, { askAboutLocks }));
const setAction = (pattern: string, action: string, skipLocked = false, lockedCount = 0) => {
  useAppStore.setState((s) => {
    Object.assign(s.action, { field: "File Name", pattern, action });
  });
  return press(() => store().applyBulkDecide({ skipLocked, lockedCount }));
};
const skip = (...paths: string[]) =>
  press(() => store().removeFromList(paths, [], { undoable: true }));
const undoSkip = () => press(() => store().undoSkipNow());
const saved = (path: string) => list().rows.find((row) => row.path === path)!;
const inReview = () => list().rows.filter((row) => row.outcome === "").map((row) => row.path);
/** The files that Execute would delete. */
const toDelete = () => marked().filter((path) => inReview().includes(path));
const closeQuestion = () =>
  useAppStore.setState((s) => {
    s.execute.lockConflict = null;
  });
/** The buttons of the lock dialog (LockConfirmDialog.tsx). */
const answerQuestion = (isUnlocking: boolean) => {
  const { paths, decision, opts } = answeredMarks(question()!, isUnlocking);
  closeQuestion();
  return press(() => store().setDecisions(paths, decision, opts));
};

beforeEach(() => open(pair()));
afterEach(async () => {
  await answerAll();
  useAppStore.setState(start, true);
  vi.unstubAllGlobals();
});

describe("a photo that is marked for delete takes its clip along", () => {
  const expectBothByOneRequest = () => {
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
    expect(markedOnScreen()).toEqual(marked());
    expect(writes).toHaveLength(1);
  };

  it("one mark: both are marked by one request", async () => {
    await mark("delete", "/dup.heic");
    expectBothByOneRequest();
  });

  it("the toolbar: both are marked by one request", async () => {
    await toolbar("delete", "/dup.heic");
    expectBothByOneRequest();
  });

  it("Keep best: both are marked by one request", async () => {
    await keepBest();
    expectBothByOneRequest();
  });

  it("the window shows it at once, and takes both back when it was not saved", async () => {
    void store().setDecisions(["/dup.heic"], "delete");
    expect(markedOnScreen()).toEqual(["/dup.heic", "/dup.mov"]);
    await step("refused");
    await answerAll();
    expect(markedOnScreen()).toEqual([]);
    expect(store().manifest.error).toMatch(/^2 files not saved/);
  });

  it("marks what 'Decide one by one' marks for the same photos", async () => {
    await open([...pair(), file("/copy/dup.heic"), file("/copy/dup.mov")]);
    await mark("delete", "/dup.heic", "/best.heic");
    const split = splitClips(store().manifest.groups[0].items);
    const choice = new Map(split.pictures.map((row) => [row.file_path, savedMark(row)]));
    const inView = [...clipMarks(split, choice)].filter(([, is]) => is === "delete");
    expect(inView.map(([path]) => path)).toEqual(marked().filter((path) => path.endsWith("mov")));
  });
});

describe("a clip stays while a photo of it stays", () => {
  it("one of two stills of the photo is marked, then the other one", async () => {
    await open([...pair(), file("/dup.jpg")]);
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic"]);
    await mark("delete", "/dup.jpg");
    expect(marked()).toEqual(["/dup.heic", "/dup.mov", "/dup.jpg"]);
  });

  it("the only clip of a photo whose copy in another folder stays", async () => {
    const rows = [...pair(), file("/copy/dup.heic")];
    await open(rows);
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic"]);
    await mark("delete", "/copy/dup.heic"); // Now nothing needs it any more.
    expect(marked()).toEqual(["/dup.heic", "/dup.mov", "/copy/dup.heic"]);

    await open(edited(rows, "/copy/dup.heic", { suggestion: "keep" }));
    await keepBest();
    expect(marked()).toEqual(["/dup.heic"]);
  });

  const besideAMarkedClip = (also: Partial<SavedRow>) => [
    file("/dup.heic"),
    file("/dup.jpg"),
    file("/dup.mov", { decision: "delete", ...also }),
    file("/copy/dup.heic"),
    file("/copy/dup.mov"),
  ];

  it("the last clip of a photo whose own clip is marked already", async () => {
    await open(besideAMarkedClip({}));
    await mark("delete", "/dup.jpg", "/copy/dup.heic"); // `/dup.heic` stays.
    expect(marked()).toEqual(["/dup.jpg", "/dup.mov", "/copy/dup.heic"]);
  });

  it("the last clip of a photo whose own clip is marked and locked", async () => {
    await open(besideAMarkedClip({ locked: true }));
    await mark("delete", "/dup.jpg", "/copy/dup.heic");
    expect(marked()).toEqual(["/dup.jpg", "/dup.mov", "/copy/dup.heic"]);
  });

  it("a clip that is marked by itself marks no photo", async () => {
    await mark("delete", "/dup.mov");
    expect(marked()).toEqual(["/dup.mov"]);
  });

  it("Keep best leaves the photo that is locked, and so its clip", async () => {
    await open(edited(pair(), "/dup.heic", { locked: true }));
    await keepBest();
    expect(marked()).toEqual([]);
  });
});

describe("a photo that is not to be deleted any more frees its clip", () => {
  it.each([
    ["Keep", "", []],
    ["Skip", "ignore", ["/dup.heic:ignore"]],
  ] as const)("%s", async (_name, decision, left) => {
    await mark("delete", "/dup.heic");
    expect(marked()).toContain("/dup.mov");
    await mark(decision, "/dup.heic");
    expect(marked()).toEqual(left);
  });

  it("Keep best, for a clip that was marked by itself while its photo is the best", async () => {
    await mark("delete", "/best.mov");
    await keepBest();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("also a clip that the user had marked himself before: less is deleted", async () => {
    await mark("delete", "/dup.mov");
    await mark("delete", "/dup.heic");
    await mark("", "/dup.heic");
    expect(marked()).toEqual([]);
  });

  it("a clip that he has kept since stays kept when the photo is marked once more", async () => {
    await mark("delete", "/dup.heic");
    await mark("", "/dup.mov");
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic"]);
  });

  it("Keep best does mark that clip: it decides the whole group, and has an Undo", async () => {
    await mark("delete", "/dup.heic");
    await mark("", "/dup.mov");
    await keepBest();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
    await press(() => store().undoGroupDecision());
    expect(marked()).toEqual(["/dup.heic"]);
  });

  it("nor does a mark on the copy of the photo take the clip that he has kept", async () => {
    await open([...pair(), file("/copy/dup.heic"), file("/copy/dup.mov")]);
    await mark("delete", "/dup.heic");
    await mark("", "/dup.mov");
    await mark("delete", "/copy/dup.heic");
    expect(marked()).toEqual(["/dup.heic", "/copy/dup.heic", "/copy/dup.mov"]);
  });

  it("a clip on Skip stays on Skip", async () => {
    await mark("ignore", "/dup.mov");
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic", "/dup.mov:ignore"]);
    await keepBest();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov:ignore"]);
  });
});

describe("Keep best, when only a clip was kept and nothing is locked", () => {
  it("marks nothing, for no file would stay, and tells of no lock", async () => {
    await open([
      file("/one.heic", { decision: "delete" }),
      file("/one.mov"),
      file("/two.heic", { decision: "delete" }),
    ]);
    await keepBest();
    expect(writes).toEqual([]);
    expect(marked()).toEqual(["/one.heic", "/two.heic"]);
    const said = describeApiError(store().manifest.error!, (_key, english) => english);
    expect(said.detail).toBe(
      "No file of this group would be kept, so nothing was marked. Choose the file to keep yourself."
    );
  });
});

describe("a locked clip", () => {
  const isLocked = () => list().rows.find((row) => row.path === "/dup.mov")!.locked;
  beforeEach(() => open(edited(pair(), "/dup.mov", { locked: true })));

  it("a mark asks and names it, and nothing is written before the answer", async () => {
    await mark("delete", "/dup.heic");
    expect(question()?.paths).toEqual(["/dup.mov"]);
    expect(writes).toEqual([]);
    await answerQuestion(true);
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
    expect(isLocked()).toBe(false);
  });

  it("'Unlocked only' marks the photo, leaves the clip, and does not ask again", async () => {
    await mark("delete", "/dup.heic");
    await answerQuestion(false);
    expect(question()).toBeNull();
    expect(marked()).toEqual(["/dup.heic"]);
    expect(isLocked()).toBe(true);
  });

  it("the toolbar and the Keep best button leave it and count it", async () => {
    await toolbar("delete", "/dup.heic");
    expect(store().toast).toMatchObject({ affectedCount: 1, lockedCount: 1 });
    await toolbar("", "/dup.heic");
    await keepBest();
    expect(store().groupDecision).toMatchObject({ lockedLeft: 1 });
    expect(marked()).toEqual(["/dup.heic"]);
    expect(isLocked()).toBe(true);
  });

  it("Keep best from the menu asks and names it", async () => {
    await keepBest(true);
    expect(question()?.paths).toEqual(["/dup.mov"]);
    expect(writes).toEqual([]);
  });

  it("a lock that another window has set is asked about, too", async () => {
    await open(pair());
    list().rows.find((row) => row.path === "/dup.mov")!.locked = true;
    await mark("delete", "/dup.heic");
    expect(question()?.paths).toEqual(["/dup.mov"]);
    expect(marked()).toEqual([]);
  });
});

describe("Undo", () => {
  it.each([
    ["the toolbar", () => toolbar("delete", "/dup.heic"), () => store().undoBulk()],
    ["Keep best", () => keepBest(), () => store().undoGroupDecision()],
  ])("%s: photo and clip go back in one request", async (_name, run, undo) => {
    await run();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
    writes = [];
    await press(undo);
    expect(marked()).toEqual([]);
    expect(writes).toHaveLength(1);
  });

  it("the messages count the clip", async () => {
    await toolbar("delete", "/dup.heic", "/best.heic");
    expect(store().toast).toMatchObject({ affectedCount: 4, lockedCount: 0 });
    await mark("ignore", "/best.heic");
    await press(() => store().undoBulk());
    // Touched since: the best photo and, with it, its clip.
    expect(store().toast).toMatchObject({ kind: "undone", affectedCount: 2, leftCount: 2 });
    expect(marked()).toEqual(["/best.heic:ignore"]);
  });

  it("of Skip: the clip goes back to its delete mark with the photo", async () => {
    await mark("delete", "/dup.heic");
    await toolbar("ignore", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic:ignore"]);
    await press(() => store().undoBulk());
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("does not mark the clip again when the photo was kept since", async () => {
    await mark("delete", "/dup.heic");
    await toolbar("", "/dup.heic");
    await mark("", "/dup.heic");
    await press(() => store().undoBulk());
    expect(marked()).toEqual([]);
  });

  it("of Set Action: the same", async () => {
    await mark("delete", "/dup.heic");
    await setAction("dup", "");
    await mark("", "/dup.heic");
    await press(() => store().undoBulk());
    expect(marked()).toEqual([]);
  });

  it("of Keep best: the clip it has freed is not marked again when its photo stays", async () => {
    await mark("delete", "/best.heic");
    await keepBest();
    await mark("", "/best.heic");
    await press(() => store().undoGroupDecision());
    expect(marked()).toEqual([]);
  });

  it("of a decided group: the same", async () => {
    await mark("delete", "/best.heic");
    const deletePaths = ["/dup.heic", "/dup.mov"];
    await press(() =>
      store().decideGroup({ groupNumber: 1, deletePaths, lockPaths: [], source: "view" })
    );
    await mark("", "/best.heic");
    await press(() => store().undoGroupDecision());
    expect(marked()).toEqual([]);
  });

  it("a copy in another folder that stays with a clip of its own does not count", async () => {
    await open([...pair(), file("/copy/dup.heic"), file("/copy/dup.mov")]);
    await mark("delete", "/dup.heic");
    await toolbar("", "/dup.heic");
    await mark("", "/copy/dup.heic");
    await press(() => store().undoBulk());
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("the last clip of a copy that stays is not marked again", async () => {
    await open([...pair(), file("/copy/dup.heic")]);
    await mark("delete", "/dup.heic", "/copy/dup.heic");
    await toolbar("", "/dup.heic");
    await mark("", "/copy/dup.heic");
    await press(() => store().undoBulk());
    expect(marked()).toEqual(["/dup.heic"]);
  });

  it("a photo that it lets stay takes its clip off, whoever has marked the clip", async () => {
    // The copy is marked first; then its original takes the clip along.
    const layouts = [
      { copy: "/copy/dup.heic", original: "/dup.heic" },
      { copy: "/dup.jpg", original: "/dup.heic" },
    ];
    for (const { copy, original } of layouts) {
      await open([...pair(), file(copy)]);
      await toolbar("delete", copy);
      await mark("delete", original);
      expect(marked()).toHaveLength(3);
      writes = [];
      await press(() => store().undoBulk());
      expect(marked()).toEqual([original]);
      expect(markedOnScreen()).toEqual([original]);
      expect(writes).toHaveLength(1);
      expect(store().toast).toBeNull();
      expect(store().manifest.error).toBeNull();
    }
  });

  it("of Set Action and of Keep best: the same", async () => {
    const copy = "/copy/dup.heic";
    await open([...pair(), file(copy)]);
    await setAction("copy", "delete");
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic", "/dup.mov", copy]);
    await press(() => store().undoBulk());
    expect(marked()).toEqual(["/dup.heic"]);

    const best = file("/best.jpg", { suggestion: "keep" });
    const other = file(copy, { suggestion: "delete" });
    await open([best, file("/dup.heic"), file("/dup.mov"), other]);
    await keepBest();
    expect(marked()).toEqual([copy]);
    await mark("delete", "/dup.heic");
    expect(marked()).toEqual(["/dup.heic", "/dup.mov", copy]);
    await press(() => store().undoGroupDecision());
    expect(marked()).toEqual(["/dup.heic"]);
  });

  it("a clip that was marked by itself before the action stays marked", async () => {
    await mark("delete", "/dup.mov");
    await toolbar("delete", "/dup.heic");
    await press(() => store().undoBulk());
    expect(marked()).toEqual(["/dup.mov"]);
  });

  it("a clip that it takes off and that was locked is asked about; left out, it stays", async () => {
    for (const isUnlocking of [true, false]) {
      await open([...pair(), file("/copy/dup.heic")]);
      await toolbar("delete", "/copy/dup.heic");
      await mark("delete", "/dup.heic");
      saved("/dup.mov").locked = true; // in another window
      await press(() => store().undoBulk());
      expect(question()).toMatchObject({ op: "undo", paths: ["/dup.mov"] });
      closeQuestion();
      const paths = ["/dup.mov"];
      const answer = isUnlocking ? { confirmedLocked: paths } : { excludePaths: paths };
      await press(() => store().undoBulk(answer));
      expect(question()).toBeNull();
      expect(marked()).toEqual(isUnlocking ? ["/dup.heic"] : ["/dup.heic", "/dup.mov"]);
    }
  });

  it("of a lock on a marked clip does not depend on what was pressed on its photo", async () => {
    await mark("delete", "/dup.heic");
    await setAction("dup.mov", "__lock__");
    await mark("delete", "/dup.heic");
    await press(() => store().undoBulk());
    expect(list().rows.find((row) => row.path === "/dup.mov")!.locked).toBe(false);
  });
});

describe("Undo of 'Skip now' and the delete mark of a clip", () => {
  /** The buttons of the question about files that were locked meanwhile. */
  const answerRestore = (isUnlocking: boolean) => {
    const { paths, relock, freed, undoId } = question()!;
    const files = answeredMarks(question()!, isUnlocking).paths;
    useAppStore.setState((s) => {
      s.execute.lockConflict = null;
      s.toast = null; // It can have gone while the question was open.
    });
    const answer = isUnlocking ? { confirmedLocked: paths } : { leftForLock: paths };
    return press(() => store().restoreToReview(files, { ...answer, relock, freed, undoId }));
  };

  it("a clip that the Skip had freed is asked about when it was locked meanwhile", async () => {
    for (const isUnlocking of [true, false]) {
      await open(pair());
      await mark("delete", "/dup.heic");
      await skip("/dup.heic");
      saved("/dup.mov").locked = true; // in another window
      await undoSkip();
      expect(question()).toMatchObject({ op: "restore", paths: ["/dup.mov"] });
      await answerRestore(isUnlocking);
      expect(toDelete()).toEqual(isUnlocking ? ["/dup.heic", "/dup.mov"] : ["/dup.heic"]);
    }
  });

  it("the clip comes back unmarked when its photo was kept meanwhile", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.mov");
    await mark("", "/dup.heic");
    await undoSkip();
    expect(marked()).toEqual([]);
    expect(markedOnScreen()).toEqual([]);
    expect(inReview()).toHaveLength(4);
    expect(store().toast).toBeNull(); // It is back: nothing was left out.
  });

  it("the clip comes back marked when its photo is marked", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.mov");
    await undoSkip();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);

    await skip("/dup.mov");
    await mark("", "/dup.heic");
    await mark("delete", "/dup.heic");
    await undoSkip();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("photo and clip that were skipped together come back as they were", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.heic", "/dup.mov");
    await undoSkip();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
    expect(inReview()).toHaveLength(4);
  });

  it("a clip the user had marked by itself comes back marked", async () => {
    await mark("delete", "/dup.mov");
    await skip("/dup.mov");
    await undoSkip();
    expect(marked()).toEqual(["/dup.mov"]);
  });

  it("but not when he has pressed Keep on its photo since", async () => {
    await mark("delete", "/dup.mov");
    await skip("/dup.mov");
    await mark("", "/dup.heic");
    await undoSkip();
    expect(marked()).toEqual([]);
  });

  it("the clip comes back unmarked when its photo is kept while the Undo is on its way", async () => {
    // Before the server has it, and after.
    for (const stages of [0, 1]) {
      await open(pair());
      await mark("delete", "/dup.heic");
      await skip("/dup.mov");
      void store().undoSkipNow();
      for (let i = 0; i < stages; i++) await step();
      await mark("", "/dup.heic");
      expect(inReview()).toHaveLength(4);
      expect(marked()).toEqual([]);
    }
  });

  it("Keep best while the Undo is on its way is refused and told: the group has the clip again", async () => {
    for (const stages of [0, 1]) {
      await open(pair());
      await mark("delete", "/best.heic");
      await skip("/best.mov");
      void store().undoSkipNow();
      for (let i = 0; i < stages; i++) await step();
      await keepBest();
      expect(marked()).toEqual(["/best.heic", "/best.mov"]);
      expect(store().manifest.error).toMatch(/409 Conflict: group_changed$/);
    }
  });

  it("the same after the question about a file that was locked meanwhile", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.mov");
    await mark("", "/dup.heic");
    saved("/dup.mov").locked = true; // in another window
    await undoSkip();
    expect(question()).toMatchObject({ op: "restore", paths: ["/dup.mov"] });
    await answerRestore(true);
    expect(marked()).toEqual([]);
    expect(inReview()).toHaveLength(4);
  });

  it("the clip comes back unmarked when the answer leaves its photo out", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.heic", "/dup.mov");
    saved("/dup.heic").locked = true;
    await undoSkip();
    await answerRestore(false);
    expect(inReview()).toEqual(["/best.heic", "/best.mov", "/dup.mov"]);
    expect(saved("/dup.mov").decision).toBe("");
  });

  it("the clip of a photo that was skipped before never comes back with a mark that was not shown", async () => {
    for (const isShown of [false, true]) {
      await open(edited(pair(), "/best.heic", { outcome: "ignored" }));
      saved("/best.mov").decision = "delete"; // in another window
      if (isShown) await press(() => store().loadManifest(LIST));
      await skip("/best.mov");
      await undoSkip();
      expect(inReview()).toContain("/best.mov");
      expect(marked()).toEqual(isShown ? ["/best.mov"] : []);
    }
  });

  it("a photo that comes back frees its clip also when no list shows the clip any more", async () => {
    await open([file("/best.jpg"), file("/dup.heic"), file("/dup.mov")]);
    await skip("/dup.heic");
    // All three before the first answer. The second Skip leaves the clip alone in its group.
    void store().setDecisions(["/dup.mov"], "delete");
    void store().removeFromList(["/best.jpg"], [], { undoable: true });
    await undoSkip();
    expect(inReview()).toEqual(["/dup.heic", "/dup.mov"]);
    expect(marked()).toEqual([]);
    expect(markedOnScreen()).toEqual([]);
  });

  it("a copy that comes back unmarked frees the clip that was marked since", async () => {
    await open([...pair(), file("/copy/dup.heic")]);
    await skip("/copy/dup.heic");
    await mark("delete", "/dup.heic");
    expect(toDelete()).toEqual(["/dup.heic", "/dup.mov"]);
    await undoSkip();
    expect(inReview()).toHaveLength(5);
    expect(toDelete()).toEqual(["/dup.heic"]);
    expect(markedOnScreen()).toEqual(["/dup.heic"]);
    expect(store().toast).toBeNull(); // The copy is back: nothing was left out.
  });

  it("a clip that the prune took along comes back as it was, with its photo", async () => {
    await open([file("/best.jpg"), file("/dup.heic"), file("/dup.mov")]);
    server.settings["ui.prune_singletons"] = "always";
    await mark("delete", "/dup.heic");
    await skip("/best.jpg", "/dup.heic");
    expect(inReview()).toEqual([]);
    await undoSkip();
    expect(inReview()).toHaveLength(3);
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("a clip that the prune took along comes back unmarked without its photo", async () => {
    await open([file("/best.jpg"), file("/dup.heic"), file("/dup.mov")]);
    server.settings["ui.prune_singletons"] = "always";
    await mark("delete", "/dup.heic");
    await skip("/best.jpg", "/dup.heic");
    saved("/dup.heic").locked = true;
    await undoSkip();
    await answerRestore(false);
    expect(inReview()).toEqual(["/best.jpg", "/dup.mov"]);
    expect(saved("/dup.mov").decision).toBe("");
  });
});

describe("a photo that is skipped stays on the disk, so its clip is not deleted", () => {
  const unmarkOf = () => writes.map((body) => (body as { unmark?: string[] }).unmark);
  /** The buttons of the question about a Skip. */
  const answerSkip = (isUnlocking: boolean) => {
    const { paths: locked } = question()!;
    const { paths } = answeredMarks(question()!, isUnlocking);
    closeQuestion();
    return press(() =>
      isUnlocking
        ? store().removeFromList(paths, locked, { undoable: true })
        : store().removeFromList(paths, [], { undoable: true, leftForLock: locked })
    );
  };

  it("Skip now frees the clip in the same request, counts it, and its Undo gives both back", async () => {
    await mark("delete", "/dup.heic");
    writes = [];
    await skip("/dup.heic");
    expect(toDelete()).toEqual([]);
    expect(markedOnScreen()).toEqual([]);
    expect(inReview()).toContain("/dup.mov"); // It is not skipped itself.
    expect(unmarkOf()[0]).toEqual(["/dup.mov"]);
    expect(store().toast).toMatchObject({ kind: "skip-now", affectedCount: 1, freedCount: 1 });

    await undoSkip();
    expect(toDelete()).toEqual(["/dup.heic", "/dup.mov"]);
    expect(markedOnScreen()).toEqual(toDelete());
  });

  it("also a clip that the user had marked by itself, and its Undo marks it again", async () => {
    await mark("delete", "/dup.mov");
    await skip("/dup.heic");
    expect(toDelete()).toEqual([]);
    await undoSkip();
    expect(toDelete()).toEqual(["/dup.mov"]);
  });

  it("the Undo leaves a clip alone that he has pressed something on since", async () => {
    await mark("delete", "/dup.heic");
    await skip("/dup.heic");
    await mark("", "/dup.mov");
    await undoSkip();
    expect(toDelete()).toEqual(["/dup.heic"]);
  });

  it("the Undo also finds the clip when its group had gone from the list", async () => {
    await open([file("/best.jpg"), file("/dup.heic"), file("/dup.mov")]);
    await mark("delete", "/dup.heic");
    await skip("/best.jpg", "/dup.heic");
    expect(store().manifest.groups).toEqual([]);
    expect(toDelete()).toEqual([]);
    await undoSkip();
    expect(toDelete()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("a locked clip is asked about by name; 'Unlocked only' skips the photo and leaves it", async () => {
    for (const isUnlocking of [true, false]) {
      await open(
        pair().map((row) =>
          row.capture === "dup" ? { ...row, decision: "delete", locked: row.isVideo } : row
        ) as SavedRow[]
      );
      await skip("/dup.heic");
      expect(question()).toMatchObject({ op: "remove", paths: ["/dup.mov"] });
      expect(inReview()).toHaveLength(4);
      await answerSkip(isUnlocking);
      expect(question()).toBeNull();
      expect(inReview()).not.toContain("/dup.heic");
      expect(toDelete()).toEqual(isUnlocking ? [] : ["/dup.mov"]);
      expect(saved("/dup.mov").locked).toBe(!isUnlocking);
    }
  });

  it("no later mark on another still, and no Keep best, marks the clip", async () => {
    await open([...pair(), file("/dup.jpg", { suggestion: "delete" })]);
    await skip("/dup.heic");
    await mark("delete", "/dup.jpg");
    expect(toDelete()).toEqual(["/dup.jpg"]);
    await mark("", "/dup.jpg");
    await keepBest();
    expect(toDelete()).toEqual(["/dup.jpg"]);
  });

  it("nor a mark on the photo that comes while Execute is skipping it", async () => {
    await open([
      ...edited(pair(), "/dup.heic", { decision: "ignore" }),
      file("/other.jpg"),
    ]);
    void store().executeDecisions();
    await step(); // It has done its work; the window does not know yet.
    await mark("delete", "/dup.heic");
    expect(saved("/dup.heic").outcome).toBe("ignored");
    expect(toDelete()).toEqual([]);
  });

  it.each([
    ["Keep", ""],
    ["Skip", "ignore"],
  ] as const)("%s on a photo that is not marked frees a clip marked by itself", async (_n, to) => {
    await mark("delete", "/dup.mov");
    await mark(to, "/dup.heic");
    expect(toDelete()).toEqual([]);
  });
});

describe("Set Action", () => {
  it.each([
    ["Keep", ""],
    ["Skip", "__ignore__"],
  ])("%s on the photo alone frees its clip, and its Undo gives both back", async (_n, action) => {
    await mark("delete", "/dup.heic");
    await setAction("dup.heic", action);
    expect(toDelete()).toEqual([]);
    expect(store().toast).toMatchObject({ affectedCount: 2 });
    await press(() => store().undoBulk());
    expect(toDelete()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("delete marks only the files that its pattern finds", async () => {
    await setAction("dup.heic", "delete");
    expect(marked()).toEqual(["/dup.heic"]);
    await open(pair());
    await setAction("dup.mov", "delete");
    expect(marked()).toEqual(["/dup.mov"]);
  });

  it("'Done, as marked' before its answer does not mark the clip again, and that is told", async () => {
    await mark("delete", "/dup.mov");
    void setAction("dup.heic", "__ignore__");
    void store().keepAsMarked(1); // The window still shows the clip as marked.
    await answerAll();
    expect(toDelete()).toEqual([]);
    expect(markedOnScreen()).toEqual([]);
    expect(store().manifest.error).toBe("1 file not saved");
  });
});

describe("photo and clip are both chosen, and the photo is left for its lock", () => {
  const both = ["/dup.heic", "/dup.mov"];
  beforeEach(() => open(edited(pair(), "/dup.heic", { locked: true })));

  it.each([
    ["the toolbar", () => toolbar("delete", ...both)],
    ["'Unlocked only'", () => mark("delete", ...both).then(() => answerQuestion(false))],
    ["Set Action", () => setAction("dup", "delete", true)],
  ])("%s marks the clip neither", async (_name, run) => {
    await run();
    expect(question()).toBeNull();
    expect(marked()).toEqual([]);
    expect(markedOnScreen()).toEqual([]);
    expect(store().manifest.error).toBeNull();
  });

  it("the other files that were chosen are marked, and only the lock is counted", async () => {
    await toolbar("delete", ...both, "/best.heic");
    expect(marked()).toEqual(["/best.heic", "/best.mov"]);
    expect(store().toast).toMatchObject({ affectedCount: 2, lockedCount: 1 });
  });

  it.each([
    ["the toolbar", () => toolbar("", ...both)],
    ["Set Action", () => setAction("dup", "", true, 1)],
  ])("the message of %s counts the clip that is kept, and the lock", async (_name, run) => {
    await open(
      pair().map((row) =>
        row.capture === "dup" ? { ...row, decision: "delete", locked: !row.isVideo } : row
      )
    );
    await run();
    expect(marked()).toEqual(["/dup.heic"]);
    expect(store().toast).toMatchObject({ affectedCount: 1, lockedCount: 1 });
    await press(() => store().undoBulk());
    expect(marked()).toEqual(both);
  });

  it("a clip that is chosen without its photo is marked by itself", async () => {
    await toolbar("delete", "/dup.mov");
    expect(marked()).toEqual(["/dup.mov"]);
  });
});

describe("photo and clip are both chosen, with any marks, and the photo is locked or not", () => {
  const both = ["/dup.heic", "/dup.mov"];
  const yesOrNo = [false, true];
  const states = yesOrNo.flatMap((isLocked) =>
    yesOrNo.flatMap((isPhotoMarked) =>
      yesOrNo.map((isClipMarked) => ({ isLocked, isPhotoMarked, isClipMarked }))
    )
  );
  const markOf = (isMarked: boolean) => (isMarked ? "delete" : "");
  const openWith = ({ isLocked, isPhotoMarked, isClipMarked }: (typeof states)[0]) =>
    open([
      file(both[0], { locked: isLocked, decision: markOf(isPhotoMarked) }),
      file(both[1], { decision: markOf(isClipMarked) }),
      file("/other.jpg"),
    ]);
  type Press = (to: "" | "delete" | "ignore", files?: string[]) => Promise<void>;
  const ways: Record<string, Press> = {
    toolbar: (to, files = both) => toolbar(to, ...files),
    "the lock dialog": async (to, files = both) => {
      await mark(to, ...files);
      if (question()) await answerQuestion(false);
    },
    "Set Action": (to) => setAction("dup", to === "ignore" ? "__ignore__" : to, true),
  };

  const cases = Object.entries(ways).flatMap(([name, run]) =>
    states.map((state) => ({ name, run, state }))
  );

  const inWords =
    "photo locked $state.isLocked, marked $state.isPhotoMarked, clip marked $state.isClipMarked";
  describe.each(cases)(`$name: ${inWords}`, ({ run, state }) => {
    it("Keep and Skip are always done on the clip", async () => {
      for (const to of ["", "ignore"] as const) {
        await openWith(state);
        await run(to);
        expect(saved(both[1]).decision).toBe(to);
        expect(saved(both[0]).decision).toBe(state.isLocked ? markOf(state.isPhotoMarked) : to);
        expect(markedOnScreen()).toEqual(toDelete());
      }
    });

    it("Delete marks the clip only when its photo goes", async () => {
      await openWith(state);
      await run("delete");
      // The clip is left with a locked photo: only its own mark from before is there.
      const isClipMarked = state.isLocked ? state.isClipMarked : true;
      expect(saved(both[1]).decision).toBe(markOf(isClipMarked));
      if (isClipMarked && !state.isClipMarked) expect(saved(both[0]).decision).toBe("delete");
      expect(markedOnScreen()).toEqual(toDelete());
    });

    it("Delete never marks the last clip while a copy stays", async () => {
      await openWith(state);
      const copy = ["/copy/dup.heic", "/copy/dup.mov"];
      await open([...list().rows, ...copy.map((path) => file(path))]);
      await run("delete", [...both, ...copy]);
      const isPhotoStaying = saved(both[0]).decision === "";
      expect(isPhotoStaying).toBe(state.isLocked && !state.isPhotoMarked);
      const isLast = isPhotoStaying && state.isClipMarked;
      expect(saved(copy[1]).decision).toBe(markOf(!isLast));
      expect(markedOnScreen()).toEqual(toDelete());
    });
  });

  describe.each(states.map((state) => ({ state })))(inWords, ({ state }) => {
    it("'Skip now' always takes the clip out of the review", async () => {
      await openWith(state);
      await skip(...both);
      if (question()) {
        const { paths, opts } = answeredMarks(question()!, false);
        closeQuestion();
        await press(() => store().removeFromList(paths, [], { undoable: true, ...opts }));
      }
      expect(inReview()).toEqual(state.isLocked ? [both[0], "/other.jpg"] : ["/other.jpg"]);
      expect(store().toast).toMatchObject({ affectedCount: state.isLocked ? 1 : 2, freedCount: 0 });
    });
  });
});

describe("photo and clip are both chosen, and a copy in another folder stays", () => {
  const copy = "/copy/dup.heic";
  beforeEach(() => open([...pair(), file(copy)]));

  it.each([
    ["a mark", () => mark("delete", "/dup.heic", "/dup.mov")],
    ["the toolbar", () => toolbar("delete", "/dup.heic", "/dup.mov")],
    ["Set Action", () => setAction("^/dup", "delete")],
  ])("%s leaves the clip for it", async (_name, run) => {
    await run();
    expect(marked()).toEqual(["/dup.heic"]);
  });

  it("Keep on the copy also frees a clip whose photo is deleted already", async () => {
    await mark("delete", "/dup.heic", copy);
    expect(marked()).toEqual(["/dup.heic", "/dup.mov", copy]);
    list().isHeldOpen = (path) => path === copy;
    await press(() => store().executeDecisions());
    expect(list().deleted).toEqual(["/dup.heic"]);
    expect(toDelete()).toEqual(["/dup.mov", copy]);
    await mark("", copy);
    expect(toDelete()).toEqual([]);
  });
});

describe("Execute asks about a locked photo that is marked with its clip", () => {
  const isBoth = (row: SavedRow) => row.capture === "dup";
  const answerExecute = (isUnlocking: boolean) => {
    const args = answeredExecute(question()!, isUnlocking, store().manifest.groups);
    closeQuestion();
    return press(() => store().executeDecisions(args));
  };

  it.each([
    ["'Unlocked only' leaves the clip with it", false, []],
    ["'Unlock' deletes both", true, ["/dup.heic", "/dup.mov"]],
  ])("%s", async (_name, isUnlocking, deleted) => {
    await open(
      pair().map((row) =>
        isBoth(row) ? { ...row, decision: "delete", locked: !row.isVideo } : row
      ) as SavedRow[]
    );
    await press(() => store().executeDecisions());
    expect(question()).toMatchObject({ op: "execute", paths: ["/dup.heic"] });
    await answerExecute(isUnlocking);
    expect(list().deleted).toEqual(deleted);
  });
});

describe("what is no clip of a photo in its group is not touched", () => {
  const expectOnlyTheFirst = async (rows: SavedRow[]) => {
    await open([...rows, file("/best.jpg")]);
    const { path } = rows[0];
    await mark("delete", path);
    expect(writes.map((body) => body.decisions)).toEqual([[{ file_path: path, decision: "delete" }]]);
    expect(marked()).toEqual([path]);
  };

  it("the video of another photo", () => expectOnlyTheFirst([file("/dup.heic"), file("/other.mov")]));
  it("a video in another folder", () => expectOnlyTheFirst([file("/dup.heic"), file("/copy/dup.mov")]));
  it("a RAW next to its JPEG", () => expectOnlyTheFirst([file("/dup.jpg"), file("/dup.dng")]));
});

describe("the clip goes by what is saved, not by what a failed press had shown", () => {
  it("a still whose mark failed stays, and so the clip", async () => {
    await open([...pair(), file("/dup.jpg")]);
    void store().setDecisions(["/dup.jpg"], "delete");
    void store().setDecisions(["/dup.heic"], "delete");
    await step("refused");
    await answerAll();
    expect(marked()).toEqual(["/dup.heic"]);
    expect(markedOnScreen()).toEqual(marked());
  });

  it("a photo that is marked again before its first mark fails takes the clip along", async () => {
    void store().setDecisions(["/dup.heic"], "delete");
    void store().setDecisions(["/dup.heic"], "delete");
    await step("refused");
    await answerAll();
    expect(marked()).toEqual(["/dup.heic", "/dup.mov"]);
  });

  it("also when another list was opened before the request went out", async () => {
    await open([...pair(), file("/dup.jpg")]);
    (server.lists as Map<string, SavedList>).set("/data/other.db", new SavedList([]));
    list().rows.find((row) => row.path === "/dup.jpg")!.locked = true; // another window
    void store().setDecisions(["/dup.jpg"], "delete");
    void store().setDecisions(["/dup.heic"], "delete");
    void store().loadManifest("/data/other.db");
    await settle();
    // The other list is open before the first mark is refused.
    while (store().manifest.path === LIST) {
      server.travelling.at(-1)!.step();
      await settle();
    }
    await answerAll();
    expect(marked()).toEqual(["/dup.heic"]);
  });
});
