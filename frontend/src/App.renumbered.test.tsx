// A group's number is its place in the list, so every answer that takes a group out
// gives the later ones another number. Whatever stays open meanwhile (the Execute
// dialog, a menu, the focus) must keep to the files it was opened for.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { useAppStore } from "./store/useAppStore";
import { FakeReviewServer, SavedList, type SavedRow } from "./test/fakeReviewServer";
import {
  CTX_APPLY_BEST_COPY,
  EXECUTE_BTN_EXECUTE,
  EXECUTE_DIALOG,
  rowDecisionOptionTestid,
  rowFileTestid,
  rowGroupTestid,
} from "./testids";

const LIST = "/data/scan.db";
const start = useAppStore.getState();
const store = () => useAppStore.getState();

const group = (name: string, marks: Partial<Record<string, SavedRow["decision"]>> = {}) =>
  ["best", "dup"].map(
    (part): SavedRow => ({
      path: `/${part}${name}`,
      group: name,
      decision: marks[part] ?? "",
      locked: false,
      suggestion: part === "best" ? "keep" : "delete",
      outcome: "",
    })
  );

let list: SavedList;
let server: FakeReviewServer;

const isListRequest = (input: unknown) =>
  /\/api\/(manifest|remove|execute|prune|decision|lock|action|settings)/.test(String(input));

async function answerAll() {
  const settle = () =>
    act(() => new Promise<void>((resolve) => globalThis.setImmediate(resolve)));
  await settle();
  while (server.travelling.length > 0) {
    server.travelling[0].step();
    await settle();
  }
}

async function show(rows: SavedRow[]) {
  list = new SavedList(rows);
  server = new FakeReviewServer(new Map([[LIST, list]]));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>
  );
  await answerAll();
  act(() => void store().loadManifest(LIST));
  await answerAll();
}

const marked = () => list.rows.filter((row) => row.decision === "delete").map((row) => row.path);

beforeEach(() => {
  useAppStore.setState(start, true);
  vi.stubGlobal(
    "EventSource",
    class {
      addEventListener() {}
      close() {}
    }
  );
  // jsdom has no layout, and the lists draw only the rows that fit.
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1200);
  vi.spyOn(globalThis, "fetch").mockImplementation((input, init) =>
    isListRequest(input) ? server.fetch(input, init) : new Promise(() => {})
  );
});
afterEach(async () => {
  await answerAll();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Execute (only selected)", () => {
  const executeButton = () => screen.getByTestId(EXECUTE_BTN_EXECUTE);
  const nothingLeft = /None of the selected files is in the list any more/;

  it("offers nothing more once its files are gone, although another group has their number", async () => {
    await show([...group("1", { best: "ignore", dup: "delete" }), ...group("2", { dup: "delete" })]);
    act(() => store().openExecuteDialog(["/dup1"]));
    fireEvent.click(executeButton());
    await answerAll();

    expect(list.deleted).toEqual(["/dup1"]);
    expect(store().manifest.groups.map((g) => g.group_number)).toEqual([1]); // it was 2
    fireEvent.click(executeButton());
    await answerAll();
    expect(list.deleted).toEqual(["/dup1"]);
    expect(executeButton()).toBeDisabled();
    expect(screen.getByTestId(EXECUTE_DIALOG)).toHaveTextContent(nothingLeft);
  });

  it("keeps to its files when the list is read again because it had changed", async () => {
    await show([
      ...group("1", { dup: "delete" }),
      ...group("2", { dup: "delete" }),
      ...group("3", { dup: "delete" }),
    ]);
    act(() => store().openExecuteDialog(["/dup2"]));
    list.rows[0].outcome = "ignored"; // another window took group 1 out
    fireEvent.click(executeButton());
    await answerAll();
    expect(list.deleted).toEqual([]);
    fireEvent.click(executeButton());
    await answerAll();

    expect(list.deleted).toEqual(["/dup2"]);
  });

  it("does not offer the whole list when no selected file is in it", async () => {
    await show(group("1", { dup: "delete" }));
    act(() => store().openExecuteDialog(["/gone"]));

    expect(screen.getByTestId(EXECUTE_DIALOG)).toHaveTextContent(nothingLeft);
    expect(executeButton()).toBeDisabled();
  });
});

describe("a menu that is open while an answer gives the groups other numbers", () => {
  async function keepBestFromMenuOn(testid: string) {
    await show([...group("1"), ...group("2"), ...group("3")]);
    act(() => void store().removeFromList(["/dup1"]));
    fireEvent.contextMenu(screen.getByTestId(testid));
    await answerAll(); // group 2 is number 1 now, and group 3 is number 2
    fireEvent.click(screen.getByTestId(CTX_APPLY_BEST_COPY));
    await answerAll();
  }

  it("Keep best on a file decides the group it was opened on", async () => {
    await keepBestFromMenuOn(rowFileTestid("2", "dup2"));
    expect(marked()).toEqual(["/dup2"]);
  });

  it("Keep best on a group decides the group it was opened on", async () => {
    await keepBestFromMenuOn(rowGroupTestid("2"));
    expect(marked()).toEqual(["/dup2"]);
  });
});

describe("a button that has the focus while an answer moves the rows", () => {
  it("is not another file's button afterwards", async () => {
    await show([...group("1"), ...group("2"), ...group("3")]);
    act(() => void store().removeFromList(["/dup1"]));
    const button = screen.getByTestId(rowDecisionOptionTestid("2", "dup2", "delete"));
    button.focus();
    await answerAll();

    // The Space bar presses the button that has the focus.
    expect(document.activeElement).toBe(
      screen.getByTestId(rowDecisionOptionTestid("1", "dup2", "delete"))
    );
  });
});
