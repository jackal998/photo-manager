// LockConfirmDialog tests — real behaviour only.
//
// Covers:
//   1. Not rendered when lockConflict is null.
//   2. Rendered with correct testid when lockConflict is set.
//   3. All three button testids present when open.
//   4. Cancel clears lockConflict and does NOT call execute/remove.
//   5. Unlock & Apply (execute op) re-runs the ORIGINAL scope, naming the locked
//      rows it showed (confirmedLocked; must NOT broaden to the whole manifest —
//      over-deletion guard).
//   6. Unlock & Apply (remove op) removes the full ORIGINAL list, naming the
//      locked rows (must NOT narrow to just the locked subset — under-action guard).
//   7. Unlocked Only (execute op) calls executeDecisions({scopePaths}) with no name.
//   8. Unlocked Only (remove op) calls removeFromList(unlockedPaths).
//   9. Body text is context-sensitive (IMMEDIATE for execute, DEFERRED for remove).
//  10. Locked path list is rendered.
//  11. op="decision" (#733): Unlock & Apply / Unlocked Only re-run setDecisions
//      with the pending decision; Unlock & Apply is NOT the destructive variant.
//  12. op="decide-group": Unlock & Apply / Unlocked Only re-run decideGroup
//      for the group that was pressed; NOT destructive.

