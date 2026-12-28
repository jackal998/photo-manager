// What the window shows is what Execute goes by, so it has to be what the list
// file holds. These tests press quickly, let answers come late or fail, and then
// compare the window with the server.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DecisionValue, Group } from "../api/types";
import {
  FakeReviewServer,
  SavedList,
  type SavedRow,
  type Travelling,
  type Trouble,
} from "../test/fakeReviewServer";
import { PressWitness } from "../test/pressWitness";
import { withLockedLeft } from "../lib/clipsInList";
import { findGroup } from "../lib/groupState";
import { answeredExecute, answeredMarks, stillStands } from "./presses";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const OTHER = "/data/other.db";
const start = useAppStore.getState();
const store = () => useAppStore.getState();

/** Three files: the best copy, a duplicate, and one Keep best has no opinion about. */
function group(name: string, seeds: Partial<Record<string, Partial<SavedRow>>> = {}): SavedRow[] {
  return ["best", "dup", "other"].map((part) => ({
    path: `/${part}${name}`,
    group: name,
    decision: "",
    locked: false,
    suggestion: part === "best" ? "keep" : part === "dup" ? "delete" : null,
    outcome: "",
    ...seeds[part],
  }));
}

let server: FakeReviewServer;

function serve(lists: Record<string, SavedRow[]>): void {
  const saved = Object.entries(lists).map(
    ([name, rows]) => [name, new SavedList(structuredClone(rows))] as const
  );
  server = new FakeReviewServer(new Map(saved));
}
const saved = (list = LIST) => server.lists.get(list)!;

const read = (groups: readonly Group[]) =>
  groups
    .map(
      (g) =>
        `${g.group_number}${g.handled ? " handled" : ""}: ` +
        g.items
          .map((row) =>
            [row.file_path.slice(1), row.user_decision, row.is_locked && "locked"]
              .filter(Boolean)
              .join(":")
          )
          .join(" ")
    )
    .join("\n");
const shown = () => read(store().manifest.groups);
const shownRow = (path: string) =>
  store()
    .manifest.groups.flatMap((g) => g.items)
    .find((row) => row.file_path === path)!;

/** Everything that can run without another answer has run after this. */
const settle = () => new Promise<void>((resolve) => globalThis.setImmediate(resolve));

async function step(trouble: Parameters<(typeof server.travelling)[0]["step"]>[0] = null) {
  server.travelling[0].step(trouble);
  await settle();
}
/** The oldest request does its work and its answer arrives. */
async function answer() {
  await step();
  await step();
}
async function answerAll() {
  await settle();
  while (server.travelling.length > 0) await step();
}
async function open(list = LIST) {
  const loaded = store().loadManifest(list);
  await answerAll();
  await loaded;
}

beforeEach(() => {
  useAppStore.setState(start, true);
  serve({ [LIST]: [...group("1"), ...group("2")], [OTHER]: [...group("8"), ...group("9")] });
  vi.spyOn(globalThis, "fetch").mockImplementation((...args) => server.fetch(...args));
});
afterEach(async () => {
  await answerAll(); // a request left over would hold up the next test's writes
  vi.restoreAllMocks();
});

describe("pressing on while an answer is on its way", () => {
  it("keeps a delete mark on the screen when an earlier Skip answers", async () => {
    await open();
    void store().removeFromList(["/other1"], [], { undoable: true });
    void store().setDecisions(["/dup2"], "delete");
    await answer(); // the Skip: a whole list that does not hold the new mark yet

    expect(shownRow("/dup2").user_decision).toBe("delete");
    await answerAll();
    expect(shown()).toBe(read(saved().view()));
  });

  it("shows the delete that Done as marked saved, although the mark itself failed", async () => {
    await open();
    void store().setDecisions(["/dup1"], "delete");
    void store().keepAsMarked(1);
    await step("refused");
    await answerAll();

    expect(saved().view()[0].items[1].user_decision).toBe("delete");
    expect(shown()).toBe(read(saved().view()));
  });

  it("shows what Keep best saved when it was pressed before the Undo of a bulk mark answered", async () => {
    await open();
    store().setSelection(["/other1"]);
    void store().applyBulkDecision("delete");
    await answerAll();
    void store().undoBulk();
    void store().keepBest(1, { askAboutLocks: false });
    await answerAll();

    expect(shown()).toBe(read(saved().view()));
  });

  it("does not let an older reload take back a newer mark", async () => {
    await open();
    void store().loadManifest(LIST);
    await step(); // the server has read the list; the answer is still travelling
    void store().setDecisions(["/dup1"], "delete");
    while (server.travelling.some((r) => r.route === "/api/decision")) {
      server.travelling.find((r) => r.route === "/api/decision")!.step();
      await settle();
    }
    await answerAll();

    expect(shown()).toBe(read(saved().view()));
  });

  it("shows the list again as it is when an answer got lost after the write", async () => {
    await open();
    void store().setDecisions(["/dup1"], "delete");
    await step("answer-lost");
    await answerAll();

    expect(saved().view()[0].items[1].user_decision).toBe("delete");
    expect(shown()).toBe(read(saved().view()));
  });
});

