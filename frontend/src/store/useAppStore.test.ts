// Tests for useAppStore — real behaviour, no branch-coverage padding.
//
// Each test exercises a state transition that a real user can trigger:
//  - ingestScanEvent: stage / finished / failed-error / failed-clean-cancel /
//    completed_empty
//  - setDecision: optimistic apply + revert on PATCH failure
//  - loadManifest: happy path
//  - executeDecisions: success / 409 locked_paths / 409 already_running / prunePrompt
//  - removeFromList: success / 409 locked_paths
//  - pruneSingletons: success
//  - saveManifest: success
//  - revealInExplorer: 403/501 non-fatal surfaced as executeError

import { listState } from "../lib/listState";
import { beforeEach, describe, expect, it, vi } from "vitest";

// ---------------------------------------------------------------------------
// Mock api/client so no real network calls are made.
//
// The pre-existing stubs (startScan, getManifest, patchDecisions, …) keep their
// vi.fn() forms so existing tests stay untouched.
//
// The Phase-2C2 functions (postExecute, postRemove, postPrune, postSave,
// postReveal) and ApiConflictError are imported from the real module so the
// real 409-parsing logic in postJsonOrConflict runs.  Tests for those actions
// control behaviour by mocking global.fetch with crafted Response objects.
// ---------------------------------------------------------------------------

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return {
    // Keep stubs for the actions already tested at the vi.fn() boundary.
    startScan: vi.fn(),
    cancelScan: vi.fn(),
    getManifest: vi.fn(),
    patchDecisions: vi.fn(),
    patchLocks: vi.fn(),
    getSettings: vi.fn(),
    patchSettings: vi.fn(),
    browseFs: vi.fn(),
    bulkDecide: vi.fn(),
    scanEventsUrl: vi.fn((id: string) => `/api/scan/${id}/events`),
    // postPruneCandidates is the backend singleton classifier maybeOfferPrune
    // calls — stubbed so tests control which buckets it returns.
    postPruneCandidates: vi.fn(),
    // Pass through real implementations so 409 parsing is exercised.
    postExecute: real.postExecute,
    postRemove: real.postRemove,
    postRestore: real.postRestore,
    postPrune: real.postPrune,
    postSave: real.postSave,
    postReveal: real.postReveal,
    applyBestCopy: real.applyBestCopy,
    ApiConflictError: real.ApiConflictError,
  };
});

import * as client from "../api/client";
import { useAppStore } from "./useAppStore";
import { loadDensity } from "../lib/density";
import type { Group } from "../api/types";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeGroup(groupNumber: number, filePaths: string[]): Group {
  return {
    group_number: groupNumber,
    member_count: filePaths.length,
    items: filePaths.map((fp, i) => ({
      file_path: fp,
      basename: fp.split("/").at(-1) ?? fp,
      folder: fp.split("/").slice(0, -1).join("/"),
      action: "",
      user_decision: "" as const,
      is_locked: false,
      is_ref_winner: i === 0,
      similarity: { kind: "ref" as const, percent: null },
      score: null,
      file_size_bytes: 1024,
      pixel_width: 800,
      pixel_height: 600,
      shot_date: null,
      creation_date: null,
      phash: null,
      hamming_distance: null,
      thumbnail_url: `/api/image?path=${encodeURIComponent(fp)}&size=512`,
    })),
  };
}

// ---------------------------------------------------------------------------
// Reset store before each test so state doesn't bleed.
// ---------------------------------------------------------------------------

beforeEach(() => {
  useAppStore.setState({
    scan: {
      taskId: null,
      status: "idle",
      stageName: "",
      completed: 0,
      total: 0,
      filesPerSec: 0,
      log: [],
      error: null,
      outputPath: null,
      stageStartedAt: null,
    },
    manifest: {
      path: null,
      groups: [],
      totalGroups: 0,
      totalFiles: 0,
      loading: false,
      error: null,
    },
    settings: {
      values: {
        "sorting.defaults": null,
        "ui.prune_singletons": null,
        "ui.scan_dialog.autotune_read_knee": null,
      },
      loading: false,
    },
    preview: {
      selectedFilePath: null,
      fullResPath: null,
      selectedGroupId: null,
    },
    selection: {
      selectedPaths: [],
      anchorPath: null,
      scrollToPath: null,
    },
    execute: {
      executeOpen: false,
      executeRunning: false,
      executeResult: null,
      executeError: null,
      lockConflict: null,
      prunePrompt: null,
      prunePending: null,
      scopeGroupNumbers: null,
    },
    toast: null,
    keepBestPending: [],
  });
  vi.clearAllMocks();
  // Default the authoritative prune pref to "never" so the maybeOfferPrune tail
  // (now run by executeDecisions / removeFromList) is a benign no-op in tests
  // that don't opt into the prune flow. clearAllMocks keeps implementations, so
  // re-establish this each test to neutralise any per-test override that bled.
  vi.mocked(client.getSettings).mockResolvedValue({
    "sorting.defaults": null,
    "ui.prune_singletons": "never",
    "ui.scan_dialog.autotune_read_knee": null,
  });
  // Default: no singletons, so maybeOfferPrune is a clean no-op in tests that
  // don't opt into the prune flow.
  vi.mocked(client.postPruneCandidates).mockResolvedValue({
    plain: [],
    actioned: [],
    locked: [],
  });
});

// ---------------------------------------------------------------------------
// ingestScanEvent
// ---------------------------------------------------------------------------

describe("ingestScanEvent – stage", () => {
  it("updates stageName, completed, total, filesPerSec", () => {
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "HASH",
      completed: 42,
      total: 100,
      files_per_sec: 7.5,
    });
    const { scan } = useAppStore.getState();
    expect(scan.stageName).toBe("HASH");
    expect(scan.completed).toBe(42);
    expect(scan.total).toBe(100);
    expect(scan.filesPerSec).toBe(7.5);
    // Status stays running (we didn't start a scan, but stage is not terminal)
    expect(scan.status).toBe("idle");
  });

  // #740 — stageStartedAt feeds the ETA min-samples gate (ScanDialog.tsx).
  it("stamps stageStartedAt on a stage TRANSITION", () => {
    expect(useAppStore.getState().scan.stageStartedAt).toBeNull();
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "WALK",
      completed: 1,
      total: 0,
      files_per_sec: 0,
    });
    expect(useAppStore.getState().scan.stageStartedAt).not.toBeNull();
  });

  it("does NOT re-stamp stageStartedAt for repeated emits of the SAME stage", () => {
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "HASH",
      completed: 1,
      total: 100,
      files_per_sec: 1,
    });
    const first = useAppStore.getState().scan.stageStartedAt;
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "HASH",
      completed: 2,
      total: 100,
      files_per_sec: 2,
    });
    expect(useAppStore.getState().scan.stageStartedAt).toBe(first);
  });

  it("re-stamps stageStartedAt when the stage changes", () => {
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "WALK",
      completed: 1,
      total: 0,
      files_per_sec: 0,
    });
    const walkStartedAt = useAppStore.getState().scan.stageStartedAt;
    useAppStore.getState().ingestScanEvent("stage", {
      event: "stage",
      stage_name: "HASH",
      completed: 1,
      total: 100,
      files_per_sec: 1,
    });
    // Different stage → a fresh (non-null) timestamp. We can't assert a
    // strictly later Date.now() without flaking on a fast CI clock, but the
    // transition must produce SOME stamp — null would mean the reset logic
    // regressed to "never stamps after the first stage".
    expect(useAppStore.getState().scan.stageStartedAt).not.toBeNull();
    expect(walkStartedAt).not.toBeNull();
  });
});

describe("ingestScanEvent – finished", () => {
  it("sets status=finished and appends output_path to log", () => {
    useAppStore.getState().ingestScanEvent("finished", {
      event: "finished",
      output_path: "/tmp/scan.db",
    });
    const { scan } = useAppStore.getState();
    expect(scan.status).toBe("finished");
    expect(scan.log.some((l) => l.includes("/tmp/scan.db"))).toBe(true);
  });
});

describe("ingestScanEvent – failed (real error)", () => {
  it("sets status=failed, records error, appends to log", () => {
    useAppStore.getState().ingestScanEvent("failed", {
      event: "failed",
      msg: "disk full",
    });
    const { scan } = useAppStore.getState();
    expect(scan.status).toBe("failed");
    expect(scan.error).toBe("disk full");
    expect(scan.log.some((l) => l.includes("disk full"))).toBe(true);
  });
});

describe("ingestScanEvent – failed (clean cancel)", () => {
  it("sets status=cancelled, error stays null", () => {
    useAppStore.getState().ingestScanEvent("failed", {
      event: "failed",
      msg: "Scan cancelled.",
    });
    const { scan } = useAppStore.getState();
    expect(scan.status).toBe("cancelled");
    expect(scan.error).toBeNull();
    expect(scan.log.some((l) => l.includes("cancelled"))).toBe(true);
  });
});

describe("ingestScanEvent – completed_empty", () => {
  it("sets status=finished and notes nothing was found", () => {
    useAppStore.getState().ingestScanEvent("completed_empty", {
      event: "completed_empty",
    });
    const { scan } = useAppStore.getState();
    expect(scan.status).toBe("finished");
    expect(scan.log.some((l) => l.toLowerCase().includes("no files"))).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// setDecision – optimistic apply
// ---------------------------------------------------------------------------

describe("setDecision – optimistic apply", () => {
  it("updates user_decision before the PATCH resolves", async () => {
    // Arrange: seed manifest with a group.
    const group = makeGroup(1, ["/photos/a.jpg"]);
    useAppStore.setState((s) => ({
      ...s,
      manifest: {
        path: "/data/scan.db",
        groups: [group],
        totalGroups: 1,
        totalFiles: 1,
        loading: false,
        error: null,
      },
    }));

    let resolvePatched!: () => void;
    const patchedPromise = new Promise<void>((res) => {
      resolvePatched = res;
    });
    vi.mocked(client.patchDecisions).mockImplementation(async () => {
      await patchedPromise;
      return { updated: 1 };
    });

    // Act: call setDecision but don't await yet.
    const pendingSet = useAppStore.getState().setDecision("/photos/a.jpg", "delete");

    // Assert: optimistic update is visible before PATCH resolves.
    const row = useAppStore.getState().manifest.groups[0].items[0];
    expect(row.user_decision).toBe("delete");

    // Cleanup: let PATCH resolve.
    resolvePatched();
    await pendingSet;
  });
});

describe("setDecision – reverts on PATCH failure", () => {
  it("restores original user_decision and sets manifest.error on PATCH failure", async () => {
    const group = makeGroup(1, ["/photos/b.jpg"]);
    // original decision is ""
    useAppStore.setState((s) => ({
      ...s,
      manifest: {
        path: "/data/scan.db",
        groups: [group],
        totalGroups: 1,
        totalFiles: 1,
        loading: false,
        error: null,
      },
    }));

    vi.mocked(client.patchDecisions).mockRejectedValue(
      new Error("server error")
    );

    await useAppStore.getState().setDecision("/photos/b.jpg", "ignore");

    const row = useAppStore.getState().manifest.groups[0].items[0];
    // Should have reverted to ""
    expect(row.user_decision).toBe("");
    expect(useAppStore.getState().manifest.error).toBe("server error");
  });
});

// ---------------------------------------------------------------------------
// loadManifest – happy path
// ---------------------------------------------------------------------------

describe("loadManifest – confirm threshold (PR-3)", () => {
  it("loadManifest stores confirm_below and clears needsLookOnly", async () => {
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [],
      total_groups: 0,
      total_files: 0,
      confirm_below: "medium",
    });
    useAppStore.setState({
      resultView: { ...useAppStore.getState().resultView, needsLookOnly: true },
    });

    await useAppStore.getState().loadManifest("/data/out.db");

    const state = useAppStore.getState();
    expect(state.manifest.confirmBelow).toBe("medium");
    expect(state.resultView.needsLookOnly).toBe(false);
  });
});

describe("loadManifest – happy path", () => {
  it("sets manifest state from server response", async () => {
    const group = makeGroup(3, ["/p/img1.jpg", "/p/img2.jpg"]);
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [group],
      total_groups: 1,
      total_files: 2,
    });

    await useAppStore.getState().loadManifest("/data/out.db");

    const { manifest } = useAppStore.getState();
    expect(manifest.path).toBe("/data/out.db");
    expect(manifest.groups).toHaveLength(1);
    expect(manifest.totalGroups).toBe(1);
    expect(manifest.totalFiles).toBe(2);
    expect(manifest.loading).toBe(false);
    expect(manifest.error).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// loadManifest – post-scan keeper selection (#692, Qt #239 parity)
//
// Only the post-scan auto-load passes { selectKeepers: true }; the
// manifest-OPEN call sites pass nothing. So opening a manifest must keep the
// old "clear the selection" behaviour even when KEEP rows are present, while
// the post-scan path selects the action==="KEEP" rows across all groups and
// arms the one-shot scrollToPath at the first keeper.
// ---------------------------------------------------------------------------

describe("loadManifest – selectKeepers (#692)", () => {
  it("selects every KEEP row across groups and scrolls to the first", async () => {
    const g1 = makeGroup(1, ["/p/k1.jpg", "/p/d1.jpg"]);
    g1.items[0].action = "KEEP";
    const g2 = makeGroup(2, ["/p/k2.jpg", "/p/d2.jpg"]);
    g2.items[0].action = "KEEP";
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [g1, g2],
      total_groups: 2,
      total_files: 4,
    });

    await useAppStore
      .getState()
      .loadManifest("/data/out.db", { selectKeepers: true });

    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual(["/p/k1.jpg", "/p/k2.jpg"]);
    expect(selection.scrollToPath).toBe("/p/k1.jpg"); // first keeper into view
    expect(selection.anchorPath).toBe("/p/k2.jpg"); // anchor = last, like setSelection
  });

  it("the manifest-OPEN path (no opts) clears the selection even with KEEP rows", async () => {
    const g = makeGroup(1, ["/p/k.jpg", "/p/d.jpg"]);
    g.items[0].action = "KEEP";
    // A stale selection that opening a manifest must wipe.
    useAppStore.setState({
      selection: {
        selectedPaths: ["/p/old.jpg"],
        anchorPath: "/p/old.jpg",
        scrollToPath: null,
      },
    });
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [g],
      total_groups: 1,
      total_files: 2,
    });

    await useAppStore.getState().loadManifest("/data/out.db");

    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual([]); // NOT auto-selected on open
    expect(selection.anchorPath).toBeNull();
    expect(selection.scrollToPath).toBeNull();
  });

  it("selectKeepers with no KEEP rows is a no-op (auto-select was off)", async () => {
    const g = makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]); // all action=""
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [g],
      total_groups: 1,
      total_files: 2,
    });

    await useAppStore
      .getState()
      .loadManifest("/data/out.db", { selectKeepers: true });

    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual([]);
    expect(selection.scrollToPath).toBeNull();
    expect(selection.anchorPath).toBeNull();
  });

  it("clearScrollTarget consumes the one-shot without touching the selection", () => {
    useAppStore.setState({
      selection: {
        selectedPaths: ["/p/k.jpg"],
        anchorPath: "/p/k.jpg",
        scrollToPath: "/p/k.jpg",
      },
    });

    useAppStore.getState().clearScrollTarget();

    const { selection } = useAppStore.getState();
    expect(selection.scrollToPath).toBeNull();
    expect(selection.selectedPaths).toEqual(["/p/k.jpg"]); // selection untouched
  });
});

// ---------------------------------------------------------------------------
// Phase 2C2 destructive store actions
//
// These tests mock global.fetch and let the REAL client (postExecute,
// postRemove, etc.) parse real Response objects, so that 409-parsing logic in
// postJsonOrConflict is exercised rather than bypassed.
// ---------------------------------------------------------------------------

// ---- shared fetch-mock helpers --------------------------------------------

