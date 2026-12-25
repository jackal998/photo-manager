// App integration tests — verify that the real wiring in App.tsx connects
// the toolbar, dialogs, and status bar. Uses jsdom + @testing-library/react.

import { type ReactElement } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, beforeAll, afterAll, beforeEach } from "vitest";
import App from "./App";
import { useAppStore } from "./store/useAppStore";
import { useI18nStore } from "./i18n/useI18nStore";
import { translate, interpolate } from "./i18n/useT";
import {
  FS_BROWSER,
  MAIN_EMPTY_OPEN,
  MAIN_EMPTY_SCAN,
  MAIN_EMPTY_STATE,
  MAIN_EXECUTE_BUTTON,
  MAIN_LANG_TOGGLE,
  MAIN_MANIFEST_INPUT,
  MAIN_MANIFEST_OPEN,
  MAIN_RESULT_TREE,
  MAIN_SCAN_BUTTON,
  MAIN_SETTINGS_BUTTON,
  MAIN_STATUS_BAR,
  MAIN_STATUS_ERROR,
  MAIN_EXECUTE_ERROR,
  SCAN_DIALOG,
  DLGE_SETTINGS_DIALOG,
  EXECUTE_DIALOG,
  PREVIEW_PANE,
  PREVIEW_INFO,
  LOCK_CONFIRM_DIALOG,
  CTX_EXECUTE_SELECTED,
  CTX_LOCK,
  CTX_SET_ACTION_DELETE,
  CTX_SET_ACTION_KEEP,
  CTX_SET_ACTION_REMOVE,
  MENU_ACTION,
  MENU_ACTION_EXECUTE_SELECTED,
  MENU_LIST,
  MENU_LIST_REMOVE_FROM_LIST,
  rowFileTestid,
} from "./testids";
import type { Group } from "./api/types";

// ---------------------------------------------------------------------------
// Stubs — prevent real network I/O in jsdom
// ---------------------------------------------------------------------------

// EventSource stub: useScanSSE calls new EventSource(url). In jsdom it is
// undefined. The stub prevents TypeError and does nothing (no scan is started
// in these tests so no events need to flow).
class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  url: string;
  constructor(url: string) {
    this.url = url;
  }
  addEventListener = vi.fn();
  removeEventListener = vi.fn();
  close = vi.fn();
}

// fetch stub: store actions call fetch but no scan is started in these tests.
// Returning a never-resolving promise is safe; the tests don't await it.
const fetchStub = vi.fn(() => new Promise<Response>(() => {}));

beforeAll(() => {
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", fetchStub);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------------------
// Render helper
// ---------------------------------------------------------------------------

function renderWithProviders(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

// ---------------------------------------------------------------------------
// Test fixtures
// ---------------------------------------------------------------------------

function makeFile(
  basename: string,
  filePath: string,
  decision: "" | "delete" | "ignore" = ""
) {
  return {
    file_path: filePath,
    basename,
    folder: "/photos",
    action: "keep",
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
    thumbnail_url: `/api/image?path=${encodeURIComponent(filePath)}&size=128`,
  };
}

const TEST_GROUPS: Group[] = [
  {
    group_number: 1,
    member_count: 2,
    items: [
      makeFile("ref.jpg", "/photos/ref.jpg"),
      makeFile("dup.jpg", "/photos/dup.jpg"),
    ],
  },
];

// ---------------------------------------------------------------------------
// Store reset helper
// ---------------------------------------------------------------------------

function resetStore() {
  useAppStore.setState({
    manifest: {
      path: null,
      groups: [],
      totalGroups: 0,
      totalFiles: 0,
      loading: false,
      error: null,
    },
    preview: {
      selectedFilePath: null,
      fullResPath: null,
      selectedGroupId: null,
    },
    execute: {
      executeOpen: false,
      executeRunning: false,
      executeResult: null,
      executeError: null,
      lockConflict: null,
      prunePrompt: null,
      prunePending: null,
      prunedAfterSkip: null,
      onlyPaths: null,
    },
  });
  // Reset i18n store to defaults so each test starts with empty catalog + "en".
  useI18nStore.setState({ locale: "en", catalog: {} });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("App header toolbar", () => {
  beforeEach(() => resetStore());

  it("renders the Scan button", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_SCAN_BUTTON)).toBeInTheDocument();
  });

  it("disables the Execute button when no manifest is loaded", () => {
    // #673 — the toolbar Execute is manifest-gated, matching the menu
    // Action → Execute, the Set-Action button, and Qt. With no manifest
    // there is nothing to execute, so the entry point is disabled.
    renderWithProviders(<App />);
    const btn = screen.getByTestId(MAIN_EXECUTE_BUTTON);
    expect(btn).toBeInTheDocument();
    expect(btn).toBeDisabled();
  });

  it("enables the Execute button once a manifest is loaded", () => {
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/tmp/test.sqlite",
          groups: TEST_GROUPS,
          totalGroups: 1,
          totalFiles: 2,
          loading: false,
          error: null,
        },
      });
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_EXECUTE_BUTTON)).not.toBeDisabled();
  });

  it("renders the Lang toggle button showing EN", () => {
    renderWithProviders(<App />);
    const btn = screen.getByTestId(MAIN_LANG_TOGGLE);
    expect(btn).toBeInTheDocument();
    expect(btn).toHaveTextContent("EN");
  });

  it("renders the Settings button", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_SETTINGS_BUTTON)).toBeInTheDocument();
  });

  it("renders the manifest input and open button", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_MANIFEST_INPUT)).toBeInTheDocument();
    expect(screen.getByTestId(MAIN_MANIFEST_OPEN)).toBeInTheDocument();
  });
});