describe("opening another list while an answer is on its way", () => {
  /** Another list is on the screen; the request pressed before is still out. */
  async function openOther() {
    const waiting = [...server.travelling];
    void store().loadManifest(OTHER);
    await settle();
    while (server.travelling.some((r) => !waiting.includes(r))) {
      server.travelling.find((r) => !waiting.includes(r))!.step();
      await settle();
    }
    expect(store().manifest.path).toBe(OTHER);
  }

  it("does not put the answer of a Skip into it", async () => {
    await open();
    void store().removeFromList(["/other1"], [], { undoable: true });
    await openOther();
    await answerAll();

    expect(shown()).toBe(read(saved(OTHER).view()));
    // Its Undo would write to the list that is open now.
    expect(store().toast).toBeNull();
  });

  it("does not take a mark back in it, and says what failed", async () => {
    serve({ [LIST]: group("1"), [OTHER]: group("1", { dup: { decision: "delete" } }) });
    await open();
    void store().setDecisions(["/dup1"], "delete");
    await openOther();
    await step("refused");
    await answerAll();

    expect(shown()).toBe(read(saved(OTHER).view()));
    expect(store().manifest.error).toBe(
      "Other list: 1 file not known: HTTP 500: database is locked"
    );
  });

  it("names the group whose decision could not be saved", async () => {
    await open();
    void store().keepBest(2, { askAboutLocks: false });
    await openOther();
    await step("refused");
    await answerAll();

    expect(store().manifest.error).toBe(
      "Other list: Group 2 not known: HTTP 500: database is locked"
    );
  });

  it("still reads it again when an answer about the list that is gone gets lost too", async () => {
    await open();
    void store().setLocks(["/dup1"], true);
    await openOther();
    const [old] = server.travelling;
    void store().setDecisions(["/dup9"], "delete");
    await settle();
    server.travelling.find((r) => r !== old)!.step("answer-lost");
    await settle();
    server.travelling.find((r) => r !== old)!.step("refused"); // so it could not be read
    await settle();
    old.step("answer-lost");
    await answerAll();
    expect(shown()).not.toBe(read(saved(OTHER).view()));

    void store().setLocks(["/best8"], true); // the next write has it read
    await answerAll();
    expect(shown()).toBe(read(saved(OTHER).view()));
  });

  it("asks no question about a file of the list that is gone", async () => {
    await open();
    saved().rows.find((row) => row.path === "/dup1")!.locked = true; // another window
    void store().setDecisions(["/dup1"], "delete");
    await openOther();
    await answerAll();

    expect(store().execute.lockConflict).toBeNull();
    expect(store().manifest.error).toBe(
      "Other list: 1 file not saved: 409 Conflict: locked_paths"
    );
  });

  it.each([
    ["with other slashes and capitals", "C:\\Data\\scan.db", "c:/data/scan.db"],
    ["on a server", "\\\\nas\\scans\\scan.db", "//NAS/scans/scan.db"],
  ])("knows the open list when it is written %s", async (_name, first, second) => {
    serve({ [first]: group("1") });
    (server.lists as Map<string, SavedList>).set(second, saved(first));
    await open(first);
    void store().setDecisions(["/dup1"], "delete");
    void store().loadManifest(second);
    await settle();
    while (server.travelling.length > 0) {
      server.travelling[server.travelling.length - 1].step(); // the newest first
      await settle();
    }

    expect(shownRow("/dup1").user_decision).toBe("delete");
    expect(shown()).toBe(read(saved(first).view()));
  });

  it("shows the list opened last, whichever answer comes first", async () => {
    void store().loadManifest(LIST);
    void store().loadManifest(OTHER);
    await settle();
    while (server.travelling.length > 0) {
      server.travelling[server.travelling.length - 1].step();
      await settle();
    }

    expect(store().manifest.path).toBe(OTHER);
    expect(shown()).toBe(read(saved(OTHER).view()));
  });
});

