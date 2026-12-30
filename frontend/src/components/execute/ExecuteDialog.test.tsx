// ExecuteDialog tests — real behaviour only, no metric-gaming padding.
//
// Covers:
//   1. Renders the dialog when executeOpen=true; absent when false.
//   2. ExecuteTree shows only decided rows (user_decision !== "").
//   3. TypeFilter "delete" hides ignore-only rows.
//   4. TypeFilter "ignore" hides delete-only rows.
//   5. AllDeleteBanner appears when an entire group is marked delete; absent otherwise.
//   6. Execute button calls store.executeDecisions().
//   7. Execute-selected scopes to the selected file path.
//   8. Execute button is disabled when no decided rows exist.
//   9. Execute-selected button is disabled when no row is selected.

import { act, render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

import {
  ExecuteDialog,
  findAllDeleteGroupIds,
  completeDeleteGroupIds,
} from "./ExecuteDialog";
import { useAppStore } from "@/store/useAppStore";
import {
  EXECUTE_DIALOG,
  EXECUTE_BTN_EXECUTE,
  EXECUTE_BTN_EXECUTE_SELECTED,
  EXECUTE_ALL_DELETE_BANNER,
  EXECUTE_HIDDEN_DESTRUCTIVE_BANNER,
  EXECUTE_ALL_DELETE_CONFIRM,
  EXECUTE_ALL_DELETE_CONFIRM_NO,
  EXECUTE_ALL_DELETE_CONFIRM_YES,
  EXECUTE_TYPE_FILTER,
  EXECUTE_TREE,
  EXECUTE_PREVIEW_IMAGE,
  EXECUTE_PREVIEW_PANE,
  EXECUTE_RESULT_MISSING,
  EXECUTE_RESULT_FAILED,
  SIMPLE_AWAY,
  SIMPLE_GONE_TICK,
  SIMPLE_NO_ROOM,
  executeAllDeleteJumpTestid,
} from "@/testids";
import type { Group } from "@/api/types";
import { postExecuteQuestion } from "@/api/client";
import type { ExecuteDrive } from "@/lib/simple/question";
import { listState } from "@/lib/listState";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  postExecuteQuestion: vi.fn(),
}));

const NOTHING: ExecuteDrive = { kind: "bin", files: 0, bytes: 0, waiting_files: 0, waiting_bytes: 0, large_files: 0, large_bytes: 0, is_known: true };
const drive = (about: Partial<ExecuteDrive>): ExecuteDrive => ({ ...NOTHING, ...about });

/** What the server says of the places where the files go. */
const answers = (drives: Record<string, ExecuteDrive>) =>
  vi.mocked(postExecuteQuestion).mockResolvedValue({ drives });

/** Press, and wait until the app has looked where the files go. */
const press = (testId: string) =>
  act(async () => {
    fireEvent.click(screen.getByTestId(testId));
  });

/** The answer is about the list as it is now, and no other. */
const agreed = () => listState(useAppStore.getState().manifest.groups);

// ---------------------------------------------------------------------------
// Test fixtures
// ---------------------------------------------------------------------------

function makeFile(
  basename: string,
  filePath: string,
  decision: "" | "delete" | "ignore",
  groupId = "1"
) {
  return {
    file_path: filePath,
    basename,
    folder: "/photos",
    action: decision === "delete" ? "delete" : "keep",
    user_decision: decision,
    is_locked: false,
    is_ref_winner: false,
    similarity: { kind: "near_dup" as const, percent: null },
    score: null,
    file_size_bytes: 1024,
    pixel_width: 800,
    pixel_height: 600,
    shot_date: null,
    creation_date: null,
    phash: null,
    hamming_distance: 0,
    thumbnail_url: `/api/image?path=${filePath}&size=128&group=${groupId}`,
  };
}

/** A group with one "delete" file and one "ignore" file. */
const MIXED_GROUP: Group = {
  group_number: 1,
  member_count: 2,
  items: [
    makeFile("ref.jpg", "/photos/ref.jpg", "delete"),
    makeFile("dup.jpg", "/photos/dup.jpg", "ignore"),
  ],
};

/** A group where every item is "delete" — triggers AllDeleteBanner. */
const ALL_DELETE_GROUP: Group = {
  group_number: 2,
  member_count: 2,
  items: [
    makeFile("a.jpg", "/photos/a.jpg", "delete", "2"),
    makeFile("b.jpg", "/photos/b.jpg", "delete", "2"),
  ],
};

/** A group with NO decided rows — should not appear in the tree. */
const UNDECIDED_GROUP: Group = {
  group_number: 3,
  member_count: 2,
  items: [
    makeFile("c.jpg", "/photos/c.jpg", ""),
    makeFile("d.jpg", "/photos/d.jpg", ""),
  ],
};