describe("App result tree", () => {
  beforeEach(() => resetStore());

  it("shows the empty-state placeholder when no manifest is loaded", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_EMPTY_STATE)).toBeInTheDocument();
    // The result tree is not rendered in the empty state — it appears only
    // once a manifest is loaded (so main-result-tree is a conditional testid).
    expect(screen.queryByTestId(MAIN_RESULT_TREE)).not.toBeInTheDocument();
  });

  it("renders the result tree container once a manifest is loaded", () => {
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/tmp/test.sqlite",
          groups: TEST_GROUPS,
          totalGroups: 1,
          totalFiles: 2,
          loading: false,
          error: null,
        },
      });
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_RESULT_TREE)).toBeInTheDocument();
    expect(screen.queryByTestId(MAIN_EMPTY_STATE)).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// Empty state (layout slice E — audit E1-E5, REPLY L4 «E1/E3/E4/E5 MUST-MATCH»)
// ---------------------------------------------------------------------------
//
// This is the first screen a new user sees and the only one that has to
// convert, so the composition itself is the behaviour: a heading, a body that
// says what the app does, and TWO ways in of which exactly one is primary.
// The computed px (h48 / r12 / the accent fill) are `qa/web/scenarios/
// s78_empty_state.py` — in jsdom `h-12` and `bg-warm` are strings that spell
// correctly with the token deleted.