/** Craft a 200 Response with JSON body. */
function ok200(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

/** Craft a 409 Response with a discriminated detail body. */
function conflict409(detail: unknown): Response {
  return new Response(JSON.stringify({ detail }), {
    status: 409,
    headers: { "Content-Type": "application/json" },
  });
}

/** Craft a non-2xx Response. */
function errorResponse(status: number, statusText = "Error"): Response {
  return new Response(JSON.stringify({ detail: statusText }), {
    status,
    statusText,
    headers: { "Content-Type": "application/json" },
  });
}

/** Seed the store with a manifest so actions that check manifest.path proceed. */
function seedManifest(groups: Group[] = []): void {
  useAppStore.setState((s) => ({
    ...s,
    manifest: {
      path: "/data/scan.db",
      groups,
      totalGroups: groups.length,
      totalFiles: groups.reduce((n, g) => n + g.items.length, 0),
      loading: false,
      error: null,
    },
  }));
}

// ---------------------------------------------------------------------------
// executeDecisions
// ---------------------------------------------------------------------------

describe("executeDecisions – success replaces manifest groups and clears running", () => {
  it("replaces manifest.groups with result.groups and sets executeResult", async () => {
    // Seed manifest with two decided files in one group.
    const initialGroup = makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"]);
    initialGroup.items[0].user_decision = "delete";
    initialGroup.items[1].user_decision = "ignore";
    seedManifest([initialGroup]);

    // Server returns a reduced groups array (one file was deleted).
    const afterGroup = makeGroup(1, ["/photos/b.jpg"]);
    const executeResult = {
      success_paths: ["/photos/a.jpg"],
      failed: [],
      ignored: ["/photos/b.jpg"],
      missing: [],
      db_write_failed: [],
      log_path: null,
      groups: [afterGroup],
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(ok200(executeResult));

    await useAppStore.getState().executeDecisions();

    const { manifest, execute } = useAppStore.getState();
    // Groups must be the server's authoritative list, not the original.
    expect(manifest.groups).toHaveLength(1);
    expect(manifest.groups[0].items).toHaveLength(1);
    expect(manifest.groups[0].items[0].file_path).toBe("/photos/b.jpg");
    expect(execute.executeResult).toEqual(executeResult);
    expect(execute.executeRunning).toBe(false);
    // No conflict surfaced.
    expect(execute.lockConflict).toBeNull();
  });

  it.each([
    ["bulk-decision", false],
    ["skip-now", true],
  ] as const)("a standing %s toast survives the execute: %s", async (kind, survives) => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    useAppStore.setState({
      toast: {
        id: 3,
        kind,
        groupNumber: null,
        decision: null,
        affectedCount: 1,
        lockedCount: 0,
        snapshot: [{ file_path: "/p/a.jpg", decision: "", locked: false }],
        undoing: false,
      },
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        success_paths: ["/p/a.jpg"],
        failed: [],
        ignored: [],
        missing: [],
        db_write_failed: [],
        log_path: null,
        groups: [],
      })
    );

    await useAppStore.getState().executeDecisions({ scopePaths: ["/p/a.jpg"] });

    expect(useAppStore.getState().toast !== null).toBe(survives);
  });
});

describe("executeDecisions – the default request recycles, it never unlinks", () => {
  it("executeDecisions sends recycle: true by default", async () => {
    const group = makeGroup(1, ["/photos/e.jpg", "/photos/f.jpg"]);
    group.items[0].user_decision = "delete";
    group.items[1].user_decision = "ignore";
    seedManifest([group]);

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        success_paths: ["/photos/e.jpg"],
        failed: [],
        ignored: ["/photos/f.jpg"],
        missing: [],
        db_write_failed: [],
        log_path: null,
        groups: [],
      })
    );

    await useAppStore.getState().executeDecisions();

    expect(fetchBody(fetchSpy, 0)).toMatchObject({ recycle: true });
  });
});

describe("executeDecisions – 409 locked_paths captures originalPaths and op=execute", () => {
  it("sets lockConflict with op=execute and originalPaths = all decided paths", async () => {
    // Seed two decided files.
    const group = makeGroup(1, ["/photos/c.jpg", "/photos/d.jpg"]);
    group.items[0].user_decision = "delete";
    group.items[1].user_decision = "delete";
    seedManifest([group]);

    // Backend reports one of the paths is locked.
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/photos/c.jpg"] })
    );

    await useAppStore.getState().executeDecisions();

    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).not.toBeNull();
    expect(execute.lockConflict!.op).toBe("execute");
    expect(execute.lockConflict!.paths).toEqual(["/photos/c.jpg"]);
    // originalPaths must include ALL decided files so "Unlock Only" can filter.
    expect(execute.lockConflict!.originalPaths).toContain("/photos/c.jpg");
    expect(execute.lockConflict!.originalPaths).toContain("/photos/d.jpg");
    expect(execute.executeRunning).toBe(false);
  });
});

describe("executeDecisions – 409 execute_already_running sets executeError, not lockConflict", () => {
  it("surfaces executeError and leaves lockConflict null", async () => {
    const group = makeGroup(1, ["/photos/e.jpg"]);
    group.items[0].user_decision = "delete";
    seedManifest([group]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "execute_already_running" })
    );

    await useAppStore.getState().executeDecisions();

    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).toBeNull();
    expect(execute.executeError).toBeTruthy();
    expect(execute.executeRunning).toBe(false);
  });
});

describe("executeDecisions – offers a prune when the backend reports singletons", () => {
  it("opens the prune dialog with the backend's buckets (pref=ask)", async () => {
    seedManifest([makeGroup(1, ["/photos/f.jpg", "/photos/g.jpg"])]);

    const executeResult = {
      success_paths: ["/photos/f.jpg"],
      failed: [],
      ignored: [],
      missing: [],
      db_write_failed: [],
      log_path: null,
      groups: [], // web review view drops singletons; the FE never sees them
    };

    // maybeOfferPrune asks the backend for candidates, then reads the pref.
    vi.mocked(client.postPruneCandidates).mockResolvedValue({
      plain: [],
      actioned: ["/photos/g.jpg"],
      locked: [],
    });
    vi.mocked(client.getSettings).mockResolvedValue({
      "sorting.defaults": null,
      "ui.prune_singletons": "ask",
      "ui.scan_dialog.autotune_read_knee": null,
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(ok200(executeResult));

    await useAppStore.getState().executeDecisions();

    const { execute } = useAppStore.getState();
    expect(execute.prunePrompt).not.toBeNull();
    expect(execute.prunePrompt!.actioned).toEqual(["/photos/g.jpg"]);
    expect(execute.prunePrompt!.lockedToPrune).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// removeFromList
// ---------------------------------------------------------------------------

describe("removeFromList – success replaces manifest groups", () => {
  it("updates manifest.groups from the server response", async () => {
    const initialGroup = makeGroup(1, ["/photos/h.jpg", "/photos/i.jpg"]);
    seedManifest([initialGroup]);

    const afterGroup = makeGroup(1, ["/photos/i.jpg"]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ removed: 1, groups: [afterGroup] })
    );

    await useAppStore.getState().removeFromList(["/photos/h.jpg"]);

    const { manifest } = useAppStore.getState();
    expect(manifest.groups).toHaveLength(1);
    expect(manifest.groups[0].items).toHaveLength(1);
    expect(manifest.groups[0].items[0].file_path).toBe("/photos/i.jpg");
  });
});

describe("removeFromList – 409 locked_paths sets lockConflict op=remove with originalPaths", () => {
  it("preserves the caller's path list in lockConflict.originalPaths", async () => {
    const group = makeGroup(1, ["/photos/j.jpg", "/photos/k.jpg"]);
    group.items[0].is_locked = true;
    seedManifest([group]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/photos/j.jpg"] })
    );

    const paths = ["/photos/j.jpg", "/photos/k.jpg"];
    await useAppStore.getState().removeFromList(paths);

    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).not.toBeNull();
    expect(execute.lockConflict!.op).toBe("remove");
    expect(execute.lockConflict!.originalPaths).toEqual(paths);
    expect(execute.lockConflict!.paths).toEqual(["/photos/j.jpg"]);
  });
});

// ---------------------------------------------------------------------------
// The immediate Skip's undo toast (#909)
//
// "Skip now" / List → Skip Selected now FINALIZE outcome='ignored' on the
// spot. Before #909 one mis-click dropped a multi-row selection from the
// review with no confirm and no way back short of a re-scan; the toast is the
// way back, so what it records and what its Undo sends are the behaviour.
// ---------------------------------------------------------------------------

/** The JSON body of the n-th fetch call (0-based) on a fetch spy. */
function fetchBody(spy: { mock: { calls: unknown[][] } }, n: number): unknown {
  const init = spy.mock.calls[n][1] as { body: string };
  return JSON.parse(init.body);
}

describe("removeFromList(undoable) – an immediate Skip raises the undo toast", () => {
  it("records the skipped rows and reports how many left the review", async () => {
    const group = makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg", "/p/d.jpg"]);
    group.items[1].user_decision = "delete";
    seedManifest([group]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ removed: 2, groups: [makeGroup(1, ["/p/c.jpg", "/p/d.jpg"])] })
    );

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg", "/p/b.jpg"], [], { undoable: true });

    const { toast } = useAppStore.getState();
    expect(toast).not.toBeNull();
    expect(toast!.kind).toBe("skip-now");
    expect(toast!.affectedCount).toBe(2);
    expect(toast!.lockedCount).toBe(0);
    expect(toast!.snapshot.map((r) => r.file_path)).toEqual([
      "/p/a.jpg",
      "/p/b.jpg",
    ]);
    expect(toast!.prunedPaths).toEqual([]);
  });

  it("the Execute dialog's already-confirmed Skip raises none", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ removed: 1, groups: [makeGroup(1, ["/p/b.jpg", "/p/c.jpg"])] })
    );

    await useAppStore.getState().removeFromList(["/p/a.jpg"]);

    expect(useAppStore.getState().toast).toBeNull();
  });

  it("raises none when the skip was refused — nothing was written", async () => {
    const group = makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]);
    group.items[0].is_locked = true;
    seedManifest([group]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/p/a.jpg"] })
    );

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg", "/p/b.jpg"], [], { undoable: true });

    expect(useAppStore.getState().toast).toBeNull();
    expect(useAppStore.getState().execute.lockConflict!.op).toBe("remove");
  });
});

describe("undoSkipNow – puts the skipped rows back in the review", () => {
  function seedSkipToast(prunedPaths: string[] = []): void {
    useAppStore.setState({
      toast: {
        id: 7,
        kind: "skip-now",
        groupNumber: null,
        decision: null,
        affectedCount: 2,
        lockedCount: 0,
        snapshot: [
          { file_path: "/p/a.jpg", decision: "", locked: false },
          { file_path: "/p/b.jpg", decision: "delete", locked: false },
        ],
        prunedPaths,
        undoing: false,
      },
    });
  }

  it("POSTs the rows to /api/restore, renders the result and clears the toast", async () => {
    seedManifest([]);
    seedSkipToast();
    const restored = makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ restored: 2, groups: [restored] }));

    await useAppStore.getState().undoSkipNow();

    expect(fetchSpy.mock.calls[0][0]).toBe("/api/restore");
    expect(fetchBody(fetchSpy, 0)).toEqual({
      manifest_path: "/data/scan.db",
      file_paths: ["/p/a.jpg", "/p/b.jpg"],
      relock: [],
    });
    const state = useAppStore.getState();
    expect(state.manifest.groups).toEqual([restored]);
    expect(state.toast).toBeNull();
  });

  it("keeps the toast up when the restore fails, so the way back is not lost", async () => {
    seedManifest([]);
    seedSkipToast();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(errorResponse(422));

    await useAppStore.getState().undoSkipNow();

    const { toast, manifest } = useAppStore.getState();
    expect(toast).not.toBeNull();
    expect(toast!.undoing).toBe(false);
    expect(manifest.error).toBeTruthy();
  });

  // #981 — a locked dismissed row is gated like every other locked action.
  it("a locked row routes the Undo to lockConflict op=restore and keeps the toast", async () => {
    seedManifest([]);
    seedSkipToast(["/p/c.jpg"]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/p/b.jpg"] })
    );

    await useAppStore.getState().undoSkipNow();

    const { toast, execute, manifest } = useAppStore.getState();
    expect(execute.lockConflict).not.toBeNull();
    expect(execute.lockConflict!.op).toBe("restore");
    expect(execute.lockConflict!.paths).toEqual(["/p/b.jpg"]);
    // The whole Undo list (skipped rows + pruned singletons), not just the locked row.
    expect(execute.lockConflict!.originalPaths).toEqual([
      "/p/a.jpg",
      "/p/b.jpg",
      "/p/c.jpg",
    ]);
    expect(toast).not.toBeNull();
    expect(toast!.undoing).toBe(false);
    expect(manifest.error).toBeNull();
  });
});

describe("a Skip forced through the lock dialog – Undo locks the rows again (#1007)", () => {
  it("a refused undoable skip says so on the conflict, for the dialog's re-send", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/p/b.jpg"] })
    );

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg", "/p/b.jpg"], [], { undoable: true });

    const { execute, toast } = useAppStore.getState();
    expect(execute.lockConflict!.undoable).toBe(true);
    expect(toast).toBeNull(); // nothing was written yet
  });

  it("Undo sends the rows that were locked, and only those, to be locked again", async () => {
    const group = makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg", "/p/d.jpg"]);
    group.items[1].is_locked = true;
    seedManifest([group]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ removed: 2, groups: [] }))
      .mockResolvedValueOnce(ok200({ restored: 2, groups: [group] }));

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg", "/p/b.jpg"], ["/p/b.jpg"], { undoable: true });
    await useAppStore.getState().undoSkipNow();

    expect(fetchBody(fetchSpy, 1)).toMatchObject({
      file_paths: ["/p/a.jpg", "/p/b.jpg"],
      relock: ["/p/b.jpg"],
    });
  });

  it("a lock this screen had not read yet is put back too", async () => {
    // Another window locked b: the screen still shows it unlocked, the server
    // refused the skip, and the user confirmed b by name.
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"])]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ removed: 1, groups: [] }))
      .mockResolvedValueOnce(ok200({ restored: 1, groups: [] }));

    await useAppStore
      .getState()
      .removeFromList(["/p/b.jpg"], ["/p/b.jpg"], { undoable: true });
    await useAppStore.getState().undoSkipNow();

    expect(fetchBody(fetchSpy, 1)).toMatchObject({ relock: ["/p/b.jpg"] });
  });

  it("a locked partner the prune took comes back locked", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ removed: 1, groups: [] }))
      .mockResolvedValueOnce(
        ok200({ pruned: ["/p/b.jpg"], locked_skipped: [], groups: [] })
      )
      .mockResolvedValueOnce(ok200({ restored: 2, groups: [] }));

    await useAppStore.getState().removeFromList(["/p/a.jpg"], [], { undoable: true });
    const toastId = useAppStore.getState().toast!.id;
    await useAppStore.getState().applyPrune(["/p/b.jpg"], toastId, ["/p/b.jpg"]);
    await useAppStore.getState().undoSkipNow();

    expect(fetchBody(fetchSpy, 2)).toMatchObject({
      file_paths: ["/p/a.jpg", "/p/b.jpg"],
      relock: ["/p/b.jpg"],
    });
  });
});

describe("restoreToReview – the lock-confirm retry for op=restore (#981)", () => {
  it("confirmedLocked names the row, replaces the groups and clears the skip toast", async () => {
    seedManifest([]);
    useAppStore.setState({
      toast: {
        id: 9,
        kind: "skip-now",
        groupNumber: null,
        decision: null,
        affectedCount: 1,
        lockedCount: 0,
        snapshot: [{ file_path: "/p/a.jpg", decision: "", locked: true }],
        prunedPaths: [],
        undoing: false,
      },
    });
    const restored = makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ restored: 1, groups: [restored] }));

    await useAppStore
      .getState()
      .restoreToReview(["/p/a.jpg"], {
        confirmedLocked: ["/p/a.jpg"],
        relock: ["/p/a.jpg"],
      });

    expect(fetchSpy.mock.calls[0][0]).toBe("/api/restore");
    expect(fetchBody(fetchSpy, 0)).toEqual({
      manifest_path: "/data/scan.db",
      file_paths: ["/p/a.jpg"],
      confirmed_locked: ["/p/a.jpg"],
      // The dialog said this row comes back unlocked, so it is not locked again.
      relock: [],
    });
    const state = useAppStore.getState();
    expect(state.manifest.groups).toEqual([restored]);
    expect(state.toast).toBeNull();
    expect(state.execute.lockConflict).toBeNull();
  });

  it("a 409 again sets lockConflict op=restore with the caller's path list", async () => {
    seedManifest([]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/p/a.jpg"] })
    );

    await useAppStore.getState().restoreToReview(["/p/a.jpg", "/p/z.jpg"]);

    const { execute } = useAppStore.getState();
    expect(execute.lockConflict!.op).toBe("restore");
    expect(execute.lockConflict!.originalPaths).toEqual(["/p/a.jpg", "/p/z.jpg"]);
  });
});

