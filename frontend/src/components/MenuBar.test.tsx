// MenuBar tests — real wiring + manifest-gating, no padding.
//
// The behaviours that matter: each menu item dispatches the right callback,
// and the manifest-gated Action items are disabled until a manifest loads
// (the second ActionDialog entry point must obey the same gate as the
// toolbar button).

import { type ComponentProps } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi } from "vitest";

import { MenuBar } from "./MenuBar";
import {
  MAIN_MENU_BAR,
  MENU_FILE,
  MENU_FILE_SCAN,
  MENU_FILE_OPEN,
  MENU_ACTION,
  MENU_ACTION_SET,
  MENU_ACTION_EXECUTE,
  MENU_ACTION_EXECUTE_SELECTED,
  MENU_LIST,
  MENU_LIST_REMOVE_FROM_LIST,
  MENU_VIEW,
  MENU_VIEW_DECIDE_MANY,
  MENU_VIEW_LANG_ZH,
} from "@/testids";
import { loadList } from "@/components/decide/viewFixture";
import { many } from "@/components/decideMany/manyFixture";
import { NO_SESSION } from "@/lib/decideMany/session";
import { useDecideMany } from "@/store/decideMany";
import type { GroupDecision } from "@/store/types";
import { useAppStore } from "@/store/useAppStore";

function setup(overrides: Partial<ComponentProps<typeof MenuBar>> = {}) {
  const handlers = {
    onScan: vi.fn(),
    onOpenManifest: vi.fn(),
    onSetAction: vi.fn(),
    onExecute: vi.fn(),
    onExecuteSelected: vi.fn(),
    onRemoveFromList: vi.fn(),
    onSetLocale: vi.fn(),
  };
  render(
    <MenuBar
      manifestLoaded={false}
      hasSelection={false}
      locale="en"
      {...handlers}
      {...overrides}
    />
  );
  return handlers;
}