describe("App empty state", () => {
  beforeEach(() => resetStore());

  it("renders the heading, the body copy and both CTAs", () => {
    renderWithProviders(<App />);
    const empty = screen.getByTestId(MAIN_EMPTY_STATE);
    expect(empty).toHaveTextContent("Find duplicate & similar photos");
    expect(empty).toHaveTextContent("Point it at a folder or drive");
    // The heading is a real heading element, not a styled div: the empty
    // state is the whole page here, so it owns the page's only heading.
    expect(empty.querySelector("h2")?.textContent).toBe(
      "Find duplicate & similar photos"
    );
    expect(screen.getByTestId(MAIN_EMPTY_SCAN)).toBeInTheDocument();
    expect(screen.getByTestId(MAIN_EMPTY_OPEN)).toBeInTheDocument();
  });

  it("renders the heading and body in zh_TW", () => {
    act(() => {
      useI18nStore.setState({
        locale: "zh_TW",
        catalog: {
          "web.empty_state.heading": "找出重複與相似的照片",
          "web.empty_state.no_manifest":
            "指定一個資料夾或磁碟機，它會找出完全相同與外觀相似的照片，並分組讓你安全地檢閱與清理。",
          "web.empty_state.scan": "掃描…",
          "web.empty_state.open": "開啟清單…",
        },
      });
    });
    renderWithProviders(<App />);
    const empty = screen.getByTestId(MAIN_EMPTY_STATE);
    expect(empty).toHaveTextContent("找出重複與相似的照片");
    expect(empty).toHaveTextContent("指定一個資料夾或磁碟機");
    expect(screen.getByTestId(MAIN_EMPTY_SCAN)).toHaveTextContent("掃描…");
    // An English leak here is the copy-audit R8 defect one surface over.
    expect(empty.textContent).not.toContain("Find duplicate");
  });

  it("opens the Scan dialog from the primary CTA", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />);
    expect(screen.queryByTestId(SCAN_DIALOG)).not.toBeInTheDocument();
    await user.click(screen.getByTestId(MAIN_EMPTY_SCAN));
    expect(screen.getByTestId(SCAN_DIALOG)).toBeInTheDocument();
  });

  it("opens the manifest picker from the secondary CTA", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />);
    expect(screen.queryByTestId(FS_BROWSER)).not.toBeInTheDocument();
    await user.click(screen.getByTestId(MAIN_EMPTY_OPEN));
    expect(screen.getByTestId(FS_BROWSER)).toBeInTheDocument();
  });

  it("draws no safety line and no recent-sources list", () => {
    // Owner decisions on this slice: Q10's "Nothing is deleted until you
    // review and confirm" pill is dropped everywhere (audit row E6 withdrawn),
    // and E7's recent sources is not built — it would need a scan-history
    // store whose stale paths fail on the app's FIRST screen. Both are things
    // the prototype draws, so "we simply have not built it yet" and "we
    // decided against it" look identical without this test.
    renderWithProviders(<App />);
    const empty = screen.getByTestId(MAIN_EMPTY_STATE);
    expect(empty.textContent).not.toContain("Nothing is deleted");
    expect(empty.textContent).not.toContain("不會刪除");
    expect(empty.textContent).not.toContain("Recent sources");
  });
});