describe("immediate Skip + singleton prune – Undo reverses both", () => {
  function preferAlwaysPrune(plain: string[]): void {
    vi.mocked(client.postPruneCandidates).mockResolvedValue({
      plain,
      actioned: [],
      locked: [],
    });
    vi.mocked(client.getSettings).mockResolvedValue({
      "sorting.defaults": null,
      "ui.prune_singletons": "always",
      "ui.scan_dialog.autotune_read_knee": null,
    });
  }

  it("restores the partner the prune took, or the skipped row comes back alone and unseen", async () => {
    // Skipping one row of a pair leaves its partner a singleton; with the
    // "always" pref the prune finalizes it too. A row restored without its
    // partner is a one-member group, which the review tree never shows — an
    // Undo that visibly does nothing.
    const pair = makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]);
    seedManifest([pair]);
    preferAlwaysPrune(["/p/b.jpg"]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ removed: 1, groups: [] }))
      .mockResolvedValueOnce(
        ok200({ pruned: ["/p/b.jpg"], locked_skipped: [], groups: [] })
      )
      .mockResolvedValueOnce(ok200({ restored: 2, groups: [pair] }));

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg"], [], { undoable: true });
    expect(useAppStore.getState().toast!.prunedPaths).toEqual(["/p/b.jpg"]);

    await useAppStore.getState().undoSkipNow();

    expect(fetchBody(fetchSpy, 2)).toEqual({
      manifest_path: "/data/scan.db",
      file_paths: ["/p/a.jpg", "/p/b.jpg"],
      relock: [], // the partner was not locked
    });
    expect(useAppStore.getState().manifest.groups).toEqual([pair]);
  });

  it("an execute's prune never lands in a standing skip toast", async () => {
    // The skip's toast is still up when the user runs Execute; that prune is
    // the execute's consequence, not the skip's, so Undo must not revive it.
    const group = makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"]);
    group.items[2].user_decision = "delete";
    seedManifest([group]);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        ok200({ removed: 1, groups: [makeGroup(1, ["/p/b.jpg", "/p/c.jpg"])] })
      )
      .mockResolvedValueOnce(
        ok200({
          success_paths: ["/p/c.jpg"],
          failed: [],
          ignored: [],
          missing: [],
          db_write_failed: [],
          log_path: null,
          groups: [],
        })
      )
      .mockResolvedValueOnce(
        ok200({ pruned: ["/p/b.jpg"], locked_skipped: [], groups: [] })
      );

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg"], [], { undoable: true });
    preferAlwaysPrune(["/p/b.jpg"]);
    await useAppStore.getState().executeDecisions();

    const { toast } = useAppStore.getState();
    expect(toast!.kind).toBe("skip-now");
    expect(toast!.prunedPaths).toEqual([]);
  });

  it("a slow prune from an earlier skip never folds into a later skip's toast", async () => {
    // Review F2: with pref=always there is no dialog to serialise the flows,
    // and a prune reload takes seconds on a large manifest. Skip A (pair A/B),
    // then skip C (pair C/D) while A's prune is still in flight: B belongs to
    // the FIRST skip, whose toast is gone — folding it into the second would
    // make that Undo revive B while A stays skipped.
    seedManifest([
      makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]),
      makeGroup(2, ["/p/c.jpg", "/p/d.jpg"]),
    ]);
    vi.mocked(client.getSettings).mockResolvedValue({
      "sorting.defaults": null,
      "ui.prune_singletons": "always",
      "ui.scan_dialog.autotune_read_knee": null,
    });
    vi.mocked(client.postPruneCandidates)
      .mockResolvedValueOnce({ plain: ["/p/b.jpg"], actioned: [], locked: [] })
      .mockResolvedValueOnce({ plain: ["/p/d.jpg"], actioned: [], locked: [] });
    let releaseFirstPrune!: (r: Response) => void;
    const firstPrune = new Promise<Response>((resolve) => {
      releaseFirstPrune = resolve;
    });
    let removeCalls = 0;
    let pruneCalls = 0;
    // A standing implementation, not a queue of once-values: the two flows
    // interleave, so the order of requests is the thing under test. Restored
    // below — clearAllMocks would leave it routing every later test's fetch.
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/remove") {
        removeCalls += 1;
        return ok200({
          removed: 1,
          groups: removeCalls === 1 ? [makeGroup(2, ["/p/c.jpg", "/p/d.jpg"])] : [],
        });
      }
      if (url === "/api/prune") {
        pruneCalls += 1;
        if (pruneCalls === 1) return firstPrune;
        return ok200({ pruned: ["/p/d.jpg"], locked_skipped: [], groups: [] });
      }
      throw new Error(`unexpected fetch ${url}`);
    });

    const first = useAppStore
      .getState()
      .removeFromList(["/p/a.jpg"], [], { undoable: true });
    await vi.waitFor(() => expect(pruneCalls).toBe(1));
    await useAppStore
      .getState()
      .removeFromList(["/p/c.jpg"], [], { undoable: true });
    releaseFirstPrune(
      ok200({ pruned: ["/p/b.jpg"], locked_skipped: [], groups: [] })
    );
    await first;
    fetchSpy.mockRestore();

    const { toast } = useAppStore.getState();
    expect(toast!.snapshot.map((r) => r.file_path)).toEqual(["/p/c.jpg"]);
    expect(toast!.prunedPaths).toEqual(["/p/d.jpg"]);
  });

  it("a prune confirmed in the dialog folds into the skip that opened it", async () => {
    // The "ask" path: the dialog resolves the prompt THIS skip opened, and
    // calls applyPrune without knowing about toasts — the owner travels on
    // the prompt.
    const pair = makeGroup(1, ["/p/a.jpg", "/p/b.jpg"]);
    seedManifest([pair]);
    vi.mocked(client.postPruneCandidates).mockResolvedValue({
      plain: ["/p/b.jpg"],
      actioned: [],
      locked: [],
    });
    vi.mocked(client.getSettings).mockResolvedValue({
      "sorting.defaults": null,
      "ui.prune_singletons": "ask",
      "ui.scan_dialog.autotune_read_knee": null,
    });
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ removed: 1, groups: [] }))
      .mockResolvedValueOnce(
        ok200({ pruned: ["/p/b.jpg"], locked_skipped: [], groups: [] })
      );

    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg"], [], { undoable: true });
    expect(useAppStore.getState().execute.prunePrompt).not.toBeNull();
    // What PruneConfirmDialog's Remove does.
    await useAppStore.getState().applyPrune(["/p/b.jpg"]);

    expect(useAppStore.getState().toast!.prunedPaths).toEqual(["/p/b.jpg"]);
  });
});

describe("loadManifest – a new manifest takes the undo toast with it", () => {
  it("an Undo pressed after loading another manifest never writes to it", async () => {
    // Review F1: the toast's rows live in the manifest that was loaded when
    // the user skipped. Loading another one (Open, or a scan that auto-loads)
    // before the toast expires used to leave the toast up, and its Undo then
    // POSTed those rows to the NEW manifest — a no-op there, while the rows
    // stayed skipped in the old one and the toast cleared as if it had worked.
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"])]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        ok200({ removed: 1, groups: [makeGroup(1, ["/p/b.jpg", "/p/c.jpg"])] })
      );
    await useAppStore
      .getState()
      .removeFromList(["/p/a.jpg"], [], { undoable: true });
    expect(useAppStore.getState().toast).not.toBeNull();

    vi.mocked(client.getManifest).mockResolvedValueOnce({
      manifest_path: "/data/other.db",
      groups: [makeGroup(1, ["/q/x.jpg", "/q/y.jpg"])],
      total_groups: 1,
      total_files: 2,
    } as never);
    await useAppStore.getState().loadManifest("/data/other.db");

    expect(useAppStore.getState().toast).toBeNull();
    await useAppStore.getState().undoSkipNow();
    // Only the skip itself ever reached the network.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("an Undo already in flight restores the OLD manifest without painting it over the new one", async () => {
    // Undo pressed, then another manifest opened before the restore returned
    // (a restore reloads the whole review — seconds on a large manifest).
    const m2 = makeGroup(1, ["/q/x.jpg", "/q/y.jpg"]);
    seedManifest([]);
    useAppStore.setState({
      toast: {
        id: 42,
        kind: "skip-now",
        groupNumber: null,
        decision: null,
        affectedCount: 1,
        lockedCount: 0,
        snapshot: [{ file_path: "/p/a.jpg", decision: "", locked: false }],
        prunedPaths: [],
        undoing: false,
      },
    });
    let releaseRestore!: (r: Response) => void;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        releaseRestore = resolve;
      })
    );

    const undo = useAppStore.getState().undoSkipNow();
    vi.mocked(client.getManifest).mockResolvedValueOnce({
      manifest_path: "/data/other.db",
      groups: [m2],
      total_groups: 1,
      total_files: 2,
    } as never);
    await useAppStore.getState().loadManifest("/data/other.db");
    releaseRestore(
      ok200({ restored: 1, groups: [makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])] })
    );
    await undo;

    // The restore went to the manifest the rows live in…
    expect(fetchBody(fetchSpy, 0)).toMatchObject({ manifest_path: "/data/scan.db" });
    // …and the screen still shows the one the user just opened.
    expect(useAppStore.getState().manifest.path).toBe("/data/other.db");
    expect(useAppStore.getState().manifest.groups).toEqual([m2]);
  });
});

// ---------------------------------------------------------------------------
// applyBestCopy (#744)
// ---------------------------------------------------------------------------

describe("applyBestCopy – success replaces manifest groups (no optimistic update)", () => {
  it("updates manifest.groups from the server response", async () => {
    const before = makeGroup(1, ["/photos/keeper.jpg", "/photos/peer.jpg"]);
    seedManifest([before]);

    const after = makeGroup(1, ["/photos/keeper.jpg", "/photos/peer.jpg"]);
    after.items[0].user_decision = "";
    after.items[0].is_locked = true;
    after.items[1].user_decision = "delete";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 2,
        affected_paths: ["/photos/keeper.jpg", "/photos/peer.jpg"],
        action_applied: "apply_best_copy",
        groups: [after],
      })
    );

    await useAppStore.getState().applyBestCopy(1);

    const { manifest } = useAppStore.getState();
    expect(manifest.groups[0].items[0].user_decision).toBe("");
    expect(manifest.groups[0].items[0].is_locked).toBe(true);
    expect(manifest.groups[0].items[1].user_decision).toBe("delete");
  });

  it("keeps the other groups when only the touched one is answered", async () => {
    // Catches: the list shrinks to the one group the button was pressed on.
    const other = makeGroup(2, ["/photos/c.jpg", "/photos/d.jpg"]);
    seedManifest([makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"]), other]);
    const after = makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"]);
    after.items[1].user_decision = "delete";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 2,
        affected_paths: ["/photos/a.jpg", "/photos/b.jpg"],
        action_applied: "apply_best_copy",
        groups: [after],
        groups_partial: true,
      })
    );

    await useAppStore.getState().applyBestCopy(1);

    expect(useAppStore.getState().manifest.groups).toEqual([after, other]);
  });

  it("sends what it shows, and marks nothing when the group is another one now", async () => {
    const pressed = makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"]);
    const now = makeGroup(1, ["/photos/c.jpg", "/photos/d.jpg"]);
    seedManifest([pressed]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(conflict409({ code: "group_changed" }));
    vi.mocked(client.getManifest).mockResolvedValueOnce({
      manifest_path: "/data/scan.db",
      groups: [now],
      total_groups: 1,
      total_files: 2,
    } as never);

    await useAppStore.getState().applyBestCopy(1);

    expect(fetchBody(fetchSpy, 0)).toMatchObject({
      file_paths: ["/photos/a.jpg", "/photos/b.jpg"],
      shown_state: listState([pressed]),
    });
    expect(useAppStore.getState().manifest.groups).toEqual([now]);
    expect(useAppStore.getState().manifest.error).toContain("group_changed");
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("does not put its answer into another list opened meanwhile", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"])]);
    const other = makeGroup(1, ["/other/x.jpg", "/other/y.jpg"]);
    vi.spyOn(globalThis, "fetch").mockImplementationOnce(async () => {
      seedManifest([other]);
      useAppStore.setState((state) => {
        state.manifest.path = "/data/other.db";
      });
      return ok200({
        matched: 1,
        affected_paths: ["/photos/b.jpg"],
        action_applied: "apply_best_copy",
        groups: [makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"])],
      });
    });

    await useAppStore.getState().applyBestCopy(1);

    expect(useAppStore.getState().manifest.groups).toEqual([other]);
  });

  it("loads the list again when the answered group is another one here", async () => {
    // Another window removed the first group meanwhile, so the numbers moved.
    seedManifest([
      makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"]),
      makeGroup(2, ["/photos/c.jpg", "/photos/d.jpg"]),
    ]);
    const now = makeGroup(1, ["/photos/c.jpg", "/photos/d.jpg"]);
    now.items[1].user_decision = "delete";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 2,
        affected_paths: ["/photos/c.jpg", "/photos/d.jpg"],
        action_applied: "apply_best_copy",
        groups: [now],
        groups_partial: true,
      })
    );
    vi.mocked(client.getManifest).mockResolvedValueOnce({
      manifest_path: "/data/scan.db",
      groups: [now],
      total_groups: 1,
      total_files: 2,
    } as never);

    await useAppStore.getState().applyBestCopy(1);

    expect(useAppStore.getState().manifest.groups).toEqual([now]);
  });

  it("sends group_number in the request body", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg"])]);
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ matched: 0, affected_paths: [], action_applied: "apply_best_copy", groups: [] })
    );

    await useAppStore.getState().applyBestCopy(7);

    const body = JSON.parse((fetchSpy.mock.calls[0][1] as { body: string }).body);
    expect(body.group_number).toBe(7);
  });

  it("is a no-op when no manifest is loaded", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    await useAppStore.getState().applyBestCopy(1);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe("applyBestCopy – 409 locked_paths sets lockConflict op=apply-best-copy with groupNumber", () => {
  it("sets lockConflict.groupNumber and the pressed files for the retry", async () => {
    const group = makeGroup(1, ["/photos/keeper.jpg", "/photos/peer.jpg"]);
    seedManifest([group]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({
        code: "locked_paths",
        locked_paths: ["/photos/peer.jpg"],
        matched_total: 2,
      })
    );

    await useAppStore.getState().applyBestCopy(1);

    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).not.toBeNull();
    expect(execute.lockConflict!.op).toBe("apply-best-copy");
    expect(execute.lockConflict!.groupNumber).toBe(1);
    expect(execute.lockConflict!.paths).toEqual(["/photos/peer.jpg"]);
    expect(execute.lockConflict!.originalPaths).toEqual([
      "/photos/keeper.jpg",
      "/photos/peer.jpg",
    ]);
    expect(execute.lockConflict!.manifestPath).toBe("/data/scan.db");
    // manifest.groups is untouched on a conflict (no optimistic update to revert).
    expect(useAppStore.getState().manifest.groups[0].items).toHaveLength(2);
  });

  it("a non-conflict error sets manifest.error instead", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      errorResponse(422, "Group not found")
    );

    await useAppStore.getState().applyBestCopy(1);

    const { execute, manifest } = useAppStore.getState();
    expect(execute.lockConflict).toBeNull();
    expect(manifest.error).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
describe("applyBestCopy – a lock retry acts on the group pressed, not its number", () => {
  it("sends the pressed files when the number now names other files", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({
        code: "locked_paths",
        locked_paths: ["/photos/b.jpg"],
        matched_total: 2,
      })
    );
    await useAppStore.getState().applyBestCopy(1);
    const { lockConflict } = useAppStore.getState().execute;

    // The list is replaced while the dialog is open: number 1 is now other files.
    seedManifest([makeGroup(1, ["/photos/c.jpg", "/photos/d.jpg"])]);
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ matched: 0, affected_paths: [], action_applied: "apply_best_copy", groups: [] })
    );
    await useAppStore.getState().applyBestCopy(1, {
      confirmedLocked: ["/photos/b.jpg"],
      pressed: {
        manifestPath: lockConflict!.manifestPath!,
        filePaths: lockConflict!.originalPaths!,
      },
    });

    expect(fetchBody(fetchSpy, 0)).toMatchObject({
      file_paths: ["/photos/a.jpg", "/photos/b.jpg"],
    });
  });

  it("a 409 that arrives after another list opened does not open the dialog", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockImplementationOnce(async () => {
      useAppStore.setState((state) => {
        state.manifest.path = "/data/other.db";
      });
      return conflict409({
        code: "locked_paths",
        locked_paths: ["/photos/b.jpg"],
        matched_total: 2,
      });
    });

    await useAppStore.getState().applyBestCopy(1);

    expect(useAppStore.getState().execute.lockConflict).toBeNull();
  });

  it("a retry for a list no longer open writes nothing", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg", "/photos/b.jpg"])]);
    useAppStore.setState((state) => {
      state.manifest.path = "/data/other.db";
    });
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    await useAppStore.getState().applyBestCopy(1, {
      pressed: {
        manifestPath: "/data/scan.db",
        filePaths: ["/photos/a.jpg", "/photos/b.jpg"],
      },
    });

    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

// applyBestCopy → undo toast (#878 layout slice G, open questions Q5)
//
// Q5 took the confirm dialog away from this action and gave it a toast with an
// Undo instead. That makes the toast's numbers and its snapshot the only
// account and the only reversal of a bulk write, so both are tested here
// against a group shaped like the real one: a keeper, a duplicate, and a
// locked row the write is required to leave alone.
// ---------------------------------------------------------------------------

/** keeper + peer + locked peer, the shape apply-best-copy meets in practice.
 *  The two non-keepers carry a duplicate classification, because that is what
 *  makes them write-targets — and a locked one of them is what the toast is
 *  supposed to report as skipped. */
function seedKeepBestGroup(): void {
  const group = makeGroup(1, [
    "/photos/keeper.jpg",
    "/photos/peer.jpg",
    "/photos/locked.jpg",
  ]);
  group.items[1].action = "REVIEW_DUPLICATE";
  group.items[1].user_decision = "ignore";
  group.items[2].action = "EXACT";
  group.items[2].is_locked = true;
  seedManifest([group]);
}

/** The server's reply when skip_locked narrowed the write to the two unlocked rows. */
function keepBestResponse() {
  const after = makeGroup(1, [
    "/photos/keeper.jpg",
    "/photos/peer.jpg",
    "/photos/locked.jpg",
  ]);
  after.items[0].user_decision = "";
  after.items[0].is_locked = true;
  after.items[1].action = "REVIEW_DUPLICATE";
  after.items[1].user_decision = "delete";
  after.items[2].action = "EXACT";
  after.items[2].is_locked = true;
  return {
    matched: 2,
    affected_paths: ["/photos/keeper.jpg", "/photos/peer.jpg"],
    action_applied: "apply_best_copy",
    groups: [after],
  };
}

describe("applyBestCopy – raises the Q5 undo toast", () => {
  it("counts the rows it marked delete and the locked rows it skipped", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    const { toast } = useAppStore.getState();
    expect(toast).not.toBeNull();
    expect(toast!.groupNumber).toBe(1);
    // The keeper is in affected_paths too, but it was not marked for deletion
    // — reporting `matched` (2) would over-count by exactly the keeper.
    expect(toast!.affectedCount).toBe(1);
    expect(toast!.lockedCount).toBe(1);
  });

  it("snapshots the PRIOR decision and lock of every row it touched", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    const snapshot = useAppStore.getState().toast!.snapshot;
    expect(snapshot).toHaveLength(2);
    const byPath = new Map(snapshot.map((r) => [r.file_path, r]));
    expect(byPath.get("/photos/keeper.jpg")).toEqual({
      file_path: "/photos/keeper.jpg",
      decision: "",
      locked: false,
    });
    // "ignore", not "" — a snapshot that assumed undecided would silently turn
    // Undo into "clear the group" for anyone who had already triaged a row.
    expect(byPath.get("/photos/peer.jpg")).toEqual({
      file_path: "/photos/peer.jpg",
      decision: "ignore",
      locked: false,
    });
    // The locked row was never written, so it is not in the snapshot either.
    expect(byPath.has("/photos/locked.jpg")).toBe(false);
  });

  it("raises NO toast when the write touched nothing", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg"])]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 0,
        affected_paths: [],
        action_applied: "apply_best_copy",
        groups: [makeGroup(1, ["/photos/a.jpg"])],
      })
    );

    await useAppStore.getState().applyBestCopy(1);

    expect(useAppStore.getState().toast).toBeNull();
  });

  it("a second keep-best REPLACES the toast rather than queueing one", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200(keepBestResponse()))
      .mockResolvedValueOnce(ok200(keepBestResponse()));

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    const first = useAppStore.getState().toast!.id;
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    const second = useAppStore.getState().toast!.id;

    expect(second).toBeGreaterThan(first);
  });
});