describe("MenuBar", () => {
  it("renders the four top-level menus", () => {
    setup();
    expect(screen.getByTestId(MAIN_MENU_BAR)).toBeInTheDocument();
    expect(screen.getByTestId(MENU_FILE)).toBeInTheDocument();
    expect(screen.getByTestId(MENU_ACTION)).toBeInTheDocument();
    expect(screen.getByTestId(MENU_LIST)).toBeInTheDocument();
    expect(screen.getByTestId(MENU_VIEW)).toBeInTheDocument();
  });

  it("File → Scan Sources dispatches onScan", async () => {
    const user = userEvent.setup();
    const h = setup();
    await user.click(screen.getByTestId(MENU_FILE));
    await user.click(await screen.findByTestId(MENU_FILE_SCAN));
    expect(h.onScan).toHaveBeenCalledOnce();
  });

  it("File → Open Manifest dispatches onOpenManifest", async () => {
    const user = userEvent.setup();
    const h = setup();
    await user.click(screen.getByTestId(MENU_FILE));
    await user.click(await screen.findByTestId(MENU_FILE_OPEN));
    expect(h.onOpenManifest).toHaveBeenCalledOnce();
  });

  it("Action items are disabled with no manifest and do not dispatch", async () => {
    const user = userEvent.setup();
    const h = setup({ manifestLoaded: false });
    await user.click(screen.getByTestId(MENU_ACTION));
    const setItem = await screen.findByTestId(MENU_ACTION_SET);
    expect(setItem).toHaveAttribute("data-disabled");
    await user.click(setItem);
    expect(h.onSetAction).not.toHaveBeenCalled();
  });

  it("Action → Set Action dispatches onSetAction when a manifest is loaded", async () => {
    const user = userEvent.setup();
    const h = setup({ manifestLoaded: true });
    await user.click(screen.getByTestId(MENU_ACTION));
    await user.click(await screen.findByTestId(MENU_ACTION_SET));
    expect(h.onSetAction).toHaveBeenCalledOnce();
  });

  it("Action → Execute dispatches onExecute when a manifest is loaded", async () => {
    const user = userEvent.setup();
    const h = setup({ manifestLoaded: true });
    await user.click(screen.getByTestId(MENU_ACTION));
    await user.click(await screen.findByTestId(MENU_ACTION_EXECUTE));
    expect(h.onExecute).toHaveBeenCalledOnce();
  });

  it("Execute (only selected) is disabled without a main-tree selection", async () => {
    const user = userEvent.setup();
    // Manifest loaded but nothing selected → the entry must stay gated.
    const h = setup({ manifestLoaded: true, hasSelection: false });
    await user.click(screen.getByTestId(MENU_ACTION));
    const item = await screen.findByTestId(MENU_ACTION_EXECUTE_SELECTED);
    expect(item).toHaveAttribute("data-disabled");
    await user.click(item);
    expect(h.onExecuteSelected).not.toHaveBeenCalled();
  });

  it("Execute (only selected) is disabled without a manifest even with a selection", async () => {
    const user = userEvent.setup();
    const h = setup({ manifestLoaded: false, hasSelection: true });
    await user.click(screen.getByTestId(MENU_ACTION));
    const item = await screen.findByTestId(MENU_ACTION_EXECUTE_SELECTED);
    expect(item).toHaveAttribute("data-disabled");
    await user.click(item);
    expect(h.onExecuteSelected).not.toHaveBeenCalled();
  });

  it("Execute (only selected) dispatches onExecuteSelected with manifest + selection", async () => {
    const user = userEvent.setup();
    const h = setup({ manifestLoaded: true, hasSelection: true });
    await user.click(screen.getByTestId(MENU_ACTION));
    await user.click(await screen.findByTestId(MENU_ACTION_EXECUTE_SELECTED));
    expect(h.onExecuteSelected).toHaveBeenCalledOnce();
  });

  it("View → 中文 dispatches onSetLocale('zh_TW')", async () => {
    const user = userEvent.setup();
    const h = setup({ locale: "en" });
    await user.click(screen.getByTestId(MENU_VIEW));
    await user.click(await screen.findByTestId(MENU_VIEW_LANG_ZH));
    expect(h.onSetLocale).toHaveBeenCalledWith("zh_TW");
  });

  it.each([
    ["opens the screen", 2, true],
    ["is off with only one such group", 1, false],
  ])("View → Decide many at once %s", async (_, count, isOpen) => {
    loadList(many(count));
    useDecideMany.setState({ session: NO_SESSION });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    setup();
    await user.click(screen.getByTestId(MENU_VIEW));
    await user.click(await screen.findByTestId(MENU_VIEW_DECIDE_MANY));
    expect(useDecideMany.getState().session.isOpen).toBe(isOpen);
    useDecideMany.setState({ session: NO_SESSION });
  });

  it("View → Decide many at once leads back to the last page while it can be undone", async () => {
    loadList([]);
    const last = { page: 1, cursor: "", decision: 7 };
    useDecideMany.setState({ session: { ...NO_SESSION, last } });
    useAppStore.setState({ groupDecision: { id: 7, undoing: false } as GroupDecision });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    setup();
    await user.click(screen.getByTestId(MENU_VIEW));
    await user.click(await screen.findByTestId(MENU_VIEW_DECIDE_MANY));
    expect(useDecideMany.getState().session.isOpen).toBe(true);
    useDecideMany.setState({ session: NO_SESSION });
    useAppStore.setState({ groupDecision: null });
  });

  it("List → Remove from List is disabled without a selection", async () => {
    const h = setup({ manifestLoaded: true, hasSelection: false });
    await userEvent.click(screen.getByTestId(MENU_LIST));
    const item = await screen.findByTestId(MENU_LIST_REMOVE_FROM_LIST);
    expect(item).toHaveAttribute("data-disabled");
    await userEvent.click(item);
    expect(h.onRemoveFromList).not.toHaveBeenCalled();
  });

  it("List → Remove from List is disabled without a manifest even with a selection", async () => {
    const h = setup({ manifestLoaded: false, hasSelection: true });
    await userEvent.click(screen.getByTestId(MENU_LIST));
    const item = await screen.findByTestId(MENU_LIST_REMOVE_FROM_LIST);
    expect(item).toHaveAttribute("data-disabled");
    await userEvent.click(item);
    expect(h.onRemoveFromList).not.toHaveBeenCalled();
  });

  it("List → Remove from List dispatches with manifest + selection", async () => {
    const h = setup({ manifestLoaded: true, hasSelection: true });
    await userEvent.click(screen.getByTestId(MENU_LIST));
    const item = await screen.findByTestId(MENU_LIST_REMOVE_FROM_LIST);
    await userEvent.click(item);
    expect(h.onRemoveFromList).toHaveBeenCalledOnce();
  });
});