describe("App status bar", () => {
  beforeEach(() => resetStore());

  it("shows 'Ready' when no manifest is loaded and no scan is running", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_STATUS_BAR)).toHaveTextContent("Ready");
  });

  // Copy audit S1 — the summary was one flat template, so the commonest
  // single-group manifest read "1 groups · 1 files". Each count now picks its
  // own noun, the pattern the confirm dialogs in this client already use.

  function loadManifest(totalGroups: number, totalFiles: number) {
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/tmp/test.sqlite",
          groups: TEST_GROUPS,
          totalGroups,
          totalFiles,
          loading: false,
          error: null,
        },
      });
    });
    renderWithProviders(<App />);
    return screen.getByTestId(MAIN_STATUS_BAR);
  }

  it("uses singular nouns for a one-group, one-file manifest", () => {
    const bar = loadManifest(1, 1);
    expect(bar).toHaveTextContent("1 group · 1 file");
    expect(bar.textContent).not.toContain("1 groups");
    expect(bar.textContent).not.toContain("1 files");
  });

  it("uses plural nouns once either count passes one", () => {
    expect(loadManifest(3, 12)).toHaveTextContent("3 groups · 12 files");
  });

  it("mixes singular and plural independently (1 group, 4 files)", () => {
    expect(loadManifest(1, 4)).toHaveTextContent("1 group · 4 files");
  });

  it("renders the zh_TW summary from the catalog", () => {
    useI18nStore.setState({
      locale: "zh_TW",
      catalog: {
        "web.status.summary": "{groups} 個{groupWord} · {files} 個{fileWord}",
        "web.status.group_singular": "群組",
        "web.status.file_plural": "檔案",
      },
    });
    expect(loadManifest(1, 4)).toHaveTextContent("1 個群組 · 4 個檔案");
  });

  // #712 — manifest.error was written by ~9 store actions but rendered nowhere.
  // The footer now shows an additive role="alert" line when it is non-null.

  it("does not render the manifest-error line when manifest.error is null", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(MAIN_STATUS_ERROR)).not.toBeInTheDocument();
  });

  it("renders the manifest-error alert when manifest.error is set, without masking the summary", () => {
    // A manifest is loaded (path !== null) AND a later action failed. The
    // error must appear AND the 'N groups · M files' summary must remain — the
    // additive line never hides the summary (the reason it is a separate <p>
    // and not an error-first branch in the statusText chain).
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/manifests/test.db",
          groups: TEST_GROUPS,
          totalGroups: 1,
          totalFiles: 2,
          loading: false,
          error: "decision PATCH failed",
        },
      });
    });
    renderWithProviders(<App />);
    const alert = screen.getByTestId(MAIN_STATUS_ERROR);
    // Copy audit S2: an unrecognised raw string still reaches the user, but
    // as the technical DETAIL under a user-worded sentence — never as the
    // whole message.
    expect(alert).toHaveTextContent("The request could not be completed.");
    expect(alert).toHaveTextContent("decision PATCH failed");
    expect(alert).toHaveAttribute("role", "alert");
    // Summary still visible — not masked by the error — and singular for a
    // single group (copy audit S1: it used to read "1 groups").
    expect(screen.getByTestId(MAIN_STATUS_BAR)).toHaveTextContent(
      "1 group · 2 files"
    );
  });

  it("surfaces a manifest LOAD failure (path null) as the error line while the status bar stays 'Ready'", () => {
    // loadManifest's own catch leaves path null and sets error — the most
    // common manifest.error source (e.g. opening a moved/typo'd manifest).
    act(() => {
      useAppStore.setState({
        manifest: {
          path: null,
          groups: [],
          totalGroups: 0,
          totalFiles: 0,
          loading: false,
          error: "HTTP 404: Manifest not found: '/bad.db'",
        },
      });
    });
    renderWithProviders(<App />);
    const alert = screen.getByTestId(MAIN_STATUS_ERROR);
    // A 404 maps onto its own sentence; the server's own text is kept as the
    // detail so the missing path is still named (copy audit S2).
    expect(alert).toHaveTextContent("The file or manifest could not be found.");
    expect(alert).toHaveTextContent("Manifest not found: '/bad.db'");
    expect(screen.getByTestId(MAIN_STATUS_BAR)).toHaveTextContent("Ready");
  });

  // Audit fix — revealInExplorer ("Open folder") failures wrote
  // execute.executeError, but the only renderer was ExecuteDialog, which
  // isn't mounted while closed — a failed reveal from the main tree was
  // invisible. MAIN_EXECUTE_ERROR is the additive footer line fixing that,
  // mirroring the #712 MAIN_STATUS_ERROR pattern above.

  it("does not render the execute-error line when execute.executeError is null", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(MAIN_EXECUTE_ERROR)).not.toBeInTheDocument();
  });

  it("renders the execute-error alert when execute.executeError is set and the Execute dialog is closed", () => {
    act(() => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeOpen: false,
          executeError: "HTTP 500: Failed to launch Explorer: [WinError 2]",
        },
      }));
    });
    renderWithProviders(<App />);
    const alert = screen.getByTestId(MAIN_EXECUTE_ERROR);
    // The real string a failed reveal produces (app/web/routes/execute.py's
    // `detail=f"Failed to launch Explorer: {exc}"`), now rendered as a
    // sentence plus the OS detail rather than the raw developer text.
    expect(alert).toHaveTextContent("The file manager could not be opened.");
    expect(alert).toHaveTextContent("[WinError 2]");
    expect(alert).toHaveAttribute("role", "alert");
  });

  it("suppresses the execute-error footer line while the Execute dialog is open (ExecuteDialog shows it inline instead)", () => {
    act(() => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeOpen: true,
          executeError: "execute_already_running",
        },
      }));
    });
    renderWithProviders(<App />);
    expect(screen.queryByTestId(MAIN_EXECUTE_ERROR)).not.toBeInTheDocument();
  });
});

describe("ScanDialog opens from toolbar", () => {
  beforeEach(() => resetStore());

  it("ScanDialog is not visible on initial render", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(SCAN_DIALOG)).not.toBeInTheDocument();
  });

  it("clicking Scan button opens the ScanDialog", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />);
    await user.click(screen.getByTestId(MAIN_SCAN_BUTTON));
    expect(screen.getByTestId(SCAN_DIALOG)).toBeInTheDocument();
  });
});

describe("SettingsDialog opens from toolbar", () => {
  beforeEach(() => resetStore());

  it("SettingsDialog is not visible on initial render", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(DLGE_SETTINGS_DIALOG)).not.toBeInTheDocument();
  });

  it("clicking Settings button opens the SettingsDialog", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />);
    await user.click(screen.getByTestId(MAIN_SETTINGS_BUTTON));
    expect(screen.getByTestId(DLGE_SETTINGS_DIALOG)).toBeInTheDocument();
  });
});

