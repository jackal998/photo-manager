// Deciding a whole group: what the window shows, what is sent, and what Undo
// brings back. A small server in memory answers the two routes, so each test
// compares the window with what was really saved.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DecideGroupRequest, FileRow, Group, RowState } from "../api/types";
import { useAppStore } from "./useAppStore";

const LIST = "/data/scan.db";
const store = () => useAppStore.getState();

type RowSeed = Partial<
  Pick<FileRow, "user_decision" | "is_locked" | "suggestion" | "confidence_level">
>;

function group(groupNumber: number, rows: Record<string, RowSeed>, handled = false): Group {
  const items = Object.entries(rows).map(
    ([file_path, seed]) =>
      ({
        file_path,
        basename: file_path.slice(1),
        folder: "/",
        user_decision: "",
        is_locked: false,
        suggestion: null,
        confidence_level: "medium",
        ...seed,
      }) as FileRow
  );
  return { group_number: groupNumber, member_count: items.length, items, handled };
}

/** Best copy, a duplicate, and a file Keep best has no opinion about. */
const usual = (n = 1) =>
  group(n, {
    [`/best${n}`]: { suggestion: "keep" },
    [`/dup${n}`]: { suggestion: "delete" },
    [`/other${n}`]: {},
  });

// ---------------------------------------------------------------------------
// The server
// ---------------------------------------------------------------------------

interface Patch {
  decisions: { file_path: string; decision: RowState["decision"]; locked?: boolean }[];
  confirmed_locked: string[];
  handled?: { file_paths: string[]; value: boolean };
}
interface Call {
  route: string;
  body: DecideGroupRequest & Patch;
}

let saved: Group[];
let calls: Call[];
/** Answers waiting to be let through, in the order the requests arrived. */
let gates: (() => void)[] | null;
let refuseNext: Response | null;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const conflict = (detail: object) => json({ detail }, 409);

const savedRows = () => saved.flatMap((g) => g.items);
const savedRow = (path: string) => savedRows().find((row) => row.file_path === path)!;
const state = (row: FileRow): RowState => ({
  file_path: row.file_path,
  decision: row.user_decision,
  locked: row.is_locked,
});

/** Files of a part that was answered by itself, in a stricter way of grouping. */
let answeredBefore: string[] = [];

function serve(route: string, body: Call["body"]): Response {
  if (route.endsWith("/api/manifest")) return json({ manifest_path: LIST, groups: saved });
  if (route.endsWith("/api/action/decide-group")) {
    const target = saved.find((g) => g.items[0].file_path === body.file_paths[0]);
    const paths = new Set(target?.items.map((row) => row.file_path));
    if (new Set(body.file_paths).size < body.file_paths.length) return json({}, 422);
    if (target === undefined || paths.size !== body.file_paths.length) {
      return conflict({ code: "group_changed" });
    }
    const before = target.items.map(state);
    const handled_before = target.handled ?? false;
    const after = before.map((row) => {
      if (body.lock_paths.includes(row.file_path)) {
        return { ...row, decision: "" as const, locked: true };
      }
      const decision = body.delete_paths.includes(row.file_path)
        ? ("delete" as const)
        : row.decision === "delete"
          ? ("" as const)
          : row.decision;
      return { ...row, decision, locked: row.locked && decision === row.decision };
    });
    const refused = before
      .filter((row, i) => row.locked && row.decision !== after[i].decision)
      .map((row) => row.file_path)
      .filter((path) => !body.confirmed_locked.includes(path));
    if (refused.length > 0) {
      return conflict({ code: "locked_paths", locked_paths: refused });
    }
    target.items.forEach((row, i) => {
      row.user_decision = after[i].decision;
      row.is_locked = after[i].locked;
    });
    target.handled = true;
    const opened_by_undo = handled_before
      ? []
      : target.items.map((row) => row.file_path).filter((path) => !answeredBefore.includes(path));
    return json({ before, after, handled_before, opened_by_undo });
  }
  if (route.endsWith("/api/decision")) {
    const refused = body.decisions
      .map((d) => d.file_path)
      .filter((path) => savedRow(path).is_locked && !body.confirmed_locked.includes(path));
    if (refused.length > 0) {
      return conflict({ code: "locked_paths", locked_paths: refused });
    }
    for (const d of body.decisions) {
      savedRow(d.file_path).user_decision = d.decision;
      if (d.locked !== undefined) savedRow(d.file_path).is_locked = d.locked;
    }
    if (body.handled !== undefined) {
      const first = body.handled.file_paths[0];
      saved.find((g) => g.items.some((row) => row.file_path === first))!.handled =
        body.handled.value;
    }
    return json({ updated: body.decisions.length });
  }
  throw new Error(`no such route here: ${route}`);
}

