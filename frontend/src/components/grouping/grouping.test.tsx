// The change of the way of grouping as the user sees it: the panel, the message, and where
// the list stands afterwards. That the list scrolls to the same height: scenario s87.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FileRow, Group } from "@/api/types";
import { ResultTree } from "@/components/ResultTree";
import { StatusBar } from "@/components/StatusBar";
import { Toast } from "@/components/Toast";
import { useI18nStore } from "@/i18n/useI18nStore";
import { useOtherWays } from "@/store/otherWays";
import { useAppStore } from "@/store/useAppStore";
import {
  MAIN_GROUPING_BUTTON,
  MAIN_GROUPING_LOOK_ALIKES,
  MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS,
  MAIN_GROUPING_PANEL,
  MAIN_TOAST,
  MAIN_TOAST_UNDO,
  rowFileTestid,
  rowGroupTestid,
} from "@/testids";

const WIDE = "look_alikes_and_bursts";
const STRICT = "look_alikes";
const start = useAppStore.getState();
const store = () => useAppStore.getState();

const group = (group_number: number, names: string[], marked: string[] = []) =>
  ({
    group_number,
    member_count: names.length,
    question: "medium",
    items: names.map(
      (name) =>
        ({
          file_path: `/p/${name}`,
          basename: name,
          folder: "/p",
          action: "",
          user_decision: marked.includes(name) ? "delete" : "",
          is_locked: false,
          is_ref_winner: false,
          similarity: { kind: "near_dup", percent: 95 },
          score: null,
          file_size_bytes: 1,
          thumbnail_url: "",
          confidence_level: "medium",
        }) as FileRow
    ),
  }) as Group;

const LISTS: Record<string, Group[]> = {
  [WIDE]: [group(1, ["a", "b"]), group(2, ["c", "d", "lone", "e", "f"]), group(3, ["x", "y"])],
  [STRICT]: [group(1, ["a", "b"]), group(2, ["c", "d"]), group(3, ["e", "f"]), group(4, ["x", "y"])],
};
const REPLACED = ["c", "d", "lone", "e", "f"].map((name) => `/p/${name}`);

function show(grouping = WIDE) {
  act(() => {
    useAppStore.setState((s) => {
      s.manifest = { ...s.manifest, path: "/list.db", groups: LISTS[grouping], grouping, confirmBelow: "high" };
    });
  });
  render(
    <>
      <ResultTree />
      <StatusBar statusText="" />
      <Toast />
    </>
  );
}
async function change(way: typeof STRICT | typeof WIDE) {
  await act(async () => {
    await store().changeGrouping(way);
  });
}
async function openPanel() {
  await act(async () => {
    fireEvent.keyDown(screen.getByTestId(MAIN_GROUPING_BUTTON), { key: "Enter" });
  });
}
const place = () => ({
  selected: store().selection.selectedPaths,
  file: store().preview.selectedFilePath,
  group: store().preview.selectedGroupId,
});
const isOpen = (n: number, name: string) =>
  screen.queryByTestId(rowFileTestid(String(n), name)) !== null;
const click = (testid: string, more = {}) => fireEvent.click(screen.getByTestId(testid), more);

beforeEach(() => {
  useAppStore.setState(start, true);
  useOtherWays.setState({ ready: {} });
  useI18nStore.setState({ locale: "en", catalog: {} });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(2000);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1000);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    const way =
      init?.body == null ? url.searchParams.get("grouping")! : JSON.parse(String(init.body)).grouping;
    const groups = LISTS[way];
    return new Response(
      JSON.stringify({
        grouping: way,
        groups: groups.filter((g) => g.items.some((row) => REPLACED.includes(row.file_path))),
        replaced: REPLACED,
        total_groups: groups.length,
        total_files: groups.reduce((n, g) => n + g.items.length, 0),
      })
    );
  });
});
afterEach(() => vi.restoreAllMocks());

