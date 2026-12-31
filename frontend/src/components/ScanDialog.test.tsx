// ScanDialog tests — real behaviour only, no metric-gaming padding.
//
// Covers:
//   1. Dialog renders with the correct testid when open.
//   2. Add-source button appends a source row.
//   3. Start button is disabled when fields are empty; enabled when filled.
//   4. Filling fields + clicking Start calls store.startScan with correct payload.
//   5. While scan.status === "running" the running-state UI (progress bar,
//      status text, log area, cancel button) is visible and Start button is gone.
//   6. Cancel button calls store.cancelScan.

import { render, screen, act, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";

import { useAppStore } from "@/store/useAppStore";
import { useI18nStore } from "@/i18n/useI18nStore";
import { getSettings, patchSettings } from "@/api/client";
import { ScanDialog } from "./ScanDialog";

// ScanDialog now loads persisted sources/output from GET /api/settings on open
// and persists them via PATCH on Start Scan (#678-E / s23a/s23b). Mock just
// those two client fns (spread the rest so the store's other client imports
// stay real); default to "no persisted sources" so the existing tests behave
// exactly as before (the `loaded.length > 0` guard skips any async setState).
vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    getSettings: vi.fn().mockResolvedValue({}),
    patchSettings: vi.fn().mockResolvedValue({ updated: 0 }),
  };
});

const mockGetSettings = vi.mocked(getSettings);
const mockPatchSettings = vi.mocked(patchSettings);
import {
  SCAN_ADD_SOURCE,
  SCAN_AUTO_SELECT,
  SCAN_AUTOTUNE,
  SCAN_READ_EVERY_FILE,
  SCAN_BURST_GROUPING_CONTENT,
  SCAN_AGGRESSIVE_DELETE,
  SCAN_CONFIRM_BELOW,
  SCAN_CLOUD_ANALYSIS_OPT_IN,
  SCAN_RULE_B3,
  SCAN_RULE_B6,
  SCAN_RULE_B8,
  SCAN_RULES,
  SCAN_CANCEL_BUTTON,
  SCAN_COLOR_THRESHOLD,
  SCAN_DHASH_PARITY_NOTE,
  SCAN_DHASH_THRESHOLD,
  SCAN_DIALOG,
  SCAN_EMPTY_MESSAGE,
  SCAN_OUTPUT_PATH,
  SCAN_PHASH_PARITY_NOTE,
  SCAN_PHASH_THRESHOLD,
  SCAN_PROGRESS_BAR,
  SCAN_PROGRESS_LOG,
  SCAN_RESCAN_CONFIRM_CANCEL,
  SCAN_RESCAN_CONFIRM_DIALOG,
  SCAN_RESCAN_CONFIRM_DISCARD,
  SCAN_START_BUTTON,
  SCAN_STATUS_TEXT,
  scanSourceLabelTestid,
  scanSourcePathTestid,
  scanSourceRecursiveTestid,
} from "@/testids";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function renderDialog(open = true) {
  const onOpenChange = vi.fn();
  const result = render(
    <ScanDialog open={open} onOpenChange={onOpenChange} />
  );
  return { ...result, onOpenChange };
}

/** Seed the Zustand store's scan slice directly. */
function seedScanState(patch: Partial<ReturnType<typeof useAppStore.getState>["scan"]>) {
  useAppStore.setState((s) => ({
    scan: { ...s.scan, ...patch },
  }));
}

/**
 * Seed the loaded manifest with rows carrying the given decisions, so the
 * rescan-confirm gate (Qt s27 / #142) has pending decisions to discard. Only
 * `user_decision` is read by the gate selector; the rest of FileRow is filled
 * with throwaway values and cast.
 */
function seedManifestDecisions(decisions: Array<"" | "delete" | "ignore">) {
  const items = decisions.map((d, i) => ({
    file_path: `C:/p/file${i}.jpg`,
    basename: `file${i}.jpg`,
    user_decision: d,
  }));
  useAppStore.setState((s) => ({
    manifest: {
      ...s.manifest,
      groups: [{ group_number: 1, member_count: items.length, items }],
    },
  }) as never);
}