import { render, screen, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

import type { AppStore } from "@/store/types";
import { useAppStore } from "@/store/useAppStore";
import { LockConfirmDialog } from "./LockConfirmDialog";
import {
  LOCK_CONFIRM_BTN_CANCEL,
  LOCK_CONFIRM_BTN_UNLOCK_APPLY,
  LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
  LOCK_CONFIRM_DIALOG,
} from "@/testids";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** What a refused Skip or its Undo adds to the conflict for the re-send (#1007). */
function seedConflictExtras(extras: {
  undoable?: boolean;
  relock?: string[];
  agreed?: number;
  undoId?: number;
}) {
  useAppStore.setState((s) => ({
    ...s,
    execute: {
      ...s.execute,
      lockConflict: { ...s.execute.lockConflict!, ...extras },
    },
  }));
}

const LIST = "/data/scan.db";

/** The list is open, holds these files, and still offers the Undo with this id. */
function seedWhatItIsAbout(path: string, files: string[], undoId: number) {
  useAppStore.setState((s) => {
    const known = new Set(s.manifest.groups.flatMap((g) => g.items.map((i) => i.file_path)));
    const items = files
      .filter((file) => !known.has(file))
      .map((file_path) => ({ file_path, user_decision: "", is_locked: false }));
    s.manifest.path = path;
    s.manifest.error = null;
    if (items.length > 0) s.manifest.groups.push({ group_number: 99, items } as never);
    s.toast = { id: undoId } as never;
    s.groupDecision = { id: undoId } as never;
  });
}

function seedLockConflict(
  op: "execute" | "remove" | "decision" | "decide-group" | "prune" | "restore" | "undo",
  paths: string[] = ["/photos/a.jpg"],
  originalPaths: string[] | null = null,
  pendingDecision?: "" | "delete" | "ignore",
  groupNumber?: number,
  manifestPath = LIST
) {
  act(() => {
    seedWhatItIsAbout(manifestPath, originalPaths ?? paths, 7);
    useAppStore.setState((s) => ({
      ...s,
      execute: {
        ...s.execute,
        lockConflict: {
          paths,
          op,
          // Default originalPaths to the locked paths themselves when not
          // explicitly provided (simulates: all paths in scope were locked).
          originalPaths: originalPaths ?? [...paths],
          pendingDecision,
          groupNumber,
          manifestPath,
          undoId: op === "undo" ? 7 : undefined,
          notSaved: "1 file not saved: 409 Conflict: locked_paths",
        },
      },
    }));
  });
}

function clearLockConflict() {
  act(() => {
    useAppStore.setState((s) => ({
      ...s,
      execute: { ...s.execute, lockConflict: null },
    }));
  });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("LockConfirmDialog", () => {
  let executeDecisionsMock: ReturnType<typeof vi.fn>;
  let removeFromListMock: ReturnType<typeof vi.fn>;
  let setDecisionsMock: ReturnType<typeof vi.fn>;
  let decideGroupMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    removeFromListMock = vi.fn().mockResolvedValue(undefined);
    setDecisionsMock = vi.fn().mockResolvedValue(undefined);
    decideGroupMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({
      executeDecisions: executeDecisionsMock,
      removeFromList: removeFromListMock,
      setDecisions: setDecisionsMock,
      decideGroup: decideGroupMock,
    } as never);
    clearLockConflict();
  });

  it("is not rendered when lockConflict is null", () => {
    render(<LockConfirmDialog />);
    expect(screen.queryByTestId(LOCK_CONFIRM_DIALOG)).not.toBeInTheDocument();
  });

  it("renders with LOCK_CONFIRM_DIALOG testid when lockConflict is set", () => {
    seedLockConflict("execute");
    render(<LockConfirmDialog />);
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
  });

  it("all three button testids are present when open", () => {
    seedLockConflict("execute");
    render(<LockConfirmDialog />);
    expect(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL)).toBeInTheDocument();
    expect(
      screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY)
    ).toBeInTheDocument();
    expect(
      screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY)
    ).toBeInTheDocument();
  });

  it("Cancel clears lockConflict and does not call execute/remove", async () => {
    const user = userEvent.setup();
    seedLockConflict("execute");
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL));
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(executeDecisionsMock).not.toHaveBeenCalled();
    expect(removeFromListMock).not.toHaveBeenCalled();
  });

  it("Unlock & Apply (execute) re-runs the ORIGINAL scope naming the locked rows, not the whole manifest", async () => {
    const user = userEvent.setup();
    // Simulate a SCOPED execute ("Execute selected"): the conflict's original
    // scope is a subset of the manifest. Re-running unscoped would delete files
    // the user never selected — the over-deletion bug this test guards.
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/sel1.jpg", "/photos/locked.jpg"];
    seedLockConflict("execute", lockedPaths, originalPaths);
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: originalPaths,
      confirmedLocked: lockedPaths,
    });
    expect(removeFromListMock).not.toHaveBeenCalled();
  });

  it.each([
    [LOCK_CONFIRM_BTN_UNLOCK_APPLY, { scopePaths: ["/a.jpg", "/b.jpg"], confirmedLocked: ["/a.jpg"] }],
    [LOCK_CONFIRM_BTN_UNLOCKED_ONLY, { scopePaths: ["/b.jpg"] }],
  ])("an answer to Execute's question names the list the user agreed to: %s", async (id, sent) => {
    const user = userEvent.setup();
    seedLockConflict("execute", ["/a.jpg"], ["/a.jpg", "/b.jpg"]);
    seedConflictExtras({ agreed: 77 });
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(id));
    expect(executeDecisionsMock).toHaveBeenCalledWith({ ...sent, agreed: 77 });
  });

  it("Unlock & Apply (remove) removes the full ORIGINAL list naming the locked rows, not just the locked subset", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg"];
    seedLockConflict("remove", lockedPaths, originalPaths);
    seedConflictExtras({ undoable: true });
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    // Removes the FULL original list (force-unlocking the locked one), so the
    // user's unlocked files are not silently dropped from the operation.
    // And it offers Undo, as the refused Skip would have (#1007).
    expect(removeFromListMock).toHaveBeenCalledWith(originalPaths, lockedPaths, {
      undoable: true,
    });
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  it("Unlocked Only (execute) calls executeDecisions with scopePaths excluding locked paths", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg", "/photos/also-ok.jpg"];
    seedLockConflict("execute", lockedPaths, originalPaths);
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
    // Must pass scopePaths = originalPaths minus the locked ones.
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/ok.jpg", "/photos/also-ok.jpg"],
    });
    expect(removeFromListMock).not.toHaveBeenCalled();
  });

  it("Unlocked Only (remove) calls removeFromList with paths excluding locked paths", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg"];
    seedLockConflict("remove", lockedPaths, originalPaths);
    seedConflictExtras({ undoable: true });
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
    // Must pass only the non-locked paths so removeFromList removes them, and which files
    // he left: one of them can be the clip of a photo that he skips.
    expect(removeFromListMock).toHaveBeenCalledWith(["/photos/ok.jpg"], [], {
      undoable: true,
      leftForLock: ["/photos/locked.jpg"],
    });
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  it("body mentions DELETE for execute op (IMMEDIATE danger copy), correctly scoped to the Recycle Bin", () => {
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    // The description should call out DELETE for execute operations, but
    // must NOT claim deletion is permanent — actual semantics are
    // send2trash to the OS Recycle Bin (matches DeleteConfirmDialog).
    expect(
      screen.getByText(/about to be deleted \(sent to the Recycle Bin\)/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/permanently/i)).not.toBeInTheDocument();
  });

  it("body mentions the skip fate (DEFERRED copy) for remove op", () => {
    seedLockConflict("remove", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(/about to be skipped/i)
    ).toBeInTheDocument();
  });

  // ---------------------------------------------------------------------------
  // Singular/plural grammar (review finding on the web-audit-remediation
  // branch: the i18n pass had flattened "file(s)"/"row(s)"/"group(s)" into
  // fixed templates, so n=1 read "1 locked file(s) are about to be deleted").
  // ---------------------------------------------------------------------------

  it("uses singular grammar for n=1 (execute op): '1 locked file is about to be deleted'", () => {
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(/^1 locked file is about to be deleted/)
    ).toBeInTheDocument();
  });

  it("uses plural grammar for n>1 (execute op): '2 locked files are about to be deleted'", () => {
    seedLockConflict("execute", ["/a.jpg", "/b.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(/^2 locked files are about to be deleted/)
    ).toBeInTheDocument();
  });

  it("uses singular grammar for n=1 (decide-group op): '1 locked row'", () => {
    seedLockConflict("decide-group", ["/a.jpg"], null, undefined, 1);
    render(<LockConfirmDialog />);
    expect(screen.getByText(/1 locked row\./)).toBeInTheDocument();
    expect(screen.queryByText(/1 locked rows\./)).not.toBeInTheDocument();
  });

  it("uses plural grammar for n>1 (decide-group op): '2 locked rows'", () => {
    seedLockConflict("decide-group", ["/a.jpg", "/b.jpg"], null, undefined, 1);
    render(<LockConfirmDialog />);
    expect(screen.getByText(/2 locked rows\./)).toBeInTheDocument();
  });

  it("uses singular grammar + 'it' pronoun for n=1 (prune op)", () => {
    seedLockConflict("prune", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(
        "1 locked singleton group would be pruned. Unlock and prune it, or keep it in the list."
      )
    ).toBeInTheDocument();
  });

  it("uses plural grammar + 'them' pronoun for n>1 (prune op)", () => {
    seedLockConflict("prune", ["/a.jpg", "/b.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(
        "2 locked singleton groups would be pruned. Unlock and prune them, or keep them in the list."
      )
    ).toBeInTheDocument();
  });

  it("renders the locked path list when open", () => {
    const paths = ["/photos/locked1.jpg", "/photos/locked2.jpg"];
    seedLockConflict("execute", paths);
    render(<LockConfirmDialog />);
    expect(screen.getByText("/photos/locked1.jpg")).toBeInTheDocument();
    expect(screen.getByText("/photos/locked2.jpg")).toBeInTheDocument();
  });

  // ---------------------------------------------------------------------------
  // #733 — op="decision" (PATCH /api/decision 409 locked_paths)
  // ---------------------------------------------------------------------------

  it("Unlock & Apply (decision) re-runs setDecisions with the ORIGINAL scope, confirming the dialog's rows by name, and the pending decision", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg"];
    seedLockConflict("decision", lockedPaths, originalPaths, "delete");
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    expect(setDecisionsMock).toHaveBeenCalledWith(originalPaths, "delete", {
      confirmedLocked: lockedPaths,
    });
    expect(executeDecisionsMock).not.toHaveBeenCalled();
    expect(removeFromListMock).not.toHaveBeenCalled();
  });

  it("Unlocked Only (decision) re-runs setDecisions with the pending decision, excluding locked paths", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = [
      "/photos/ok.jpg",
      "/photos/locked.jpg",
      "/photos/also-ok.jpg",
    ];
    seedLockConflict("decision", lockedPaths, originalPaths, "ignore");
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
    expect(setDecisionsMock).toHaveBeenCalledWith(
      ["/photos/ok.jpg", "/photos/also-ok.jpg"],
      "ignore",
      { leftForLock: lockedPaths }
    );
    expect(executeDecisionsMock).not.toHaveBeenCalled();
    expect(removeFromListMock).not.toHaveBeenCalled();
  });

  it("Unlocked Only (decision) is a no-op when every original path was locked", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    seedLockConflict("decision", lockedPaths, lockedPaths, "delete");
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
    expect(setDecisionsMock).not.toHaveBeenCalled();
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
  });

  // The question can have stayed open while something else changed the list.
  it.each([
    ["the message it would undo is another one", "undo", (s: AppStore) => {
      s.toast = { id: 8 } as never;
    }],
    ["the message it would undo has gone", "undo", (s: AppStore) => {
      s.toast = null;
    }],
    ["another list is open", "decision", (s: AppStore) => {
      s.manifest.path = "/data/other.db";
    }],
    ["another list is open", "execute", (s: AppStore) => {
      s.manifest.path = "/data/other.db";
    }],
    ["one of its files has left the list", "decision", (s: AppStore) => {
      s.manifest.groups = [];
    }],
  ] as const)("writes nothing and says so when %s (%s)", async (_why, op, change) => {
    const undoBulk = vi.fn();
    useAppStore.setState({ undoBulk } as never);
    const user = userEvent.setup();
    for (const button of [LOCK_CONFIRM_BTN_UNLOCK_APPLY, LOCK_CONFIRM_BTN_UNLOCKED_ONLY]) {
      seedLockConflict(op, ["/photos/a.jpg"], ["/photos/a.jpg", "/photos/b.jpg"], "delete");
      const { unmount } = render(<LockConfirmDialog />);
      act(() => useAppStore.setState(change));
      await user.click(screen.getByTestId(button));
      expect(useAppStore.getState().execute.lockConflict).toBeNull();
      expect(useAppStore.getState().manifest.error).toContain("not saved");
      unmount();
    }
    for (const write of [undoBulk, setDecisionsMock, executeDecisionsMock]) {
      expect(write).not.toHaveBeenCalled();
    }
  });

  it("Cancel (decision) clears lockConflict and does not call setDecisions", async () => {
    const user = userEvent.setup();
    seedLockConflict("decision", ["/photos/a.jpg"], undefined, "delete");
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL));
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(setDecisionsMock).not.toHaveBeenCalled();
  });

  it("body for op='decision' says nothing is deleted yet (DEFERRED copy, Qt #417 parity)", () => {
    seedLockConflict("decision", ["/a.jpg"], ["/a.jpg", "/b.jpg"], "delete");
    render(<LockConfirmDialog />);
    expect(screen.getByText(/nothing is deleted yet/i)).toBeInTheDocument();
  });

  it("Unlock & Apply uses the default (non-destructive) variant for op='decision', but destructive for op='execute'", () => {
    seedLockConflict("decision", ["/a.jpg"], ["/a.jpg"], "delete");
    const { unmount } = render(<LockConfirmDialog />);
    const decisionBtn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    // Daylight (issue 878): "default" variant = bg-warm (accent terracotta);
    // "destructive" = bg-danger-warm.
    expect(decisionBtn.className).toContain("bg-warm");
    expect(decisionBtn.className).not.toContain("bg-danger-warm");
    unmount();

    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const executeBtn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(executeBtn.className).toContain("bg-danger-warm");
  });

  // ---------------------------------------------------------------------------
  // op="decide-group": the decision goes to the group that was pressed, in the
  // list it was pressed in.
  // -------------------------------------------------------------------------

  describe("op='decide-group' answers", () => {
    const A = "/photos/a.jpg"; // locked, marked for delete now
    const B = "/photos/b.jpg"; // locked, not marked
    const C = "/photos/c.jpg";
    const seed = () => {
      seedGroupDecisions({ [A]: "delete", [B]: "", [C]: "" });
      seedLockConflict("decide-group", [A, B], [A, B, C], undefined, 1, "/data/scan.db");
      act(() => {
        useAppStore.setState((s) => {
          s.execute.lockConflict!.decide = {
            deletePaths: [B, C],
            lockPaths: [A],
            source: "keep-best",
          };
        });
      });
    };
    const pressed = { manifestPath: "/data/scan.db", filePaths: [A, B, C] };
    afterEach(clearGroups);

    it("Unlock & Apply sends the same decision, naming the locked rows it showed", async () => {
      const user = userEvent.setup();
      seed();
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
      expect(decideGroupMock).toHaveBeenCalledWith({
        groupNumber: 1,
        deletePaths: [B, C],
        lockPaths: [A],
        source: "keep-best",
        confirmedLocked: [A, B],
        pressed,
      });
      expect(useAppStore.getState().execute.lockConflict).toBeNull();
    });

    it("Unlocked Only leaves the locked rows exactly as they are now, and counts them", async () => {
      const user = userEvent.setup();
      seed();
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
      // A keeps its delete mark, B gets none; only C is decided.
      expect(decideGroupMock).toHaveBeenCalledWith({
        groupNumber: 1,
        deletePaths: [C, A],
        lockPaths: [],
        source: "keep-best",
        lockedLeft: 2,
        pressed,
      });
    });
  });

  it("Cancel (decide-group) clears lockConflict and decides nothing", async () => {
    const user = userEvent.setup();
    seedLockConflict("decide-group", ["/photos/a.jpg"], null, undefined, 1);
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL));
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(decideGroupMock).not.toHaveBeenCalled();
  });

  it("body for op='decide-group' says nothing is deleted yet (non-destructive queueing copy)", () => {
    seedLockConflict("decide-group", ["/a.jpg"], null, undefined, 1);
    render(<LockConfirmDialog />);
    expect(screen.getByText(/nothing is deleted yet/i)).toBeInTheDocument();
  });

  it("Unlock & Apply uses the default (non-destructive) variant for op='decide-group'", () => {
    seedLockConflict("decide-group", ["/a.jpg"], null, undefined, 1);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
  });
});