describe("Execute", () => {
  it("deletes nothing when the file holds another mark than the window shows", async () => {
    await open();
    saved().rows.find((row) => row.path === "/best2")!.decision = "delete"; // another window
    void store().executeDecisions();
    await answerAll();

    expect(saved().deleted).toEqual([]);
    expect(store().execute.executeError).toBe("409 Conflict: list_changed");
    expect(shown()).toBe(read(saved().view()));
  });

  describe("right after a Skip that is not saved yet", () => {
    async function executeAfterSkip(
      meanwhile: () => void,
      { trouble = null as Trouble, marked = ["/dup2"], skipped = ["/dup1", "/other1"] } = {}
    ): Promise<void> {
      await open();
      void store().setDecisions(marked, "delete");
      await answerAll();
      void store().removeFromList(skipped);
      void store().executeDecisions();
      meanwhile();
      await settle();
      await step(trouble);
      await answerAll();
    }

    it("goes on when only the numbers of the groups are new", async () => {
      await executeAfterSkip(() => {});
      expect(store().execute.executeError).toBeNull();
      expect(saved().deleted).toEqual(["/dup2"]);
      expect(shown()).toBe("1: best2 other2");
    });

    it("says that the list has changed when another window changed it", async () => {
      await executeAfterSkip(() => {
        saved().rows.find((row) => row.path === "/best2")!.decision = "delete";
      });
      expect(store().execute.executeError).toBe("409 Conflict: list_changed");
      expect(saved().deleted).toEqual([]);
      expect(shown()).toBe(read(saved().view()));
    });

    it("deletes nothing when the marked files are now a group of their own", async () => {
      // The question that belongs to a whole group was not asked: there was none.
      const marked = ["/dup2", "/other2"];
      const regroup = () => {
        const [first, best2] = ["/best1", "/best2"].map((path) => saved().rows.find((row) => row.path === path)!);
        best2.group = first.group;
      };
      await executeAfterSkip(regroup, { marked, skipped: ["/dup1"] });
      expect(store().execute.executeError).toBe("409 Conflict: list_changed");
      expect(saved().deleted).toEqual([]);
    });

    it("says that a change was not saved when the Skip was not", async () => {
      await executeAfterSkip(() => {}, { trouble: "refused" });
      expect(store().execute.executeError).toBe("409 Conflict: marks_not_saved");
      expect(saved().deleted).toEqual([]);
    });
  });

  describe("whose answer is older than a mark that was pressed meanwhile", () => {
    const marksShown = () => shownRow("/dup1").user_decision;

    /** Execute is done and its answer is on the way: the list in it is from now. */
    async function executeGroup2(alsoMarked: string[] = []): Promise<void> {
      const paths = ["/dup2", "/other2"];
      await open();
      void store().setDecisions([...paths, ...alsoMarked], "delete");
      await answerAll();
      void store().executeDecisions({ scopePaths: paths });
      await settle();
      await step();
      expect(saved().deleted).toEqual(paths);
    }
    /** One request after the other, but not that of Execute. */
    async function answerOthers(trouble: Trouble = null): Promise<void> {
      const other = () => server.travelling.find((one) => one.route !== "/api/execute");
      other()!.step(trouble);
      await settle();
      while (other() !== undefined) {
        other()!.step();
        await settle();
      }
    }
    /** The answer of Execute arrives, and the list cannot be read after it. */
    async function answerExecute(): Promise<void> {
      await step();
      expect(server.travelling.map((one) => one.route)).toContain("/api/manifest");
      while (server.travelling.length > 0) {
        await step(server.travelling[0].route === "/api/manifest" ? "refused" : null);
      }
    }

    /** The server could not read the list after Execute (execute_service.py). */
    function answerWithoutList(): void {
      const { answer: usual } = SavedList.prototype;
      vi.spyOn(SavedList.prototype, "answer").mockImplementation(function (
        this: SavedList,
        route,
        body
      ) {
        const said = usual.call(this, route, body) as object;
        return route === "/api/execute" ? { ...said, groups: null } : said;
      });
    }

    it.each([
      ["and it can be read again", null, null],
      ["and says so when it cannot be read again", "refused", "409 Conflict: list_not_read"],
    ] as const)(
      "keeps the other groups on the screen when the answer has no list, %s",
      async (_, trouble, message) => {
        answerWithoutList();
        await executeGroup2();
        await step();
        expect(store().execute.executeError).toBeNull();
        expect(store().execute.executeResult?.success_paths).toEqual(["/dup2", "/other2"]);
        expect(shown()).toBe("1: best1 dup1 other1");
        expect(server.travelling[0].route).toBe("/api/manifest");
        await step(trouble);
        // No question about files that are left alone when nobody can read which these are.
        expect(server.travelling.length).toBe(trouble === null ? 1 : 0);
        await answerAll();
        expect(shown()).toBe(read(saved().view()));
        expect(store().execute.executeError).toBe(message);
        expect(store().manifest.error).toBeNull();
      }
    );

    it.each([
      ["was saved", null],
      ["was saved, and only its answer got lost", "answer-lost"],
    ] as const)("does not hide a delete mark that %s, to come up later without a word", async (_how, trouble) => {
      await executeGroup2();
      void store().setDecisions(["/dup1"], "delete");
      await answerOthers(trouble);
      expect(marksShown()).toBe("delete");
      await answerExecute();
      expect([marksShown(), saved().rows[1].decision]).toEqual(["delete", "delete"]);
    });

    it("does not show a delete mark again that the user has taken off", async () => {
      await executeGroup2(["/dup1"]);
      void store().setDecisions(["/dup1"], "");
      await answerOthers();
      await answerExecute();
      expect([marksShown(), saved().rows[1].decision]).toEqual(["", ""]);
    });

    it("still takes the files off the screen that are gone, and a group with one file left", async () => {
      await executeGroup2();
      void store().setDecisions(["/dup1"], "delete");
      await answerOthers();
      await answerExecute();
      expect(shown()).toBe(read(saved().view()));
      expect(shown()).toBe("1: best1 dup1:delete other1");
    });

    it("leaves a deleted file in the list when that could not be written down", async () => {
      await open();
      saved().cannotWrite = ["/other2"];
      void store().setDecisions(["/dup2", "/other2"], "delete");
      await answerAll();
      void store().executeDecisions();
      await settle();
      await step();
      void store().setDecisions(["/dup1"], "delete");
      await answerOthers();
      await answerExecute();
      expect(shown()).toBe(read(saved().view()));
      expect(shown()).toBe("1: best1 dup1:delete other1\n2: best2 other2:delete");
    });

    describe("and Keep best is pressed before the list could be read", () => {
      /** The best copy is deleted; both files left were to go because of it. */
      async function executeBest(): Promise<void> {
        serve({ [LIST]: [...group("1", { other: { suggestion: "delete" } }), ...group("2")] });
        await open();
        void store().setDecisions(["/best1"], "delete");
        await answerAll();
        void store().executeDecisions();
        await settle();
        await step();
        void store().setDecisions(["/best2"], ""); // in the dialog, while Execute runs
        await answerOthers();
        await answerExecute();
        expect(shown().split("\n")[0]).toBe("1: dup1 other1");
      }
      const pressKeepBest = async () => {
        void store().keepBest(1, { askAboutLocks: false });
        await answerAll();
      };

      it("it goes by the files that are left, as the answer of Execute has them", async () => {
        await executeBest();
        await pressKeepBest();
        expect(shown().split("\n")[0]).toBe("1 handled: dup1:locked other1:delete");
        expect(shown()).toBe(read(saved().view()));
      });

      it("its message goes when the next press finds all as wanted", async () => {
        serve({ [LIST]: [...group("1", { other: { suggestion: "delete" } }), ...group("2")] });
        await open();
        await pressKeepBest();
        answerWithoutList();
        void store().executeDecisions({ scopePaths: ["/dup1"] });
        await settle();
        await step();
        void store().setDecisions(["/best2"], ""); // in the dialog, while Execute runs
        await answerOthers();
        await answerExecute();
        await pressKeepBest();
        expect(store().manifest.error).toBe("Group 1 not saved: 409 Conflict: suggestion_not_known");
        await pressKeepBest();
        expect(shown().split("\n")[0]).toBe("1 handled: best1:locked other1:delete");
        expect(store().manifest.error).toBeNull();
      });

      it("it marks nothing and says so while nobody knows which one is the best", async () => {
        answerWithoutList();
        await executeBest();
        await pressKeepBest();
        expect(shown().split("\n")[0]).toBe("1: dup1 other1");
        expect(store().manifest.error).toBe(
          "Group 1 not saved, still left: 409 Conflict: suggestion_not_known"
        );
        // The press has the list read, so the next one works.
        await pressKeepBest();
        expect(shown().split("\n")[0]).toBe("1 handled: dup1:locked other1:delete");
        expect(store().manifest.error).toBeNull();
      });
    });
  });
});

describe("Remove, in the question about files that are left alone", () => {
  it("closes the question at once, and leaves the next one open when the answer comes", async () => {
    serve({ [LIST]: [...group("1"), ...group("2")] });
    await open();
    const ask = (plain: string[]) =>
      useAppStore.setState(({ execute }) => ({
        execute: { ...execute, prunePrompt: { plain, actioned: [], lockedToPrune: [], undoToastId: null } },
      }));
    ask(["/other1"]);
    void store().applyPrune(["/other1"]);
    expect(store().execute.prunePrompt).toBeNull();
    ask(["/other2"]);
    await settle();
    await answerAll();
    expect(shown()).toBe(read(saved().view()));
    expect(store().execute.prunePrompt?.plain).toEqual(["/other2"]);
  });

  it("leaves the other chosen files chosen", async () => {
    await open();
    store().setSelection(["/other1", "/dup2"]);
    void store().applyPrune(["/other1"]);
    await answerAll();
    expect(store().selection.selectedPaths).toEqual(["/dup2"]);
  });
});