/** Fill the source label/path + output so the Start button is enabled. */
async function fillStartFields(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByRole("textbox", { name: /source label/i }), "Pics");
  await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
  await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("ScanDialog", () => {
  beforeEach(() => {
    // Default: no persisted sources (existing tests see the blank-row dialog).
    // GET always returns the allowlisted keys (null when unset); sources.* are
    // optional and omitted here so the `loaded.length > 0` guard skips override.
    mockGetSettings.mockReset().mockResolvedValue({
      "sorting.defaults": null,
      "ui.prune_singletons": null,
      "ui.scan_dialog.autotune_read_knee": null,
    });
    mockPatchSettings.mockReset().mockResolvedValue({ updated: 0 } as never);
    // Reset store to idle before each test.
    useAppStore.setState((s) => ({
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
      // Clear any pending decisions seeded by the rescan-gate tests so the
      // default-path tests (no gate) start clean regardless of test order.
      manifest: { ...s.manifest, groups: [] },
      settings: s.settings,
    }));
    // Every test starts English with an empty catalog; the copy tests below
    // seed a zh_TW catalog explicitly.
    useI18nStore.setState({ locale: "en", catalog: {} });
  });

  it("renders the dialog with the SCAN_DIALOG testid when open", () => {
    renderDialog(true);
    expect(screen.getByTestId(SCAN_DIALOG)).toBeInTheDocument();
  });

  it("does not render the dialog content when closed", () => {
    renderDialog(false);
    expect(screen.queryByTestId(SCAN_DIALOG)).not.toBeInTheDocument();
  });

  it("renders one source row and an add-source button on first open", () => {
    renderDialog();
    // There should be exactly one label input and one path input by default.
    const labelInputs = screen.getAllByRole("textbox", { name: /source label/i });
    expect(labelInputs).toHaveLength(1);
    expect(screen.getByTestId(SCAN_ADD_SOURCE)).toBeInTheDocument();
  });

  it("adds a source row when Add source is clicked", async () => {
    const user = userEvent.setup();
    renderDialog();
    const addBtn = screen.getByTestId(SCAN_ADD_SOURCE);
    await user.click(addBtn);
    const labelInputs = screen.getAllByRole("textbox", { name: /source label/i });
    expect(labelInputs).toHaveLength(2);
  });

  it("Start button is disabled when source fields are empty", () => {
    renderDialog();
    expect(screen.getByTestId(SCAN_START_BUTTON)).toBeDisabled();
  });

  it("Start button is enabled when label, path, and output are filled", async () => {
    const user = userEvent.setup();
    renderDialog();
    const labelInput = screen.getByRole("textbox", { name: /source label/i });
    const pathInput = screen.getByRole("textbox", { name: /source path/i });
    const outputInput = screen.getByTestId(SCAN_OUTPUT_PATH);

    await user.type(labelInput, "Photos");
    await user.type(pathInput, "C:/photos");
    await user.type(outputInput, "C:/scan.db");

    expect(screen.getByTestId(SCAN_START_BUTTON)).not.toBeDisabled();
  });

  it("calls store.startScan with correct payload when Start is clicked", async () => {
    const user = userEvent.setup();

    // Spy on the store action — replace with a no-op so we don't hit real API.
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "MyPhotos");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");

    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(startScanMock).toHaveBeenCalledOnce();
    const [req] = startScanMock.mock.calls[0] as [{ sources: Record<string, string>; output_path: string; recursive_map: Record<string, boolean> }];
    expect(req.sources).toEqual({ MyPhotos: "D:/pics" });
    expect(req.output_path).toBe("D:/out.db");
    // #896 — the Recursive box was never touched, so subfolders are included
    // (Qt default); unticked, a folder of subfolders scanned 0 files.
    expect(req.recursive_map).toEqual({ MyPhotos: true });
  });

  it("a new source row includes subfolders by default (#896)", async () => {
    const user = userEvent.setup();
    renderDialog();

    const first = screen.getAllByRole("checkbox", { name: /recursive/i });
    expect(first).toHaveLength(1);
    expect(first[0]).toBeChecked();

    await user.click(screen.getByTestId(SCAN_ADD_SOURCE));
    const both = screen.getAllByRole("checkbox", { name: /recursive/i });
    expect(both).toHaveLength(2);
    expect(both[1]).toBeChecked();
  });

  it("shows running-state UI when scan.status is running", () => {
    // Seed running state before render so the component sees it immediately.
    act(() => {
      seedScanState({
        status: "running",
        stageName: "HASH",
        completed: 10,
        total: 100,
        log: ["Starting scan…", "Hashing files…"],
      });
    });

    renderDialog();

    expect(screen.getByTestId(SCAN_PROGRESS_BAR)).toBeInTheDocument();
    // #740 — the status text now shows the LOCALIZED stage label, not the
    // raw SSE stage id "HASH" (the catalog is empty in tests, so this is
    // the English fallback wired in lib/scanProgress.ts, matching the
    // desktop scan_dialog.stage_hash wording).
    expect(screen.getByTestId(SCAN_STATUS_TEXT)).toHaveTextContent("Hashing files");
    expect(screen.getByTestId(SCAN_PROGRESS_LOG)).toBeInTheDocument();
    expect(screen.getByTestId(SCAN_CANCEL_BUTTON)).toBeInTheDocument();
    // Start button should not be present while running.
    expect(screen.queryByTestId(SCAN_START_BUTTON)).not.toBeInTheDocument();
  });

  it("log area shows all log lines while running", () => {
    act(() => {
      seedScanState({
        status: "running",
        stageName: "WALK",
        completed: 5,
        total: 0,
        log: ["Line 1", "Line 2", "Line 3"],
      });
    });

    renderDialog();
    const log = screen.getByTestId(SCAN_PROGRESS_LOG);
    expect(log).toHaveTextContent("Line 1");
    expect(log).toHaveTextContent("Line 2");
    expect(log).toHaveTextContent("Line 3");
  });

  it("indeterminate bar shows file count when total is 0", () => {
    act(() => {
      seedScanState({
        status: "running",
        stageName: "WALK",
        completed: 42,
        total: 0,
        log: [],
      });
    });

    renderDialog();
    // The "42 files found" text appears inside the progress bar container.
    expect(screen.getByTestId(SCAN_PROGRESS_BAR)).toHaveTextContent("42 files found");
  });

  it("calls store.cancelScan when Cancel is clicked", async () => {
    const user = userEvent.setup();
    const cancelMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ cancelScan: cancelMock } as never);

    act(() => {
      seedScanState({ status: "running", stageName: "HASH", completed: 0, total: 0, log: [] });
    });

    renderDialog();
    await user.click(screen.getByTestId(SCAN_CANCEL_BUTTON));
    expect(cancelMock).toHaveBeenCalledOnce();
  });

  it("shows error message when scan status is failed", () => {
    act(() => {
      seedScanState({ status: "failed", error: "Connection refused" });
    });

    renderDialog();
    expect(screen.getByRole("alert")).toHaveTextContent("Connection refused");
  });

  it("stays open after completed_empty with the no-files message and Start enabled (#896)", async () => {
    // Qt `_on_completed_empty` parity: an empty scan leaves the dialog open with
    // "No media files found" in view and Start Scan re-enabled, so the user can
    // fix the sources and retry. The web dialog used to close here, leaving the
    // status bar at "Ready" and nothing on screen to say the scan found nothing.
    const user = userEvent.setup();
    const resetScanMock = vi.fn();
    useAppStore.setState({ resetScan: resetScanMock } as never);

    const { onOpenChange } = renderDialog();
    await fillStartFields(user);

    act(() => {
      // The store state left by the completed_empty SSE handler:
      // status = "finished", outputPath still null.
      seedScanState({ status: "finished", outputPath: null });
    });

    expect(onOpenChange).not.toHaveBeenCalled();
    expect(resetScanMock).not.toHaveBeenCalled();
    expect(screen.getByTestId(SCAN_DIALOG)).toBeInTheDocument();
    expect(screen.getByTestId(SCAN_EMPTY_MESSAGE)).toHaveTextContent(
      "No media files found — nothing to scan."
    );
    expect(screen.getByTestId(SCAN_START_BUTTON)).not.toBeDisabled();
  });

  it("closing the dialog after an empty result resets the scan (#896, #661 Bug 2)", async () => {
    // The empty result is not reset while it is on screen; closing the dialog
    // must reset it, or the idle-gated settings load never re-arms and the next
    // open shows the stale no-files message.
    const user = userEvent.setup();
    const resetScanMock = vi.fn();
    useAppStore.setState({ resetScan: resetScanMock } as never);

    const { onOpenChange } = renderDialog();
    act(() => {
      seedScanState({ status: "finished", outputPath: null });
    });
    expect(onOpenChange).not.toHaveBeenCalled();

    await user.keyboard("{Escape}");

    expect(resetScanMock).toHaveBeenCalledOnce();
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("auto-closes dialog and loads manifest when scan finishes with an output path", () => {
    // Complementary case: finished with real output_path must also close + loadManifest.
    // Auto-select defaults OFF, so the post-scan load opts out of keeper selection.
    const loadManifestMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ loadManifest: loadManifestMock } as never);

    const { onOpenChange } = renderDialog();

    act(() => {
      seedScanState({ status: "finished", outputPath: "C:/scan.db" });
    });

    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(loadManifestMock).toHaveBeenCalledWith("C:/scan.db", {
      selectKeepers: false,
    });
  });

  it("calls resetScan after a finished transition (#661 Bug 2)", () => {
    // Without resetScan, scan.status stays "finished" forever, so the
    // idle-gated load-from-settings effect never re-arms and reopening the
    // dialog shows stale sources.
    const resetScanMock = vi.fn();
    useAppStore.setState({ resetScan: resetScanMock } as never);

    const { onOpenChange } = renderDialog();

    act(() => {
      seedScanState({ status: "finished", outputPath: "C:/scan.db" });
    });

    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(resetScanMock).toHaveBeenCalledOnce();
  });

  it("calls resetScan after a cancelled transition (#661 Bug 2)", () => {
    const resetScanMock = vi.fn();
    useAppStore.setState({ resetScan: resetScanMock } as never);

    const { onOpenChange } = renderDialog();

    act(() => {
      seedScanState({ status: "cancelled" });
    });

    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(resetScanMock).toHaveBeenCalledOnce();
  });

  it("passes selectKeepers:true to loadManifest when auto-select is enabled (#692)", () => {
    // When the user turned on "Auto select after scan", the post-scan load must
    // select + scroll to the auto-selected keepers (Qt #239 parity). The flag is
    // read at the scan-finish call site from the (frozen) checkbox state.
    const loadManifestMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ loadManifest: loadManifestMock } as never);

    renderDialog();

    // Turn the checkbox on (it lives in the always-mounted <details> section).
    act(() => {
      fireEvent.click(screen.getByTestId(SCAN_AUTO_SELECT));
    });

    act(() => {
      seedScanState({ status: "finished", outputPath: "C:/scan.db" });
    });

    expect(loadManifestMock).toHaveBeenCalledWith("C:/scan.db", {
      selectKeepers: true,
    });
  });

  // -------------------------------------------------------------------------
  // Source persistence (#678-E / s23a/s23b)
  // -------------------------------------------------------------------------

  it("loads persisted sources and output from settings on open", async () => {
    mockGetSettings.mockResolvedValue({
      "sources.list": [
        { path: "C:/photos/alpha", recursive: true },
        { path: "C:/photos/beta", recursive: false },
      ],
      "sources.output": "C:/out/scan.db",
    } as never);

    renderDialog();

    // Both persisted rows load in (labels derived from basename), replacing the
    // initial blank row; the output field shows the persisted path.
    expect(await screen.findByDisplayValue("C:/photos/alpha")).toBeInTheDocument();
    expect(screen.getByDisplayValue("C:/photos/beta")).toBeInTheDocument();
    expect(screen.getByDisplayValue("alpha")).toBeInTheDocument();
    expect(screen.getByDisplayValue("beta")).toBeInTheDocument();
    expect(screen.getByTestId(SCAN_OUTPUT_PATH)).toHaveValue("C:/out/scan.db");
    // The first persisted row's recursive flag round-trips (checked).
    const recursiveBoxes = screen.getAllByRole("checkbox", { name: /recursive/i });
    expect(recursiveBoxes[0]).toBeChecked();
    expect(recursiveBoxes[1]).not.toBeChecked();
  });

  it("loads a persisted source with no recursive flag as recursive (#896)", async () => {
    // Qt's resolve_source_entries defaults a missing flag to True; an explicit
    // persisted false (the user unticked the box) must still load unticked.
    mockGetSettings.mockResolvedValue({
      "sources.list": [
        { path: "C:/photos/legacy" },
        { path: "C:/photos/flat", recursive: false },
      ],
    } as never);

    renderDialog();

    expect(await screen.findByDisplayValue("C:/photos/legacy")).toBeInTheDocument();
    // By index testid: rows render sorted by path, so DOM order is not idx.
    expect(screen.getByTestId(scanSourceRecursiveTestid(0))).toBeChecked();
    expect(screen.getByTestId(scanSourceRecursiveTestid(1))).not.toBeChecked();
  });

  it("persists sources and output via patchSettings when Start is clicked", async () => {
    const user = userEvent.setup();
    useAppStore.setState({ startScan: vi.fn().mockResolvedValue(undefined) } as never);

    renderDialog();
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "Pics");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");

    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(mockPatchSettings).toHaveBeenCalledWith({
      "sources.list": [{ path: "D:/pics", recursive: true }],
      "sources.output": "D:/out.db",
      // #743: the auto-tune preference persists (default ON here).
      "ui.scan_dialog.autotune_read_knee": true,
    });
  });

  it("loads the persisted auto-tune-read-knee preference on open (#743)", async () => {
    // Persisted OFF should override the ON default when the dialog opens.
    mockGetSettings.mockResolvedValueOnce({
      "sources.list": [],
      "sources.output": "",
      "ui.scan_dialog.autotune_read_knee": false,
    } as never);

    renderDialog();

    const knee = await screen.findByTestId(SCAN_AUTOTUNE);
    await waitFor(() => expect(knee).not.toBeChecked());
  });

  it("reads only what changed, unless the user asks for every file, and only for this scan", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    const every = await screen.findByTestId(SCAN_READ_EVERY_FILE);
    expect(every).not.toBeChecked();
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "MyPhotos");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
    await user.click(screen.getByTestId(SCAN_START_BUTTON));
    await user.click(every);
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    const sent = startScanMock.mock.calls.map(([req]) => (req as { read_every_file: boolean }).read_every_file);
    expect(sent).toEqual([false, true]);
    expect(JSON.stringify(mockPatchSettings.mock.calls)).not.toContain("read_every");
  });

  it("confirm-below loads the saved value and sends it on Start", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValueOnce({
      "sources.list": [],
      "sources.output": "",
      "scan.auto_select.confirm_below": "medium",
    } as never);
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    const select = await screen.findByTestId(SCAN_CONFIRM_BELOW);
    await waitFor(() => expect(select).toHaveValue("medium"));
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "MyPhotos");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    const [req] = startScanMock.mock.calls[0] as [{ auto_select_confirm_below: string }];
    expect(req.auto_select_confirm_below).toBe("medium");
  });

  it("burst grouping loads the saved value and sends it on Start", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValueOnce({
      "sources.list": [],
      "sources.output": "",
      "scan.burst_grouping": "content",
    } as never);
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    const radio = await screen.findByTestId(SCAN_BURST_GROUPING_CONTENT);
    await waitFor(() => expect(radio).toBeChecked());
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "MyPhotos");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    const [req] = startScanMock.mock.calls[0] as [{ burst_grouping: string }];
    expect(req.burst_grouping).toBe("content");
  });

  it("confirm-below change is persisted", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);
    renderDialog();
    const select = await screen.findByTestId(SCAN_CONFIRM_BELOW);

    await user.selectOptions(select, "medium");

    expect(mockPatchSettings).toHaveBeenCalledWith({
      "scan.auto_select.confirm_below": "medium",
    });
  });

  it("confirm-below defaults to high when unset", async () => {
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);
    renderDialog();

    const select = await screen.findByTestId(SCAN_CONFIRM_BELOW);
    await waitFor(() => expect(select).toHaveValue("high"));
  });

  it("rules block shows the defaults when unset", async () => {
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);
    renderDialog();

    await screen.findByTestId(SCAN_RULES);
    for (const testid of [SCAN_RULE_B3, SCAN_RULE_B6, SCAN_RULE_B8]) {
      await waitFor(() =>
        expect(screen.getByTestId(testid)).toHaveAttribute("data-state", "checked")
      );
    }
  });

  it("rules load the saved values and are sent on Start", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValueOnce({
      "sources.list": [],
      "sources.output": "",
      "scan.auto_select.rules": { B8: false },
    } as never);
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    const b8 = await screen.findByTestId(SCAN_RULE_B8);
    await waitFor(() => expect(b8).toHaveAttribute("data-state", "unchecked"));
    await user.type(screen.getByRole("textbox", { name: /source label/i }), "MyPhotos");
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/pics");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    const [req] = startScanMock.mock.calls[0] as [{ auto_select_rules: Record<string, boolean> }];
    expect(req.auto_select_rules).toEqual({
      B3: true, B4: true, B5: true, B6: true, B7: false, B8: false,
    });
  });

  it("a rule change is persisted with all six ids", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);
    renderDialog();
    const b8 = await screen.findByTestId(SCAN_RULE_B8);

    await user.click(b8);

    expect(mockPatchSettings).toHaveBeenCalledWith({
      "scan.auto_select.rules": { B3: true, B4: true, B5: true, B6: true, B7: false, B8: false },
    });
  });

  it("a late settings load does not overwrite a rule the user already changed", async () => {
    const user = userEvent.setup();
    let resolveSettings: (value: unknown) => void = () => undefined;
    mockGetSettings.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSettings = resolve;
      }) as never
    );
    renderDialog();
    const b8 = await screen.findByTestId(SCAN_RULE_B8);

    await user.click(b8); // user turns B8 off before the settings arrive
    resolveSettings({
      "sources.list": [],
      "sources.output": "",
      "scan.auto_select.rules": { B3: false, B8: true },
    });

    await waitFor(() => expect(mockGetSettings).toHaveBeenCalled());
    expect(b8).toHaveAttribute("data-state", "unchecked");
    expect(screen.getByTestId(SCAN_RULE_B3)).toHaveAttribute("data-state", "checked");
  });

  it("decision rules read muted while aggressive delete is off", async () => {
    const user = userEvent.setup();
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);
    renderDialog();
    await screen.findByTestId(SCAN_RULES);
    const b3Label = screen.getByText("Copies of the same picture: mark the extra copies for delete");
    expect(b3Label).toHaveClass("text-ink-muted");

    await user.click(screen.getByTestId(SCAN_AUTO_SELECT));
    await user.click(screen.getByTestId(SCAN_AGGRESSIVE_DELETE));

    expect(b3Label).toHaveClass("text-ink");
    expect(b3Label).not.toHaveClass("text-ink-muted");
  });

  it("cloud analysis opt-in renders unchecked by default and PATCHes the key on change", async () => {
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
    } as never);

    renderDialog();

    const optIn = await screen.findByTestId(SCAN_CLOUD_ANALYSIS_OPT_IN);
    expect(optIn).not.toBeChecked();

    const user = userEvent.setup();
    await user.click(optIn);
    expect(optIn).toBeChecked();
    expect(mockPatchSettings).toHaveBeenLastCalledWith({
      "scan.cloud_analysis_opt_in": true,
    });

    await user.click(optIn);
    expect(optIn).not.toBeChecked();
    expect(mockPatchSettings).toHaveBeenLastCalledWith({
      "scan.cloud_analysis_opt_in": false,
    });
  });

  it("a late settings load does not untick a cloud opt-in the user already ticked", async () => {
    // The settings GET is held open; the user ticks the box first (PATCH true
    // is stored), then the stale GET resolves with false. The click must win.
    let resolveSettings!: (value: unknown) => void;
    const pending = new Promise((resolve) => {
      resolveSettings = resolve;
    });
    mockGetSettings.mockReturnValue(pending as never);

    renderDialog();

    const optIn = await screen.findByTestId(SCAN_CLOUD_ANALYSIS_OPT_IN);
    expect(optIn).not.toBeChecked();

    const user = userEvent.setup();
    await user.click(optIn);
    expect(optIn).toBeChecked();
    expect(mockPatchSettings).toHaveBeenLastCalledWith({
      "scan.cloud_analysis_opt_in": true,
    });

    await act(async () => {
      resolveSettings({
        "sources.list": [],
        "sources.output": "",
        "scan.cloud_analysis_opt_in": false,
      });
    });
    expect(optIn).toBeChecked();
  });

  it("loads a persisted cloud analysis opt-in of true as checked", async () => {
    mockGetSettings.mockResolvedValue({
      "sources.list": [],
      "sources.output": "",
      "scan.cloud_analysis_opt_in": true,
    } as never);

    renderDialog();

    const optIn = await screen.findByTestId(SCAN_CLOUD_ANALYSIS_OPT_IN);
    await waitFor(() => expect(optIn).toBeChecked());
  });

  it("does not clobber user-typed input when a non-empty settings load resolves late", async () => {
    // Race-safety by design: if the user (or a test driver) starts editing the
    // pristine blank row before the async settings load resolves, the load must
    // NOT overwrite their input. This is the s03-reopen interleaving (a dialog
    // reopened after a Start Scan persisted a prior source list) — the load
    // fills only a still-pristine dialog.
    let resolveSettings!: (v: unknown) => void;
    mockGetSettings.mockReturnValue(
      new Promise((r) => {
        resolveSettings = r;
      }) as never
    );
    const user = userEvent.setup();
    useAppStore.setState({ startScan: vi.fn().mockResolvedValue(undefined) } as never);

    renderDialog();
    // User edits the pristine row BEFORE the settings load resolves.
    await user.type(screen.getByRole("textbox", { name: /source path/i }), "D:/mine");
    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/mine.db");

    // The (late) load resolves with DIFFERENT persisted values.
    await act(async () => {
      resolveSettings({
        "sources.list": [{ path: "C:/stale", recursive: true }],
        "sources.output": "C:/stale.db",
      });
    });

    // The user's in-progress input survives — the load filled nothing.
    expect(screen.getByRole("textbox", { name: /source path/i })).toHaveValue("D:/mine");
    expect(screen.getByTestId(SCAN_OUTPUT_PATH)).toHaveValue("D:/mine.db");
  });

  it("falls back to a single blank row when persisted sources are malformed", async () => {
    // Malformed settings.json (hand-edited / partial write) must not crash the
    // dialog or render broken rows — mirrors the Qt _load_from_settings guard.
    mockGetSettings.mockResolvedValue({
      "sources.list": [{ recursive: true }, "nope", null, { path: "" }],
    } as never);

    renderDialog();

    // No valid entries → the initial blank row remains, nothing extra rendered.
    await waitFor(() => {
      const labels = screen.getAllByRole("textbox", { name: /source label/i });
      expect(labels).toHaveLength(1);
    });
    expect(screen.getByRole("textbox", { name: /source label/i })).toHaveValue("");
  });

  // -------------------------------------------------------------------------
  // Re-scan confirmation gate (Qt s27 / #142)
  // -------------------------------------------------------------------------

  it("opens the rescan-confirm gate instead of scanning when decisions are pending", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);
    seedManifestDecisions(["delete"]);

    renderDialog();
    await fillStartFields(user);
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    // The confirm appears; the scan has NOT started.
    expect(screen.getByTestId(SCAN_RESCAN_CONFIRM_DIALOG)).toBeInTheDocument();
    expect(startScanMock).not.toHaveBeenCalled();
    // Body carries the pluralized count so the user (and QA) can see how many
    // decisions would be discarded.
    expect(screen.getByTestId(SCAN_RESCAN_CONFIRM_DIALOG)).toHaveTextContent(
      "1 pending decision"
    );
  });

  it("proceeds with the scan when the gate's Discard & Rescan is clicked", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);
    seedManifestDecisions(["delete", "ignore"]);

    renderDialog();
    await fillStartFields(user);
    await user.click(screen.getByTestId(SCAN_START_BUTTON));
    // Plural body for two pending decisions.
    expect(screen.getByTestId(SCAN_RESCAN_CONFIRM_DIALOG)).toHaveTextContent(
      "2 pending decisions"
    );

    await user.click(screen.getByTestId(SCAN_RESCAN_CONFIRM_DISCARD));

    expect(startScanMock).toHaveBeenCalledOnce();
  });

  it("does not scan and keeps the dialog open when the gate is cancelled", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);
    seedManifestDecisions(["delete"]);

    renderDialog();
    await fillStartFields(user);
    await user.click(screen.getByTestId(SCAN_START_BUTTON));
    await user.click(screen.getByTestId(SCAN_RESCAN_CONFIRM_CANCEL));

    expect(startScanMock).not.toHaveBeenCalled();
    // The scan dialog stays open (true Qt parity — the nested-modal guard keeps
    // it from closing on the confirm's dismiss).
    expect(screen.getByTestId(SCAN_DIALOG)).toBeInTheDocument();
    expect(screen.queryByTestId(SCAN_RESCAN_CONFIRM_DIALOG)).not.toBeInTheDocument();
  });

  // -------------------------------------------------------------------------
  // Grouping-sensitivity thresholds (#736) — number inputs, per-scan only
  // -------------------------------------------------------------------------

  it("renders the three grouping-sensitivity threshold inputs with correct defaults/min/max", () => {
    renderDialog();

    const phash = screen.getByTestId(SCAN_PHASH_THRESHOLD);
    const dhash = screen.getByTestId(SCAN_DHASH_THRESHOLD);
    const meanColor = screen.getByTestId(SCAN_COLOR_THRESHOLD);

    // #823: the two near-duplicate hashes floor at 2, not 1. The mean-colour
    // gate is a different predicate and keeps its own 0–100 range.
    expect(phash).toHaveValue(10);
    expect(phash).toHaveAttribute("type", "number");
    expect(phash).toHaveAttribute("min", "2");
    expect(phash).toHaveAttribute("max", "20");

    expect(dhash).toHaveValue(10);
    expect(dhash).toHaveAttribute("min", "2");
    expect(dhash).toHaveAttribute("max", "20");

    expect(meanColor).toHaveValue(30);
    expect(meanColor).toHaveAttribute("min", "0");
    expect(meanColor).toHaveAttribute("max", "100");
  });

  // -------------------------------------------------------------------------
  // Near-duplicate threshold floor (#823)
  // -------------------------------------------------------------------------
  //
  // `classify` groups on `0 < distance <= threshold`, and photographic pHashes
  // always carry exactly 32 of their 64 bits, so every pairwise distance is
  // even. A threshold of 1 admitted nothing at all — the "strictest" end of the
  // control switched near-duplicate detection off. These three pin the floor at
  // the browser hint, at the wire, and in the copy that explains why.

  it("clamps a below-floor pHash/dHash threshold up to 2 in the scan request (#823)", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    await fillStartFields(user);

    await user.clear(screen.getByTestId(SCAN_PHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_PHASH_THRESHOLD), "1");
    await user.clear(screen.getByTestId(SCAN_DHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_DHASH_THRESHOLD), "1");

    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(startScanMock).toHaveBeenCalledOnce();
    const [req] = startScanMock.mock.calls[0] as [
      { threshold: number; dhash_threshold: number },
    ];
    // The `min` attribute is only a browser hint — typing past it is allowed,
    // and pre-#823 a typed 1 went straight onto the wire. The authoritative
    // guard is clampThresholdInput at request-build time.
    expect(req.threshold).toBe(2);
    expect(req.dhash_threshold).toBe(2);
  });

  it("snaps a below-floor hash threshold to 2 in the FIELD on blur (#823)", async () => {
    const user = userEvent.setup();
    renderDialog();

    // `min` only makes the browser set rangeUnderflow — it never corrects the
    // field. Without the blur snap the dialog shows "1" while the scan runs at
    // 2, which is the same class of dishonesty #823 exists to remove. Qt's
    // QSpinBox snaps the shown value, so this is also client parity.
    for (const testid of [SCAN_PHASH_THRESHOLD, SCAN_DHASH_THRESHOLD]) {
      const input = screen.getByTestId(testid);
      await user.clear(input);
      await user.type(input, "1");
      expect(input).toHaveValue(1); // mid-edit: not clamped per keystroke
      await user.tab();
      expect(input).toHaveValue(2);
    }
  });

  it("snaps the displayed hash thresholds to what Start Scan actually sends (#823)", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    await fillStartFields(user);

    await user.clear(screen.getByTestId(SCAN_PHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_PHASH_THRESHOLD), "1");
    await user.clear(screen.getByTestId(SCAN_DHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_DHASH_THRESHOLD), "1");

    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    // What the user sees after Start must equal what the wire carries.
    const [req] = startScanMock.mock.calls[0] as [
      { threshold: number; dhash_threshold: number },
    ];
    expect(req.threshold).toBe(2);
    expect(req.dhash_threshold).toBe(2);
    expect(screen.getByTestId(SCAN_PHASH_THRESHOLD)).toHaveValue(2);
    expect(screen.getByTestId(SCAN_DHASH_THRESHOLD)).toHaveValue(2);
  });

  it("renders the odd-value parity note under both hash threshold inputs (#823)", async () => {
    renderDialog();

    for (const testid of [SCAN_PHASH_PARITY_NOTE, SCAN_DHASH_PARITY_NOTE]) {
      const note = screen.getByTestId(testid);
      // The floor alone is a silent change; the note is what stops a user
      // hunting for the positions that disappeared.
      expect(note.textContent).toContain("Starts at 2");
      expect(note.textContent).toContain("odd value");
    }
  });

  it("includes changed threshold values in the startScan request payload", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    await fillStartFields(user);

    await user.clear(screen.getByTestId(SCAN_PHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_PHASH_THRESHOLD), "5");
    await user.clear(screen.getByTestId(SCAN_DHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_DHASH_THRESHOLD), "7");
    await user.clear(screen.getByTestId(SCAN_COLOR_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_COLOR_THRESHOLD), "42");

    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(startScanMock).toHaveBeenCalledOnce();
    const [req] = startScanMock.mock.calls[0] as [
      { threshold: number; dhash_threshold: number; mean_color_threshold: number },
    ];
    expect(req.threshold).toBe(5);
    expect(req.dhash_threshold).toBe(7);
    expect(req.mean_color_threshold).toBe(42);
  });

  it("falls back to the default when a threshold input is cleared to empty (never sends NaN)", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();
    await fillStartFields(user);

    await user.clear(screen.getByTestId(SCAN_PHASH_THRESHOLD));
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(startScanMock).toHaveBeenCalledOnce();
    const [req] = startScanMock.mock.calls[0] as [{ threshold: number }];
    expect(req.threshold).toBe(10);
  });

  it("resets threshold inputs to defaults when the dialog closes and reopens (never persisted)", async () => {
    const user = userEvent.setup();
    const { rerender } = renderDialog(true);

    await user.clear(screen.getByTestId(SCAN_PHASH_THRESHOLD));
    await user.type(screen.getByTestId(SCAN_PHASH_THRESHOLD), "5");
    expect(screen.getByTestId(SCAN_PHASH_THRESHOLD)).toHaveValue(5);

    // Close then reopen (same component instance — ScanDialog's hooks stay
    // mounted while Radix un/re-renders DialogContent). The reset-on-open
    // effect must fire again and restore the default, proving the threshold
    // is per-scan React state with no persistence layer to read back from.
    rerender(<ScanDialog open={false} onOpenChange={vi.fn()} />);
    rerender(<ScanDialog open={true} onOpenChange={vi.fn()} />);

    expect(screen.getByTestId(SCAN_PHASH_THRESHOLD)).toHaveValue(10);
  });

  // -------------------------------------------------------------------------
  // Source list — display-only alphabetization (#736)
  // -------------------------------------------------------------------------

  it("renders source rows alphabetized by path (display-only) while the start-scan payload keeps insertion order", async () => {
    const user = userEvent.setup();
    const startScanMock = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ startScan: startScanMock } as never);

    renderDialog();

    // Add 3 rows in NON-alphabetical insertion order: Zebra(0), Alpha(1), Mango(2).
    await user.type(screen.getByTestId(scanSourceLabelTestid(0)), "Zebra");
    await user.type(screen.getByTestId(scanSourcePathTestid(0)), "/z-path");

    await user.click(screen.getByTestId(SCAN_ADD_SOURCE));
    await user.type(screen.getByTestId(scanSourceLabelTestid(1)), "Alpha");
    await user.type(screen.getByTestId(scanSourcePathTestid(1)), "/a-path");

    await user.click(screen.getByTestId(SCAN_ADD_SOURCE));
    await user.type(screen.getByTestId(scanSourceLabelTestid(2)), "Mango");
    await user.type(screen.getByTestId(scanSourcePathTestid(2)), "/m-path");

    // Rendered DOM order (document order) is alphabetized by path, case-insensitive.
    const pathInputs = screen.getAllByRole("textbox", { name: /source path/i });
    expect(pathInputs.map((el) => (el as HTMLInputElement).value)).toEqual([
      "/a-path",
      "/m-path",
      "/z-path",
    ]);

    // Each row's testid stays bound to its ORIGINAL insertion index — idx 0
    // is still "Zebra" even though it renders last (risk #3: testid idx drift).
    expect(screen.getByTestId(scanSourceLabelTestid(0))).toHaveValue("Zebra");
    expect(screen.getByTestId(scanSourceLabelTestid(1))).toHaveValue("Alpha");
    expect(screen.getByTestId(scanSourceLabelTestid(2))).toHaveValue("Mango");

    await user.type(screen.getByTestId(SCAN_OUTPUT_PATH), "D:/out.db");
    await user.click(screen.getByTestId(SCAN_START_BUTTON));

    expect(startScanMock).toHaveBeenCalledOnce();
    const [req] = startScanMock.mock.calls[0] as [{ sources: Record<string, string> }];
    // sourcesMap/recursiveMap in startScanNow must keep iterating the
    // ORIGINAL unsorted `sources` array (risk #1: priority regression) — the
    // submitted key order is insertion order, NOT the alphabetized display.
    expect(Object.keys(req.sources)).toEqual(["Zebra", "Alpha", "Mango"]);
    expect(req.sources).toEqual({
      Zebra: "/z-path",
      Alpha: "/a-path",
      Mango: "/m-path",
    });
  });

  // Copy audit SC1 — this was the largest untranslated surface in the client:
  // of 935 lines only `browse`, the parity note and the two picker titles went
  // through t(), so a zh_TW user opened an entirely English Scan dialog.
  describe("copy is catalog-driven (copy audit SC1/SC3/SC5)", () => {
    it("renders the zh_TW catalog values for the dialog chrome", async () => {
      useI18nStore.setState({
        locale: "zh_TW",
        catalog: {
          "web.scan.title": "掃描來源",
          "web.scan.source_list_header": "來源",
          "web.scan.add_source": "+ 新增來源",
          "web.scan.output_label": "輸出路徑",
          "web.scan.advanced_settings_label": "進階設定",
          "web.scan.start_button": "開始掃描",
        },
      });
      renderDialog();
      await waitFor(() => expect(mockGetSettings).toHaveBeenCalled());

      const dialog = screen.getByTestId(SCAN_DIALOG);
      for (const zh of ["掃描來源", "來源", "+ 新增來源", "輸出路徑", "進階設定"]) {
        expect(dialog).toHaveTextContent(zh);
      }
      expect(screen.getByTestId(SCAN_START_BUTTON)).toHaveTextContent("開始掃描");
      // The English that used to be unavoidable here.
      expect(dialog.textContent).not.toContain("Start Scan");
      expect(dialog.textContent).not.toContain("Advanced settings");
    });

    it("translates the source row's placeholders and the Recursive label", async () => {
      useI18nStore.setState({
        locale: "zh_TW",
        catalog: {
          "web.scan.source_label_placeholder": "標籤",
          "web.scan.source_path_placeholder": "路徑",
          "web.scan.recursive": "包含子資料夾",
        },
      });
      renderDialog();
      await waitFor(() => expect(mockGetSettings).toHaveBeenCalled());

      expect(screen.getByTestId(scanSourceLabelTestid(0))).toHaveAttribute(
        "placeholder",
        "標籤"
      );
      expect(screen.getByTestId(scanSourcePathTestid(0))).toHaveAttribute(
        "placeholder",
        "路徑"
      );
      expect(screen.getByTestId(SCAN_DIALOG)).toHaveTextContent("包含子資料夾");
    });

    it("translates the Advanced-settings hover tooltips (copy audit SC3)", async () => {
      useI18nStore.setState({
        locale: "zh_TW",
        catalog: { "web.scan.phash_desc": "兩張 pHash 可相差幾個位元仍算同組。", "web.scan.phash_tooltip": "感知雜湊的 Hamming 距離說明。" },
      });
      renderDialog();
      await waitFor(() => expect(mockGetSettings).toHaveBeenCalled());

      const desc = screen.getByText("兩張 pHash 可相差幾個位元仍算同組。");
      expect(desc).toHaveAttribute("title", "感知雜湊的 Hamming 距離說明。");
    });
  });
});