/** A group with exactly ONE decided row — pins the file_count singular case. */
const SINGLE_DECIDED_GROUP: Group = {
  group_number: 4,
  member_count: 1,
  items: [makeFile("only.jpg", "/photos/only.jpg", "delete", "4")],
};

// ---------------------------------------------------------------------------
// jsdom virtualizer fix (same as ResultTree.test.tsx)
// ---------------------------------------------------------------------------

function stubOffsetHeight(height = 3000, width = 1024) {
  const heightDesc = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "offsetHeight"
  );
  const widthDesc = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "offsetWidth"
  );
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get() {
      return height;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get() {
      return width;
    },
  });
  return () => {
    if (heightDesc) {
      Object.defineProperty(HTMLElement.prototype, "offsetHeight", heightDesc);
    }
    if (widthDesc) {
      Object.defineProperty(HTMLElement.prototype, "offsetWidth", widthDesc);
    }
  };
}

// ---------------------------------------------------------------------------
// Store seeding helpers
// ---------------------------------------------------------------------------

const pathsOf = (group: Group) => group.items.map((row) => row.file_path);

function openDialog(
  groups: Group[] = [MIXED_GROUP],
  onlyPaths: string[] | null = null
) {
  useAppStore.setState((s) => ({
    manifest: {
      ...s.manifest,
      path: "/manifests/test.db",
      groups,
    },
    execute: {
      ...s.execute,
      executeOpen: true,
      executeRunning: false,
      executeError: null,
      lockConflict: null,
      onlyPaths,
    },
  }));
}