describe("Skip now", () => {
  describe("while the server is still at it", () => {
    const chosen = () => store().selection.selectedPaths;
    async function skip(...paths: string[]) {
      await open();
      store().setSelection(paths);
      void store().removeFromList(["/dup1"], [], { undoable: true });
    }

    it("a second press leaves the Undo as it is", async () => {
      await skip("/dup1");
      void store().removeFromList(["/dup1"], [], { undoable: true });
      await answerAll();
      void store().undoSkipNow();
      await answerAll();
      expect(shown()).toBe("1: best1 dup1 other1\n2: best2 dup2 other2");
      expect(read(saved().view())).toBe(shown());
    });

    it("no other press reaches the file, which nobody sees", async () => {
      await skip("/dup1");
      // As when a menu was open since before.
      void store().setDecisions(["/dup1", "/dup2"], "delete");
      void store().setLocks(["/dup1", "/dup2"], true);
      await answerAll();
      const { decision, locked } = saved().rows.find((row) => row.path === "/dup1")!;
      expect([decision, locked]).toEqual(["", false]);
      expect(shownRow("/dup2")).toMatchObject({ user_decision: "delete", is_locked: true });
    });

    it("only the files that stay are still chosen", async () => {
      await skip("/dup1", "/dup2");
      expect(chosen()).toEqual(["/dup2"]);
      store().toggleSelection("/other1"); // Ctrl+click
      await answerAll();
      expect(chosen()).toEqual(["/dup2", "/other1"]);
    });

    it("the file is chosen again when it comes back", async () => {
      await skip("/dup2", "/dup1");
      await settle();
      await step("refused");
      await answerAll();
      expect(chosen()).toEqual(["/dup2", "/dup1"]);
      expect(store().selection.anchorPath).toBe("/dup1");
    });

    it("but not when the user has chosen others by then", async () => {
      await skip("/dup2", "/dup1");
      store().setSelection(["/other1"]);
      await settle();
      await step("refused");
      await answerAll();
      expect(chosen()).toEqual(["/other1"]);
    });
  });

  it.each([
    ["saved", null, "1: best1 other1"],
    ["not saved", "refused", "1: best1 dup1 other1"],
  ] as const)("shows at once, before the server has answered, and then what was %s", async (_, trouble, then) => {
    serve({ [LIST]: group("1") });
    await open();
    const select = (path: string) =>
      store().setSelection([path]);
    select("/dup1");
    void store().removeFromList(["/dup1"], [], { undoable: true });
    expect(shown()).toBe("1: best1 other1");
    select("/other1"); // the user goes on
    await settle();
    await step(trouble);
    await answerAll();
    expect(shown()).toBe(then);
    expect(shown()).toBe(read(saved().view()));
    expect(store().selection.selectedPaths).toEqual(["/other1"]);
  });

  it("asks first, with the files still there, when one of them is locked", async () => {
    serve({ [LIST]: group("1", { dup: { locked: true } }) });
    await open();
    void store().removeFromList(["/dup1"]);
    expect(shown()).toBe("1: best1 dup1:locked other1");
    await settle();
    await answerAll();
    expect(store().execute.lockConflict?.paths).toEqual(["/dup1"]);
    expect(shown()).toBe("1: best1 dup1:locked other1");
  });

  it("does not empty the page when the server could not read the list again", async () => {
    await open();
    const { answer: usual } = SavedList.prototype;
    vi.spyOn(SavedList.prototype, "answer").mockImplementation(function (this: SavedList, route, body) {
      const said = usual.call(this, route, body) as object;
      return route === "/api/remove" ? { ...said, groups: null } : said;
    });
    const before = shown();
    void store().removeFromList(["/dup1"]);
    await settle();
    await answer();
    await step("refused"); // the read after it
    expect(store().manifest.error).toContain("list_not_loaded");
    expect(shown()).toBe(before);
    await answerAll(); // it is read once more
    expect(shown()).toBe(read(saved().view()));
  });
});

describe("Keep best on a group whose best copy is locked and marked for delete", () => {
  const openIt = async () => {
    const marked = { decision: "delete", locked: true } as const;
    serve({ [LIST]: group("1", { best: marked, other: { suggestion: "delete" } }) });
    await open();
  };
  const nothingIsMarked = () => {
    expect(shown()).toBe("1: best1:delete:locked dup1 other1");
    expect(read(saved().view())).toBe(shown());
    expect(store().manifest.error).toBe(
      "Group 1 not saved, still left: 409 Conflict: none_kept_for_lock"
    );
  };

  it("the button marks nothing, for no file would stay", async () => {
    await openIt();
    void store().keepBest(1, { askAboutLocks: false });
    await answerAll();
    nothingIsMarked();
  });

  it("the menu, and then only the unlocked files, marks nothing either", async () => {
    await openIt();
    void store().keepBest(1, { askAboutLocks: true });
    await answerAll();
    const { decide, paths } = store().execute.lockConflict!;
    const left = withLockedLeft(store().manifest.groups[0].items, decide!, paths);
    useAppStore.setState((s) => void (s.execute.lockConflict = null)); // the dialog closes
    void store().decideGroup({ ...decide!, ...left, groupNumber: 1, lockedLeft: 1 });
    await answerAll();
    nothingIsMarked();
  });
});

// ---------------------------------------------------------------------------
// Many random users
// ---------------------------------------------------------------------------