// ---------------------------------------------------------------------------
// #972 — Execute copy follows the locked rows' own decision: Skip rows leave
// the review (left on disk), Delete rows go to the Recycle Bin. A mixed set
// names both fates; an unknown row counts as Delete (never understated).
// ---------------------------------------------------------------------------

function seedGroupDecisions(decisions: Record<string, "" | "delete" | "ignore">) {
  const items = Object.entries(decisions).map(([file_path, user_decision]) => ({
    file_path,
    user_decision,
  }));
  act(() => {
    useAppStore.setState((s) => ({
      ...s,
      manifest: {
        ...s.manifest,
        groups: [{ group_number: 1, member_count: items.length, items }],
      },
    }) as never);
  });
}

function clearGroups() {
  act(() => {
    useAppStore.setState((s) => ({
      ...s,
      manifest: { ...s.manifest, groups: [] },
    }) as never);
  });
}

describe("LockConfirmDialog — Execute copy by locked-row fate (#972)", () => {
  afterEach(() => {
    clearGroups();
    clearLockConflict();
  });

  it("Skip-only: title and body say skipped / left on disk, never deleted", () => {
    seedGroupDecisions({ "/a.jpg": "ignore", "/b.jpg": "ignore" });
    seedLockConflict("execute", ["/a.jpg", "/b.jpg"]);
    render(<LockConfirmDialog />);
    expect(screen.getByText("Locked files in skip scope")).toBeInTheDocument();
    expect(
      screen.getByText(/^2 locked files are about to be skipped \(left on disk/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Recycle Bin/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/deleted/i)).not.toBeInTheDocument();
  });

  it("Skip-only, n=1: singular grammar 'is about to be skipped'", () => {
    seedGroupDecisions({ "/a.jpg": "ignore" });
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(/^1 locked file is about to be skipped/)
    ).toBeInTheDocument();
  });

  it("Delete-only keeps the original delete wording and title", () => {
    seedGroupDecisions({ "/a.jpg": "delete" });
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    expect(screen.getByText("Locked files in delete scope")).toBeInTheDocument();
    expect(
      screen.getByText(/^1 locked file is about to be deleted \(sent to the Recycle Bin\)/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/skipped/i)).not.toBeInTheDocument();
  });

  it("mixed set names both fates with their own counts", () => {
    seedGroupDecisions({ "/a.jpg": "ignore", "/b.jpg": "delete", "/c.jpg": "delete" });
    seedLockConflict("execute", ["/a.jpg", "/b.jpg", "/c.jpg"]);
    render(<LockConfirmDialog />);
    expect(screen.getByText("Locked files in delete scope")).toBeInTheDocument();
    expect(
      screen.getByText(
        /^2 locked files will be deleted \(sent to the Recycle Bin\), and 1 locked file will be skipped \(left on disk/
      )
    ).toBeInTheDocument();
  });

  it("a locked path missing from the groups counts as Delete, not Skip", () => {
    seedGroupDecisions({ "/a.jpg": "ignore" });
    seedLockConflict("execute", ["/a.jpg", "/unknown.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(
        /^1 locked file will be deleted \(sent to the Recycle Bin\), and 1 locked file will be skipped/
      )
    ).toBeInTheDocument();
  });

  it("Unlock & Apply still re-runs the original scope, naming the locked row, for Skip-only", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    seedGroupDecisions({ "/a.jpg": "ignore" });
    seedLockConflict("execute", ["/a.jpg"], ["/a.jpg", "/z.jpg"]);
    render(<LockConfirmDialog />);
    await userEvent.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/a.jpg", "/z.jpg"],
      confirmedLocked: ["/a.jpg"],
    });
  });
});

