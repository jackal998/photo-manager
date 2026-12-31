// The list and "Decide one by one" in one window: which of the two gets a key,
// and where the user stands after going from one to the other.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import type { Group } from "./api/types";
import {
  group,
  loadList,
  look,
  openGroup,
  press,
  row,
  savedMarks,
  savedRow,
  server,
  setUp,
  tearDown,
  wait,
} from "./components/decide/viewFixture";
import { useI18nStore } from "./i18n/useI18nStore";
import { useAppStore } from "./store/useAppStore";
import {
  DECIDE_BACK,
  DECIDE_KEEP_ALL,
  MAIN_LANG_TOGGLE,
  MAIN_RESULT_TREE,
  MAIN_STATUS_DECIDE,
  MAIN_STATUS_NEEDS_LOOK,
  MAIN_TOAST,
  groupDoneTestid,
  rowFileTestid,
  rowGroupTestid,
} from "./testids";

const plain = (n: number): Group =>
  group(n, [row(`${n}-1.jpg`, { confidence_level: "high" }), row(`${n}-2.jpg`, { confidence_level: "high" })]);

beforeEach(() => {
  useI18nStore.setState({ locale: "en", catalog: {} });
  setUp();
  // jsdom has no layout; the virtualizer needs a window to put rows in.
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(4000);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1000);
});
afterEach(async () => {
  await tearDown();
  vi.restoreAllMocks();
});

async function start(groups: Group[], view: { needsLookOnly?: boolean } = {}) {
  act(() =>
    useAppStore.setState((s) => {
      s.selection = { selectedPaths: [], anchorPath: null, scrollToPath: null };
      s.preview = { selectedFilePath: null, fullResPath: null, selectedGroupId: null };
      s.resultView = {
        ...s.resultView,
        filterText: "",
        needsLookOnly: false,
        handledOnly: false,
        ...view,
      };
    })
  );
  loadList(groups);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>
  );
  await wait();
}

const byId = (testid: string) => screen.getByTestId(testid);
const tree = () => byId(MAIN_RESULT_TREE);
const header = (n: number) => byId(rowGroupTestid(String(n)));
const selected = () => useAppStore.getState().selection.selectedPaths;
const isExpanded = (n: number) => header(n).getAttribute("aria-expanded");
const clickRow = async (name: string) => {
  fireEvent.click(byId(rowFileTestid(name.split("-")[0], name)));
  await wait();
};
/** A click as the browser does it: the button gets the focus on the way. */
async function realClick(element: HTMLElement) {
  const hasFocus = fireEvent.mouseDown(element);
  if (hasFocus) act(() => element.focus());
  fireEvent.click(element);
  await wait();
}

describe("Enter and Space in the list", () => {
  it("Enter opens the view at the group of the row with the frame", async () => {
    await start([group(1), group(2), group(3)]);
    await clickRow("2-2.jpg");
    act(() => tree().focus());
    press("Enter");
    expect(openGroup()).toBe("2");
  });

  it("also when nothing has the focus; a held Enter opens it once and saves nothing", async () => {
    await start([group(1), group(2)]);
    await clickRow("1-1.jpg");
    act(() => (document.activeElement as HTMLElement).blur());
    press("Enter");
    await look();
    press("Enter", { repeat: true });
    await wait();
    expect([openGroup(), savedMarks(1)]).toEqual(["1", "?"]);
  });

  it("on a header, open or collapsed, Enter opens and Space collapses", async () => {
    await start([group(1), group(2)]);
    act(() => header(2).focus());
    press(" ");
    expect([isExpanded(2), openGroup()]).toEqual(["false", undefined]);
    press("Enter");
    expect(openGroup()).toBe("2");
    press("Escape");
    await wait();
    // Back at the header, which stays collapsed; Space means the same there.
    expect(isExpanded(2)).toBe("false");
    expect(tree()).toHaveFocus();
    press(" ");
    expect(isExpanded(2)).toBe("true");
  });

  it("does nothing on a group that needs no look, without a frame, and in a text field", async () => {
    await start([plain(1), group(2)]);
    press("Enter");
    expect(openGroup()).toBeUndefined();
    await clickRow("1-1.jpg");
    press("Enter");
    act(() => header(1).focus());
    press("Enter");
    expect(openGroup()).toBeUndefined();
    press(" ");
    expect(isExpanded(1)).toBe("false");

    await clickRow("2-1.jpg");
    const field = document.querySelector<HTMLInputElement>("input")!;
    act(() => field.focus());
    press("Enter");
    expect(openGroup()).toBeUndefined();
  });

  it("the arrow keys take the frame from a header back to the rows", async () => {
    await start([group(1), group(2)]);
    await clickRow("1-1.jpg");
    act(() => header(2).focus());
    press("ArrowDown");
    expect(selected()).toEqual(["/p/1-2.jpg"]);
    expect(tree()).toHaveFocus();
  });
});

