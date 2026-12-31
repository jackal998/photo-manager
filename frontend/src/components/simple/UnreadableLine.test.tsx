// What the user learns of the files that could not be read, and that nothing else changes.

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { overview, pair, PLACES } from "@/lib/simple/testFixtures";
import type { Overview, Unreadable } from "@/lib/simple/types";
import { useSimple, type Step } from "@/store/simple";
import { SIMPLE_CLEAR, SIMPLE_UNREADABLE, SIMPLE_UNREADABLE_CLOSE, SIMPLE_UNREADABLE_LIST } from "@/testids";
import { SimpleView } from "./SimpleView";

const api = vi.hoisted(() => ({ getUnreadable: vi.fn(), getCleaning: vi.fn() }));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), ...api }));

const atFirst = useSimple.getState();
const cleared = { files: 1, bytes: 9, places: {}, left: {}, left_drives: {} };

function show(step: Step, over: Partial<Overview>) {
  const result = overview(step === "found" ? [pair("a.jpg")] : [], over);
  api.getCleaning.mockResolvedValue({ found: result });
  useSimple.setState({ ...atFirst, places: PLACES, result, step }, true);
  render(<SimpleView />);
}

const files = (n: number): Unreadable[] =>
  Array.from({ length: n }, (_, at) => ({ path: `D:\\old\\IMG_${at}.jpg`, why: at === 1 ? "not_read" : "damaged" }));

beforeEach(() => {
  vi.clearAllMocks();
  // There is no layout here, and the list draws what fits in its box.
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(392);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(584);
});
afterEach(() => vi.restoreAllMocks());

describe("the files that could not be read", () => {
  it.each<[Step, Partial<Overview>]>([
    ["found", {}],
    ["nothing", {}],
    ["done", { last: cleared }],
  ])("are named on the step %s only when the user asks", async (step, over) => {
    show(step, { unreadable: 3, ...over });
    expect(screen.getByTestId(SIMPLE_UNREADABLE)).toHaveTextContent("3 more files could not be read. All of them stay.");
    expect(api.getUnreadable).not.toHaveBeenCalled();

    api.getUnreadable.mockResolvedValue(files(3));
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE));
    const rows = within(await screen.findByTestId(SIMPLE_UNREADABLE_LIST)).getAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "IMG_0.jpgDamaged, or a kind the app does not knowD:\\old",
      "IMG_1.jpgThe app could not open or read itD:\\old",
      "IMG_2.jpgDamaged, or a kind the app does not knowD:\\old",
    ]);
    expect(api.getUnreadable.mock.calls).toEqual([["C:\\data\\cleaning.sqlite"]]);
    expect(new Set(rows.map((row) => row.style.transform)).size).toBe(3); // none over another
    // Nothing in the window can do something to a file.
    const buttons = within(screen.getByRole("dialog")).getAllByRole("button");
    expect(buttons).toEqual([screen.getByTestId(SIMPLE_UNREADABLE_CLOSE)]);
    fireEvent.click(buttons[0]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("are not mentioned when there is none, or nobody knows", () => {
    for (const unreadable of [0, null]) {
      show("found", { unreadable });
      expect(screen.getByTestId(SIMPLE_CLEAR)).toBeInTheDocument();
      expect(screen.queryByText(/could not be read/)).toBeNull();
      cleanup();
    }
  });

  it("change no number of the result", () => {
    show("found", { unreadable: 97 });
    expect(screen.getByText(/Looked through 100 files/)).toBeInTheDocument();
    expect(screen.getByTestId(SIMPLE_CLEAR)).toHaveTextContent("Clear 1 file…");
    expect(screen.getByText("99 files stay")).toBeInTheDocument();
  });

  it("are drawn a few at a time when there are thousands", async () => {
    show("nothing", { unreadable: 20_000 });
    api.getUnreadable.mockResolvedValue(files(20_000));
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE));
    const list = await screen.findByTestId(SIMPLE_UNREADABLE_LIST);
    const rows = within(list).getAllByRole("listitem");
    expect(rows.length).toBeLessThan(40);
    expect(rows[0]).toHaveAttribute("aria-setsize", "20000");
  });

  it("are those of the new search when one ends while the window is open", async () => {
    show("nothing", { unreadable: 3 });
    api.getUnreadable.mockResolvedValueOnce(files(3)).mockResolvedValueOnce(files(1));
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE));
    expect(await screen.findByText("IMG_2.jpg")).toBeInTheDocument();
    const scanned = { folders: ["D:\\"], at: "2026-12-28T09:00:00" };
    act(() => useSimple.setState({ result: overview([], { unreadable: 1, scanned }) }));
    await vi.waitFor(() => expect(screen.queryByText("IMG_2.jpg")).toBeNull());
    expect(await screen.findByText("IMG_0.jpg")).toBeInTheDocument();
  });

  it("say so when their names cannot be shown, and can be asked for again", async () => {
    show("found", { unreadable: 1 });
    expect(screen.getByTestId(SIMPLE_UNREADABLE)).toHaveTextContent("1 more file could not be read. It stays.");
    api.getUnreadable.mockRejectedValueOnce(new Error("503")).mockResolvedValue(files(1));
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE));
    expect(await screen.findByText(/cannot be shown right now/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE_CLOSE));
    fireEvent.click(screen.getByTestId(SIMPLE_UNREADABLE));
    expect(await screen.findByText("IMG_0.jpg")).toBeInTheDocument();
  });
});