describe("undoKeepBest – restores the snapshot and dismisses the toast", () => {
  async function stage() {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
  }

  it("sends ONE decision PATCH, each row with its prior lock, naming only the locks the action created", async () => {
    // A7 (#999, design 3.3). The keeper was unlocked before the action and
    // locked BY it, so it is the one lock Undo confirms (actionLocked). The
    // peer was never locked and is restored unlocked. The second, separate
    // lock PATCH of the old Undo is gone: the lock rides in the same request.
    await stage();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().undoKeepBest();

    expect(client.patchDecisions).toHaveBeenCalledTimes(1);
    expect(client.patchDecisions).toHaveBeenCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/keeper.jpg", decision: "", locked: false },
        { file_path: "/photos/peer.jpg", decision: "ignore", locked: false },
      ],
      { confirmedLocked: ["/photos/keeper.jpg"] }
    );
    expect(client.patchLocks).not.toHaveBeenCalled();
  });

  it("puts the rows back and clears the toast", async () => {
    await stage();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().undoKeepBest();

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].user_decision).toBe("");
    expect(items[0].is_locked).toBe(false);
    expect(items[1].user_decision).toBe("ignore");
    // The locked row is still exactly as it was — the undo never touched it.
    expect(items[2].is_locked).toBe(true);
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("keeps the toast up when the undo fails, so the reversal is not lost", async () => {
    await stage();
    vi.mocked(client.patchDecisions).mockRejectedValue(new Error("boom"));

    await useAppStore.getState().undoKeepBest();

    const { toast, manifest } = useAppStore.getState();
    expect(toast).not.toBeNull();
    expect(toast!.undoing).toBe(false);
    expect(manifest.error).toBeTruthy();
  });

  it("is a no-op with no toast", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg"])]);
    await useAppStore.getState().undoKeepBest();
    expect(client.patchDecisions).not.toHaveBeenCalled();
  });
});

describe("undoKeepBest – matches rows by path when the group numbers moved", () => {
  it("restores the rows even though their group is now numbered differently", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    // Another write renumbered the groups; the toast still says group 1.
    useAppStore.setState((state) => {
      state.manifest.groups[0].group_number = 2;
    });
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().undoKeepBest();

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items.map((row) => row.user_decision)).toEqual(["", "ignore", ""]);
  });
});

describe("undoKeepBest – named confirmation (A7, #999, design 3.3)", () => {
  async function stage() {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
  }

  function lockAfterToast(path: string) {
    useAppStore.setState((s) => {
      for (const group of s.manifest.groups) {
        for (const item of group.items) {
          if (item.file_path === path) item.is_locked = true;
        }
      }
    });
  }

  // #999 — the lock the user set AFTER the toast appeared. The old Undo forced
  // it away silently; A7 refuses the write and asks, and the toast stays up.
  it("#999: a lock set after the toast gets a 409 naming it, the dialog opens on op undo, the toast stays", async () => {
    await stage();
    lockAfterToast("/photos/peer.jpg");
    vi.mocked(client.patchDecisions).mockRejectedValue(
      new client.ApiConflictError("locked_paths", ["/photos/peer.jpg"], 2)
    );

    await useAppStore.getState().undoKeepBest();

    const { toast, execute, manifest } = useAppStore.getState();
    expect(execute.lockConflict).toEqual(
      expect.objectContaining({ op: "undo", paths: ["/photos/peer.jpg"] })
    );
    expect(toast).not.toBeNull();
    expect(toast!.undoing).toBe(false);
    // Nothing was restored locally: the refused write did not happen.
    expect(manifest.groups[0].items[1].user_decision).toBe("delete");
    expect(client.patchLocks).not.toHaveBeenCalled();
  });

  it("sends ONE PATCH whose keeper lock is confirmed, and no separate lock PATCH", async () => {
    await stage();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().undoKeepBest();

    expect(client.patchDecisions).toHaveBeenCalledTimes(1);
    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/keeper.jpg", decision: "", locked: false },
        { file_path: "/photos/peer.jpg", decision: "ignore", locked: false },
      ],
      { confirmedLocked: ["/photos/keeper.jpg"] }
    );
    expect(client.patchLocks).not.toHaveBeenCalled();
  });

  it("a toolbar Undo of unlocked rows succeeds: one PATCH, locked:false on unlocked rows is not refused", async () => {
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");
    await useAppStore.getState().undoKeepBest();

    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/a.jpg", decision: "", locked: false },
        { file_path: "/photos/b.jpg", decision: "", locked: false },
      ],
      { confirmedLocked: [] }
    );
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("D10(a): a keeper already locked BEFORE the action is not named, so Undo asks again", async () => {
    seedKeepBestGroup();
    useAppStore.setState((s) => {
      s.manifest.groups[0].items[0].is_locked = true;
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200(keepBestResponse())
    );
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    // The toast records the keeper as locked before the action: not action-made.
    const keeper = useAppStore
      .getState()
      .toast!.snapshot.find((r) => r.file_path === "/photos/keeper.jpg");
    expect(keeper!.locked).toBe(true);
    vi.mocked(client.patchDecisions).mockRejectedValue(
      new client.ApiConflictError("locked_paths", ["/photos/keeper.jpg"], 2)
    );

    await useAppStore.getState().undoKeepBest();

    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      expect.any(Array),
      { confirmedLocked: [] }
    );
    expect(useAppStore.getState().execute.lockConflict).toEqual(
      expect.objectContaining({ op: "undo", paths: ["/photos/keeper.jpg"] })
    );
    expect(useAppStore.getState().toast).not.toBeNull();
  });

  it("Unlock & Apply re-sends with the dialog's rows added to the action's confirmed set", async () => {
    await stage();
    vi.mocked(client.patchDecisions)
      .mockRejectedValueOnce(
        new client.ApiConflictError("locked_paths", ["/photos/peer.jpg"], 2)
      )
      .mockResolvedValueOnce({ updated: 2 });

    await useAppStore.getState().undoKeepBest();
    await useAppStore
      .getState()
      .undoKeepBest({ confirmedLocked: ["/photos/peer.jpg"] });

    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/keeper.jpg", decision: "", locked: false },
        { file_path: "/photos/peer.jpg", decision: "ignore", locked: false },
      ],
      { confirmedLocked: ["/photos/keeper.jpg", "/photos/peer.jpg"] }
    );
    expect(useAppStore.getState().toast).toBeNull();
  });

  // A7 H1: two consecutive 409s. Each round's dialog re-sends everything the
  // earlier rounds confirmed, so the third PATCH succeeds and names all of them.
  it("two consecutive 409s accumulate: the third PATCH names every confirmed row", async () => {
    const g = makeGroup(1, ["/photos/keeper.jpg", "/photos/peer.jpg", "/photos/c.jpg"]);
    g.items[1].user_decision = "ignore";
    seedManifest([g]);
    const after = makeGroup(1, ["/photos/keeper.jpg", "/photos/peer.jpg", "/photos/c.jpg"]);
    after.items[0].is_locked = true;
    after.items[1].user_decision = "delete";
    after.items[2].user_decision = "delete";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 3,
        affected_paths: ["/photos/keeper.jpg", "/photos/peer.jpg", "/photos/c.jpg"],
        action_applied: "apply_best_copy",
        groups: [after],
      })
    );
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    vi.mocked(client.patchDecisions)
      .mockRejectedValueOnce(
        new client.ApiConflictError("locked_paths", ["/photos/peer.jpg"], 3)
      )
      .mockRejectedValueOnce(
        new client.ApiConflictError("locked_paths", ["/photos/c.jpg"], 3)
      )
      .mockResolvedValueOnce({ updated: 3 });

    // Round 1: the first undo is refused for peer; the dialog opens on [peer].
    await useAppStore.getState().undoKeepBest();
    expect(useAppStore.getState().execute.lockConflict!.paths).toEqual([
      "/photos/peer.jpg",
    ]);
    // The user confirms peer (Unlock & Apply names the dialog's paths).
    await useAppStore.getState().undoKeepBest({
      confirmedLocked: useAppStore.getState().execute.lockConflict!.paths,
    });
    // Round 2: c is locked too. The reopened dialog keeps the confirmed peer
    // in paths beside c, so the next Unlock & Apply re-sends both.
    expect(useAppStore.getState().execute.lockConflict!.paths).toEqual([
      "/photos/peer.jpg",
      "/photos/c.jpg",
    ]);
    await useAppStore.getState().undoKeepBest({
      confirmedLocked: useAppStore.getState().execute.lockConflict!.paths,
    });

    expect(client.patchDecisions).toHaveBeenCalledTimes(3);
    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/keeper.jpg", decision: "", locked: false },
        { file_path: "/photos/peer.jpg", decision: "ignore", locked: false },
        { file_path: "/photos/c.jpg", decision: "", locked: false },
      ],
      { confirmedLocked: ["/photos/keeper.jpg", "/photos/peer.jpg", "/photos/c.jpg"] }
    );
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("Unlocked only undoes the rest and leaves the excluded row exactly as it was", async () => {
    await stage();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 1 });

    await useAppStore
      .getState()
      .undoKeepBest({ excludePaths: ["/photos/peer.jpg"] });

    expect(client.patchDecisions).toHaveBeenLastCalledWith(
      "/data/scan.db",
      [{ file_path: "/photos/keeper.jpg", decision: "", locked: false }],
      { confirmedLocked: ["/photos/keeper.jpg"] }
    );
    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].is_locked).toBe(false);
    expect(items[1].user_decision).toBe("delete");
    expect(useAppStore.getState().toast).toBeNull();
  });
});

describe("applyBestCopy – a repeat on the same group must not cost the undo", () => {
  // The defect: the SECOND apply reads an already-applied group, so its own
  // "before" is the first apply's RESULT. Snapshotting that and replacing the
  // toast makes Undo restore the damage — i.e. a double-click on the button
  // silently converts Q5's undo-instead-of-confirm bargain into no safety net.

  it("refuses a second apply while the first is still in flight", async () => {
    seedKeepBestGroup();
    let release: (r: Response) => void = () => {};
    const inFlight = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockReturnValueOnce(inFlight)
      .mockResolvedValueOnce(ok200(keepBestResponse()));

    const first = useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    expect(useAppStore.getState().keepBestPending).toContain(1);

    // The second call happens while the first is still awaiting its response.
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    release(ok200(keepBestResponse()));
    await first;
    // Cleared in `finally`, so a later retry (e.g. from LockConfirmDialog) works.
    expect(useAppStore.getState().keepBestPending).not.toContain(1);
  });

  it("clears the pending flag even when the apply fails", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({
        code: "locked_paths",
        locked_paths: ["/photos/locked.jpg"],
        matched_total: 2,
      })
    );

    await useAppStore.getState().applyBestCopy(1);

    // The 409 opens LockConfirmDialog, whose buttons re-run applyBestCopy —
    // a group left marked pending would refuse that retry forever.
    expect(useAppStore.getState().keepBestPending).not.toContain(1);
  });

  it("keeps the ORIGINAL snapshot when a second apply lands on the same group", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200(keepBestResponse()))
      .mockResolvedValueOnce(ok200(keepBestResponse()));

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    const byPath = new Map(
      useAppStore.getState().toast!.snapshot.map((r) => [r.file_path, r])
    );
    // Pre-FIRST-apply values, not the post-first-apply ones the second call saw.
    expect(byPath.get("/photos/peer.jpg")!.decision).toBe("ignore");
    expect(byPath.get("/photos/keeper.jpg")!.locked).toBe(false);
  });

  it("Undo after two applies restores the ORIGINAL decisions and locks", async () => {
    seedKeepBestGroup();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200(keepBestResponse()))
      .mockResolvedValueOnce(ok200(keepBestResponse()));
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    await useAppStore.getState().undoKeepBest();

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].user_decision).toBe("");
    expect(items[0].is_locked).toBe(false);
    expect(items[1].user_decision).toBe("ignore");
    expect(useAppStore.getState().toast).toBeNull();
  });

  // #999 (A7 review, HIGH): a row the user locks between two applies on the same
  // group is in the carried snapshot as unlocked. The second apply must not
  // count it as a lock the action created, so Undo never confirms it.
  it("a row locked between two applies is NOT confirmed by the second apply's Undo", async () => {
    const K = "/photos/k.jpg";
    const X = "/photos/x.jpg";
    const Y = "/photos/y.jpg";
    seedManifest([makeGroup(1, [K, X, Y])]);
    const after1 = makeGroup(1, [K, X, Y]);
    after1.items[0].is_locked = true; // keeper, locked by apply #1
    after1.items[1].user_decision = "delete";
    after1.items[2].user_decision = "delete";
    const after2 = makeGroup(1, [K, X, Y]);
    after2.items[0].is_locked = true;
    after2.items[1].is_locked = true; // X: locked by the user, skipped by apply #2
    after2.items[2].user_decision = "delete";
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        ok200({
          matched: 3,
          affected_paths: [K, X, Y],
          action_applied: "apply_best_copy",
          groups: [after1],
        })
      )
      .mockResolvedValueOnce(
        ok200({
          matched: 1,
          affected_paths: [Y],
          action_applied: "apply_best_copy",
          groups: [after2],
        })
      );

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    // The user locks X between the two applies, through the ungated lock PATCH.
    useAppStore.setState((s) => {
      s.manifest.groups[0].items[1].is_locked = true;
    });
    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    const toast = useAppStore.getState().toast!;
    expect(toast.actionLocked).toEqual([K]);
    expect(toast.actionLocked).not.toContain(X);

    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 3 });
    await useAppStore.getState().undoKeepBest();
    const calls = vi.mocked(client.patchDecisions).mock.calls;
    const confirmed = calls[calls.length - 1][2]!.confirmedLocked;
    expect(confirmed).not.toContain(X);
  });

  it("a DIFFERENT group still replaces the snapshot", async () => {
    const a = makeGroup(1, ["/photos/a0.jpg", "/photos/a1.jpg"]);
    const b = makeGroup(2, ["/photos/b0.jpg", "/photos/b1.jpg"]);
    seedManifest([a, b]);
    const respFor = (n: number, paths: string[]) => ({
      matched: 2,
      affected_paths: paths,
      action_applied: "apply_best_copy",
      groups: [makeGroup(n, paths)],
    });
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200(respFor(1, ["/photos/a0.jpg", "/photos/a1.jpg"])))
      .mockResolvedValueOnce(ok200(respFor(2, ["/photos/b0.jpg", "/photos/b1.jpg"])));

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });
    await useAppStore.getState().applyBestCopy(2, { skipLocked: true });

    const toast = useAppStore.getState().toast!;
    expect(toast.groupNumber).toBe(2);
    // Group 1's paths must NOT be carried into group 2's undo — a snapshot
    // spanning two groups would have Undo write rows the user never touched.
    expect(toast.snapshot.map((r) => r.file_path)).toEqual([
      "/photos/b0.jpg",
      "/photos/b1.jpg",
    ]);
  });
});

