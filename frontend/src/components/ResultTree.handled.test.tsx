// Deciding groups in the list: which groups stay, where the cursor and the
// preview go, and what the list says when nothing is left.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ResultTree } from "./ResultTree";
import { useI18nStore } from "@/i18n/useI18nStore";
import { useAppStore } from "@/store/useAppStore";
import {
  groupDoneTestid,
  groupHandledTestid,
  MAIN_LIST_EMPTY,
  MAIN_RESULT_TREE,
  rowGroupTestid,
} from "@/testids";
import type { FileRow, Group } from "@/api/types";

function group(n: number, level: NonNullable<FileRow["confidence_level"]> = "medium", handled = false): Group {
  const items = ["a", "b"].map(
    (name) =>
      ({
        file_path: `/photos/${n}${name}.jpg`,
        basename: `${n}${name}.jpg`,
        folder: "/photos",
        action: "",
        user_decision: "",
        is_locked: false,
        is_ref_winner: false,
        similarity: { kind: "near_dup", percent: 95 },
        score: null,
        file_size_bytes: 1000,
        pixel_width: null,
        pixel_height: null,
        shot_date: null,
        creation_date: null,
        phash: null,
        hamming_distance: 0,
        thumbnail_url: "",
        confidence_level: level,
      }) as FileRow
  );
  return { group_number: n, member_count: 2, items, handled };
}

function show(groups: Group[], view: { needsLookOnly?: boolean; handledOnly?: boolean }) {
  act(() => {
    useAppStore.setState((s) => {
      s.manifest = {
        ...s.manifest,
        path: "/data/scan.db",
        groups,
        loading: false,
        error: null,
        confirmBelow: "high",
      };
      s.groupDecision = null;
      s.toast = null;
      s.selection = { selectedPaths: [], anchorPath: null, scrollToPath: null };
      s.preview = { selectedFilePath: null, fullResPath: null, selectedGroupId: null };
      s.resultView = {
        ...s.resultView,
        filterText: "",
        needsLookOnly: false,
        handledOnly: false,
        ...view,
      };
    });
  });
  render(<ResultTree />);
}

const shownGroups = () =>
  useAppStore
    .getState()
    .manifest.groups.map((g) => g.group_number)
    .filter((n) => screen.queryByTestId(rowGroupTestid(String(n))) !== null);
const pressDone = async (n: number) => {
  await act(async () => {
    const button = screen.getByTestId(groupDoneTestid(String(n)));
    button.focus();
    fireEvent.click(button);
  });
};
const cursor = () => {
  const { selection, preview } = useAppStore.getState();
  return { selected: selection.selectedPaths, preview: preview.selectedFilePath };
};

describe("ResultTree: deciding groups", () => {
  beforeEach(() => {
    useI18nStore.setState({ locale: "en", catalog: {} });
    // jsdom has no layout; the virtualizer needs a window to put rows in.
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(2000);
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1000);
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ before: [], after: [], handled_before: false }), {
        status: 200,
      })
    );
  });
  afterEach(() => vi.restoreAllMocks());

  it("the group leaves, and the cursor and the preview go to the next group", async () => {
    show([group(1), group(2, "high"), group(3), group(4)], { needsLookOnly: true });
    expect(shownGroups()).toEqual([1, 3, 4]);

    await pressDone(1);
    expect(shownGroups()).toEqual([3, 4]);
    expect(cursor()).toEqual({ selected: ["/photos/3a.jpg"], preview: "/photos/3a.jpg" });
    // The button that had the focus is gone; the arrow keys go on in the list.
    expect(screen.getByTestId(MAIN_RESULT_TREE)).toHaveFocus();

    // The last one of the list: back to the nearest one before it.
    await pressDone(4);
    expect(cursor().selected).toEqual(["/photos/3a.jpg"]);

    await pressDone(3);
    expect(cursor()).toEqual({ selected: [], preview: null });
    expect(screen.getByTestId(MAIN_LIST_EMPTY)).toHaveTextContent("No group is left to look at.");
  });

  it("with both switches off the group stays, with its chip, and the cursor stays too", async () => {
    show([group(1), group(2)], {});
    act(() => useAppStore.getState().setSelection(["/photos/2b.jpg"]));
    await pressDone(1);
    expect(shownGroups()).toEqual([1, 2]);
    expect(screen.getByTestId(groupHandledTestid("1"))).toBeInTheDocument();
    expect(screen.queryByTestId(groupHandledTestid("2"))).toBeNull();
    expect(cursor().selected).toEqual(["/photos/2b.jpg"]);
  });

  it("offers Keep all only on a group that needs a look, handled or not", () => {
    show([group(1), group(2, "high", true), group(3, "medium", true)], {});
    const has = (n: number) => screen.queryByTestId(groupDoneTestid(String(n))) !== null;
    expect([has(1), has(2), has(3)]).toEqual([true, false, true]);
    // "Handled" on a group that was never in question says nothing.
    expect(screen.queryByTestId(groupHandledTestid("2"))).toBeNull();
  });

  it("Handled shows the decided groups, and says so when there is none", () => {
    show([group(1), group(2)], { handledOnly: true });
    expect(shownGroups()).toEqual([]);
    expect(screen.getByTestId(MAIN_LIST_EMPTY)).toHaveTextContent("No group is handled yet.");
    act(() =>
      useAppStore.setState((s) => {
        s.manifest.groups[1].handled = true;
      })
    );
    expect(shownGroups()).toEqual([2]);
    expect(screen.queryByTestId(MAIN_LIST_EMPTY)).toBeNull();
  });
});