function resetStore() {
  useAppStore.setState((s) => ({
    manifest: {
      path: null,
      groups: [],
      totalGroups: 0,
      totalFiles: 0,
      loading: false,
      error: null,
    },
    execute: {
      executeOpen: false,
      executeRunning: false,
      executeResult: null,
      executeError: null,
      lockConflict: null,
      prunePrompt: null,
      prunePending: null,
      onlyPaths: null,
    },
    preview: s.preview,
  }));
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("ExecuteDialog", () => {
  let restoreRect: (() => void) | undefined;

  beforeEach(() => {
    resetStore();
    answers({ "": drive({ files: 1, bytes: 1024 }) });
    restoreRect = stubOffsetHeight();
  });

  afterEach(() => {
    restoreRect?.();
  });

  // 1. Visibility gate
  it("renders with EXECUTE_DIALOG testid when executeOpen=true", () => {
    act(() => {
      openDialog();
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_DIALOG)).toBeInTheDocument();
  });

  // R-DIALOG-1: an interaction outside the dialog never closes it.
  it("an outside pointer-down on the overlay leaves the dialog open", async () => {
    act(() => {
      openDialog();
    });
    render(<ExecuteDialog />);
    // Radix attaches its outside-pointer listener on a timer after mount.
    await new Promise((resolve) => setTimeout(resolve, 0));
    const overlay = document.querySelector<HTMLElement>(".fixed.inset-0");
    expect(overlay).not.toBeNull();
    fireEvent.pointerDown(overlay as HTMLElement);
    expect(screen.getByTestId(EXECUTE_DIALOG)).toBeInTheDocument();
    expect(useAppStore.getState().execute.executeOpen).toBe(true);
  });

  it("does not render dialog content when executeOpen=false", () => {
    render(<ExecuteDialog />);
    expect(screen.queryByTestId(EXECUTE_DIALOG)).not.toBeInTheDocument();
  });

  // Singular/plural grammar (review finding on the web-audit-remediation
  // branch: the i18n pass had flattened "file(s)" into a fixed template, so
  // n=1 read "1 file(s)").
  it("file_count uses singular grammar for n=1 decided row", () => {
    act(() => {
      openDialog([SINGLE_DECIDED_GROUP]);
    });
    // Scoped to the toolbar count span (class "ml-auto") — ExecuteTree's
    // per-group member-count text ALSO renders "1 file"/"2 files" and would
    // collide with an unscoped getByText. Dialog content is Radix-portaled
    // to document.body, so query there rather than the render container.
    render(<ExecuteDialog />);
    const countSpan = document.querySelector("span.ml-auto");
    expect(countSpan).toHaveTextContent("1 file");
  });

  it("file_count uses plural grammar for n>1 decided rows", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    const countSpan = document.querySelector("span.ml-auto");
    expect(countSpan).toHaveTextContent("2 files");
  });

  // 2. ExecuteTree shows decided rows only
  it("renders the ExecuteTree container", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_TREE)).toBeInTheDocument();
  });

  it("shows decided rows in the tree (delete + ignore both visible on 'all')", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    // Both ref.jpg (delete) and dup.jpg (ignore) are decided.
    expect(screen.getByTestId("execute-row-1-ref.jpg")).toBeInTheDocument();
    expect(screen.getByTestId("execute-row-1-dup.jpg")).toBeInTheDocument();
  });

  it("does not show undecided rows in the tree", () => {
    act(() => {
      openDialog([UNDECIDED_GROUP]);
    });
    render(<ExecuteDialog />);
    // No decided rows → empty state message.
    expect(screen.queryByTestId("execute-row-3-c.jpg")).not.toBeInTheDocument();
    expect(screen.getByText(/no decided rows match/i)).toBeInTheDocument();
  });

  it("delete-only group produces only delete rows in tree when filter is 'all'", () => {
    act(() => {
      openDialog([ALL_DELETE_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId("execute-row-2-a.jpg")).toBeInTheDocument();
    expect(screen.getByTestId("execute-row-2-b.jpg")).toBeInTheDocument();
  });

  // 4. TypeFilter "ignore" — verify ignore rows appear (filter='all' baseline)
  it("ignore-decided row is visible on default 'all' filter", () => {
    act(() => {
      openDialog([
        {
          group_number: 10,
          member_count: 1,
          items: [makeFile("only_ignore.jpg", "/photos/only_ignore.jpg", "ignore", "10")],
        },
      ]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId("execute-row-10-only_ignore.jpg")).toBeInTheDocument();
  });

  // 5. AllDeleteBanner
  it("AllDeleteBanner is visible when a group has all members delete", () => {
    act(() => {
      openDialog([ALL_DELETE_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_BANNER)).toBeInTheDocument();
  });

  it("AllDeleteBanner is absent when no group has all members delete", () => {
    act(() => {
      openDialog([MIXED_GROUP]); // mixed group: one delete, one ignore → NOT all-delete
    });
    render(<ExecuteDialog />);
    expect(screen.queryByTestId(EXECUTE_ALL_DELETE_BANNER)).not.toBeInTheDocument();
  });

  it("AllDeleteBanner shows jump anchor for each all-delete group", () => {
    act(() => {
      openDialog([ALL_DELETE_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(
      screen.getByTestId(executeAllDeleteJumpTestid("2"))
    ).toBeInTheDocument();
  });

  // 6. Execute button calls store.executeDecisions()
  it("Execute button calls store.executeDecisions()", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({
      executeDecisions: executeDecisionsMock,
    } as never);

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    await press(EXECUTE_BTN_EXECUTE);

    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({ agreed: agreed() });
  });

  // 7. Execute-selected scopes to selected file path
  // Uses an "ignore"-decided row so the all-delete gate doesn't fire.
  it("clicking a row then Execute-selected calls executeDecisions with scopePaths", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({
      executeDecisions: executeDecisionsMock,
    } as never);

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    // Select dup.jpg (user_decision="ignore") — bypasses the all-delete gate.
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"));
    });

    await press(EXECUTE_BTN_EXECUTE_SELECTED);

    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/dup.jpg"],
    });
  });

  // 7a-i (#697). Ctrl+click builds a multi-selection; Execute-selected scopes
  // to ALL selected rows. ref (delete) + dup (ignore) is a mixed scope, so the
  // all-delete gate stays closed and executeDecisions fires directly.
  it("Ctrl+click selects multiple rows; Execute-selected scopes to all of them", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"), {
        ctrlKey: true,
      });
    });

    // Both rows are visually selected.
    expect(screen.getByTestId("execute-row-1-ref.jpg")).toHaveAttribute(
      "aria-selected",
      "true"
    );
    expect(screen.getByTestId("execute-row-1-dup.jpg")).toHaveAttribute(
      "aria-selected",
      "true"
    );

    await press(EXECUTE_BTN_EXECUTE_SELECTED);

    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/ref.jpg", "/photos/dup.jpg"],
      agreed: agreed(),
    });
  });

  // 7a-ii (#697). A PLAIN click REPLACES the selection (not additive) — the
  // invariant s51/s64 depend on: click A then plain-click B ⇒ only B selected.
  it("a plain click replaces the selection rather than adding to it", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"));
    });

    expect(screen.getByTestId("execute-row-1-ref.jpg")).toHaveAttribute(
      "aria-selected",
      "false"
    );
    expect(screen.getByTestId("execute-row-1-dup.jpg")).toHaveAttribute(
      "aria-selected",
      "true"
    );

    await press(EXECUTE_BTN_EXECUTE_SELECTED);
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/dup.jpg"],
    });
  });

  // 7a-iii (#697). Ctrl+click toggles a row back OUT of the selection.
  it("Ctrl+click toggles a row out of the selection", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"), {
        ctrlKey: true,
      });
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"), {
        ctrlKey: true,
      });
    });

    expect(screen.getByTestId("execute-row-1-dup.jpg")).toHaveAttribute(
      "aria-selected",
      "false"
    );
    expect(screen.getByTestId("execute-row-1-ref.jpg")).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  // 7b. Execute-selected on a delete-only row shows DeleteConfirmDialog gate first.
  it("Execute-selected on a delete-only row shows the delete-confirm gate", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({
      executeDecisions: executeDecisionsMock,
    } as never);

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    // Select ref.jpg (user_decision="delete") — triggers all-delete gate.
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });

    await press(EXECUTE_BTN_EXECUTE_SELECTED);

    // DeleteConfirmDialog should have appeared; executeDecisions not yet called.
    expect(
      screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM)
    ).toBeInTheDocument();
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  // 8. Execute button is disabled when no decided rows
  it("Execute button is disabled when no decided rows exist", () => {
    act(() => {
      openDialog([UNDECIDED_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE)).toBeDisabled();
  });

  // 9. Execute-selected disabled when nothing is selected
  it("Execute-selected button is disabled when no row is selected", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED)).toBeDisabled();
  });

  // 10. Preview pane is always present in the dialog
  it("preview pane is rendered", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_PREVIEW_PANE)).toBeInTheDocument();
  });

  // 11. Error message displayed when executeError is set
  it("shows error message when executeError is non-null", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
      useAppStore.setState((s) => ({
        execute: { ...s.execute, executeError: "Server unavailable" },
      }));
    });
    render(<ExecuteDialog />);
    expect(screen.getByRole("alert")).toHaveTextContent("Server unavailable");
  });

  it("says in words why nothing was deleted, not with the server's code", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
      useAppStore.setState((s) => ({
        execute: { ...s.execute, executeError: "409 Conflict: list_changed" },
      }));
    });
    render(<ExecuteDialog />);
    expect(screen.getByRole("alert")).toHaveTextContent(/^The list had changed .* nothing was deleted/);
  });

  // #742 — Files-Not-Found / Files-Failed-to-Delete split rendered from the
  // last executeResult, distinct from the whole-op executeError alert above.
  it("renders the Files Not Found section from executeResult.missing", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeResult: {
            success_paths: [],
            failed: [],
            ignored: [],
            missing: ["/photos/gone.jpg"],
            db_write_failed: [],
            log_path: null,
            groups: [],
          },
        },
      }));
    });
    render(<ExecuteDialog />);
    const section = screen.getByTestId(EXECUTE_RESULT_MISSING);
    expect(section).toHaveTextContent("/photos/gone.jpg");
    expect(screen.queryByTestId(EXECUTE_RESULT_FAILED)).not.toBeInTheDocument();
  });

  it("renders the Files Failed to Delete section with the decoded reason from executeResult.failed", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeResult: {
            success_paths: [],
            failed: [["/photos/locked.mp4", "file is in use by another process"]],
            ignored: [],
            missing: [],
            db_write_failed: [],
            log_path: null,
            groups: [],
          },
        },
      }));
    });
    render(<ExecuteDialog />);
    const section = screen.getByTestId(EXECUTE_RESULT_FAILED);
    expect(section).toHaveTextContent("/photos/locked.mp4");
    expect(section).toHaveTextContent("file is in use by another process");
    expect(screen.queryByTestId(EXECUTE_RESULT_MISSING)).not.toBeInTheDocument();
  });

  it("renders neither result section when executeResult is null", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    expect(screen.queryByTestId(EXECUTE_RESULT_MISSING)).not.toBeInTheDocument();
    expect(screen.queryByTestId(EXECUTE_RESULT_FAILED)).not.toBeInTheDocument();
  });

  // 12. Execute button disabled while executeRunning
  it("Execute button is disabled while executeRunning=true", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
      useAppStore.setState((s) => ({
        execute: { ...s.execute, executeRunning: true },
      }));
    });
    render(<ExecuteDialog />);
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE)).toBeDisabled();
  });

  // -------------------------------------------------------------------------
  // #676 / #502 — filter-scoped execute ("visible = committed") + the
  // hidden-destructive banner. The data-safety core: a non-"all" filter must
  // scope the commit to the visible rows so hidden decisions aren't executed.
  // -------------------------------------------------------------------------

  /** Open the Radix Select TypeFilter and pick the option matching `name`.
   * Uses user-event (real pointer sequence) — fireEvent.pointerDown alone
   * does not open a Radix Select in jsdom. */
  async function selectFilter(
    user: ReturnType<typeof userEvent.setup>,
    name: RegExp
  ) {
    await user.click(screen.getByTestId(EXECUTE_TYPE_FILTER));
    await user.click(await screen.findByRole("option", { name }));
  }

  it("under 'Skip only' filter, Execute scopes the commit to the visible (ignore) rows", async () => {
    const user = userEvent.setup();
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([MIXED_GROUP]); // ref.jpg=delete, dup.jpg=ignore
    });
    render(<ExecuteDialog />);

    await selectFilter(user, /skip only/i);

    // (B) hidden-destructive banner surfaces — the 1 delete row is hidden.
    expect(
      screen.getByTestId(EXECUTE_HIDDEN_DESTRUCTIVE_BANNER)
    ).toBeInTheDocument();

    // (A) Execute commits ONLY the visible ignore row — the hidden delete is
    // NOT in scope (this is the data-safety fix for #676).
    await user.click(screen.getByTestId(EXECUTE_BTN_EXECUTE));
    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/dup.jpg"],
    });
  });

  it("hidden-destructive banner is absent under 'All decided' and 'Delete only' filters", async () => {
    const user = userEvent.setup();
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    // Default 'all' — deletes are visible, nothing hidden.
    expect(
      screen.queryByTestId(EXECUTE_HIDDEN_DESTRUCTIVE_BANNER)
    ).not.toBeInTheDocument();
    await selectFilter(user, /delete only/i);
    // 'Delete only' — deletes ARE the visible subset, nothing hidden.
    expect(
      screen.queryByTestId(EXECUTE_HIDDEN_DESTRUCTIVE_BANNER)
    ).not.toBeInTheDocument();
  });

  it("under 'Delete only' filter, Execute on a mixed group fires the all-delete confirm (not yet committed)", async () => {
    const user = userEvent.setup();
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([MIXED_GROUP]); // 1 delete + 1 ignore
    });
    render(<ExecuteDialog />);
    await selectFilter(user, /delete only/i);
    await user.click(screen.getByTestId(EXECUTE_BTN_EXECUTE));
    // Visible scope = [ref.jpg] (delete) → all-delete gate fires first.
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM)).toBeInTheDocument();
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  // #502 composition rule (docs/features.md, "filter and 'Execute selected'
  // highlight intersect"): a row highlighted under "All decided" and then
  // hidden by the filter must NOT ride along on Execute selected. The bug sent
  // the raw selection, so the hidden pending delete was executed with no
  // confirm — the HiddenDestructiveBanner had just told the user it was out of
  // scope.
  it("under 'Skip only', Execute-selected does not send a highlighted delete row the filter hides", async () => {
    const user = userEvent.setup();
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([MIXED_GROUP]); // ref.jpg=delete, dup.jpg=ignore
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"), {
        ctrlKey: true,
      });
    });
    await selectFilter(user, /skip only/i);
    expect(screen.queryByTestId("execute-row-1-ref.jpg")).not.toBeInTheDocument();

    await user.click(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED));

    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/dup.jpg"],
    });
  });

  it("Execute-selected is disabled when every highlighted row is hidden by the filter", async () => {
    const user = userEvent.setup();
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED)).toBeEnabled();

    await selectFilter(user, /skip only/i);
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED)).toBeDisabled();
  });

  // The confirm gate must judge the SAME narrowed set the call will send:
  // under "Delete only" the highlighted skip row is hidden, so the visible
  // selection is one delete row → the complete-delete confirm fires, and
  // confirming commits only that row (the hidden skip row keeps its decision).
  it("under 'Delete only', Execute-selected gates and commits only the visible highlighted rows", async () => {
    const user = userEvent.setup();
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);

    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-ref.jpg"));
    });
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-1-dup.jpg"), {
        ctrlKey: true,
      });
    });
    await selectFilter(user, /delete only/i);
    await user.click(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED));

    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM)).toBeInTheDocument();
    expect(executeDecisionsMock).not.toHaveBeenCalled();

    await user.click(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES));
    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/ref.jpg"],
      agreed: agreed(),
    });
  });

  // The dialog stays mounted (App renders it unconditionally), so its local
  // highlight would survive Cancel.
  it("opens with no row selected and no preview, also when one was selected before (#966)", () => {
    act(() => {
      openDialog([MIXED_GROUP]);
    });
    render(<ExecuteDialog />);
    const row = () => screen.getByTestId("execute-row-1-ref.jpg");
    act(() => {
      fireEvent.click(row());
    });
    expect(row()).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId(EXECUTE_PREVIEW_IMAGE)).toBeInTheDocument();
    act(() => {
      useAppStore.getState().closeExecuteDialog();
    });

    act(() => {
      openDialog([MIXED_GROUP]);
    });
    expect(row()).toHaveAttribute("aria-selected", "false");
    expect(screen.queryByTestId(EXECUTE_PREVIEW_IMAGE)).not.toBeInTheDocument();
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED)).toBeDisabled();
  });

  // Reopening via "Execute (only selected)" on a
  // DIFFERENT group must not let that out-of-scope row ride along: it is not
  // in the tree, and the confirm gate sees an empty in-scope subset, so the
  // base code sent it with no prompt at all.
  it("a highlight left over from an earlier open is not sent once the dialog is scoped to other groups", () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP]); // unscoped "Execute…"
    });
    render(<ExecuteDialog />);
    act(() => {
      fireEvent.click(screen.getByTestId("execute-row-2-a.jpg"));
    });
    act(() => {
      useAppStore.getState().closeExecuteDialog();
    });

    act(() => {
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP], pathsOf(MIXED_GROUP)); // scoped to group 1
    });
    expect(screen.queryByTestId("execute-row-2-a.jpg")).not.toBeInTheDocument();
    const btn = screen.getByTestId(EXECUTE_BTN_EXECUTE_SELECTED);
    expect(btn).toBeDisabled();
    act(() => {
      fireEvent.click(btn);
    });
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  // -------------------------------------------------------------------------
  // #733 — the pre-execute blocking gate must fire whenever ANY group is
  // complete-delete, not just when the ENTIRE scope is complete-delete. A
  // mixed manifest (one complete-delete group + one group with keeps) used
  // to slip through with no blocking confirm — only the passive banner.
  // -------------------------------------------------------------------------

  it("mixed manifest: unscoped Execute blocks when ANY group is complete-delete, even though another group has keeps", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      // group 1 (MIXED_GROUP) has a keep row; group 2 (ALL_DELETE_GROUP) is
      // entirely delete. The bug: isAllDeleteScope() looked at every decided
      // row across BOTH groups, saw group 1's ignore row, and returned false.
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP]);
    });
    render(<ExecuteDialog />);

    await press(EXECUTE_BTN_EXECUTE);

    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM)).toBeInTheDocument();
    expect(executeDecisionsMock).not.toHaveBeenCalled();
  });

  // -------------------------------------------------------------------------
  // "Execute (only selected)" — group-pull scope (#430). When the dialog is
  // opened with onlyPaths set, every groups-derived view confines to
  // those files, and Execute commits ONLY the scoped groups' decided rows
  // (even under the default 'all' filter). This is the unit-level mirror of
  // the s44 layer-3 scenario.
  // -------------------------------------------------------------------------

  it("scoped dialog shows only the scoped group's rows (out-of-scope group hidden)", () => {
    act(() => {
      // Group 1 (mixed) in scope; group 2 (all-delete) out of scope.
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP], pathsOf(MIXED_GROUP));
    });
    render(<ExecuteDialog />);
    // In-scope group-1 rows present.
    expect(screen.getByTestId("execute-row-1-ref.jpg")).toBeInTheDocument();
    expect(screen.getByTestId("execute-row-1-dup.jpg")).toBeInTheDocument();
    // Out-of-scope group-2 rows absent — confinement.
    expect(screen.queryByTestId("execute-row-2-a.jpg")).not.toBeInTheDocument();
    expect(screen.queryByTestId("execute-row-2-b.jpg")).not.toBeInTheDocument();
  });

  it("scoped dialog's AllDeleteBanner reflects only the scoped groups", () => {
    act(() => {
      // The all-delete group (2) is OUT of scope, so its banner must not show;
      // the in-scope group (1) is mixed → no all-delete banner.
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP], pathsOf(MIXED_GROUP));
    });
    render(<ExecuteDialog />);
    expect(
      screen.queryByTestId(EXECUTE_ALL_DELETE_BANNER)
    ).not.toBeInTheDocument();
  });

  it("scoped Execute commits ONLY the scoped group's decided rows under the 'all' filter", async () => {
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      // Scope to the MIXED group (1). The all-delete group (2) is out of scope
      // and must neither appear in the commit nor trigger the all-delete gate.
      openDialog([MIXED_GROUP, ALL_DELETE_GROUP], pathsOf(MIXED_GROUP));
    });
    render(<ExecuteDialog />);

    await press(EXECUTE_BTN_EXECUTE);

    // No all-delete confirm (the in-scope group is mixed) → committed directly,
    // and scoped to exactly the group-1 decided paths.
    expect(
      screen.queryByTestId(EXECUTE_ALL_DELETE_CONFIRM)
    ).not.toBeInTheDocument();
    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/ref.jpg", "/photos/dup.jpg"],
      agreed: agreed(),
    });
  });

  it("scoped Execute under 'all' filter does NOT confirm when the scoped group has undecided leftovers", async () => {
    // Qt parity (#733): under the "all" filter the complete-group check runs
    // UNFILTERED over the dialog's groups, so undecided rows count AGAINST
    // "complete". Gating on decidedPaths instead would see only the delete
    // rows and false-positive the confirm on this group.
    const partialDeleteGroup: Group = {
      group_number: 4,
      member_count: 2,
      items: [
        makeFile("e.jpg", "/photos/e.jpg", "delete", "4"),
        makeFile("f.jpg", "/photos/f.jpg", "", "4"),
      ],
    };
    const executeDecisionsMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: executeDecisionsMock } as never);
    act(() => {
      openDialog([partialDeleteGroup, ALL_DELETE_GROUP], pathsOf(partialDeleteGroup));
    });
    render(<ExecuteDialog />);

    await press(EXECUTE_BTN_EXECUTE);

    expect(
      screen.queryByTestId(EXECUTE_ALL_DELETE_CONFIRM)
    ).not.toBeInTheDocument();
    expect(executeDecisionsMock).toHaveBeenCalledOnce();
    expect(executeDecisionsMock).toHaveBeenCalledWith({
      scopePaths: ["/photos/e.jpg"],
      agreed: agreed(),
    });
  });

  // -------------------------------------------------------------------------
  // Where the files go (R-EXEC-5): the same question as in the simple way.
  // -------------------------------------------------------------------------

  const execute = () => {
    const mock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ executeDecisions: mock } as never);
    return mock;
  };

  it("deletes for good only on the drives the user ticked", async () => {
    const mock = execute();
    answers({
      "C:": drive({ files: 1, bytes: 10 }),
      "D:": drive({ kind: "gone", files: 2, bytes: 20 }),
      "E:": drive({ kind: "gone", files: 1, bytes: 10 }),
    });
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    expect(mock).not.toHaveBeenCalled();
    expect(screen.queryByText(/can be restored/)).not.toBeInTheDocument();
    const ticks = screen.getAllByTestId(SIMPLE_GONE_TICK);
    expect(ticks.map((tick) => (tick as HTMLInputElement).checked)).toEqual([false, false]);

    fireEvent.click(ticks[0]);
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES)).toHaveTextContent("2 of them for good");
    await press(EXECUTE_ALL_DELETE_CONFIRM_YES);
    expect(mock.mock.calls).toEqual([[{ agreed: agreed(), forGood: ["D:"] }]]);
  });

  it("offers no tick for a drive where nothing can go, and never names it", async () => {
    const mock = execute();
    answers({
      "D:": drive({ files: 1, bytes: 10 }),
      "E:": drive({ kind: "missed", files: 3, bytes: 30 }),
      "N:": drive({ kind: "away", files: 2, bytes: 20 }),
    });
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    const [away, missed] = screen.getAllByTestId(SIMPLE_AWAY);
    expect(away).toHaveTextContent("2 files are on a drive that does not answer");
    expect(missed).toHaveTextContent("3 files are on a drive whose Recycle Bin did not take a file");
    expect(screen.queryByTestId(SIMPLE_GONE_TICK)).not.toBeInTheDocument();
    await press(EXECUTE_ALL_DELETE_CONFIRM_YES);
    expect(mock.mock.calls).toEqual([[{ agreed: agreed() }]]);
  });

  it("a tick is for one question: the next one starts without it", async () => {
    const mock = execute();
    answers({ "D:": drive({ kind: "gone", files: 1, bytes: 20 }) });
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    await press(EXECUTE_ALL_DELETE_CONFIRM_NO);
    await press(EXECUTE_BTN_EXECUTE);
    expect(screen.getByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES)).toBeDisabled();
    expect(mock).not.toHaveBeenCalled();
  });

  it("asks again when more files would be gone for good than at the tick", async () => {
    execute();
    answers({ "D:": drive({ kind: "gone", files: 1, bytes: 20 }), "N:": drive({ kind: "away", files: 2, bytes: 20 }) });
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES)).toBeEnabled();
    answers({ "D:": drive({ kind: "gone", files: 3, bytes: 40 }) });
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(screen.getByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES)).toBeDisabled();
  });

  it("says what does not fit, and looks again when the user has emptied the bin", async () => {
    execute();
    answers({ "C:": drive({ files: 1, bytes: 10, waiting_files: 3, waiting_bytes: 30 }) });
    openDialog([ALL_DELETE_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    expect(screen.getByTestId(SIMPLE_NO_ROOM)).toHaveTextContent("3 files do not fit");
    answers({ "C:": drive({ files: 4, bytes: 40 }) });
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(screen.queryByTestId(SIMPLE_NO_ROOM)).not.toBeInTheDocument();
    expect(screen.getByText(/can be restored/)).toBeInTheDocument();
  });

  it.each([
    [{ large_files: 2, large_bytes: 30 }, /^2 files are larger .* Make the bin larger/],
    [{ waiting_files: 2, waiting_bytes: 30, is_known: false }, /^Windows does not say .* 2 files.*Try again in a while/],
  ])("does not send the user to the Recycle Bin when that does not help: %j", async (stays, words) => {
    execute();
    answers({ "C:": drive({ files: 1, bytes: 10, ...stays }) });
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    expect(screen.getByTestId(SIMPLE_NO_ROOM)).toHaveTextContent(words);
    expect(screen.queryByRole("button", { name: "Open the Recycle Bin" })).not.toBeInTheDocument();
  });

  it("a whole group is asked about at once, and nothing can go before the app has looked", async () => {
    const mock = execute();
    let found!: (answer: { drives: Record<string, ExecuteDrive> }) => void;
    vi.mocked(postExecuteQuestion).mockReturnValue(new Promise((resolve) => (found = resolve)));
    openDialog([ALL_DELETE_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    expect(screen.getByTestId(EXECUTE_ALL_DELETE_CONFIRM_YES)).toBeDisabled();
    expect(screen.getByText(/Looking how much room/)).toBeInTheDocument();

    // The answer to a question that was closed starts nothing and opens nothing.
    await press(EXECUTE_ALL_DELETE_CONFIRM_NO);
    await act(async () => found({ drives: { "D:": drive({ kind: "gone", files: 2 }) } }));
    expect(screen.queryByTestId(EXECUTE_ALL_DELETE_CONFIRM)).not.toBeInTheDocument();
    expect(mock).not.toHaveBeenCalled();
  });

  it("deletes nothing when the app cannot say where the files go", async () => {
    const mock = execute();
    vi.mocked(postExecuteQuestion).mockRejectedValue(new Error("no answer"));
    openDialog([MIXED_GROUP]);
    render(<ExecuteDialog />);
    await press(EXECUTE_BTN_EXECUTE);
    expect(mock).not.toHaveBeenCalled();
    expect(screen.getByText(/no answer/)).toBeInTheDocument();
    expect(screen.getByTestId(EXECUTE_BTN_EXECUTE)).toBeEnabled();
  });

  // Pure narrowing logic (change C) — deterministic, no Select driving.
  describe("findAllDeleteGroupIds (filter-narrowed)", () => {
    const gAllDelete: Group = {
      group_number: 1,
      member_count: 2,
      items: [
        makeFile("a", "/p/a", "delete", "1"),
        makeFile("b", "/p/b", "delete", "1"),
      ],
    };
    const gMixed: Group = {
      group_number: 2,
      member_count: 2,
      items: [
        makeFile("c", "/p/c", "delete", "2"),
        makeFile("d", "/p/d", "ignore", "2"),
      ],
    };
    const gDeletePlusUndecided: Group = {
      group_number: 3,
      member_count: 2,
      items: [
        makeFile("e", "/p/e", "delete", "3"),
        makeFile("f", "/p/f", "", "3"),
      ],
    };
    const all = [gAllDelete, gMixed, gDeletePlusUndecided];

    it("filter 'all' requires every member (incl. undecided) to be delete", () => {
      expect(findAllDeleteGroupIds(all, "all")).toEqual(["1"]);
    });
    it("filter 'delete' qualifies any group holding >=1 visible delete row", () => {
      expect(findAllDeleteGroupIds(all, "delete")).toEqual(["1", "2", "3"]);
    });
    it("filter 'ignore' never qualifies a group on its (hidden) delete rows", () => {
      expect(findAllDeleteGroupIds(all, "ignore")).toEqual([]);
    });
  });

  // Pure narrowing logic for the #733 pre-execute BLOCKING gate — distinct
  // from findAllDeleteGroupIds (the passive banner), which narrows by the
  // active TypeFilter instead of an explicit scope set.
  describe("completeDeleteGroupIds (#733 pre-execute blocking gate)", () => {
    const gComplete: Group = {
      group_number: 1,
      member_count: 2,
      items: [
        makeFile("a", "/p/a", "delete", "1"),
        makeFile("b", "/p/b", "delete", "1"),
      ],
    };
    const gWithKeeps: Group = {
      group_number: 2,
      member_count: 2,
      items: [
        makeFile("c", "/p/c", "delete", "2"),
        makeFile("d", "/p/d", "ignore", "2"),
      ],
    };
    const gUndecided: Group = {
      group_number: 3,
      member_count: 2,
      items: [
        makeFile("e", "/p/e", "delete", "3"),
        makeFile("f", "/p/f", "", "3"),
      ],
    };

    it("unscoped (null): a group where every item is delete qualifies", () => {
      expect(completeDeleteGroupIds([gComplete], null)).toEqual(["1"]);
    });

    it("unscoped: a mixed manifest (one complete group + one group with keeps) returns only the complete group", () => {
      expect(completeDeleteGroupIds([gComplete, gWithKeeps], null)).toEqual([
        "1",
      ]);
    });

    it("unscoped: a group with undecided rows is NOT complete", () => {
      expect(completeDeleteGroupIds([gUndecided], null)).toEqual([]);
    });

    it("scoped: narrowing to a subset of a mixed group can make it complete IN SCOPE", () => {
      // gWithKeeps: c=delete, d=ignore. Scoping to just [c] narrows the
      // group's in-scope subset to all-delete, even though the group overall
      // (including the out-of-scope d=ignore row) is mixed.
      expect(completeDeleteGroupIds([gWithKeeps], ["/p/c"])).toEqual(["2"]);
    });

    it("scoped: an empty in-scope subset never qualifies", () => {
      expect(
        completeDeleteGroupIds([gComplete], ["/p/does-not-exist"])
      ).toEqual([]);
    });

    it("result IDs are sorted numerically", () => {
      const g10: Group = {
        group_number: 10,
        member_count: 1,
        items: [makeFile("x", "/p/x", "delete", "10")],
      };
      const g2: Group = {
        group_number: 2,
        member_count: 1,
        items: [makeFile("y", "/p/y", "delete", "2")],
      };
      expect(completeDeleteGroupIds([g10, g2], null)).toEqual(["2", "10"]);
    });
  });
});