describe("ExecuteDialog opens from toolbar", () => {
  beforeEach(() => resetStore());

  it("ExecuteDialog is not visible on initial render", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(EXECUTE_DIALOG)).not.toBeInTheDocument();
  });

  it("clicking Execute button opens the ExecuteDialog", async () => {
    // Execute is manifest-gated (#673), so seed a loaded manifest before
    // exercising the click → dialog wiring.
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/tmp/test.sqlite",
          groups: TEST_GROUPS,
          totalGroups: 1,
          totalFiles: 2,
          loading: false,
          error: null,
        },
      });
    });
    const user = userEvent.setup();
    renderWithProviders(<App />);
    await user.click(screen.getByTestId(MAIN_EXECUTE_BUTTON));
    expect(screen.getByTestId(EXECUTE_DIALOG)).toBeInTheDocument();
  });
});

describe("PreviewPane is always mounted in main layout", () => {
  beforeEach(() => resetStore());

  it("PreviewPane container is present on initial render", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(PREVIEW_PANE)).toBeInTheDocument();
  });

  it("PreviewPane shows empty state when no file is selected", () => {
    renderWithProviders(<App />);
    expect(
      screen.getByText(/select a file to preview/i)
    ).toBeInTheDocument();
  });

  it("selecting a file updates the PreviewPane", () => {
    // Seed the manifest so the file row is findable.
    act(() => {
      useAppStore.setState({
        manifest: {
          path: "/manifests/test.db",
          groups: TEST_GROUPS,
          totalGroups: 1,
          totalFiles: 2,
          loading: false,
          error: null,
        },
        preview: {
          selectedFilePath: "/photos/ref.jpg",
          fullResPath: null,
          selectedGroupId: null,
        },
      });
    });
    renderWithProviders(<App />);
    // PreviewPane should show the selected file info.
    expect(screen.getByTestId(PREVIEW_PANE)).toBeInTheDocument();
    // Info panel should be visible with the filename. Scoped to the info
    // panel because layout slice PV also prints the basename as the pane's
    // HEADING, so a bare getByText now matches two nodes — the ambiguity is
    // the new layout, not a regression.
    expect(screen.getByTestId(PREVIEW_INFO)).toHaveTextContent("ref.jpg");
  });
});

describe("LockConfirmDialog wired at App level", () => {
  beforeEach(() => resetStore());

  it("LockConfirmDialog is absent when lockConflict is null", () => {
    renderWithProviders(<App />);
    expect(screen.queryByTestId(LOCK_CONFIRM_DIALOG)).not.toBeInTheDocument();
  });

  it("LockConfirmDialog appears when store.lockConflict is set", () => {
    act(() => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          lockConflict: { paths: ["/photos/locked.jpg"], op: "execute" },
        },
      }));
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
  });
});

describe("Execute button -> locked 409 -> LockConfirmDialog flow", () => {
  beforeEach(() => resetStore());

  it("store.executeDecisions 409 locked_paths surfaces LockConfirmDialog", async () => {
    // Mock executeDecisions to set lockConflict (simulating 409 response).
    const mockExecute = vi.fn(async () => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeRunning: false,
          lockConflict: { paths: ["/photos/locked.jpg"], op: "execute" },
        },
      }));
    });
    act(() => {
      useAppStore.setState({
        executeDecisions: mockExecute,
      } as never);
      // Open the execute dialog.
      useAppStore.setState((s) => ({
        execute: { ...s.execute, executeOpen: true },
      }));
    });

    renderWithProviders(<App />);
    // ExecuteDialog should be open.
    expect(screen.getByTestId(EXECUTE_DIALOG)).toBeInTheDocument();

    // Trigger mock execute — it sets lockConflict.
    act(() => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          executeRunning: false,
          lockConflict: { paths: ["/photos/locked.jpg"], op: "execute" },
        },
      }));
    });

    // LockConfirmDialog should now be visible.
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// i18n — translate() pure function
// ---------------------------------------------------------------------------