// ---------------------------------------------------------------------------
// #981 — op="restore" (POST /api/restore 409 locked_paths, the Undo of an
// immediate Skip). Restore deletes nothing, so the copy must say the rows go
// back into review and are unlocked, and the confirm is NOT destructive.
// ---------------------------------------------------------------------------

describe("LockConfirmDialog — op restore (#981)", () => {
  let restoreMock: ReturnType<typeof vi.fn>;
  let executeDecisionsMock: ReturnType<typeof vi.fn>;
  let removeFromListMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    restoreMock = vi.fn().mockResolvedValue(undefined);
    executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    removeFromListMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({
      restoreToReview: restoreMock,
      executeDecisions: executeDecisionsMock,
      removeFromList: removeFromListMock,
    } as never);
    clearLockConflict();
  });

  afterEach(() => {
    clearLockConflict();
  });

  it("states that the rows go back into review, unlocked, and nothing is deleted", () => {
    const paths = ["/photos/locked.jpg"];
    seedLockConflict("restore", paths);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText("Locked rows going back into review")
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /^1 locked file is about to go back into review and be unlocked\. Nothing is deleted: restored files stay on disk\./
      )
    ).toBeInTheDocument();
    expect(screen.queryByText(/Recycle Bin/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/about to be deleted/i)).not.toBeInTheDocument();
  });

  it("uses plural grammar for n>1", () => {
    seedLockConflict("restore", ["/a.jpg", "/b.jpg"]);
    render(<LockConfirmDialog />);
    expect(
      screen.getByText(/^2 locked files are about to go back into review/)
    ).toBeInTheDocument();
  });

  it("Unlock & Apply (restore) re-runs restoreToReview over the ORIGINAL list naming the locked rows", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg"];
    seedLockConflict("restore", lockedPaths, originalPaths);
    seedConflictExtras({ relock: ["/photos/ok.jpg"], undoId: 7 });
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    expect(restoreMock).toHaveBeenCalledWith(originalPaths, {
      confirmedLocked: lockedPaths,
      relock: ["/photos/ok.jpg"],
      undoId: 7,
    });
    expect(executeDecisionsMock).not.toHaveBeenCalled();
    expect(removeFromListMock).not.toHaveBeenCalled();
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
  });

  it("Unlocked Only (restore) restores only the unlocked subset, without force", async () => {
    const user = userEvent.setup();
    const lockedPaths = ["/photos/locked.jpg"];
    const originalPaths = ["/photos/ok.jpg", "/photos/locked.jpg", "/photos/also-ok.jpg"];
    seedLockConflict("restore", lockedPaths, originalPaths);
    seedConflictExtras({ relock: ["/photos/ok.jpg"], undoId: 7 });
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
    expect(restoreMock).toHaveBeenCalledWith(
      ["/photos/ok.jpg", "/photos/also-ok.jpg"],
      { relock: ["/photos/ok.jpg"], undoId: 7, leftForLock: lockedPaths }
    );
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  it("Cancel (restore) clears lockConflict and writes nothing", async () => {
    const user = userEvent.setup();
    seedLockConflict("restore", ["/photos/a.jpg"]);
    render(<LockConfirmDialog />);
    await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL));
    expect(useAppStore.getState().execute.lockConflict).toBeNull();
    expect(restoreMock).not.toHaveBeenCalled();
  });

  it("Unlock & Apply uses the default (non-destructive) variant for op='restore'", () => {
    seedLockConflict("restore", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
  });
});