describe("a button that was only clicked", () => {
  it("does not take the next Enter", async () => {
    await start([group(1), group(2)]);
    await clickRow("2-1.jpg");
    act(() => tree().focus());
    const button = byId(MAIN_STATUS_NEEDS_LOOK);
    await realClick(button);
    expect(tree()).toHaveFocus();
    press("Enter");
    expect(openGroup()).toBe("2");
    expect(useAppStore.getState().resultView.needsLookOnly).toBe(true);
  });

  it("in the list gives the focus to the list, and one in the toolbar to nothing", async () => {
    await start([group(1), group(2)]);
    await realClick(byId(MAIN_LANG_TOGGLE));
    expect(document.body).toHaveFocus();
    await realClick(byId(groupDoneTestid("1")));
    expect(tree()).toHaveFocus();
    expect(savedMarks(1)).toBe("kk");
  });

  it("a button reached with Tab keeps the focus and its Enter", async () => {
    await start([group(1)]);
    await clickRow("1-1.jpg");
    act(() => byId(MAIN_LANG_TOGGLE).focus());
    press("Enter");
    expect(openGroup()).toBeUndefined();
    expect(byId(MAIN_LANG_TOGGLE)).toHaveFocus();
  });
});

describe("the button in the status strip", () => {
  it("begins with the group that frees the most, wherever the cursor is", async () => {
    await start([plain(1), group(2, 5, true), group(3), group(4, 3)]);
    await clickRow("3-1.jpg");
    fireEvent.click(byId(MAIN_STATUS_DECIDE));
    expect(openGroup()).toBe("4");
  });

  it("opens a decided group at the cursor while the list shows those", async () => {
    await start([group(1), group(2, 2, true), group(3, 2, true)]);
    act(() => useAppStore.getState().setHandledOnly(true));
    await clickRow("3-1.jpg");
    fireEvent.click(byId(MAIN_STATUS_DECIDE));
    expect(openGroup()).toBe("3");
  });

  it("is off when no group needs a look", async () => {
    await start([plain(1)]);
    expect(byId(MAIN_STATUS_DECIDE)).toBeDisabled();
  });
});

describe("while the view is open", () => {
  it("the keys of the list do nothing, and no toast lies on the pictures", async () => {
    await start([group(1), group(2)]);
    await realClick(byId(groupDoneTestid("1")));
    expect(byId(MAIN_TOAST)).toBeInTheDocument();
    server.decided = [];
    await clickRow("2-1.jpg");
    fireEvent.click(byId(MAIN_STATUS_DECIDE));
    await look();
    press("k");
    press("d");
    press("ArrowDown");
    await wait();
    expect(selected()).toEqual(["/p/2-1.jpg"]);
    expect(savedRow("2-1.jpg").user_decision).toBe("");
    expect(server.decided).toEqual([]);
    expect(screen.queryByTestId(MAIN_TOAST)).toBeNull();
  });
});

describe("back in the list", () => {
  it("the cursor, the focus and the preview are at the group that was open", async () => {
    await start([group(1), group(2), group(3)]);
    await clickRow("1-2.jpg");
    act(() => tree().focus());
    press("Enter");
    await look();
    press("Enter");
    await look();
    press("n");
    press("Escape");
    await wait();
    expect(selected()).toEqual(["/p/3-1.jpg"]);
    expect(useAppStore.getState().preview.selectedFilePath).toBe("/p/3-1.jpg");
    expect(tree()).toHaveFocus();
    expect(savedMarks(1)).toBe("kd");
    press("Enter");
    expect(openGroup()).toBe("3");
  });

  it("a group that has left the list: at the next one, also with the mouse", async () => {
    await start([group(1), group(2), group(3)], { needsLookOnly: true });
    await clickRow("2-1.jpg");
    act(() => tree().focus());
    press("Enter");
    await look();
    fireEvent.click(byId(DECIDE_KEEP_ALL));
    await look();
    press("p");
    expect(openGroup()).toBe("2");
    fireEvent.click(byId(DECIDE_BACK));
    await wait();
    expect(selected()).toEqual(["/p/3-1.jpg"]);
  });

  it("the last group decided: no cursor, and the arrow keys start at the top", async () => {
    await start([group(1), plain(2)], { needsLookOnly: true });
    fireEvent.click(byId(MAIN_STATUS_DECIDE));
    await look();
    press("Enter");
    await look();
    press("Escape");
    await wait();
    expect(selected()).toEqual([]);
    expect(savedMarks(1)).toBe("kd");
  });
});