describe("applyBestCopy – lockedCount counts only rows the write could target", () => {
  it("ignores a locked row the classifier never identified as a duplicate", async () => {
    // A Ref-tier passenger (action "") and the keeper are never delete-targets,
    // so their locks were not "skipped" by anything — reporting them would tell
    // the user the button refused to touch files it was never going to touch.
    const group = makeGroup(1, [
      "/photos/keeper.jpg",
      "/photos/dup.jpg",
      "/photos/passenger.jpg",
    ]);
    group.items[1].action = "REVIEW_DUPLICATE";
    group.items[1].is_locked = true;
    group.items[2].action = ""; // Ref-tier passenger
    group.items[2].is_locked = true;
    seedManifest([group]);

    const after = makeGroup(1, [
      "/photos/keeper.jpg",
      "/photos/dup.jpg",
      "/photos/passenger.jpg",
    ]);
    after.items[0].is_locked = true;
    after.items[1].action = "REVIEW_DUPLICATE";
    after.items[1].is_locked = true;
    after.items[2].action = "";
    after.items[2].is_locked = true;
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({
        matched: 1,
        affected_paths: ["/photos/keeper.jpg"],
        action_applied: "apply_best_copy",
        groups: [after],
      })
    );

    await useAppStore.getState().applyBestCopy(1, { skipLocked: true });

    // One: the locked duplicate. Not two.
    expect(useAppStore.getState().toast!.lockedCount).toBe(1);
  });
});

// ---------------------------------------------------------------------------
// applyPrune
// ---------------------------------------------------------------------------

describe("applyPrune – success replaces groups and clears prune state", () => {
  it("updates manifest.groups and nullifies prunePrompt + prunePending", async () => {
    const group = makeGroup(1, ["/photos/l.jpg"]);
    seedManifest([group]);

    // Pre-set prune state to confirm both get cleared.
    useAppStore.setState((s) => ({
      ...s,
      execute: {
        ...s.execute,
        prunePrompt: { plain: ["/photos/l.jpg"], actioned: [], lockedToPrune: [] },
      },
    }));

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ pruned: ["/photos/l.jpg"], locked_skipped: [], groups: [] })
    );

    await useAppStore.getState().applyPrune(["/photos/l.jpg"]);

    const { manifest, execute } = useAppStore.getState();
    expect(manifest.groups).toHaveLength(0);
    expect(execute.prunePrompt).toBeNull();
    expect(execute.prunePending).toBeNull();
    // The explicit-paths body must carry `paths`, not include_actioned.
    const body = JSON.parse((fetchSpy.mock.calls[0][1] as { body: string }).body);
    expect(body.paths).toEqual(["/photos/l.jpg"]);
  });

  it("an empty set is a no-op that still clears the prune state (no fetch)", async () => {
    seedManifest([makeGroup(1, ["/photos/m.jpg"])]);
    useAppStore.setState((s) => ({
      ...s,
      execute: {
        ...s.execute,
        prunePrompt: { plain: [], actioned: [], lockedToPrune: [] },
      },
    }));
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    await useAppStore.getState().applyPrune([]);

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(useAppStore.getState().execute.prunePrompt).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// applyPrune – a late 409 locked_paths opens the prune lock gate (#1000)
// ---------------------------------------------------------------------------

describe("applyPrune – a late 409 locked_paths opens the prune lock gate (#1000)", () => {
  function seedLatePrune(pref: "ask" | "always") {
    // A row locked after the candidates read: the server refuses the prune.
    const lockGroup = makeGroup(1, ["/p/lock.jpg", "/p/sibling.jpg"]);
    lockGroup.items[0].is_locked = true;
    seedManifest([lockGroup]);
    useAppStore.setState((s) => ({
      settings: {
        ...s.settings,
        values: { ...s.settings.values, "ui.prune_singletons": pref },
      },
    }));
  }

  it("a 409 sets lockConflict op=prune with the locked row and no manifest.error", async () => {
    seedLatePrune("ask");
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: ["/p/lock.jpg"] })
    );

    await useAppStore.getState().applyPrune(["/p/lock.jpg", "/p/plain.jpg"]);

    const { manifest, execute } = useAppStore.getState();
    expect(execute.lockConflict).toEqual({
      paths: ["/p/lock.jpg"],
      op: "prune",
      originalPaths: null,
    });
    expect(execute.prunePending).toMatchObject({
      plain: ["/p/plain.jpg"],
      actioned: [],
      late: true,
    });
    expect(manifest.error).toBeNull();
  });

  it("Unlock & Apply re-sends once naming the confirmed row in confirmed_locked", async () => {
    seedLatePrune("always");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        conflict409({ code: "locked_paths", locked_paths: ["/p/lock.jpg"] })
      )
      .mockResolvedValueOnce(
        ok200({ pruned: ["/p/plain.jpg", "/p/lock.jpg"], locked_skipped: [], groups: [] })
      );

    await useAppStore.getState().applyPrune(["/p/lock.jpg", "/p/plain.jpg"]);
    await useAppStore.getState().resolvePruneLock("unlock-apply");

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    const body = JSON.parse((fetchSpy.mock.calls[1][1] as { body: string }).body);
    expect(body.confirmed_locked).toEqual(["/p/lock.jpg"]);
    expect(body.paths).toEqual(["/p/plain.jpg", "/p/lock.jpg"]);
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
  });

  it("Cancel after a late 409 writes nothing more, even on the always pref", async () => {
    seedLatePrune("always");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        conflict409({ code: "locked_paths", locked_paths: ["/p/lock.jpg"] })
      );

    await useAppStore.getState().applyPrune(["/p/lock.jpg", "/p/plain.jpg"]);
    await useAppStore.getState().resolvePruneLock("cancel");

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).toBeNull();
    expect(execute.prunePending).toBeNull();
  });

  it("on the ask pref, Unlock & Apply after a late 409 re-opens the prompt with the confirmed row and writes nothing until the user confirms", async () => {
    seedLatePrune("ask");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        conflict409({ code: "locked_paths", locked_paths: ["/p/lock.jpg"] })
      );

    await useAppStore.getState().applyPrune(["/p/lock.jpg", "/p/plain.jpg"]);
    await useAppStore.getState().resolvePruneLock("unlock-apply");

    // Only the refused request was sent: the confirmed row waits in the prompt.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const { execute } = useAppStore.getState();
    expect(execute.lockConflict).toBeNull();
    expect(execute.prunePending).toBeNull();
    expect(execute.prunePrompt).toMatchObject({
      plain: ["/p/plain.jpg"],
      actioned: [],
      lockedToPrune: ["/p/lock.jpg"],
    });
  });
});

// ---------------------------------------------------------------------------
// maybeOfferPrune — the post-destructive-op orchestrator (the Qt decision tree)
// ---------------------------------------------------------------------------

function mockPref(pref: string) {
  vi.mocked(client.getSettings).mockResolvedValue({
    "sorting.defaults": null,
    "ui.prune_singletons": pref,
    "ui.scan_dialog.autotune_read_knee": null,
  });
}

describe("maybeOfferPrune", () => {
  function mockCandidates(c: {
    plain?: string[];
    actioned?: string[];
    locked?: string[];
  }) {
    vi.mocked(client.postPruneCandidates).mockResolvedValue({
      plain: c.plain ?? [],
      actioned: c.actioned ?? [],
      locked: c.locked ?? [],
    });
  }

  it("no singletons → never even fetches the pref", async () => {
    seedManifest([]);
    mockCandidates({}); // backend reports no singletons
    await useAppStore.getState().maybeOfferPrune();
    expect(client.getSettings).not.toHaveBeenCalled();
    expect(useAppStore.getState().execute.prunePrompt).toBeNull();
  });

  it("pref=never → reads candidates+pref, then no offer / no prune call", async () => {
    seedManifest([]);
    mockCandidates({ plain: ["/p/plain.jpg"] });
    mockPref("never");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    await useAppStore.getState().maybeOfferPrune();
    // The full path ran (candidates fetched, pref read) — and correctly resolved
    // to no action. Asserting the client mocks fired makes this non-hollow: a
    // dead maybeOfferPrune that never reached the pref read would fail here.
    expect(client.postPruneCandidates).toHaveBeenCalled();
    expect(client.getSettings).toHaveBeenCalled();
    expect(useAppStore.getState().execute.prunePrompt).toBeNull();
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled(); // no /api/prune
  });

  it("pref=ask, no locked → opens the dialog with the backend buckets", async () => {
    seedManifest([]);
    mockCandidates({ plain: ["/p/plain.jpg"], actioned: ["/p/act.jpg"] });
    mockPref("ask");
    await useAppStore.getState().maybeOfferPrune();
    const p = useAppStore.getState().execute.prunePrompt;
    expect(p).not.toBeNull();
    expect(p!.plain).toEqual(["/p/plain.jpg"]);
    expect(p!.actioned).toEqual(["/p/act.jpg"]);
    expect(p!.lockedToPrune).toEqual([]);
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
  });

  it("pref=always, no locked → auto-prunes both buckets via explicit paths", async () => {
    seedManifest([]);
    mockCandidates({ plain: ["/p/plain.jpg"], actioned: ["/p/act.jpg"] });
    mockPref("always");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ pruned: [], locked_skipped: [], groups: [] }));
    await useAppStore.getState().maybeOfferPrune();
    expect(useAppStore.getState().execute.prunePrompt).toBeNull();
    const body = JSON.parse(
      (fetchSpy.mock.calls[0][1] as { body: string }).body
    );
    expect([...body.paths].sort()).toEqual(["/p/act.jpg", "/p/plain.jpg"]);
  });

  it("locked present → opens the prune LOCK gate first (no prune yet), on BOTH paths", async () => {
    seedManifest([]);
    mockCandidates({
      plain: ["/p/plain.jpg"],
      actioned: ["/p/act.jpg"],
      locked: ["/p/lock.jpg"],
    });
    mockPref("always"); // even "always" gates locked singletons (D6)
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    await useAppStore.getState().maybeOfferPrune();
    const { lockConflict, prunePending, prunePrompt } =
      useAppStore.getState().execute;
    expect(lockConflict).not.toBeNull();
    expect(lockConflict!.op).toBe("prune");
    expect(lockConflict!.paths).toEqual(["/p/lock.jpg"]);
    expect(prunePending).not.toBeNull();
    expect(prunePending!.pref).toBe("always");
    expect(prunePrompt).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled(); // gate first
  });
});

// ---------------------------------------------------------------------------
// resolvePruneLock — the lock-gate continuation
// ---------------------------------------------------------------------------

