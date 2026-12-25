// R-REVIEW-7: in the list, the clip of a Live Photo goes where its photos go: with every
// mark, with Keep best, and with their Undo. The clip is marked by the same request as
// its photo.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clipMarks, splitClips } from "../lib/decide/clips";
import { savedMark } from "../lib/decide/types";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
import { answeredMarks } from "./presses";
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
/** The buttons of the lock dialog (LockConfirmDialog.tsx). */
const answerQuestion = (isUnlocking: boolean) => {
  const { paths, decision, opts } = answeredMarks(question()!, isUnlocking);
  useAppStore.setState((s) => {
    s.execute.lockConflict = null;
  });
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

  const setAction = (pattern: string, action: string) => {
    useAppStore.setState((s) => {
      Object.assign(s.action, { field: "File Name", pattern, action });
    });
    return press(() => store().applyBulkDecide());
  };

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

  it("of a lock on a marked clip does not depend on what was pressed on its photo", async () => {
    await mark("delete", "/dup.heic");
    await setAction("dup.mov", "__lock__");
    await mark("delete", "/dup.heic");
    await press(() => store().undoBulk());
    expect(list().rows.find((row) => row.path === "/dup.mov")!.locked).toBe(false);
  });
});

describe("Undo of 'Skip now' and the delete mark of a clip", () => {
  const skip = (...paths: string[]) =>
    press(() => store().removeFromList(paths, [], { undoable: true }));
  const undoSkip = () => press(() => store().undoSkipNow());
  const saved = (path: string) => list().rows.find((row) => row.path === path)!;
  const inReview = () => list().rows.filter((row) => row.outcome === "").map((row) => row.path);
  /** The buttons of the question about files that were locked meanwhile. */
  const answerRestore = (isUnlocking: boolean) => {
    const { originalPaths, paths, relock, undoId } = question()!;
    useAppStore.setState((s) => {
      s.execute.lockConflict = null;
      s.toast = null; // It can have gone while the question was open.
    });
    const [files, confirmedLocked] = isUnlocking
      ? [originalPaths!, paths]
      : [originalPaths!.filter((path) => !paths.includes(path)), []];
    return press(() => store().restoreToReview(files, { confirmedLocked, relock, undoId }));
  };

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