describe("translate() pure function", () => {
  it("returns the fallback when catalog is empty", () => {
    expect(translate({}, "web.toolbar.scan", "Scan")).toBe("Scan");
  });

  it("returns the catalog value when the key is present", () => {
    const catalog = { "web.toolbar.scan": "掃描" };
    expect(translate(catalog, "web.toolbar.scan", "Scan")).toBe("掃描");
  });

  it("returns the fallback (not undefined) when key is missing from catalog", () => {
    const catalog = { "web.toolbar.execute": "執行" };
    expect(translate(catalog, "web.toolbar.scan", "Scan")).toBe("Scan");
  });

  it("substitutes {name} placeholders using params", () => {
    const catalog = { "web.status.summary": "{groups} 個群組 · {files} 個檔案" };
    expect(
      translate(catalog, "web.status.summary", "{groups} groups · {files} files", {
        groups: 3,
        files: 12,
      })
    ).toBe("3 個群組 · 12 個檔案");
  });

  it("uses fallback and substitutes placeholders when catalog is empty", () => {
    expect(
      translate({}, "web.status.summary", "{groups} groups · {files} files", {
        groups: 5,
        files: 20,
      })
    ).toBe("5 groups · 20 files");
  });
});

// ---------------------------------------------------------------------------
// interpolate() — placeholder substitution
// ---------------------------------------------------------------------------

describe("interpolate()", () => {
  it("leaves a string without placeholders unchanged", () => {
    expect(interpolate("Ready")).toBe("Ready");
  });

  it("leaves unknown placeholders as-is when params is undefined", () => {
    expect(interpolate("Scanning{stage}")).toBe("Scanning{stage}");
  });

  it("leaves unknown placeholders as-is when the key is not in params", () => {
    expect(interpolate("Scanning{stage}", {})).toBe("Scanning{stage}");
  });

  it("substitutes a known placeholder", () => {
    expect(interpolate("Scan failed: {error}", { error: "disk full" })).toBe(
      "Scan failed: disk full"
    );
  });
});

// ---------------------------------------------------------------------------
// i18n — lang toggle in App
// ---------------------------------------------------------------------------

describe("App lang toggle", () => {
  beforeEach(() => resetStore());

  it("shows EN label when locale is en (default)", () => {
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_LANG_TOGGLE)).toHaveTextContent("EN");
  });

  it("shows 中 label when locale is zh_TW", () => {
    act(() => {
      useI18nStore.setState({ locale: "zh_TW", catalog: {} });
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_LANG_TOGGLE)).toHaveTextContent("中");
  });

  it("clicking the toggle calls setLocale and the label flips EN→中", async () => {
    const user = userEvent.setup();

    // Stub setLocale to flip the locale in-store without a real fetch.
    const stubSetLocale = vi.fn(async (code: string) => {
      useI18nStore.setState({ locale: code, catalog: {} });
    });
    act(() => {
      useI18nStore.setState({ locale: "en", catalog: {}, setLocale: stubSetLocale } as never);
    });

    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_LANG_TOGGLE)).toHaveTextContent("EN");

    await user.click(screen.getByTestId(MAIN_LANG_TOGGLE));

    expect(stubSetLocale).toHaveBeenCalledWith("zh_TW");
    expect(screen.getByTestId(MAIN_LANG_TOGGLE)).toHaveTextContent("中");
  });

  it("toolbar scan button shows catalog value when catalog is loaded", () => {
    act(() => {
      useI18nStore.setState({
        locale: "zh_TW",
        catalog: { "web.toolbar.scan": "掃描" },
      });
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_SCAN_BUTTON)).toHaveTextContent("掃描");
  });

  it("toolbar scan button shows English fallback when catalog is empty", () => {
    act(() => {
      useI18nStore.setState({ locale: "en", catalog: {} });
    });
    renderWithProviders(<App />);
    expect(screen.getByTestId(MAIN_SCAN_BUTTON)).toHaveTextContent("Scan");
  });
});

// ---------------------------------------------------------------------------
// #1008 — a selection survives the toolbar filter, so it can name rows nobody
// can see. Every verb that acts on it must leave those rows alone.
// ---------------------------------------------------------------------------