describe("resolvePruneLock", () => {
  function seedGate(
    pref: "ask" | "always",
    pending: { plain: string[]; actioned: string[] }
  ) {
    // The locked row sits in a real (≥2-member) group, so the lock gate reads
    // it from the manifest. resolvePruneLock does not unlock it (#983).
    const lockGroup = makeGroup(1, ["/p/lock.jpg", "/p/sibling.jpg"]);
    lockGroup.items[0].is_locked = true;
    seedManifest([lockGroup]);
    useAppStore.setState((s) => ({
      execute: {
        ...s.execute,
        prunePending: { plain: pending.plain, actioned: pending.actioned, pref },
        lockConflict: { paths: ["/p/lock.jpg"], op: "prune", originalPaths: null },
      },
    }));
  }

  it("cancel on ask → holds locked, opens the dialog for unlocked buckets", async () => {
    seedGate("ask", { plain: [], actioned: ["/p/x.jpg"] });
    await useAppStore.getState().resolvePruneLock("cancel");
    const { prunePrompt, lockConflict, prunePending } =
      useAppStore.getState().execute;
    expect(lockConflict).toBeNull();
    expect(prunePending).toBeNull();
    expect(prunePrompt!.actioned).toEqual(["/p/x.jpg"]);
    expect(prunePrompt!.lockedToPrune).toEqual([]); // locked held
    expect(client.patchLocks).not.toHaveBeenCalled();
  });

  it("unlocked-only on ask → holds locked (like cancel), no unlock", async () => {
    // The prune-context lock gate's "Unlocked only" verdict: hold the locked
    // singleton, continue with the unlocked buckets (lockedToPrune empty). Pins
    // that the store does NOT unlock — a mis-wire to unlock-apply would unlock.
    seedGate("ask", { plain: [], actioned: ["/p/x.jpg"] });
    await useAppStore.getState().resolvePruneLock("unlocked-only");
    const p = useAppStore.getState().execute.prunePrompt;
    expect(p!.actioned).toEqual(["/p/x.jpg"]);
    expect(p!.lockedToPrune).toEqual([]); // locked held
    expect(client.patchLocks).not.toHaveBeenCalled();
  });

  it("unlock-apply on ask → no separate unlock; the dialog carries lockedToPrune", async () => {
    // #983: the lock is cleared by the prune write itself (confirmed_locked), never
    // by a PATCH /api/lock issued before the prune.
    seedGate("ask", { plain: [], actioned: ["/p/x.jpg"] });
    await useAppStore.getState().resolvePruneLock("unlock-apply");
    expect(client.patchLocks).not.toHaveBeenCalled();
    const p = useAppStore.getState().execute.prunePrompt;
    expect(p!.lockedToPrune).toEqual(["/p/lock.jpg"]);
  });

  it("unlock-apply on always → one prune POST names the locked path in confirmed_locked", async () => {
    seedGate("always", { plain: ["/p/a.jpg"], actioned: [] });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ pruned: [], locked_skipped: [], groups: [] }));
    await useAppStore.getState().resolvePruneLock("unlock-apply");
    expect(client.patchLocks).not.toHaveBeenCalled();
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const body = JSON.parse(
      (fetchSpy.mock.calls[0][1] as { body: string }).body
    );
    expect([...body.paths].sort()).toEqual(["/p/a.jpg", "/p/lock.jpg"]);
    expect(body.confirmed_locked).toEqual(["/p/lock.jpg"]);
    expect(useAppStore.getState().execute.prunePrompt).toBeNull();
  });

  it("cancel on always → holds locked, sweeps only the unlocked buckets", async () => {
    seedGate("always", { plain: ["/p/a.jpg"], actioned: [] });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ pruned: [], locked_skipped: [], groups: [] }));
    await useAppStore.getState().resolvePruneLock("cancel");
    expect(client.patchLocks).not.toHaveBeenCalled();
    const body = JSON.parse(
      (fetchSpy.mock.calls[0][1] as { body: string }).body
    );
    expect(body.paths).toEqual(["/p/a.jpg"]); // locked NOT included
  });

  it("applyPrune names only the lock-confirmed path the open prompt carries", async () => {
    // Dialog path (Remove): applyPrune gets no explicit list, so only a path the
    // open prompt's lockedToPrune confirmed may be named in confirmed_locked (#983).
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/sibling.jpg"])]);
    useAppStore.setState((s) => ({
      execute: {
        ...s.execute,
        prunePrompt: {
          plain: ["/p/a.jpg"],
          actioned: [],
          lockedToPrune: ["/p/lock.jpg"],
        },
      },
    }));
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ pruned: [], locked_skipped: [], groups: [] }));
    await useAppStore.getState().applyPrune(["/p/a.jpg", "/p/lock.jpg"]);
    const body = JSON.parse((fetchSpy.mock.calls[0][1] as { body: string }).body);
    expect(body.confirmed_locked).toEqual(["/p/lock.jpg"]);
  });

  it("applyPrune names nothing when no locked path is confirmed", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/sibling.jpg"])]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(ok200({ pruned: [], locked_skipped: [], groups: [] }));
    await useAppStore.getState().applyPrune(["/p/a.jpg"]);
    const body = JSON.parse((fetchSpy.mock.calls[0][1] as { body: string }).body);
    expect(body.confirmed_locked).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// saveManifest
// ---------------------------------------------------------------------------

describe("saveManifest – success resolves without setting error", () => {
  it("completes without throwing or marking manifest.error", async () => {
    seedManifest([]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ saved_to: "/data/scan.db", updated: 0 })
    );

    await useAppStore.getState().saveManifest();

    expect(useAppStore.getState().manifest.error).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// revealInExplorer
// ---------------------------------------------------------------------------

describe("revealInExplorer – 403/501 is non-fatal: surfaces executeError, does not throw", () => {
  it("sets executeError and resolves (does not reject) on a 403 response", async () => {
    seedManifest([]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(errorResponse(403, "Forbidden"));

    // The action must not throw — a crash here would bubble up to the caller.
    await expect(
      useAppStore.getState().revealInExplorer("/photos/m.jpg")
    ).resolves.toBeUndefined();

    const { execute } = useAppStore.getState();
    expect(execute.executeError).toBeTruthy();
  });

  it("sets executeError and resolves (does not reject) on a 501 response", async () => {
    seedManifest([]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(errorResponse(501, "Not Implemented"));

    await expect(
      useAppStore.getState().revealInExplorer("/photos/n.jpg")
    ).resolves.toBeUndefined();

    const { execute } = useAppStore.getState();
    expect(execute.executeError).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
// action slice — bulk-decide (the adversarial-review ship-blockers)
// ---------------------------------------------------------------------------

describe("useAppStore action slice (bulk-decide)", () => {
  it("applyBulkDecide re-throws a 409 locked_paths conflict (does not swallow it)", async () => {
    // The component relies on this throw to open the lock-confirm dialog +
    // retry naming the rows. A swallowed error made that flow dead.
    useAppStore.setState((s) => ({
      manifest: { ...s.manifest, path: "/m/test.db" },
      action: { ...s.action, field: "File Name", pattern: "IMG", action: "delete" },
    }));
    const conflict = new client.ApiConflictError("locked_paths", ["/p/a.jpg"]);
    vi.mocked(client.bulkDecide).mockReset().mockRejectedValueOnce(conflict);

    await expect(
      useAppStore.getState().applyBulkDecide()
    ).rejects.toBe(conflict);
  });

  describe("Set Action bulk apply offers Undo (#1009)", () => {
    function apply(
      action: string,
      result: { affected_paths: string[]; action_applied: string },
      opts: Parameters<ReturnType<typeof useAppStore.getState>["applyBulkDecide"]>[0] = {}
    ): Promise<void> {
      const group = makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"]);
      group.items[0].is_locked = true;
      group.items[1].user_decision = "ignore";
      useAppStore.setState((s) => ({
        toast: null,
        manifest: { ...s.manifest, path: "/m/test.db", groups: [group], error: null },
        action: { ...s.action, field: "File Name", pattern: "x", action },
      }));
      vi.mocked(client.bulkDecide)
        .mockReset()
        .mockResolvedValueOnce({
          ...result,
          matched: result.affected_paths.length,
          groups: [group],
        } as never);
      return useAppStore.getState().applyBulkDecide(opts);
    }

    it("a decision: Undo puts back each row's own decision and lock", async () => {
      await apply(
        "delete",
        { affected_paths: ["/p/a.jpg", "/p/b.jpg"], action_applied: "decision" },
        { confirmedLocked: ["/p/a.jpg"] }
      );
      expect(useAppStore.getState().toast).toMatchObject({
        kind: "bulk-decision",
        decision: "delete",
        affectedCount: 2,
        lockedCount: 0,
      });

      vi.mocked(client.patchDecisions).mockReset().mockResolvedValueOnce({ updated: 2 });
      await useAppStore.getState().undoKeepBest();

      expect(client.patchDecisions).toHaveBeenCalledWith(
        "/m/test.db",
        [
          { file_path: "/p/a.jpg", decision: "", locked: true },
          { file_path: "/p/b.jpg", decision: "ignore", locked: false },
        ],
        { confirmedLocked: [] }
      );
      expect(useAppStore.getState().toast).toBeNull();
    });

    it("the toast names the decision Skip, not the dialog's own value for it", async () => {
      await apply("__ignore__", {
        affected_paths: ["/p/c.jpg"],
        action_applied: "decision",
      });
      expect(useAppStore.getState().toast!.decision).toBe("ignore");
    });

    it("a lock: only rows that were unlocked count, and Undo names them", async () => {
      await apply("__lock__", {
        affected_paths: ["/p/a.jpg", "/p/b.jpg"],
        action_applied: "lock",
      });
      expect(useAppStore.getState().toast).toMatchObject({
        kind: "bulk-lock",
        affectedCount: 1,
        actionLocked: ["/p/b.jpg"],
      });

      vi.mocked(client.patchDecisions).mockReset().mockResolvedValueOnce({ updated: 1 });
      await useAppStore.getState().undoKeepBest();

      expect(client.patchDecisions).toHaveBeenCalledWith(
        "/m/test.db",
        [{ file_path: "/p/b.jpg", decision: "ignore", locked: false }],
        { confirmedLocked: ["/p/b.jpg"] }
      );
    });

    it("an unlock: Undo locks the rows again", async () => {
      await apply("__unlock__", {
        affected_paths: ["/p/a.jpg", "/p/b.jpg"],
        action_applied: "unlock",
      });
      expect(useAppStore.getState().toast).toMatchObject({
        kind: "bulk-unlock",
        affectedCount: 1,
        snapshot: [{ file_path: "/p/a.jpg", decision: "", locked: true }],
      });
    });

    it("Undo of an unlock keeps a decision made since, so nothing goes back to Delete", async () => {
      await apply("__unlock__", {
        affected_paths: ["/p/a.jpg"],
        action_applied: "unlock",
      });
      useAppStore.setState((s) => {
        s.manifest.groups[0].items[0].user_decision = "ignore"; // was ""
      });
      vi.mocked(client.patchDecisions).mockReset().mockResolvedValueOnce({ updated: 1 });
      await useAppStore.getState().undoKeepBest();

      expect(client.patchDecisions).toHaveBeenCalledWith(
        "/m/test.db",
        [{ file_path: "/p/a.jpg", decision: "ignore", locked: true }],
        { confirmedLocked: [] }
      );
    });

    it("only rows whose decision changed count", async () => {
      await apply("__ignore__", {
        affected_paths: ["/p/b.jpg", "/p/c.jpg"], // b is Skip already
        action_applied: "decision",
      });
      expect(useAppStore.getState().toast).toMatchObject({
        affectedCount: 1,
        snapshot: [{ file_path: "/p/c.jpg", decision: "", locked: false }],
      });
    });

    it("an apply that changes nothing leaves the earlier Undo standing", async () => {
      const done = apply("__ignore__", { affected_paths: ["/p/b.jpg"], action_applied: "decision" });
      const earlier = { id: 77, kind: "bulk-decision" as const, groupNumber: null, decision: "delete" as const,
        affectedCount: 1, lockedCount: 0, snapshot: [], undoing: false };
      useAppStore.setState({ toast: earlier });
      await done;
      expect(useAppStore.getState().toast).toEqual(earlier);
    });

    it("a pattern that matches nothing offers no Undo", async () => {
      await apply("delete", { affected_paths: [], action_applied: "decision" });
      expect(useAppStore.getState().toast).toBeNull();
    });
  });

  it("applyBulkDecide passes an empty pattern straight through to the API (#741 sub-item A no-op proof)", async () => {
    // The FE Apply-button gate no longer blocks an empty pattern (#741 —
    // #397 regression fix). This test proves the WIRING doesn't add its own
    // block either: an empty pattern reaches the API call unmodified. The
    // other half of the no-op proof — that the backend resolves an empty
    // pattern to ZERO matches — is already pinned server-side at
    // core/app_service/action_resolve.py:341 (`if not pattern: return []`)
    // and tests/test_action_resolve.py's empty-pattern-guard test.
    useAppStore.setState((s) => ({
      manifest: { ...s.manifest, path: "/m/test.db" },
      action: { ...s.action, field: "File Name", pattern: "", action: "delete" },
    }));
    vi.mocked(client.bulkDecide).mockReset().mockResolvedValueOnce({
      matched: 0,
      affected_paths: [],
      action_applied: "decision",
      groups: [],
    } as never);

    await useAppStore.getState().applyBulkDecide();

    expect(client.bulkDecide).toHaveBeenCalledWith(
      expect.objectContaining({ pattern: "" })
    );
    expect(useAppStore.getState().action.previewMatched).toBe(0);
  });

  it("previewBulkDecide drops a stale out-of-order response (latest wins)", async () => {
    // Preview A is issued first but resolves LAST; preview B is issued second
    // and resolves first. Only B (the latest request) may commit — A's late
    // arrival must be dropped, or the counter mis-states what Apply touches.
    useAppStore.setState((s) => ({
      manifest: { ...s.manifest, path: "/m/test.db" },
      action: { ...s.action, field: "File Name", pattern: "IMG", action: "delete" },
    }));

    let resolveA!: (v: unknown) => void;
    let resolveB!: (v: unknown) => void;
    const pA = new Promise((r) => { resolveA = r; });
    const pB = new Promise((r) => { resolveB = r; });
    vi.mocked(client.bulkDecide)
      .mockReset()
      .mockReturnValueOnce(pA as never)
      .mockReturnValueOnce(pB as never);

    const callA = useAppStore.getState().previewBulkDecide(); // seq N
    const callB = useAppStore.getState().previewBulkDecide(); // seq N+1 (latest)

    resolveB({ matched: 2, affected_paths: ["b"], action_applied: "decision", groups: [] });
    await callB;
    resolveA({ matched: 1, affected_paths: ["a"], action_applied: "decision", groups: [] });
    await callA;

    // B (the latest issued request) wins; A's stale late arrival is ignored.
    expect(useAppStore.getState().action.previewMatched).toBe(2);
  });
});

// ---------------------------------------------------------------------------
// openActionDialog – initialField (#735, right-click "Set Action by Field…")
// ---------------------------------------------------------------------------

describe("openActionDialog – initialField (#735)", () => {
  it("argless call keeps the default field (unchanged prior behaviour)", () => {
    useAppStore.getState().openActionDialog();
    expect(useAppStore.getState().action.field).toBe("File Name");
    expect(useAppStore.getState().action.actionDialogOpen).toBe(true);
  });

  it("a valid field value sets action.field to that value", () => {
    useAppStore.getState().openActionDialog("Size (Bytes)");
    expect(useAppStore.getState().action.field).toBe("Size (Bytes)");
    expect(useAppStore.getState().action.actionDialogOpen).toBe(true);
  });

  it("an unrecognised string value falls back to the default field", () => {
    useAppStore.getState().openActionDialog("Not A Real Field");
    expect(useAppStore.getState().action.field).toBe("File Name");
  });

  it("a non-string value (e.g. a stray DOM event from onClick={openActionDialog}) falls back to the default field", () => {
    // Regression guard: App.tsx's toolbar button wires onClick={openActionDialog}
    // directly, so the browser passes a MouseEvent as the first argument. That
    // must never leak into store.action.field.
    useAppStore.getState().openActionDialog({ type: "click" } as never);
    expect(useAppStore.getState().action.field).toBe("File Name");
  });

  it("resets transient preview/error state on open, same as the argless path", () => {
    useAppStore.setState((s) => ({
      action: { ...s.action, previewMatched: 5, actionError: "boom" },
    }));
    useAppStore.getState().openActionDialog("Similarity");
    const action = useAppStore.getState().action;
    expect(action.field).toBe("Similarity");
    expect(action.previewMatched).toBe(-1);
    expect(action.actionError).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// selection slice — main result-tree multi-selection (Phase 4)
// ---------------------------------------------------------------------------

const ORDERED = ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg", "/p/d.jpg"];

describe("selection – setSelection replaces and anchors on the last entry", () => {
  it("sets selectedPaths verbatim and anchor = last path", () => {
    useAppStore.getState().setSelection(["/p/a.jpg", "/p/b.jpg"]);
    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual(["/p/a.jpg", "/p/b.jpg"]);
    expect(selection.anchorPath).toBe("/p/b.jpg");
  });

  it("an empty selection clears the anchor", () => {
    useAppStore.getState().setSelection(["/p/a.jpg"]);
    useAppStore.getState().setSelection([]);
    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual([]);
    expect(selection.anchorPath).toBeNull();
  });
});

describe("selection – toggleSelection (Ctrl/Cmd+click) adds, removes, re-anchors", () => {
  it("adds an absent path, removes a present one, re-anchoring each time", () => {
    const { toggleSelection } = useAppStore.getState();
    toggleSelection("/p/a.jpg");
    expect(useAppStore.getState().selection.selectedPaths).toEqual(["/p/a.jpg"]);
    toggleSelection("/p/b.jpg");
    expect(useAppStore.getState().selection.selectedPaths).toEqual([
      "/p/a.jpg",
      "/p/b.jpg",
    ]);
    expect(useAppStore.getState().selection.anchorPath).toBe("/p/b.jpg");
    // Toggling an already-selected path removes it (and still re-anchors to it).
    toggleSelection("/p/a.jpg");
    expect(useAppStore.getState().selection.selectedPaths).toEqual(["/p/b.jpg"]);
    expect(useAppStore.getState().selection.anchorPath).toBe("/p/a.jpg");
  });
});

describe("selection – extendSelection (Shift+click) ranges over the visible order", () => {
  it("selects the inclusive forward range from the anchor", () => {
    useAppStore.getState().setSelection(["/p/b.jpg"]); // anchor = b
    useAppStore.getState().extendSelection("/p/d.jpg", ORDERED);
    expect(useAppStore.getState().selection.selectedPaths).toEqual([
      "/p/b.jpg",
      "/p/c.jpg",
      "/p/d.jpg",
    ]);
    // Anchor is preserved so a follow-up Shift+click re-ranges from b.
    expect(useAppStore.getState().selection.anchorPath).toBe("/p/b.jpg");
  });

  it("selects the inclusive reverse range when the target precedes the anchor", () => {
    useAppStore.getState().setSelection(["/p/c.jpg"]); // anchor = c
    useAppStore.getState().extendSelection("/p/a.jpg", ORDERED);
    expect(useAppStore.getState().selection.selectedPaths).toEqual([
      "/p/a.jpg",
      "/p/b.jpg",
      "/p/c.jpg",
    ]);
  });

  it("falls back to a single-path selection when there is no usable anchor", () => {
    useAppStore.getState().clearSelection(); // anchor = null
    useAppStore.getState().extendSelection("/p/c.jpg", ORDERED);
    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual(["/p/c.jpg"]);
    expect(selection.anchorPath).toBe("/p/c.jpg");
  });

  it("falls back to a single-path selection when the anchor scrolled out of view", () => {
    useAppStore.getState().setSelection(["/p/offscreen.jpg"]); // anchor not in ORDERED
    useAppStore.getState().extendSelection("/p/b.jpg", ORDERED);
    expect(useAppStore.getState().selection.selectedPaths).toEqual(["/p/b.jpg"]);
  });
});

describe("selection – clearSelection empties the slice", () => {
  it("resets selectedPaths and anchor", () => {
    useAppStore.getState().setSelection(["/p/a.jpg", "/p/b.jpg"]);
    useAppStore.getState().clearSelection();
    const { selection } = useAppStore.getState();
    expect(selection.selectedPaths).toEqual([]);
    expect(selection.anchorPath).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// batch decision / lock actions (multi-selection context menu)
// ---------------------------------------------------------------------------

describe("setDecisions – one PATCH for the whole list, optimistic on all", () => {
  it("applies the decision to every listed row and PATCHes once", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg", "/p/c.jpg"])]);
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().setDecisions(["/p/a.jpg", "/p/c.jpg"], "delete");

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].user_decision).toBe("delete"); // a
    expect(items[1].user_decision).toBe(""); // b — untouched
    expect(items[2].user_decision).toBe("delete"); // c
    expect(client.patchDecisions).toHaveBeenCalledTimes(1);
    expect(client.patchDecisions).toHaveBeenCalledWith(
      "/data/scan.db",
      [
        { file_path: "/p/a.jpg", decision: "delete" },
        { file_path: "/p/c.jpg", decision: "delete" },
      ],
      { confirmedLocked: [] }
    );
  });

  it("is a no-op for an empty path list (no PATCH)", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg"])]);
    await useAppStore.getState().setDecisions([], "delete");
    expect(client.patchDecisions).not.toHaveBeenCalled();
  });

  it("reverts every row and records the error when the PATCH fails", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    vi.mocked(client.patchDecisions).mockRejectedValue(new Error("server error"));

    await useAppStore.getState().setDecisions(["/p/a.jpg", "/p/b.jpg"], "delete");

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].user_decision).toBe(""); // reverted
    expect(items[1].user_decision).toBe(""); // reverted
    expect(useAppStore.getState().manifest.error).toBe("server error");
  });

  // #733 — a 409 locked_paths conflict reverts the optimistic apply (same as
  // any other failure) but routes to execute.lockConflict INSTEAD of
  // manifest.error, so LockConfirmDialog (not a bare error banner) drives
  // the recovery — mirrors removeFromList's 409 flow.
  it("on 409 locked_paths: reverts optimistically, sets lockConflict (op=decision), leaves manifest.error untouched", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    const conflict = new client.ApiConflictError("locked_paths", ["/p/b.jpg"]);
    vi.mocked(client.patchDecisions).mockRejectedValueOnce(conflict);

    await useAppStore
      .getState()
      .setDecisions(["/p/a.jpg", "/p/b.jpg"], "delete");

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].user_decision).toBe(""); // reverted
    expect(items[1].user_decision).toBe(""); // reverted
    expect(useAppStore.getState().manifest.error).toBeNull();
    expect(useAppStore.getState().execute.lockConflict).toEqual({
      paths: ["/p/b.jpg"],
      op: "decision",
      originalPaths: ["/p/a.jpg", "/p/b.jpg"],
      pendingDecision: "delete",
    });
  });

  // A6 / D7: Unlock & Apply re-sends naming the rows the dialog showed. A row
  // locked after the dialog opened gets a second 409 that names only itself,
  // and the dialog reopens for it.
  it("Unlock & Apply keeps confirmed rows across a second 409, and the re-send with both rows completes", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    const original = ["/p/a.jpg", "/p/b.jpg"];
    vi.mocked(client.patchDecisions)
      .mockRejectedValueOnce(new client.ApiConflictError("locked_paths", ["/p/b.jpg"]))
      .mockRejectedValueOnce(new client.ApiConflictError("locked_paths", ["/p/a.jpg"]))
      .mockResolvedValueOnce({ updated: 2 });

    // The dialog's Unlock & Apply: clear the conflict, re-run with the rows shown.
    const unlockApply = async () => {
      const shown = useAppStore.getState().execute.lockConflict?.paths ?? [];
      useAppStore.setState((s) => ({ execute: { ...s.execute, lockConflict: null } }));
      await useAppStore
        .getState()
        .setDecisions(original, "delete", { confirmedLocked: shown });
    };

    await useAppStore.getState().setDecisions(original, "delete");
    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual(["/p/b.jpg"]);

    // Round 2: a's lock lands while the dialog is open. The server names only a,
    // but the reopened dialog must keep b, which the user already confirmed.
    await unlockApply();
    expect(client.patchDecisions).toHaveBeenNthCalledWith(
      2,
      "/data/scan.db",
      [
        { file_path: "/p/a.jpg", decision: "delete" },
        { file_path: "/p/b.jpg", decision: "delete" },
      ],
      { confirmedLocked: ["/p/b.jpg"] }
    );
    expect(useAppStore.getState().execute.lockConflict).toEqual({
      paths: ["/p/b.jpg", "/p/a.jpg"],
      op: "decision",
      originalPaths: original,
      pendingDecision: "delete",
    });

    // Round 3: Unlock & Apply sends both rows, so the write completes.
    await unlockApply();
    expect(client.patchDecisions).toHaveBeenNthCalledWith(
      3,
      "/data/scan.db",
      [
        { file_path: "/p/a.jpg", decision: "delete" },
        { file_path: "/p/b.jpg", decision: "delete" },
      ],
      { confirmedLocked: ["/p/b.jpg", "/p/a.jpg"] }
    );
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(useAppStore.getState().manifest.error).toBeNull();
  });
});

describe("setLocks – one PATCH for the whole list, reverts all on failure", () => {
  it("locks every listed row and PATCHes once", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().setLocks(["/p/a.jpg", "/p/b.jpg"], true);

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].is_locked).toBe(true);
    expect(items[1].is_locked).toBe(true);
    expect(client.patchLocks).toHaveBeenCalledTimes(1);
    expect(client.patchLocks).toHaveBeenCalledWith("/data/scan.db", [
      { file_path: "/p/a.jpg", locked: true },
      { file_path: "/p/b.jpg", locked: true },
    ]);
  });

  it("reverts the lock on every row when the PATCH fails", async () => {
    seedManifest([makeGroup(1, ["/p/a.jpg", "/p/b.jpg"])]);
    vi.mocked(client.patchLocks).mockRejectedValue(new Error("locks failed"));

    await useAppStore.getState().setLocks(["/p/a.jpg", "/p/b.jpg"], true);

    const items = useAppStore.getState().manifest.groups[0].items;
    expect(items[0].is_locked).toBe(false);
    expect(items[1].is_locked).toBe(false);
    expect(useAppStore.getState().manifest.error).toBe("locks failed");
  });
});

// ---------------------------------------------------------------------------
// clear-on-mutation — a stale selection must never survive a groups replacement
// ---------------------------------------------------------------------------

describe("selection is cleared whenever manifest.groups is replaced", () => {
  it("removeFromList success clears the selection", async () => {
    seedManifest([makeGroup(1, ["/p/h.jpg", "/p/i.jpg"])]);
    useAppStore.getState().setSelection(["/p/h.jpg", "/p/i.jpg"]);

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ removed: 1, groups: [makeGroup(1, ["/p/i.jpg"])] })
    );

    await useAppStore.getState().removeFromList(["/p/h.jpg"]);

    expect(useAppStore.getState().selection.selectedPaths).toEqual([]);
    expect(useAppStore.getState().selection.anchorPath).toBeNull();
  });

  it("loadManifest clears any selection from the previous manifest", async () => {
    useAppStore.getState().setSelection(["/old/x.jpg"]);
    vi.mocked(client.getManifest).mockResolvedValue({
      manifest_path: "/data/out.db",
      groups: [makeGroup(1, ["/p/a.jpg"])],
      total_groups: 1,
      total_files: 1,
    });

    await useAppStore.getState().loadManifest("/data/out.db");

    expect(useAppStore.getState().selection.selectedPaths).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// manifest.error clears on entry (#718) — a stale error from a prior action
// must not linger after a later action starts, whether it succeeds or fails.
// ---------------------------------------------------------------------------

/** Stamp a stale manifest.error onto the already-seeded manifest slice. */
function seedStaleError(message = "stale error from a previous action"): void {
  useAppStore.setState((s) => ({
    manifest: { ...s.manifest, error: message },
  }));
}

describe("manifest.error clears on entry (#718)", () => {
  it("setLock success clears a stale error from a previous action", async () => {
    seedManifest([makeGroup(1, ["/p/lock-clear.jpg"])]);
    seedStaleError();
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 1 });

    await useAppStore.getState().setLock("/p/lock-clear.jpg", true);

    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it("setLock failure still ends with ITS OWN error, not the stale one and not null", async () => {
    seedManifest([makeGroup(1, ["/p/lock-fail.jpg"])]);
    seedStaleError();
    vi.mocked(client.patchLocks).mockRejectedValue(new Error("new lock failure"));

    await useAppStore.getState().setLock("/p/lock-fail.jpg", true);

    // Clear-then-fail: the entry clear runs first, then the catch block's
    // own set — the stale message must never survive and null would wrongly
    // mean "no failure happened".
    expect(useAppStore.getState().manifest.error).toBe("new lock failure");
  });

  it("setDecisions success clears a stale error from a previous action", async () => {
    seedManifest([makeGroup(1, ["/p/dec-clear.jpg"])]);
    seedStaleError();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 1 });

    await useAppStore.getState().setDecisions(["/p/dec-clear.jpg"], "delete");

    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it("setLocks success clears a stale error from a previous action", async () => {
    seedManifest([makeGroup(1, ["/p/locks-clear.jpg"])]);
    seedStaleError();
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 1 });

    await useAppStore.getState().setLocks(["/p/locks-clear.jpg"], true);

    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it("removeFromList success clears a stale error from a previous action", async () => {
    seedManifest([makeGroup(1, ["/p/remove-clear.jpg"])]);
    seedStaleError();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ removed: 1, groups: [] })
    );

    await useAppStore.getState().removeFromList(["/p/remove-clear.jpg"]);

    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it("saveManifest success clears a stale error from a previous action", async () => {
    seedManifest([]);
    seedStaleError();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      ok200({ saved_to: "/data/scan.db", updated: 0 })
    );

    await useAppStore.getState().saveManifest();

    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it("resolvePruneLock clears a stale error on entry and sends no unlock PATCH", async () => {
    // #983: unlock-apply no longer unlocks first, so there is no unlock failure
    // to surface. The entry clear still runs, and no PATCH /api/lock is issued.
    const lockGroup = makeGroup(1, ["/p/lock.jpg", "/p/sibling.jpg"]);
    lockGroup.items[0].is_locked = true;
    seedManifest([lockGroup]);
    seedStaleError();
    useAppStore.setState((s) => ({
      execute: {
        ...s.execute,
        prunePending: { plain: [], actioned: ["/p/x.jpg"], pref: "ask" },
        lockConflict: { paths: ["/p/lock.jpg"], op: "prune", originalPaths: null },
      },
    }));

    await useAppStore.getState().resolvePruneLock("unlock-apply");

    expect(useAppStore.getState().manifest.error).toBeNull();
    expect(client.patchLocks).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// openExecuteDialog scope (#430 group-pull — "Execute (only selected)")
// ---------------------------------------------------------------------------

describe("openExecuteDialog – group-pull scope from a selection", () => {
  beforeEach(() => {
    // Two groups: A = {a0,a1}, B = {b0,b1}.
    seedManifest([
      makeGroup(1, ["/p/a0.jpg", "/p/a1.jpg"]),
      makeGroup(2, ["/p/b0.jpg", "/p/b1.jpg"]),
    ]);
  });

  it("expands a single selected path to its whole group's number", () => {
    // Select just ONE row in group A; the dialog must scope to group 1 (both
    // members pulled in), proving #430 group-pull rather than per-row scope.
    useAppStore.getState().openExecuteDialog(["/p/a0.jpg"]);
    expect(useAppStore.getState().execute.executeOpen).toBe(true);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toEqual([1]);
  });

  it("unions the groups of a cross-group selection", () => {
    useAppStore.getState().openExecuteDialog(["/p/a1.jpg", "/p/b0.jpg"]);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toEqual([1, 2]);
  });

  it("opens unscoped (null) when called with no argument", () => {
    useAppStore.getState().openExecuteDialog();
    expect(useAppStore.getState().execute.executeOpen).toBe(true);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toBeNull();
  });

  it("opens unscoped when the selection is empty", () => {
    useAppStore.getState().openExecuteDialog([]);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toBeNull();
  });

  it("opens unscoped when no selected path matches any manifest row", () => {
    useAppStore.getState().openExecuteDialog(["/p/ghost.jpg"]);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toBeNull();
  });

  it("closeExecuteDialog clears the scope back to null", () => {
    useAppStore.getState().openExecuteDialog(["/p/a0.jpg"]);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toEqual([1]);
    useAppStore.getState().closeExecuteDialog();
    expect(useAppStore.getState().execute.executeOpen).toBe(false);
    expect(useAppStore.getState().execute.scopeGroupNumbers).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// #878 layout slice TB — the toolbar's counted bulk verbs (REPLY L5)
//
// L5 gave these verbs the same promise Q5 gave "Keep best · delete rest": they
// «must respect locks silently-but-visibly», with the undo toast reporting the
// skipped count. Two things are therefore load-bearing and tested here: the
// locked rows must never reach the wire (a 409 would raise the LockConfirm
// modal Q5 ruled out), and the snapshot must be the PRE-write state of exactly
// the rows that were written.
// ---------------------------------------------------------------------------

/** Two unlocked rows and one locked row, spanning TWO groups — a ctrl-click
 *  selection is not confined to a group, which is what makes the toast's
 *  groupNumber null and its undo walk every group. */
function seedBulkSelection(): void {
  const g1 = makeGroup(1, ["/photos/a.jpg", "/photos/locked.jpg"]);
  g1.items[1].is_locked = true;
  const g2 = makeGroup(2, ["/photos/b.jpg"]);
  seedManifest([g1, g2]);
  useAppStore.setState((s) => ({
    ...s,
    selection: {
      selectedPaths: ["/photos/a.jpg", "/photos/locked.jpg", "/photos/b.jpg"],
      anchorPath: null,
      scrollToPath: null,
    },
  }));
}

describe("applyBulkDecision – the toolbar's counted verbs (L5)", () => {
  beforeEach(() => {
    // The store is a module singleton and this action now reads the filter,
    // so a filterText left by a sibling test would silently shrink the
    // selection the next one writes — the test-order failure that is
    // indistinguishable from a real regression.
    useAppStore.setState((s) => {
      s.resultView.filterText = "";
    });
  });

  it("writes only the UNLOCKED rows and never sends the locked one", async () => {
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");

    expect(client.patchDecisions).toHaveBeenCalledTimes(1);
    expect(client.patchDecisions).toHaveBeenCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/a.jpg", decision: "delete" },
        { file_path: "/photos/b.jpg", decision: "delete" },
      ],
      // Not confirmed: the lock never reaches the route, so there is no 409 to
      // recover from and no LockConfirmDialog in front of a reversible write.
      { confirmedLocked: [] }
    );
  });

  it("leaves the locked row's decision untouched and reports it in the toast", async () => {
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");

    const rows = useAppStore
      .getState()
      .manifest.groups.flatMap((g) => g.items);
    const byPath = new Map(rows.map((r) => [r.file_path, r]));
    expect(byPath.get("/photos/a.jpg")!.user_decision).toBe("delete");
    expect(byPath.get("/photos/b.jpg")!.user_decision).toBe("delete");
    expect(byPath.get("/photos/locked.jpg")!.user_decision).toBe("");

    const { toast } = useAppStore.getState();
    expect(toast).not.toBeNull();
    expect(toast!.kind).toBe("bulk-decision");
    expect(toast!.decision).toBe("delete");
    expect(toast!.affectedCount).toBe(2);
    expect(toast!.lockedCount).toBe(1);
    // Null, not a group number: the selection spanned two groups.
    expect(toast!.groupNumber).toBeNull();
  });

  it("snapshots the PRIOR decision of each written row, so Undo can reverse it", async () => {
    seedBulkSelection();
    useAppStore.setState((s) => {
      s.manifest.groups[0].items[0].user_decision = "ignore";
    });
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");

    const snapshot = useAppStore.getState().toast!.snapshot;
    expect(snapshot).toEqual([
      { file_path: "/photos/a.jpg", decision: "ignore", locked: false },
      { file_path: "/photos/b.jpg", decision: "", locked: false },
    ]);
  });

  it("restores rows in BOTH groups when Undo runs", async () => {
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });
    vi.mocked(client.patchLocks).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");
    await useAppStore.getState().undoKeepBest();

    const byPath = new Map(
      useAppStore
        .getState()
        .manifest.groups.flatMap((g) => g.items)
        .map((r) => [r.file_path, r])
    );
    // The second group is the one a group-scoped undo would have missed.
    expect(byPath.get("/photos/a.jpg")!.user_decision).toBe("");
    expect(byPath.get("/photos/b.jpg")!.user_decision).toBe("");
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("raises no toast when the write fails — there is nothing to undo", async () => {
    // A toast offering to undo a write that never landed is worse than no
    // toast: pressing its Undo would PATCH the "prior" values back over rows
    // that still hold them, and the user would believe both steps worked.
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockRejectedValue(new Error("server error"));

    await useAppStore.getState().applyBulkDecision("delete");

    expect(useAppStore.getState().toast).toBeNull();
    expect(useAppStore.getState().manifest.error).toBe("server error");
  });

  it("writes ONLY the selected rows the filter leaves visible", async () => {
    // Round-2 MEDIUM: the selection survives the filter, so without the
    // visible-selection selector this wrote to rows the user could not see —
    // a bulk delete with no visible extent, and a count that disagreed with
    // the label the verb was pressed under.
    const g1 = makeGroup(1, ["/photos/keep_a.jpg", "/photos/keep_b.jpg"]);
    const g2 = makeGroup(2, ["/photos/other_c.jpg"]);
    seedManifest([g1, g2]);
    useAppStore.setState((s) => {
      s.selection = {
        selectedPaths: [
          "/photos/keep_a.jpg",
          "/photos/keep_b.jpg",
          "/photos/other_c.jpg",
        ],
        anchorPath: null,
        scrollToPath: null,
      };
      s.resultView.filterText = "keep_";
    });
    vi.mocked(client.patchDecisions).mockResolvedValue({ updated: 2 });

    await useAppStore.getState().applyBulkDecision("delete");

    expect(client.patchDecisions).toHaveBeenCalledWith(
      "/data/scan.db",
      [
        { file_path: "/photos/keep_a.jpg", decision: "delete" },
        { file_path: "/photos/keep_b.jpg", decision: "delete" },
      ],
      { confirmedLocked: [] }
    );
    const byPath = new Map(
      useAppStore
        .getState()
        .manifest.groups.flatMap((g) => g.items)
        .map((r) => [r.file_path, r])
    );
    expect(byPath.get("/photos/other_c.jpg")!.user_decision).toBe("");
    expect(useAppStore.getState().toast!.affectedCount).toBe(2);
  });

  it("does nothing when the filter hides every selected row", async () => {
    const g = makeGroup(1, ["/photos/a.jpg"]);
    seedManifest([g]);
    useAppStore.setState((s) => {
      s.selection = {
        selectedPaths: ["/photos/a.jpg"],
        anchorPath: null,
        scrollToPath: null,
      };
      s.resultView.filterText = "no-such-row";
    });

    await useAppStore.getState().applyBulkDecision("delete");

    expect(client.patchDecisions).not.toHaveBeenCalled();
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("raises no toast when a stale lock turns the write into a 409", async () => {
    // Round-2 LOW: the lock filter makes this rare, not impossible — a row
    // locked by another surface between the index and the PATCH still reaches
    // it. setDecisions routes `locked_paths` to execute.lockConflict and
    // leaves manifest.error NULL, so reading only manifest.error left a toast
    // claiming "N files set to Delete" over a write that was reverted, with
    // the LockConfirmDialog opening on top of it.
    seedBulkSelection();
    vi.mocked(client.patchDecisions).mockRejectedValue(
      new client.ApiConflictError("locked_paths", ["/photos/a.jpg"])
    );

    await useAppStore.getState().applyBulkDecision("delete");

    expect(useAppStore.getState().execute.lockConflict).not.toBeNull();
    expect(useAppStore.getState().manifest.error).toBeNull();
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("does nothing at all with an empty selection", async () => {
    seedManifest([makeGroup(1, ["/photos/a.jpg"])]);
    useAppStore.setState((s) => ({
      ...s,
      selection: { selectedPaths: [], anchorPath: null, scrollToPath: null },
    }));

    await useAppStore.getState().applyBulkDecision("delete");

    expect(client.patchDecisions).not.toHaveBeenCalled();
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("reports the skip without a write when EVERY selected row is locked", async () => {
    // The "silently-but-visibly" case at its limit: nothing happens, and the
    // user has to be told that nothing happened rather than shown a still list.
    const g = makeGroup(1, ["/photos/locked.jpg"]);
    g.items[0].is_locked = true;
    seedManifest([g]);
    useAppStore.setState((s) => ({
      ...s,
      selection: {
        selectedPaths: ["/photos/locked.jpg"],
        anchorPath: null,
        scrollToPath: null,
      },
    }));

    await useAppStore.getState().applyBulkDecision("delete");

    expect(client.patchDecisions).not.toHaveBeenCalled();
    const { toast } = useAppStore.getState();
    expect(toast!.affectedCount).toBe(0);
    expect(toast!.lockedCount).toBe(1);

    // And its Undo is a plain dismiss — an empty PATCH body is a 422, not a
    // no-op, so the guard has to be in the action rather than in the UI.
    await useAppStore.getState().undoKeepBest();
    expect(client.patchDecisions).not.toHaveBeenCalled();
    expect(client.patchLocks).not.toHaveBeenCalled();
    expect(useAppStore.getState().toast).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// #878 layout slice R — row density preference
// ---------------------------------------------------------------------------

describe("setDensity", () => {
  beforeEach(() => {
    useAppStore.getState().setDensity("comfortable");
    localStorage.clear();
  });

  it("round-trips the preference: set -> localStorage -> re-hydrate", () => {
    // The bug a user hits is reopening the app and finding the tree back at
    // comfortable — the same cross-launch contract panelWidths (#739) and
    // columnWidths (#685) already carry. `loadDensity()` IS what the store
    // hydrates from at creation, so calling it here is the re-hydrate step.
    expect(useAppStore.getState().resultView.density).toBe("comfortable");

    useAppStore.getState().setDensity("compact");
    expect(useAppStore.getState().resultView.density).toBe("compact");
    expect(localStorage.getItem("density")).toBe("compact");
    expect(loadDensity()).toBe("compact");

    useAppStore.getState().setDensity("comfortable");
    expect(loadDensity()).toBe("comfortable");
  });
});

// ---------------------------------------------------------------------------
// A8 (M1, D7): a second 409 re-opens the dialog with the rows already confirmed
// (within the request's scope) plus the newly locked ones. Naming only the new
// rows loops forever: [B] is refused for A, then [A] is refused for B. Each
// test sends round 2 with round 1's confirmed row and pins the next list.
// ---------------------------------------------------------------------------

describe("a second 409 accumulates the confirmed rows (A8, M1)", () => {
  const A = "/p/a.jpg";
  const B = "/p/b.jpg";

  it("execute: round 1's confirmed row stays named when B locks after the dialog", async () => {
    const group = makeGroup(1, [A, B]);
    group.items[0].user_decision = "delete";
    group.items[1].user_decision = "delete";
    seedManifest([group]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [A] }))
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [B] }));

    await useAppStore.getState().executeDecisions({ scopePaths: [A, B] });
    await useAppStore
      .getState()
      .executeDecisions({ scopePaths: [A, B], confirmedLocked: [A] });

    expect(fetchBody(fetchSpy, 1)).toMatchObject({ confirmed_locked: [A] });
    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual([A, B]);
  });

  it("remove: round 1's confirmed row stays named when B locks after the dialog", async () => {
    seedManifest([makeGroup(1, [A, B])]);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [A] }))
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [B] }));

    await useAppStore.getState().removeFromList([A, B]);
    await useAppStore.getState().removeFromList([A, B], [A]);

    expect(fetchBody(fetchSpy, 1)).toMatchObject({ confirmed_locked: [A] });
    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual([A, B]);
  });

  it("restore: round 1's confirmed row stays named when B locks after the dialog", async () => {
    seedManifest([makeGroup(1, [A, B])]);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [A] }))
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [B] }));

    await useAppStore.getState().restoreToReview([A, B]);
    await useAppStore.getState().restoreToReview([A, B], { confirmedLocked: [A] });

    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual([A, B]);
  });

  it("apply best copy: round 1's confirmed row stays named when B locks after the dialog", async () => {
    seedManifest([makeGroup(1, [A, B])]);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [A] }))
      .mockResolvedValueOnce(conflict409({ code: "locked_paths", locked_paths: [B] }));

    await useAppStore.getState().applyBestCopy(1);
    await useAppStore.getState().applyBestCopy(1, { confirmedLocked: [A] });

    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual([A, B]);
  });

  it("prune: round 1's confirmed row stays named when B locks after the dialog", async () => {
    seedManifest([]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: [B] })
    );

    await useAppStore.getState().applyPrune([A, B], undefined, [A]);

    expect(useAppStore.getState().execute.lockConflict?.paths).toEqual([A, B]);
  });

  it("prune: a row already confirmed is not re-offered as unlocked in the reopened gate", async () => {
    seedManifest([]);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      conflict409({ code: "locked_paths", locked_paths: [B] })
    );

    await useAppStore.getState().applyPrune([A, B], undefined, [A]);

    // A is confirmed (named, so it stays in the re-send) and must not also sit
    // in the unlocked buckets; B is the refused row and is in neither bucket.
    const pending = useAppStore.getState().execute.prunePending;
    expect(pending?.plain).toEqual([]);
    expect(pending?.actioned).toEqual([]);
  });
});