describe("the panel", () => {
  it("names the way in use and says how much work each one leaves", async () => {
    show();
    expect(screen.getByTestId(MAIN_GROUPING_BUTTON)).toHaveTextContent(
      "Grouping: look-alikes and bursts"
    );
    await openPanel();
    const [strict, wide] = [MAIN_GROUPING_LOOK_ALIKES, MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS].map(
      (id) => screen.getByTestId(id)
    );
    expect(wide).toHaveAttribute("aria-checked", "true");
    expect(strict).toHaveAttribute("aria-checked", "false");
    expect([strict.dataset.left, wide.dataset.left]).toEqual(["4", "3"]);
  });

  it("applies a way at once and closes, and Undo takes it back", async () => {
    show();
    await openPanel();
    await act(async () => click(MAIN_GROUPING_LOOK_ALIKES));
    expect(screen.queryByTestId(MAIN_GROUPING_PANEL)).toBeNull();
    expect(store().manifest.grouping).toBe(STRICT);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "Now grouping look-alikes. No mark changed."
    );
    await act(async () => click(MAIN_TOAST_UNDO));
    expect(store().manifest.grouping).toBe(WIDE);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "Grouping look-alikes and bursts again. No mark changed."
    );
    expect(screen.queryByTestId(MAIN_TOAST_UNDO)).toBeNull();
  });

  it("writes nothing when the way in use is chosen", async () => {
    show();
    await openPanel();
    await act(async () => click(MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS));
    expect(screen.queryByTestId(MAIN_GROUPING_PANEL)).toBeNull();
    expect(store().toast).toBeNull();
    const writes = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === "POST");
    expect(writes).toEqual([]);
  });

  it("stays the way back when the stricter way leaves no group", () => {
    act(() =>
      useAppStore.setState((s) => {
        s.manifest = { ...s.manifest, path: "/list.db", groups: [], grouping: STRICT };
      })
    );
    render(<StatusBar statusText="" />);
    expect(screen.getByTestId(MAIN_GROUPING_BUTTON)).toBeEnabled();
    act(() => useAppStore.setState((s) => void (s.manifest.grouping = WIDE)));
    expect(screen.getByTestId(MAIN_GROUPING_BUTTON)).toBeDisabled();
    act(() =>
      useAppStore.setState((s) => {
        s.manifest.grouping = STRICT;
        s.scan.status = "running";
      })
    );
    expect(screen.getByTestId(MAIN_GROUPING_BUTTON)).toBeDisabled();
  });
});

describe("where the list stands afterwards", () => {
  it("stays at the file, with its new group", async () => {
    show();
    click(rowFileTestid("2", "e"));
    await change(STRICT);
    expect(place()).toEqual({ selected: ["/p/e"], file: "/p/e", group: null });
    // The arrow goes on from there.
    fireEvent.keyDown(screen.getByRole("tree"), { key: "ArrowDown" });
    expect(place().file).toBe("/p/f");
  });

  it("goes to the next file when the file is in no group any more", async () => {
    show();
    click(rowFileTestid("2", "lone"));
    await change(STRICT);
    expect(place()).toEqual({ selected: ["/p/e"], file: "/p/e", group: null });
  });

  it("takes files that nobody sees any more out of the selection", async () => {
    show();
    click(rowFileTestid("2", "lone"));
    click(rowFileTestid("2", "e"), { ctrlKey: true });
    click(rowFileTestid("3", "x"), { ctrlKey: true });
    await change(STRICT);
    expect(place()).toEqual({ selected: ["/p/e", "/p/x"], file: "/p/x", group: null });
  });

  it("goes from a header to the header of the group that has its first file", async () => {
    show(STRICT);
    click(rowGroupTestid("3")); // e f; the click also closes it
    await change(WIDE);
    expect(place()).toEqual({ selected: [], file: null, group: 2 });
    expect(isOpen(2, "c")).toBe(true); // c and d were not closed
  });

  it("keeps a group closed under its new numbers", async () => {
    show();
    click(rowGroupTestid("2"));
    click(rowGroupTestid("3"));
    await change(STRICT);
    expect([isOpen(1, "a"), isOpen(2, "c"), isOpen(3, "e"), isOpen(4, "x")]).toEqual([
      true,
      false,
      false,
      false,
    ]);
  });

  it("is where it was when the change could not be made", async () => {
    show();
    click(rowGroupTestid("3")); // x y: group 4 in the other way
    await act(async () => {
      await store().readOtherWays([STRICT]);
    });
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    let refuse = () => {};
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
      if (init?.method === "POST") {
        await new Promise<void>((resolve) => (refuse = resolve));
        return new Response(JSON.stringify({ detail: "busy" }), { status: 500 });
      }
      if (!String(input).includes("/api/manifest")) return answer(input, init);
      const groups = LISTS[WIDE];
      const read = { manifest_path: "/list.db", grouping: WIDE, groups, total_groups: 3, total_files: 9 };
      return new Response(JSON.stringify(read));
    });
    let done = Promise.resolve();
    act(() => void (done = store().changeGrouping(STRICT)));
    expect(place().group).toBe(4);
    expect(isOpen(4, "x")).toBe(false);
    await act(async () => {
      refuse();
      await done;
    });
    expect(place()).toEqual({ selected: [], file: null, group: 3 });
    expect([isOpen(1, "a"), isOpen(2, "c"), isOpen(3, "x")]).toEqual([true, true, false]);
  });

  it("does not select another file for one that the text filter hides", async () => {
    show();
    click(rowFileTestid("3", "x"));
    act(() => store().setFilterText("a"));
    expect(isOpen(3, "x")).toBe(false);
    await change(STRICT);
    expect(place()).toEqual({ selected: ["/p/x"], file: "/p/x", group: null });
  });
});