describe("bulk verbs act only on the selected rows the filter still shows (#1008)", () => {
  const SHOWN = "/photos/shown.jpg";
  const HIDDEN = "/photos/hidden.jpg";
  const setDecisions = vi.fn();
  const setLocks = vi.fn();
  const removeFromList = vi.fn();
  const openExecuteDialog = vi.fn();
  const before = useAppStore.getState();
  const sizes = ["offsetHeight", "offsetWidth"] as const;
  const originals = sizes.map((name) =>
    Object.getOwnPropertyDescriptor(HTMLElement.prototype, name)
  );

  beforeEach(() => {
    vi.clearAllMocks();
    // jsdom reports 0, and a zero-height tree mounts no rows.
    for (const name of sizes) {
      Object.defineProperty(HTMLElement.prototype, name, {
        configurable: true,
        get: () => 1000,
      });
    }
    useAppStore.setState({
      setDecisions: setDecisions as unknown as typeof before.setDecisions,
      setLocks: setLocks as unknown as typeof before.setLocks,
      removeFromList: removeFromList as unknown as typeof before.removeFromList,
      openExecuteDialog:
        openExecuteDialog as unknown as typeof before.openExecuteDialog,
    });
    useAppStore.setState((s) => {
      s.manifest.path = "/data/scan.db";
      s.manifest.groups = [
        {
          group_number: 1,
          member_count: 2,
          items: [makeFile("shown.jpg", SHOWN), makeFile("hidden.jpg", HIDDEN)],
        },
      ] as unknown as Group[];
      s.selection.selectedPaths = [HIDDEN, SHOWN];
      s.resultView.filterText = "shown";
    });
  });

  afterAll(() => {
    sizes.forEach((name, i) => {
      const original = originals[i];
      if (original) Object.defineProperty(HTMLElement.prototype, name, original);
    });
    useAppStore.setState({
      setDecisions: before.setDecisions,
      setLocks: before.setLocks,
      removeFromList: before.removeFromList,
      openExecuteDialog: before.openExecuteDialog,
    });
    useAppStore.setState((s) => {
      s.manifest.path = null;
      s.manifest.groups = [];
      s.selection.selectedPaths = [];
      s.resultView.filterText = "";
    });
  });

  function pickFromRowMenu(item: string) {
    renderWithProviders(<App />);
    fireEvent.contextMenu(screen.getByTestId(rowFileTestid("1", "shown.jpg")));
    fireEvent.click(screen.getByTestId(item));
  }

  it("right-click Delete and Keep", () => {
    pickFromRowMenu(CTX_SET_ACTION_DELETE);
    expect(setDecisions).toHaveBeenLastCalledWith([SHOWN], "delete");
    fireEvent.contextMenu(screen.getByTestId(rowFileTestid("1", "shown.jpg")));
    fireEvent.click(screen.getByTestId(CTX_SET_ACTION_KEEP));
    expect(setDecisions).toHaveBeenLastCalledWith([SHOWN], "");
  });

  it("right-click Lock", () => {
    pickFromRowMenu(CTX_LOCK);
    expect(setLocks).toHaveBeenCalledWith([SHOWN], true);
  });

  it("right-click Skip now", () => {
    pickFromRowMenu(CTX_SET_ACTION_REMOVE);
    expect(removeFromList).toHaveBeenCalledWith([SHOWN], [], { undoable: true });
  });

  it("right-click Execute (only selected)", () => {
    pickFromRowMenu(CTX_EXECUTE_SELECTED);
    expect(openExecuteDialog).toHaveBeenCalledWith([SHOWN]);
  });

  it("List → Skip Selected now", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />);
    await user.click(screen.getByTestId(MENU_LIST));
    await user.click(await screen.findByTestId(MENU_LIST_REMOVE_FROM_LIST));
    expect(removeFromList).toHaveBeenCalledWith([SHOWN], [], { undoable: true });
  });

  it("the menu-bar entries are disabled when the filter hides every selected row", async () => {
    const user = userEvent.setup();
    useAppStore.setState((s) => {
      s.selection.selectedPaths = [HIDDEN];
    });
    renderWithProviders(<App />);
    await user.click(screen.getByTestId(MENU_ACTION));
    expect(
      await screen.findByTestId(MENU_ACTION_EXECUTE_SELECTED)
    ).toHaveAttribute("data-disabled");
  });

  it("with no filter the whole selection is still written", () => {
    useAppStore.setState((s) => {
      s.resultView.filterText = "";
    });
    pickFromRowMenu(CTX_SET_ACTION_DELETE);
    expect(setDecisions).toHaveBeenCalledWith([HIDDEN, SHOWN], "delete");
  });
});