describe("setActionField – a condition never moves to a field it was not built for (#963)", () => {
  const ROW = { "File Name": "IMG_1.jpg", Folder: "/photos", Action: "" };

  function seedField(field: string, pattern: string) {
    useAppStore.setState((s) => {
      s.action.field = field;
      s.action.pattern = pattern;
      s.action.rowValues = ROW;
    });
  }

  it("numeric → numeric clears the threshold, so Score >= 5 never becomes Size >= 5", () => {
    seedField("Score", "__cmp__:>=:5");
    useAppStore.getState().setActionField("Size (Bytes)");
    expect(useAppStore.getState().action.pattern).toBe("");
  });

  it("numeric → text drops the threshold for the new field's row seed", () => {
    seedField("Score", "__top_n__:3:desc");
    useAppStore.getState().setActionField("File Name");
    expect(useAppStore.getState().action.pattern).toBe("IMG_1\\.jpg");
  });

  it("text → numeric clears a typed regex the numeric panel cannot show", () => {
    seedField("File Name", "1");
    useAppStore.getState().setActionField("Size (Bytes)");
    expect(useAppStore.getState().action.pattern).toBe("");
  });

  it("text → text still keeps what the user typed", () => {
    seedField("File Name", "holiday");
    useAppStore.getState().setActionField("Folder");
    expect(useAppStore.getState().action.pattern).toBe("holiday");
  });

  it("picking the same field again keeps its condition", () => {
    seedField("Score", "__cmp__:>=:5");
    useAppStore.getState().setActionField("Score");
    expect(useAppStore.getState().action.pattern).toBe("__cmp__:>=:5");
  });
});