// ---------------------------------------------------------------------------
// #984 / F5 — "Unlock & Apply" weight follows the locked files' fate. Red
// (destructive) plus the ⊗ glyph only when an execute deletes at least one
// file; every other state is the default weight with no glyph. The glyph is
// aria-hidden, so the accessible name stays "Unlock & Apply".
// ---------------------------------------------------------------------------

describe("LockConfirmDialog — Unlock & Apply weight by fate (#984, F5)", () => {
  afterEach(() => {
    clearGroups();
    clearLockConflict();
  });

  it("execute Delete-only: destructive, ⊗ glyph, delete-scope title", () => {
    seedGroupDecisions({ "/a.jpg": "delete" });
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-danger-warm");
    expect(btn.textContent).toContain("⊗");
    expect(screen.getByText("Locked files in delete scope")).toBeInTheDocument();
  });

  it("execute Skip-only: default weight, no glyph, skip-scope title", () => {
    seedGroupDecisions({ "/a.jpg": "ignore" });
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
    expect(btn.textContent).not.toContain("⊗");
    expect(screen.getByText("Locked files in skip scope")).toBeInTheDocument();
  });

  it("execute mixed (Delete + Skip): destructive with ⊗ glyph", () => {
    seedGroupDecisions({ "/a.jpg": "ignore", "/b.jpg": "delete" });
    seedLockConflict("execute", ["/a.jpg", "/b.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-danger-warm");
    expect(btn.textContent).toContain("⊗");
    expect(screen.getByText("Locked files in delete scope")).toBeInTheDocument();
  });

  it("remove: default weight, no glyph", () => {
    seedLockConflict("remove", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
    expect(btn.textContent).not.toContain("⊗");
  });

  it("prune: default weight, no glyph", () => {
    seedLockConflict("prune", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
    expect(btn.textContent).not.toContain("⊗");
  });

  it("restore: default weight, no glyph", () => {
    seedLockConflict("restore", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
    expect(btn.textContent).not.toContain("⊗");
  });

  // A7 (#999): the Undo of a Keep best whose lock was set after the toast. The
  // dialog reuses the decision wording; Unlock & Apply and Unlocked only both
  // go back to the toast's own undo, and Cancel writes nothing.
  describe("op='undo' (A7)", () => {
    let undoMock: ReturnType<typeof vi.fn>;
    let undoGroupMock: ReturnType<typeof vi.fn>;

    beforeEach(() => {
      undoMock = vi.fn().mockResolvedValue(undefined);
      undoGroupMock = vi.fn().mockResolvedValue(undefined);
      useAppStore.setState({ undoBulk: undoMock, undoGroupDecision: undoGroupMock } as never);
    });

    it("Unlock & Apply re-runs undo confirming the dialog's rows", async () => {
      const user = userEvent.setup();
      seedLockConflict("undo", ["/photos/peer.jpg"], ["/photos/keeper.jpg", "/photos/peer.jpg"]);
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
      expect(undoMock).toHaveBeenCalledWith({ confirmedLocked: ["/photos/peer.jpg"] });
      expect(useAppStore.getState().execute.lockConflict).toBeNull();
    });

    it("answers about a group decision go back to the Undo that also restores handled", async () => {
      const user = userEvent.setup();
      const seed = () => {
        seedLockConflict("undo", ["/photos/peer.jpg"]);
        act(() => {
          useAppStore.setState((s) => {
            s.execute.lockConflict!.undoesGroup = true;
          });
        });
      };
      seed();
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
      seed();
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
      expect(undoGroupMock.mock.calls).toEqual([
        [{ confirmedLocked: ["/photos/peer.jpg"] }],
        [{ excludePaths: ["/photos/peer.jpg"] }],
      ]);
      expect(undoMock).not.toHaveBeenCalled();
    });

    it("Unlocked only re-runs undo excluding the dialog's rows", async () => {
      const user = userEvent.setup();
      seedLockConflict("undo", ["/photos/peer.jpg"], ["/photos/keeper.jpg", "/photos/peer.jpg"]);
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCKED_ONLY));
      expect(undoMock).toHaveBeenCalledWith({
        excludePaths: ["/photos/peer.jpg"],
      });
      expect(useAppStore.getState().execute.lockConflict).toBeNull();
    });

    // A7 H1 (accumulation): the store lists rows earlier rounds confirmed in
    // paths, so Unlock & Apply names all of them, not just the newest round.
    it("Unlock & Apply names every row in paths, including earlier rounds' confirmed rows", async () => {
      const user = userEvent.setup();
      seedLockConflict("undo", ["/photos/peer.jpg", "/photos/c.jpg"], ["/photos/keeper.jpg", "/photos/peer.jpg", "/photos/c.jpg"]);
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
      expect(undoMock).toHaveBeenCalledWith({
        confirmedLocked: ["/photos/peer.jpg", "/photos/c.jpg"],
      });
    });

    it("Cancel clears the dialog and writes nothing", async () => {
      const user = userEvent.setup();
      seedLockConflict("undo", ["/photos/peer.jpg"]);
      render(<LockConfirmDialog />);
      await user.click(screen.getByTestId(LOCK_CONFIRM_BTN_CANCEL));
      expect(useAppStore.getState().execute.lockConflict).toBeNull();
      expect(undoMock).not.toHaveBeenCalled();
    });

    it("uses the decision wording, not the restore or execute copy", () => {
      seedLockConflict("undo", ["/photos/peer.jpg"]);
      render(<LockConfirmDialog />);
      expect(screen.getByText("Locked rows affected")).toBeInTheDocument();
      expect(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY).className).toContain("bg-warm");
    });
  });

  it("decision: default weight, no glyph", () => {
    seedLockConflict("decision", ["/a.jpg"], ["/a.jpg"], "delete");
    render(<LockConfirmDialog />);
    const btn = screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(btn.className).toContain("bg-warm");
    expect(btn.className).not.toContain("bg-danger-warm");
    expect(btn.textContent).not.toContain("⊗");
  });

  it("accessible name stays 'Unlock & Apply' with no ⊗ when destructive", () => {
    seedGroupDecisions({ "/a.jpg": "delete" });
    seedLockConflict("execute", ["/a.jpg"]);
    render(<LockConfirmDialog />);
    const byName = screen.getByRole("button", { name: "Unlock & Apply" });
    expect(byName).toBe(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    expect(byName.getAttribute("aria-label")).toBeNull();
    expect(byName.textContent).toContain("⊗");
  });
});