/** mulberry32: small, and the same numbers on every machine. */
function randomFrom(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * The duplicate of each group is a Live Photo with its clip. The best copy can be one
 * too, and the third file can be another still of the duplicate, next to it or in
 * another folder, there with a clip of its own or without.
 * @param hasTwins the duplicate has a second still next to it, and a whole copy elsewhere
 */
function withLivePhotos(
  lists: Record<string, SavedRow[]>,
  random: () => number,
  hasTwins: boolean
): Record<string, SavedRow[]> {
  const isSo = (p: number) => random() < p;
  const clipOf = (still: SavedRow): SavedRow => ({
    ...still,
    path: still.path.replace("/", "/clip-"),
    isVideo: true,
    suggestion: null,
    decision: isSo(0.15) ? "delete" : isSo(0.1) ? "ignore" : "",
    locked: isSo(0.15),
  });
  const live = (row: SavedRow): SavedRow[] => {
    const name = row.group;
    if (row.path.startsWith("/dup")) {
      const still = { ...row, capture: `dup${name}` };
      const twin: SavedRow = { ...still, path: `/twin${name}`, decision: "", locked: false };
      return [still, clipOf(still), ...(hasTwins ? [twin] : [])];
    }
    if (row.path.startsWith("/best")) {
      const still = { ...row, capture: `best${name}` };
      return isSo(0.5) ? [still, clipOf(still)] : [row];
    }
    if (hasTwins) {
      const still = { ...row, capture: `dup${name}`, folder: "/copy" };
      return [still, clipOf(still)];
    }
    if (isSo(0.4)) return [row];
    const still = { ...row, capture: `dup${name}`, folder: isSo(0.5) ? "/copy" : undefined };
    return still.folder === "/copy" && isSo(0.5) ? [still, clipOf(still)] : [still];
  };
  return Object.fromEntries(
    Object.entries(lists).map(([name, rows]) => [name, rows.flatMap(live)])
  );
}

/** Some of the copies have no clip of their own, are locked, or were skipped before. */
function withLessOfCopies(
  lists: Record<string, SavedRow[]>,
  random: () => number
): Record<string, SavedRow[]> {
  const isSo = (p: number) => random() < p;
  const isDropped = ({ path }: SavedRow) =>
    (path.startsWith("/clip-other") || path.startsWith("/twin")) && isSo(0.4);
  const changed = (row: SavedRow): SavedRow => {
    if (row.isVideo || row.capture === undefined) return row;
    const isSkipped = !row.path.startsWith("/dup") && isSo(0.15);
    return {
      ...row,
      locked: !isSkipped && (row.locked || isSo(0.15)),
      outcome: isSkipped ? "ignored" : "",
      decision: isSkipped ? "" : row.decision,
    };
  };
  return Object.fromEntries(
    Object.entries(lists).map(([name, rows]) => [
      name,
      rows.filter((row) => !isDropped(row)).map(changed),
    ])
  );
}

type Press = [name: string, press: () => unknown];

class RandomUser {
  readonly story: string[] = [];
  readonly deletedUnseen: string[] = [];
  /** Files another window has locked. This one may or may not have read it. */
  readonly lockedElsewhere = new Set<string>();
  /** Files another window has marked, which only Execute can find out. */
  private readonly markedElsewhere = new Set<string>();
  /** The delete marks on the screen when Execute was pressed; its question is about these. */
  private agreedDeletes: string[] = [];
  readonly witness: PressWitness;
  /** A try to read a list did not get through. */
  readFailed = false;
  private readonly random: () => number;
  /** Of its own, so the same seed makes the same user with and without it. */
  private readonly line: () => number;
  private readonly disk: () => number;
  /** The connection is gone: so many reads of the list fail. */
  private outage = 0;

  /**
   * @param isOnBadLine an answer that gets lost takes the reads after it along
   * @param hasClips his photos are Live Photos
   * @param hasTwins and some have five files: see `withLivePhotos`
   * @param hasFilesInUse Execute cannot delete some of the files
   * @param isOnBadDisk files disappear and a folder is away now and then, copies are locked
   *   or skipped or have no clip, and he often chooses a photo together with its clip
   */
  constructor(
    seed: number,
    private readonly isOnBadLine: boolean,
    private readonly hasClips: boolean,
    hasTwins: boolean,
    hasFilesInUse: boolean,
    private readonly isOnBadDisk: boolean
  ) {
    this.random = randomFrom(seed);
    this.line = randomFrom(seed + 0x5bd1e995);
    this.disk = randomFrom(seed + 0x7f4a7c15);
    const lists = this.lists();
    const live = hasClips
      ? withLivePhotos(lists, randomFrom(seed + 0x2545f491), hasTwins)
      : lists;
    serve(isOnBadDisk ? withLessOfCopies(live, this.disk) : live);
    server.settings["ui.prune_singletons"] = this.pick(["never", "always"]);
    this.witness = new PressWitness(server);
    server.lists.forEach((list) => this.watchDeletes(list));
    if (!hasFilesInUse) return;
    const chance = randomFrom(seed + 0x3c6ef372);
    server.lists.forEach((list) => (list.isHeldOpen = () => chance() < 0.3));
  }

  /** Execute may only delete what the window showed as delete when it was pressed. */
  private watchDeletes(list: SavedList): void {
    const answer = list.answer.bind(list);
    list.answer = (route, body) => {
      const before = list.deleted.length;
      const said = answer(route, body);
      const deleted = list.deleted.slice(before);
      this.deletedUnseen.push(...deleted.filter((path) => !this.agreedDeletes.includes(path)));
      return said;
    };
  }

  chance(p: number): boolean {
    return this.random() < p;
  }

  pick<T>(from: readonly T[]): T {
    return from[Math.floor(this.random() * from.length)];
  }

  private lists(): Record<string, SavedRow[]> {
    const rows = (names: string[]) =>
      names.flatMap((name) =>
        group(name, {
          best: { decision: this.pick(["", "", "delete"]) },
          dup: { decision: this.pick(["", "", "ignore"]), locked: this.chance(0.2) },
          other: { decision: this.pick(["", "delete"]), locked: this.chance(0.2) },
        })
      );
    // One name in both lists: a scan of the same folder made twice.
    return { [LIST]: rows(["1", "2", "3"]), [OTHER]: rows(["1", "9"]) };
  }

  private lock(paths: string[], locked: boolean): unknown {
    this.witness.locking(paths, locked);
    return store().setLocks(paths, locked);
  }

  private decide(files: readonly string[], run: () => unknown): unknown {
    this.witness.touching(files, { isDecision: true });
    return this.witness.press("group", run);
  }

  private mark(
    paths: string[],
    value: DecisionValue,
    opts: Parameters<typeof start.setDecisions>[2] = {}
  ): unknown {
    const run = () => store().setDecisions(paths, value, opts);
    const left = opts.leftForLock ?? [];
    return this.witness.press("mark", run, { paths, value, left });
  }

  private lockInAnotherWindow(): void {
    const list = store().manifest.path!;
    const row = this.pick(saved(list).rows);
    if (row.outcome !== "" || row.locked) return;
    row.locked = true;
    this.lockedElsewhere.add(`${list} ${row.path}`);
    this.witness.lockedElsewhere.add(`${list} ${row.path}`);
  }

  /** Another window marks a file, and then the user presses Execute here. */
  private markInAnotherWindow(): void {
    const list = store().manifest.path!;
    const row = this.pick(saved(list).rows);
    if (row.outcome !== "") return;
    row.decision = "delete";
    this.markedElsewhere.add(`${list} ${row.path}`);
    this.witness.markedElsewhere(list, row.path);
  }

  /** The window, with the locks and marks of the other one that it cannot know of yet. */
  shownWithLocks(list: string): string {
    const isLocked = (path: string) =>
      this.lockedElsewhere.has(`${list} ${path}`) &&
      saved(list).rows.some((row) => row.path === path && row.locked);
    return read(
      store().manifest.groups.map((g) => ({
        ...g,
        items: g.items.map((row) =>
          isLocked(row.file_path) ? { ...row, is_locked: true } : row
        ).map((row) =>
          this.markedElsewhere.has(`${list} ${row.file_path}`)
            ? {
                ...row,
                user_decision: saved(list).rows.find((r) => r.path === row.file_path)!.decision,
              }
            : row
        ),
      }))
    );
  }

  private somePaths(): string[] {
    const paths = store().manifest.groups.flatMap((g) => g.items.map((row) => row.file_path));
    const some = [...new Set([this.pick(paths), this.pick(paths)])];
    if (!this.isOnBadDisk || this.disk() < 0.6) return some;
    const clip = some[0].replace("/", "/clip-");
    return paths.includes(clip) ? [...new Set([...some, clip])] : some;
  }

  /** Before each Execute: a file can be gone by now, and a folder away or there again. */
  private changeDisk(): void {
    if (!this.isOnBadDisk) return;
    server.lists.forEach((list) => {
      const isAway = this.disk() < 0.3;
      list.isAway = (folder) => isAway && folder === "/copy";
      const { isGone } = list;
      const gone = new Set(list.rows.filter(() => this.disk() < 0.03).map((row) => row.path));
      list.isGone = (path) => gone.has(path) || isGone(path);
    });
  }

  /** The three buttons of the lock dialog (LockConfirmDialog.tsx). */
  private lockDialog(): Press {
    const question = store().execute.lockConflict!;
    const { paths, op, originalPaths, ...rest } = question;
    const all = originalPaths ?? [];

    const yes = this.chance(0.7);
    const close = () =>
      useAppStore.setState((s) => {
        s.execute.lockConflict = null;
      });
    const undo = rest.undoesGroup === true ? store().undoGroupDecision : store().undoBulk;
    const act = (): unknown => {
      if (op === "prune") return store().resolvePruneLock(yes ? "unlock-apply" : "unlocked-only");
      const isTooLate = !stillStands(question, store());
      close();
      if (isTooLate) return undefined; // The dialog says so.
      if (op === "undo") {
        const answered = yes ? { confirmedLocked: paths } : { excludePaths: paths };
        return this.witness.press("undo", () => undo(answered), undefined, yes ? paths : []);
      }
      if (op === "decision") {
        const marks = answeredMarks(question, yes);
        return marks.paths.length > 0 && this.mark(marks.paths, marks.decision, marks.opts);
      }
      if (op === "remove") {
        const names = answeredMarks(question, yes).paths;
        const { undoable } = rest;
        this.witness.skipping(names);
        return yes
          ? store().removeFromList(names, paths, { undoable })
          : store().removeFromList(names, [], { undoable, leftForLock: paths });
      }
      if (op === "restore") {
        return store().restoreToReview(answeredMarks(question, yes).paths, {
          ...(yes ? { confirmedLocked: paths } : { leftForLock: paths }),
          relock: rest.relock,
          freed: rest.freed,
          undoId: rest.undoId,
        });
      }
      if (op === "execute") {
        return this.execute(answeredExecute(question, yes, store().manifest.groups));
      }
      const decide = {
        ...rest.decide!,
        groupNumber: rest.groupNumber!,
        pressed: { manifestPath: rest.manifestPath, filePaths: all },
      };
      if (yes) {
        return this.decide(all, () => store().decideGroup({ ...decide, confirmedLocked: paths }));
      }
      if (!this.hasClips) return undefined;
      const items = findGroup(store().manifest.groups, decide.groupNumber, all)?.items ?? [];
      const left = withLockedLeft(items, decide, paths);
      return this.decide(all, () => store().decideGroup({ ...decide, ...left }));
    };
    return [`lock dialog ${op} ${yes ? "yes" : "unlocked only"}`, act];
  }

  press(): Press {
    const { manifest, toast, execute } = store();
    // Now and then something comes in between, as a press before the dialog is drawn.
    if (execute.lockConflict !== null && this.chance(0.8)) return this.lockDialog();
    const { witness } = this;
    const list = this.pick([LIST, LIST, OTHER]);
    const load: Press = [`load ${list}`, () => store().loadManifest(list)];
    if (manifest.groups.length === 0) return load;
    const paths = this.somePaths();
    const { group_number: n, items } = this.pick(manifest.groups);
    const files = items.map((row) => row.file_path);
    const mark = this.pick(["delete", "", "ignore"] as const);
    const verb = this.pick(["delete", "", "__ignore__", "__lock__", "__unlock__"]);
    // "dup" and "other" find the clips as well.
    const patterns = ["/dup", "dup", "other", "clip"];
    const pattern = this.isOnBadDisk ? patterns[Math.floor(this.disk() * 4)] : "/dup";
    const presses: Press[] = [
      load,
      ["lock in another window", () => this.lockInAnotherWindow()],
      [`mark ${paths} ${mark}`, () => this.mark(paths, mark)],
      [`mark ${paths[0]} delete`, () => this.mark([paths[0]], "delete")],
      [`lock ${paths}`, () => this.lock(paths, true)],
      [`unlock ${paths[0]}`, () => this.lock([paths[0]], false)],
      [
        `skip ${paths}`,
        () => {
          witness.skipping(paths);
          return store().removeFromList(paths, [], { undoable: true });
        },
      ],
      [
        `keep best ${n}`,
        () =>
          this.decide(files, () =>
            store().keepBest(n, { askAboutLocks: this.chance(0.5) })
          ),
      ],
      [`as marked ${n}`, () => this.decide(files, () => store().keepAsMarked(n))],
      [
        `toolbar ${paths} ${mark}`,
        () => {
          store().setSelection(paths);
          const locked = manifest.groups.flatMap((g) => g.items.filter((row) => row.is_locked));
          const lockedPaths = locked.map((row) => row.file_path);
          const written = paths.filter((path) => !lockedPaths.includes(path));
          const left = paths.filter((path) => lockedPaths.includes(path));
          const run = () => store().applyBulkDecision(mark);
          this.witness.touching(left);
          return written.length === 0
            ? run()
            : witness.press("mark", run, { paths: written, value: mark, left });
        },
      ],
      [
        `set action ${verb} ${pattern}`,
        () => {
          useAppStore.setState((s) => {
            s.action.field = "File Name";
            s.action.pattern = pattern;
            s.action.action = verb;
          });
          const names = saved(manifest.path!)
            .rows.filter((row) => row.locked)
            .map((row) => row.path);
          const how = this.pick([{}, { skipLocked: true }, { confirmedLocked: names }]);
          const dups = manifest.groups
            .flatMap((g) => g.items.map((row) => row.file_path))
            .filter((path) => path.includes(pattern));
          // It says which files it found, but not which ones it left out for their lock.
          if (!("skipLocked" in how)) witness.touching(dups, { isMaybe: true });
          return witness
            .press("action", () => store().applyBulkDecide(how))
            .catch(() => undefined); // the dialog asks about the locked files
        },
      ],
    ];
    if (toast !== null && !toast.undoing) {
      const undo =
        toast.kind === "skip-now"
          ? store().undoSkipNow
          : toast.kind === "keep-best" || toast.kind === "group-done"
            ? store().undoGroupDecision
            : store().undoBulk;
      const press: Press = ["undo", () => witness.press("undo", () => undo())];
      presses.push(press, press, press);
    }
    if (!execute.executeRunning && this.chance(0.3)) {
      presses.push(["execute", () => this.execute()]);
      presses.push([
        "execute, after a mark in another window",
        () => {
          this.markInAnotherWindow();
          return this.execute();
        },
      ]);
    }
    return this.pick(presses);
  }

  /** @param answer to its question about locks: the user agrees to no more than before */
  private execute(answer?: Parameters<typeof start.executeDecisions>[0]): Promise<void> {
    this.changeDisk();
    if (answer === undefined) {
      this.agreedDeletes = store()
        .manifest.groups.flatMap((g) => g.items)
        .filter((row) => row.user_decision === "delete")
        .map((row) => row.file_path);
    }
    return store().executeDecisions(answer);
  }

  private troubleOnLine(isGoing: boolean, isRead: boolean): "answer-lost" | null {
    if (!this.isOnBadLine || !isGoing) return null;
    if (!isRead && this.line() < 0.2) this.outage = 1 + Math.floor(this.line() * 4);
    else if (!isRead || this.outage === 0) return null;
    else this.outage -= 1;
    return "answer-lost";
  }

  /** One of the requests goes a stage further; some fail. */
  travel(): void {
    const request = this.pick(server.travelling);
    const own = request.isGoing && this.chance(0.2)
      ? this.pick(["refused", "answer-lost"] as const)
      : null;
    const isRead = request.route === "/api/manifest";
    const trouble = own ?? this.troubleOnLine(request.isGoing, isRead);
    if (isRead && trouble) {
      this.readFailed = true;
      this.witness.readFails(request.list);
    }
    this.move(request, trouble);
  }

  private move(request: Travelling, trouble: Trouble): void {
    this.witness.travelling(request.route === "/api/manifest" && !request.isGoing);
    this.story.push(`  ${request.route} ${trouble ?? (request.isGoing ? "arrives" : "is answered")}`);
    request.step(trouble);
  }

  /** The next press after a read that failed: nothing goes wrong any more. */
  async pressAtLast(): Promise<void> {
    this.witness.messagesEnd();
    const path = store().manifest.groups[0]?.items[0].file_path;
    this.story.push(path === undefined ? "open again" : `lock ${path}`);
    // A press goes only to files that the window shows.
    if (path === undefined) void store().loadManifest(store().manifest.path!);
    else void this.lock([path], true);
    await settle();
    while (server.travelling.length > 0) {
      this.move(server.travelling[0], null);
      await settle();
    }
    this.readFailed = false;
  }

  /** What he has marked goes at the end, and he answers yes to every question. */
  async executeAtLast(): Promise<void> {
    this.story.push("execute at last");
    for (let answer: Parameters<typeof start.executeDecisions>[0]; ; ) {
      this.witness.pressing();
      void this.execute(answer);
      await settle();
      while (server.travelling.length > 0) {
        this.move(server.travelling[0], null);
        await settle();
      }
      const question = store().execute.lockConflict;
      if (question?.op !== "execute") return;
      answer = answeredExecute(question, true, store().manifest.groups);
    }
  }
}

async function play(
  seed: number,
  {
    isOnBadLine = false,
    hasClips = false,
    hasTwins = false,
    hasFilesInUse = false,
    isOnBadDisk = false,
    steps = 14,
  } = {}
): Promise<{ story: string; window: string; file: string }[]> {
  const user = new RandomUser(seed, isOnBadLine, hasClips, hasTwins, hasFilesInUse, isOnBadDisk);
  useAppStore.setState(start, true);
  const wrong: { story: string; window: string; file: string }[] = [];
  const photos = hasTwins ? ", twins" : hasClips ? ", clips" : "";
  const line = isOnBadLine ? ", bad line" : "";
  const disk = isOnBadDisk ? ", bad disk" : "";
  const how = `${line}${photos}${hasFilesInUse ? ", files in use" : ""}${disk}`;
  const story = () => `seed ${seed}${how}\n${user.story.join("\n")}`;
  const compare = () => {
    const { path } = store().manifest;
    if (path === null || user.readFailed) return;
    const [window, file] = [user.shownWithLocks(path), read(saved(path).view())];
    if (window !== file) wrong.push({ story: story(), window, file });
  };
  let running = 0;
  const pressNext = () => {
    const [name, press] = user.press();
    user.story.push(name);
    user.witness.pressing();
    running += 1;
    void Promise.resolve(press()).then(() => (running -= 1));
  };
  for (let i = 0; i < steps; i++) {
    if (server.travelling.length > 0 && user.chance(0.55)) user.travel();
    else pressNext();
    // Two presses can also come before anything else runs.
    if (user.chance(0.8)) await settle();
    if (running > 0 || server.travelling.length > 0) continue;
    await settle(); // a failed write has the list read again
    if (server.travelling.length === 0) compare();
  }
  for (let idle = 0; idle < 2; idle++) {
    await settle();
    if (running === 0 && server.travelling.length === 0) continue;
    if (server.travelling.length > 0) user.travel();
    else if (store().execute.lockConflict !== null) pressNext();
    idle = -1;
  }
  if (user.readFailed && store().manifest.path !== null) {
    // Nothing may have told the window what the file holds. The next press does.
    await user.pressAtLast();
  }
  compare();
  user.witness.stop();
  user.witness.checkTold(server);
  if (hasFilesInUse && store().manifest.path !== null) {
    // Few of his own Executes meet a Live Photo with a file in use. What one Execute left,
    // the next one finds.
    for (let i = 0; i < (isOnBadDisk ? 3 : 1); i++) {
      await user.executeAtLast();
      compare();
    }
  }
  for (const what of user.witness.wrong) wrong.push({ story: story(), window: what, file: "" });
  for (const path of user.deletedUnseen) {
    wrong.push({ story: story(), window: `${path} was not marked for delete`, file: "deleted" });
  }
  return wrong;
}

describe("any order of presses, answers and failures", () => {
  async function playMany(how: Parameters<typeof play>[1], SEQUENCES = 2500): Promise<void> {
    const wrong: Awaited<ReturnType<typeof play>> = [];
    let bad = 0;
    for (let seed = 1; seed <= SEQUENCES; seed++) {
      const found = [...(await play(seed, how)), ...(await play(seed, { ...how, isOnBadLine: true }))];
      if (found.length > 0) bad += 1;
      wrong.push(...found.slice(0, 1));
    }
    const shortest = wrong.sort((a, b) => a.story.length - b.story.length)[0];
    expect(`${bad} of ${SEQUENCES} sequences end wrong`, JSON.stringify(shortest, null, 1)).toBe(
      `0 of ${SEQUENCES} sequences end wrong`
    );
  }

  it("ends with the window showing what the list file holds, and that is what the user wanted", async () => {
    await playMany({});
  }, 120_000);

  it("the same with Live Photos: a clip goes where its photo goes", async () => {
    await playMany({ hasClips: true });
  }, 120_000);

  it("and with more steps and larger Live Photos, for what takes several presses", async () => {
    await playMany({ hasClips: true, hasTwins: true, steps: 40 }, 600);
  }, 120_000);

  it("and with files that Execute cannot delete: their clips stay with them", async () => {
    await playMany({ hasClips: true, hasTwins: true, hasFilesInUse: true, steps: 40 }, 600);
  }, 120_000);

  it("and when files are gone, a folder is away, and copies are locked or skipped", async () => {
    const how = { hasClips: true, hasTwins: true, hasFilesInUse: true, isOnBadDisk: true };
    await playMany({ ...how, steps: 40 }, 600);
  }, 120_000);

  it.each([
    [902609,"a Set Action that was refused did not send what a later one saved"],
    [2033961, "an Undo that did nothing did not send what a later one saved"],
  ])("longer, seed %i: %s", async (seed) => {
    expect(await play(seed, { steps: 40 })).toEqual([]);
  });

  it.each([
    [26188, "the marks that come with opening a list, when their answer got lost", {}],
    [6377, "a mark that comes up next to a message about something else", {}],
    [9225, "an Undo after a read that failed", { isOnBadLine: true, steps: 40 }],
    [21021937, "the Undo of Set Action opened a lock of the user's own", { isOnBadLine: true, steps: 40 }],
    [22000817, "the Undo of a decision opened a lock that the decision had not set", { steps: 40 }],
    [5010441, "the answer of Execute hid a delete mark, which came up later", {}],
    [2001456, "Keep best after Execute marked the best of the files left", {}],
    [300012364, "Keep best marked every file: the best one was locked and marked", {}],
    [61001991, "a group was called not saved, and one of its delete marks was", { isOnBadLine: true, steps: 40 }],
    [8302204, "an older delete mark was back before anything was said", { hasClips: true, hasTwins: true, hasFilesInUse: true, isOnBadLine: true, steps: 40 }],
    [91010015, "the Undo of a Skip brought a clip back marked, its photo stayed", { hasClips: true, steps: 40 }],
    [6083, "a photo that stayed lost its last clip", { hasClips: true, hasTwins: true, steps: 40 }],
    [5228, "a mark on a copy took a clip that the user had kept", { hasClips: true, hasTwins: true, steps: 40 }],
    [302312, "Keep on a photo that turned out to be skipped left its clip marked", { hasClips: true, hasTwins: true, isOnBadLine: true, steps: 40 }],
    [400132, "the same with a clip that the window had not shown as marked", { hasClips: true, hasTwins: true, isOnBadLine: true, steps: 40 }],
    [507710, "a group decision marked the clip of a skipped photo again", { hasClips: true, isOnBadLine: true, steps: 40 }],
    [503060, "a group decision took a photo back and left its clip marked", { hasClips: true, isOnBadLine: true, steps: 40 }],
  ])("seed %i, which once went wrong unseen: %s", async (seed, _what, how) => {
    expect(await play(seed, how)).toEqual([]);
  });
});