describe("a preview still in flight never lands under another condition (#963)", () => {
  const answer = {
    matched: 3,
    affected_paths: ["a", "b", "c"],
    action_applied: "decision",
    groups: [],
  };

  /** Start a preview that has not been answered yet. */
  function startPreview() {
    useAppStore.setState((s) => ({
      manifest: { ...s.manifest, path: "/m/test.db" },
      action: { ...s.action, field: "Score", pattern: "__cmp__:>=:5", action: "delete" },
    }));
    let resolve!: (v: unknown) => void;
    let reject!: (e: Error) => void;
    vi.mocked(client.bulkDecide)
      .mockReset()
      .mockReturnValueOnce(
        new Promise((res, rej) => {
          resolve = res;
          reject = rej;
        }) as never
      );
    const done = useAppStore.getState().previewBulkDecide();
    return { done, resolve, reject };
  }

  it.each([
    ["the field changes", () => useAppStore.getState().setActionField("Size (Bytes)")],
    ["the threshold is cleared", () => useAppStore.getState().setActionPattern("")],
    [
      "the dialog is closed and opened again",
      () => {
        useAppStore.getState().closeActionDialog();
        useAppStore.getState().openActionDialog();
      },
    ],
  ])("drops the answer when %s, and Apply is usable again", async (_name, change) => {
    const { done, resolve } = startPreview();
    change();
    expect(useAppStore.getState().action.actionRunning).toBe(false);
    resolve(answer);
    await done;
    const { previewMatched, previewSample, actionRunning } = useAppStore.getState().action;
    expect({ previewMatched, previewSample, actionRunning }).toEqual({
      previewMatched: -1,
      previewSample: [],
      actionRunning: false,
    });
  });

  // Only a write locks the dialog. Escape, Cancel and Apply all wait for
  // `actionRunning`, and on a large library the count takes a while.
  it("does not lock the dialog while the matches are being counted", async () => {
    const { done, resolve } = startPreview();
    expect(useAppStore.getState().action.actionRunning).toBe(false);
    resolve(answer);
    await done;
    expect(useAppStore.getState().action.previewMatched).toBe(answer.matched);
  });

  it("drops a late error too", async () => {
    const { done, reject } = startPreview();
    useAppStore.getState().setActionField("Size (Bytes)");
    reject(new Error("too late"));
    await done;
    expect(useAppStore.getState().action.actionError).toBeNull();
  });

  it("drops a preview that only started after the dialog was closed", async () => {
    // The dialog's debounce outlives a quick Cancel, so the request can start
    // after the close and answer after the next open.
    useAppStore.getState().closeActionDialog();
    const { done, resolve } = startPreview();
    useAppStore.getState().openActionDialog("Size (Bytes)", null);
    resolve(answer);
    await done;
    const { previewMatched, previewSample } = useAppStore.getState().action;
    expect({ previewMatched, previewSample }).toEqual({
      previewMatched: -1,
      previewSample: [],
    });
  });

  it.each([
    ["is dropped", () => useAppStore.getState().setActionPattern(""), () => {}],
    ["is answered", () => {}, (resolve: (v: unknown) => void) => resolve(answer)],
  ])(
    "keeps a running Apply marked as running when a preview started during it %s",
    async (_name, edit, respond) => {
      startPreview();
      let finish!: (v: unknown) => void;
      let resolvePreview!: (v: unknown) => void;
      vi.mocked(client.bulkDecide)
        .mockReturnValueOnce(new Promise((res) => (finish = res)) as never)
        .mockReturnValueOnce(new Promise((res) => (resolvePreview = res)) as never);
      const applying = useAppStore.getState().applyBulkDecide();
      const previewing = useAppStore.getState().previewBulkDecide();
      edit();
      respond(resolvePreview);
      await Promise.resolve();
      await Promise.resolve();
      expect(useAppStore.getState().action.actionRunning).toBe(true);
      finish(answer);
      await applying;
      expect(useAppStore.getState().action.actionRunning).toBe(false);
      resolvePreview(answer);
      await previewing;
    }
  );

  it("does not mark a running Apply as finished", async () => {
    startPreview();
    let finish!: (v: unknown) => void;
    vi.mocked(client.bulkDecide).mockReturnValueOnce(
      new Promise((res) => {
        finish = res;
      }) as never
    );
    const applying = useAppStore.getState().applyBulkDecide();
    useAppStore.getState().setActionField("Size (Bytes)");
    expect(useAppStore.getState().action.actionRunning).toBe(true);
    finish(answer);
    await applying;
    expect(useAppStore.getState().action.actionRunning).toBe(false);
  });
});

describe("a verb over many rows updates the screen once", () => {
  const paths = Array.from({ length: 50 }, (_, i) => `/a/${i}.jpg`);

  beforeEach(() => seedManifest([makeGroup(1, paths)]));

  it.each([
    ["setDecisions", () => useAppStore.getState().setDecisions(paths, "delete")],
    ["setLocks", () => useAppStore.getState().setLocks(paths, true)],
  ])("%s", async (_name, run) => {
    let updates = 0;
    let last = useAppStore.getState().manifest.groups;
    const stop = useAppStore.subscribe((s) => {
      if (s.manifest.groups !== last) updates += 1;
      last = s.manifest.groups;
    });
    const pending = run();
    stop();
    expect(updates).toBe(1);
    await pending;
  });
});
