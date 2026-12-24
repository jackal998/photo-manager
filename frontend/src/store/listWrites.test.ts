// What the window shows is what Execute goes by, so it has to be what the list
// file holds. These tests press quickly, let answers come late or fail, and then
// compare the window with the server.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Group } from "../api/types";
import { FakeReviewServer, SavedList, type SavedRow } from "../test/fakeReviewServer";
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
    expect(store().manifest.error).toBe("Other list: HTTP 500: database is locked");
  });

  it("names the group whose decision could not be saved", async () => {
    await open();
    void store().keepBest(2, { askAboutLocks: false });
    await openOther();
    await step("refused");
    await answerAll();

    expect(store().manifest.error).toBe(
      "Other list: Group 2 not saved, still left: HTTP 500: database is locked"
    );
  });

  it("asks no question about a file of the list that is gone", async () => {
    serve({ [LIST]: group("1", { dup: { locked: true } }), [OTHER]: group("9") });
    await open();
    void store().setDecisions(["/dup1"], "delete");
    await openOther();
    await answerAll();

    expect(store().execute.lockConflict).toBeNull();
    expect(store().manifest.error).toBe("Other list: 409 Conflict: locked_paths");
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

type Press = [name: string, press: () => unknown];

class RandomUser {
  readonly story: string[] = [];
  readonly deletedUnseen: string[] = [];
  /** A try to read a list did not get through. */
  readFailed = false;
  private readonly random: () => number;

  constructor(seed: number) {
    this.random = randomFrom(seed);
  }

  chance(p: number): boolean {
    return this.random() < p;
  }

  pick<T>(from: readonly T[]): T {
    return from[Math.floor(this.random() * from.length)];
  }

  lists(): Record<string, SavedRow[]> {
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

  private somePaths(): string[] {
    const paths = store().manifest.groups.flatMap((g) => g.items.map((row) => row.file_path));
    return [...new Set([this.pick(paths), this.pick(paths)])];
  }

  /** The three buttons of the lock dialog (LockConfirmDialog.tsx). */
  private lockDialog(): Press {
    const { paths, op, originalPaths, ...rest } = store().execute.lockConflict!;
    const all = originalPaths ?? [];
    const unlocked = all.filter((path) => !paths.includes(path));
    const yes = this.chance(0.7);
    const close = () =>
      useAppStore.setState((s) => {
        s.execute.lockConflict = null;
      });
    const undo = rest.undoesGroup === true ? store().undoGroupDecision : store().undoBulk;
    const act = (): unknown => {
      if (op === "prune") return store().resolvePruneLock(yes ? "unlock-apply" : "unlocked-only");
      close();
      if (op === "undo") return undo(yes ? { confirmedLocked: paths } : { excludePaths: paths });
      if (op === "decision") {
        if (yes) return store().setDecisions(all, rest.pendingDecision!, { confirmedLocked: paths });
        return unlocked.length > 0 && store().setDecisions(unlocked, rest.pendingDecision!);
      }
      if (op === "remove") return store().removeFromList(yes ? all : unlocked, yes ? paths : [], rest);
      if (op === "restore") {
        return store().restoreToReview(yes ? all : unlocked, {
          confirmedLocked: yes ? paths : [],
          relock: rest.relock,
        });
      }
      if (op === "execute") {
        return store().executeDecisions(
          yes ? { scopePaths: all, confirmedLocked: paths } : { scopePaths: unlocked }
        );
      }
      return (
        yes &&
        store().decideGroup({
          ...rest.decide!,
          groupNumber: rest.groupNumber!,
          pressed: { manifestPath: rest.manifestPath!, filePaths: all },
          confirmedLocked: paths,
        })
      );
    };
    return [`lock dialog ${op} ${yes ? "yes" : "unlocked only"}`, act];
  }

  press(): Press {
    const { manifest, toast, execute } = store();
    if (execute.lockConflict !== null) return this.lockDialog();
    const list = this.pick([LIST, LIST, OTHER]);
    const load: Press = [`load ${list}`, () => store().loadManifest(list)];
    if (manifest.groups.length === 0) return load;
    const paths = this.somePaths();
    const n = this.pick(manifest.groups).group_number;
    const mark = this.pick(["delete", "", "ignore"] as const);
    const verb = this.pick(["delete", "", "__ignore__", "__lock__", "__unlock__"]);
    const presses: Press[] = [
      load,
      [`mark ${paths} ${mark}`, () => store().setDecisions(paths, mark)],
      [`mark ${paths[0]} delete`, () => store().setDecision(paths[0], "delete")],
      [`lock ${paths}`, () => store().setLocks(paths, true)],
      [`unlock ${paths[0]}`, () => store().setLock(paths[0], false)],
      [`skip ${paths}`, () => store().removeFromList(paths, [], { undoable: true })],
      [`keep best ${n}`, () => store().keepBest(n, { askAboutLocks: this.chance(0.5) })],
      [`as marked ${n}`, () => store().keepAsMarked(n)],
      [
        `toolbar ${paths} ${mark}`,
        () => {
          store().setSelection(paths);
          return store().applyBulkDecision(mark);
        },
      ],
      [
        `set action ${verb} /dup`,
        () => {
          useAppStore.setState((s) => {
            s.action.field = "File Name";
            s.action.pattern = "/dup";
            s.action.action = verb;
          });
          const names = saved(manifest.path!)
            .rows.filter((row) => row.locked)
            .map((row) => row.path);
          return store()
            .applyBulkDecide(this.pick([{}, { skipLocked: true }, { confirmedLocked: names }]))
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
      presses.push(["undo", () => undo()], ["undo", () => undo()], ["undo", () => undo()]);
    }
    if (!execute.executeRunning && this.chance(0.3)) {
      presses.push(["execute", () => this.execute()]);
    }
    return this.pick(presses);
  }

  /** Execute may only delete what the window showed as delete when it was pressed. */
  private async execute(): Promise<void> {
    const list = saved(store().manifest.path!);
    const agreed = store()
      .manifest.groups.flatMap((g) => g.items)
      .filter((row) => row.user_decision === "delete")
      .map((row) => row.file_path);
    const before = list.deleted.length;
    await store().executeDecisions();
    const deleted = list.deleted.slice(before);
    this.deletedUnseen.push(...deleted.filter((path) => !agreed.includes(path)));
  }

  /** One of the requests goes a stage further; some fail. */
  travel(): void {
    const request = this.pick(server.travelling);
    const trouble = request.isGoing && this.chance(0.2)
      ? this.pick(["refused", "answer-lost"] as const)
      : null;
    if (request.route === "/api/manifest" && trouble) this.readFailed = true;
    this.story.push(`  ${request.route} ${trouble ?? (request.isGoing ? "arrives" : "is answered")}`);
    request.step(trouble);
  }
}

async function play(seed: number): Promise<{ story: string; window: string; file: string }[]> {
  const user = new RandomUser(seed);
  useAppStore.setState(start, true);
  serve(user.lists());
  server.settings["ui.prune_singletons"] = user.pick(["never", "always"]);
  const wrong: { story: string; window: string; file: string }[] = [];
  const story = () => `seed ${seed}\n${user.story.join("\n")}`;
  const compare = () => {
    const { path } = store().manifest;
    if (path === null || user.readFailed) return;
    const [window, file] = [shown(), read(saved(path).view())];
    if (window !== file) wrong.push({ story: story(), window, file });
  };
  let running = 0;
  const pressNext = () => {
    const [name, press] = user.press();
    user.story.push(name);
    running += 1;
    void Promise.resolve(press()).then(() => (running -= 1));
  };
  for (let i = 0; i < 14; i++) {
    if (server.travelling.length > 0 && user.chance(0.55)) user.travel();
    else pressNext();
    vi.advanceTimersByTime(300); // A question that waited for its turn is asked.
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
    vi.advanceTimersByTime(300);
    idle = -1;
  }
  if (user.readFailed && store().manifest.path !== null) {
    // Nothing may have told the window what the file holds. The next press does.
    void store().setLocks(["/best1"], true);
    await answerAll();
    user.readFailed = false;
  }
  compare();
  for (const path of user.deletedUnseen) {
    wrong.push({ story: story(), window: `${path} was not marked for delete`, file: "deleted" });
  }
  return wrong;
}

describe("any order of presses, answers and failures", () => {
  beforeEach(() => void vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }));
  afterEach(() => void vi.useRealTimers());

  it("ends with the window showing what the list file holds", async () => {
    const SEQUENCES = 2500;
    const wrong: Awaited<ReturnType<typeof play>> = [];
    let bad = 0;
    for (let seed = 1; seed <= SEQUENCES; seed++) {
      const found = await play(seed);
      if (found.length > 0) bad += 1;
      wrong.push(...found.slice(0, 1));
    }
    const shortest = wrong.sort((a, b) => a.story.length - b.story.length)[0];
    expect(`${bad} of ${SEQUENCES} sequences end wrong`, JSON.stringify(shortest, null, 1)).toBe(
      `0 of ${SEQUENCES} sequences end wrong`
    );
  }, 120_000);
});