function open(groups: Group[], path: string = LIST): void {
  saved = structuredClone(groups);
  useAppStore.setState((s) => {
    s.manifest = {
      ...s.manifest,
      path,
      groups: structuredClone(groups),
      loading: false,
      error: null,
      confirmBelow: "high",
    };
    s.execute.lockConflict = null;
    s.toast = null;
    s.groupDecision = null;
    s.selection = { selectedPaths: [], anchorPath: null, scrollToPath: null };
    s.resultView = {
      ...s.resultView,
      filterText: "",
      needsLookOnly: false,
      handledOnly: false,
    };
  });
}

beforeEach(() => {
  calls = [];
  gates = null;
  refuseNext = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const route = String(input).split("?")[0];
    const body = init?.body === undefined ? {} : JSON.parse(String(init.body));
    calls.push({ route, body });
    if (gates !== null) await new Promise<void>((resolve) => gates!.push(resolve));
    const refusal = refuseNext;
    refuseNext = null;
    return refusal ?? serve(route, body);
  });
});
afterEach(async () => {
  // A request left waiting would hold up the next test's writes.
  const held = gates ?? [];
  gates = null;
  for (const letGo of held) letGo();
  await new Promise((resolve) => setTimeout(resolve, 0));
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Reading the window
// ---------------------------------------------------------------------------

const shownRow = (path: string) =>
  store()
    .manifest.groups.flatMap((g) => g.items)
    .find((row) => row.file_path === path)!;
/** "best1:locked dup1:delete …": marks and locks of every row in the window. */
const read = (groups: readonly Group[]) =>
  groups
    .map(
      (g) =>
        g.items
          .map((row) =>
            [row.file_path.slice(1), row.user_decision, row.is_locked && "locked"]
              .filter(Boolean)
              .join(":")
          )
          .join(" ") + (g.handled ? " | handled" : "")
    )
    .join("\n");
const shown = () => read(store().manifest.groups);
const sent = (route: string) => calls.filter((c) => c.route.endsWith(route));

const keepBest = (n = 1) => store().keepBest(n, { askAboutLocks: false });

// ---------------------------------------------------------------------------

describe("Keep best", () => {
  it("shows the marks, the lock and Handled before the server answers, then saves the same", async () => {
    open([usual()]);
    gates = [];
    const pressed = keepBest();
    expect(shown()).toBe("best1:locked dup1:delete other1 | handled");
    expect(store().toast).toMatchObject({ kind: "keep-best", groupNumber: 1, affectedCount: 1 });
    gates.shift()!();
    await pressed;
    expect(read(saved)).toBe(shown());
  });

  it("leaves a mark on a file it has no opinion about, and a Skip too", async () => {
    const g = usual();
    g.items[2].user_decision = "delete";
    g.items.push({ ...g.items[2], file_path: "/skipped", user_decision: "ignore" });
    g.member_count = 4;
    open([g]);
    await keepBest();
    expect(shown()).toBe("best1:locked dup1:delete other1:delete skipped:ignore | handled");
    expect(read(saved)).toBe(shown());
  });

  it("from the header leaves a locked file alone, asks nothing and counts it", async () => {
    const g = usual();
    g.items[1].is_locked = true;
    open([g]);
    await keepBest();
    expect(store().execute.lockConflict).toBeNull();
    expect(shown()).toBe("best1:locked dup1:locked other1 | handled");
    expect(store().toast).toMatchObject({ affectedCount: 0, lockedCount: 1 });
    expect(read(saved)).toBe(shown());
  });

  it("from the menu asks before a locked file changes, and sends nothing yet", async () => {
    const g = usual();
    g.items[1].is_locked = true;
    open([g]);
    await store().keepBest(1, { askAboutLocks: true });
    expect(store().execute.lockConflict).toMatchObject({
      op: "decide-group",
      paths: ["/dup1"],
      originalPaths: ["/best1", "/dup1", "/other1"],
      groupNumber: 1,
      manifestPath: LIST,
    });
    expect(calls).toEqual([]);
    expect(shown()).toBe("best1 dup1:locked other1");
  });

  it("a second press writes nothing, and Undo still goes back to before the first", async () => {
    open([usual()]);
    const presses = [keepBest(), keepBest()];
    await Promise.all(presses);
    expect(sent("/decide-group")).toHaveLength(1);
    await store().undoGroupDecision();
    expect(shown()).toBe("best1 dup1 other1");
    expect(read(saved)).toBe(shown());
  });
});

describe("Keep all / Done, as marked", () => {
  it("keeps every mark and lock as it is and only sets Handled", async () => {
    const g = usual();
    g.items[1].user_decision = "delete";
    g.items[1].is_locked = true;
    open([g]);
    await store().keepAsMarked(1);
    // Nothing about the locked file changes, so there is nothing to ask.
    expect(store().execute.lockConflict).toBeNull();
    expect(shown()).toBe("best1 dup1:delete:locked other1 | handled");
    expect(read(saved)).toBe(shown());
    expect(store().toast).toMatchObject({
      kind: "group-done",
      affectedCount: 1,
      keptCount: 2,
      totalCount: 3,
    });
  });

  it("a file the list holds in two rows is one file: named once, a mark on either row counts", async () => {
    const g = usual();
    g.items.push({ ...g.items[1], user_decision: "delete" });
    open([g]);
    await store().keepAsMarked(1);
    expect(sent("/decide-group")[0].body).toMatchObject({
      file_paths: ["/best1", "/dup1", "/other1"],
      delete_paths: ["/dup1"],
    });
    expect(store().toast).toMatchObject({ affectedCount: 1, keptCount: 2, totalCount: 3 });
  });

  it("counts a file marked Skip as kept: it stays on the disk", async () => {
    const g = usual();
    g.items[2].user_decision = "ignore";
    open([g]);
    await store().keepAsMarked(1);
    expect(store().toast).toMatchObject({ affectedCount: 0, keptCount: 3, totalCount: 3 });
  });

  it("reports all files kept on a group with no mark", async () => {
    open([usual()]);
    await store().keepAsMarked(1);
    expect(store().toast).toMatchObject({ affectedCount: 0, keptCount: 3, totalCount: 3 });
    expect(shown()).toBe("best1 dup1 other1 | handled");
  });
});

describe("Undo", () => {
  const marked = () => {
    const g = usual();
    g.items[2].user_decision = "delete";
    return g;
  };
  it.each([
    ["Keep best", usual, () => keepBest()],
    ["Keep all", usual, () => store().keepAsMarked(1)],
    ["Done, as marked", marked, () => store().keepAsMarked(1)],
  ] as const)("%s: marks, locks and Handled go back, with one request", async (_name, seed, press) => {
    open([seed()]);
    const start = shown();
    await press();
    expect(store().manifest.groups[0].handled).toBe(true);
    await store().undoGroupDecision();
    expect(shown()).toBe(start);
    expect(read(saved)).toBe(start);
    expect(sent("/api/decision")).toHaveLength(1);
    expect(store().toast).toBeNull();
  });

  it("does not open again what was answered about a part of the group", async () => {
    open([usual()]);
    answeredBefore = [usual().items[0].file_path];
    await store().keepAsMarked(1);
    await store().undoGroupDecision();
    answeredBefore = [];
    const [, ...others] = usual().items.map((row) => row.file_path);
    expect(sent("/api/decision")[0].body.handled).toEqual({ file_paths: others, value: false });
  });

  it("of a group decided before keeps it handled", async () => {
    open([{ ...usual(), handled: true }]);
    await keepBest();
    await store().undoGroupDecision();
    expect(shown()).toBe("best1 dup1 other1 | handled");
    expect(read(saved)).toBe(shown());
  });

  it("pressed before the decision is saved waits for it, and wins", async () => {
    open([usual()]);
    gates = [];
    const decided = keepBest();
    const undone = store().undoGroupDecision();
    expect(shown()).toBe("best1 dup1 other1");
    expect(calls).toHaveLength(1);
    gates.shift()!();
    await decided;
    // The late answer of the first request must not bring the marks back.
    expect(shown()).toBe("best1 dup1 other1");
    await vi.waitFor(() => expect(gates).toHaveLength(1));
    gates.shift()!();
    await undone;
    expect(read(saved)).toBe("best1 dup1 other1");
  });

  it("of a new group does not touch the group decided before it", async () => {
    open([usual(1), usual(2)]);
    await keepBest(1);
    await keepBest(2);
    await store().undoGroupDecision();
    expect(shown()).toBe("best1:locked dup1:delete other1 | handled\nbest2 dup2 other2");
    expect(read(saved)).toBe(shown());
  });

  it("asks about a lock that another window set afterwards; each answer does what it says", async () => {
    const lockLater = async () => {
      open([usual()]);
      await keepBest();
      savedRow("/dup1").is_locked = true;
      useAppStore.setState((s) => {
        s.manifest.groups[0].items[1].is_locked = true;
      });
      await store().undoGroupDecision();
      expect(store().execute.lockConflict).toMatchObject({
        op: "undo",
        undoesGroup: true,
        paths: ["/dup1"],
      });
      // Refused: nothing went back, and the message with Undo is still there.
      expect(shown()).toBe("best1:locked dup1:delete:locked other1 | handled");
      expect(store().toast).toMatchObject({ kind: "keep-best", undoing: false });
    };

    await lockLater();
    await store().undoGroupDecision({ confirmedLocked: ["/dup1"] });
    expect(shown()).toBe("best1 dup1 other1");
    expect(read(saved)).toBe(shown());

    await lockLater();
    await store().undoGroupDecision({ excludePaths: ["/dup1"] });
    expect(shown()).toBe("best1 dup1:delete:locked other1");
    expect(read(saved)).toBe(shown());
  });

  it("that fails leaves the decision and its message on the screen", async () => {
    open([usual()]);
    await keepBest();
    refuseNext = json({ detail: "disk full" }, 500);
    await store().undoGroupDecision();
    expect(shown()).toBe("best1:locked dup1:delete other1 | handled");
    expect(store().toast).toMatchObject({ undoing: false });
    expect(store().manifest.error).toContain("disk full");
  });
});

describe("two quick decisions", () => {
  it("go out in order: the second waits for the first answer", async () => {
    open([usual(1), usual(2)]);
    gates = [];
    const both = [store().keepAsMarked(1), keepBest(2)];
    expect(shown()).toBe("best1 dup1 other1 | handled\nbest2:locked dup2:delete other2 | handled");
    expect(calls.map((c) => c.body.file_paths[0])).toEqual(["/best1"]);
    gates.shift()!();
    await vi.waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.file_paths[0]).toBe("/best2");
    gates.shift()!();
    await Promise.all(both);
    expect(read(saved)).toBe(shown());
  });

  it("on one group: the first answer does not bring its older marks back", async () => {
    open([usual()]);
    gates = [];
    const first = keepBest();
    const second = store().decideGroup({
      groupNumber: 1,
      deletePaths: ["/other1"],
      lockPaths: [],
      confirmedLocked: ["/best1"],
      source: "view",
    });
    const wanted = "best1:locked dup1 other1:delete | handled";
    expect(shown()).toBe(wanted);
    gates.shift()!();
    await first;
    expect(shown()).toBe(wanted);
    await vi.waitFor(() => expect(gates).toHaveLength(1));
    gates.shift()!();
    await second;
    expect(shown()).toBe(wanted);
    expect(read(saved)).toBe(wanted);
  });

  it("a mark set while a decision is on its way goes out after it", async () => {
    open([usual(1), usual(2)]);
    gates = [];
    const decided = keepBest(1);
    const marked = store().setDecisions(["/other1"], "delete");
    expect(calls).toHaveLength(1);
    gates.shift()!();
    await vi.waitFor(() => expect(gates).toHaveLength(1));
    gates.shift()!();
    await Promise.all([decided, marked]);
    expect(shown()).toContain("other1:delete");
    expect(read(saved)).toBe(shown());
  });
});

describe("a decision that cannot be saved", () => {
  it("puts the group back, takes the message away and names the group", async () => {
    open([usual()]);
    refuseNext = json({ detail: "database is locked" }, 500);
    const result = await store().decideGroup({
      groupNumber: 1,
      deletePaths: ["/dup1"],
      lockPaths: [],
      source: "keep-best",
    });
    expect(result).toMatchObject({ ok: false, reason: "failed" });
    expect(shown()).toBe("best1 dup1 other1");
    expect(store().toast).toBeNull();
    expect(store().groupDecision).toBeNull();
    expect(store().manifest.error).toMatch(/^Group 1 not saved, still left: .*database is locked/);
  });

  it("does not take back a mark the user set since", async () => {
    open([usual()]);
    gates = [];
    const decided = keepBest();
    const marked = store().setDecisions(["/other1"], "delete");
    refuseNext = json({ detail: "busy" }, 500);
    gates.shift()!();
    await vi.waitFor(() => expect(gates).toHaveLength(1));
    gates.shift()!();
    await marked;
    await vi.waitFor(() => expect(gates).toHaveLength(1)); // The list is read again.
    gates.shift()!();
    await decided;
    expect(shownRow("/other1").user_decision).toBe("delete");
    expect(shownRow("/dup1").user_decision).toBe("");
  });

  it("because the group is other files now shows the list as it is", async () => {
    open([usual()]);
    saved[0].items.pop();
    await keepBest();
    expect(shown()).toBe("best1 dup1");
    expect(store().manifest.error).toContain("group_changed");
    expect(store().toast).toBeNull();
  });

  it("because of a lock this window had not read yet asks the question", async () => {
    open([usual()]);
    savedRow("/dup1").is_locked = true;
    await keepBest();
    expect(store().execute.lockConflict).toMatchObject({ op: "decide-group", paths: ["/dup1"] });
    expect(shown()).toBe("best1 dup1:locked other1");
  });
});

describe("the answer to the lock question", () => {
  const decide = { deletePaths: ["/dup1"], lockPaths: ["/best1"], source: "keep-best" as const };
  const filePaths = ["/best1", "/dup1", "/other1"];

  it("Unlock & Apply marks the locked file and Undo puts its lock back", async () => {
    const g = usual();
    g.items[1].is_locked = true;
    open([g]);
    await store().decideGroup({
      ...decide,
      groupNumber: 1,
      confirmedLocked: ["/dup1"],
      pressed: { manifestPath: LIST, filePaths },
    });
    expect(shown()).toBe("best1:locked dup1:delete other1 | handled");
    expect(read(saved)).toBe(shown());
    await store().undoGroupDecision();
    expect(shown()).toBe("best1 dup1:locked other1");
    expect(read(saved)).toBe(shown());
  });

  it("goes only into the list it was asked in", async () => {
    open([usual()], "/data/other.db");
    const result = await store().decideGroup({
      ...decide,
      groupNumber: 1,
      confirmedLocked: ["/dup1"],
      pressed: { manifestPath: LIST, filePaths },
    });
    expect(result).toEqual({ ok: false, reason: "no_list" });
    expect(calls).toEqual([]);
    expect(shown()).toBe("best1 dup1 other1");
  });

  it("decides nothing when the number is another group by now", async () => {
    open([usual(1)]);
    await store().decideGroup({
      ...decide,
      groupNumber: 1,
      pressed: { manifestPath: LIST, filePaths: ["/best9", "/dup9"] },
    });
    expect(sent("/decide-group")).toEqual([]);
    expect(store().manifest.error).toContain("group_changed");
  });

  it("asks again with the earlier answer kept when one more file got a lock", async () => {
    const g = usual();
    g.items[1].is_locked = true;
    g.items[2].suggestion = "delete";
    open([g]);
    savedRow("/other1").is_locked = true;
    await store().decideGroup({
      ...decide,
      deletePaths: ["/dup1", "/other1"],
      groupNumber: 1,
      confirmedLocked: ["/dup1"],
      pressed: { manifestPath: LIST, filePaths },
    });
    expect(store().execute.lockConflict!.paths).toEqual(["/dup1", "/other1"]);
  });
});

describe("another list opened while a decision is on its way", () => {
  it("stays as it is, whatever the late answer says, and a failure names the other list", async () => {
    // Nothing reads a list that is not open, so after a 500 nobody knows.
    const cases: [Response | null, string | null][] = [
      [null, null],
      [json({ detail: "busy" }, 500), "Group 1 not known: HTTP 500: busy"],
      [
        conflict({ code: "locked_paths", locked_paths: ["/dup1"] }),
        "Group 1 not saved, still left: 409 Conflict: locked_paths",
      ],
    ];
    for (const [refusal, told] of cases) {
      open([usual()]);
      calls = [];
      gates = [];
      const decided = keepBest();
      const letThrough = gates.shift()!;
      const server = saved;
      open([usual()], "/data/other.db");
      saved = server;
      refuseNext = refusal;
      letThrough();
      await decided;
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(shown()).toBe("best1 dup1 other1");
      expect(store().manifest.error).toBe(told && `Other list: ${told}`);
      expect(store().execute.lockConflict).toBeNull();
      expect(store().toast).toBeNull();
    }
  });
});

describe("groups that have left the list", () => {
  it("a verb over the selection does not reach a decided group that is hidden", async () => {
    open([usual(1), usual(2)]);
    store().setNeedsLookOnly(true);
    useAppStore.setState((s) => {
      s.selection.selectedPaths = ["/dup1", "/dup2"];
    });
    await store().keepAsMarked(1);
    await store().applyBulkDecision("delete");
    expect(shown()).toBe("best1 dup1 other1 | handled\nbest2 dup2:delete other2");
    expect(read(saved)).toBe(shown());
  });
});

describe("Execute right after a decision", () => {
  it("waits for it, and deletes nothing when it could not be saved", async () => {
    // Keep all on a marked group, then the marks are taken away: if that is not
    // saved, the server would still delete the file the window shows as kept.
    const g = usual();
    g.items[1].user_decision = "delete";
    open([g, usual(2)]);
    refuseNext = json({ detail: "busy" }, 500);
    const unmark = store().decideGroup({
      groupNumber: 1,
      deletePaths: [],
      lockPaths: [],
      source: "view",
    });
    await store().executeDecisions();
    await unmark;
    expect(sent("/api/execute")).toEqual([]);
    expect(store().execute.executeError ?? store().manifest.error).toBeTruthy();
  });
});
