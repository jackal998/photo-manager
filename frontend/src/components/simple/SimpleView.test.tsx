// The page itself: what is asked before a file goes, and that nothing jumps under the pointer.

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { file, overview, pair, PLACES } from "@/lib/simple/testFixtures";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import {
  SIMPLE_CLEAR,
  SIMPLE_GO_ON,
  SIMPLE_GONE_TICK,
  SIMPLE_KEEP,
  SIMPLE_KEPT,
  SIMPLE_LARGE,
  SIMPLE_NEXT,
  SIMPLE_NO_ROOM,
  SIMPLE_NOT_NOW,
  SIMPLE_OPEN_BIN,
  SIMPLE_PAIR,
  SIMPLE_SUM,
  SIMPLE_YES,
} from "@/testids";
import { SimpleView } from "./SimpleView";

const api = vi.hoisted(() => ({
  keepCopy: vi.fn(async () => undefined),
  getBinRoom: vi.fn(),
  getCleaning: vi.fn(),
}));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), ...api }));

const atFirst = useSimple.getState();
const clear = vi.fn();

function show(result: Overview, over: Partial<typeof atFirst>) {
  api.getCleaning.mockResolvedValue({ found: result });
  useSimple.setState({ ...atFirst, places: PLACES, result, clear, ...over }, true);
  render(<SimpleView />);
}

/** The question waits until the list and the bins were looked at. */
const press = async (testId: string) => {
  await vi.waitFor(() => expect(screen.getByTestId(testId)).toBeEnabled());
  fireEvent.click(screen.getByTestId(testId));
};

const kept = () => screen.getAllByTestId(SIMPLE_PAIR).map((card) => card.dataset.kept);

beforeEach(() => vi.clearAllMocks());

describe("the question", () => {
  const onStick = pair("x.jpg", { copy: file("X:\\x.jpg"), drive: "X:" });
  const drives = { "D:": { kind: "bin", size: null }, "X:": { kind: "gone", size: null } } as const;

  it("deletes for good only what the user ticked", async () => {
    show(overview([pair("a.jpg"), onStick], { drives }), { step: "found" });
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    // Enter on a held key, or a hurried one, changes nothing.
    expect(screen.getByTestId(SIMPLE_NOT_NOW)).toHaveFocus();
    await press(SIMPLE_YES);
    expect(clear).toHaveBeenLastCalledWith({ files: 1, paths: ["D:\\sent\\a.jpg"], forGood: 0, goneDrives: [] });

    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    fireEvent.click(screen.getByTestId(SIMPLE_YES));
    expect(clear).toHaveBeenLastCalledWith({
      files: 2,
      paths: ["D:\\sent\\a.jpg", "X:\\x.jpg"],
      forGood: 1,
      goneDrives: ["X:"],
    });
  });

  it("cannot be answered with yes while nothing would go", () => {
    show(overview([onStick], { drives }), { step: "found", isAsking: true, rooms: {} });
    expect(screen.getByTestId(SIMPLE_YES)).toBeDisabled();
  });

  it("clears nothing while the bin is full, and all once the user has emptied it", async () => {
    api.getBinRoom.mockResolvedValueOnce({ "D:": 0 }).mockResolvedValueOnce({ "D:": 9000 });
    show(overview([pair("a.jpg")], { drives: { "D:": { kind: "bin", size: 9000 } } }), { step: "found" });
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    // Nothing is promised, and nothing can be agreed to, before the bin was looked at.
    expect(screen.getByTestId(SIMPLE_YES)).toBeDisabled();
    expect(await screen.findByTestId(SIMPLE_NO_ROOM)).toHaveTextContent("1 file does not fit");
    expect(screen.getByTestId(SIMPLE_YES)).toBeDisabled();
    expect(screen.queryByText(/you can put them back/)).toBeNull();
    await act(async () => void fireEvent.focus(window));
    await vi.waitFor(() => expect(screen.getByTestId(SIMPLE_YES)).toBeEnabled());
    expect(screen.queryByTestId(SIMPLE_NO_ROOM)).toBeNull();
  });

  it("forgets the ticks when it is closed", async () => {
    show(overview([onStick], { drives }), { step: "found", isAsking: true, rooms: {} });
    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    fireEvent.click(screen.getByTestId(SIMPLE_NOT_NOW));
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    expect(await screen.findByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
  });
});

describe("the question that closes by itself", () => {
  it("does not bring its ticks into the next one", async () => {
    const onStick = pair("x.jpg", { copy: file("X:\\x.jpg"), drive: "X:" });
    show(overview([onStick], { drives: { "X:": { kind: "gone", size: null } } }), { step: "found" });
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    fireEvent.click(await screen.findByTestId(SIMPLE_GONE_TICK));
    act(() => useSimple.getState().ask(false));
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    expect(await screen.findByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
  });
});

describe("the question, for who uses the keys", () => {
  it("gives the focus back to the button that asked", async () => {
    show(overview([pair("a.jpg")]), { step: "found" });
    screen.getByTestId(SIMPLE_CLEAR).focus();
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    fireEvent.click(screen.getByTestId(SIMPLE_NOT_NOW));
    await vi.waitFor(() => expect(screen.getByTestId(SIMPLE_CLEAR)).toHaveFocus());
  });
});

describe("when the user keeps every copy", () => {
  const all = [pair("a.jpg", { kept: true }), pair("b.jpg", { kept: true })];

  it.each([
    ["nothing", null],
    ["done", { files: 1, bytes: 1, places: {}, left: {}, left_drives: {} }],
  ] as const)("leads back to them from the page %s", (step, last) => {
    show(overview(all, { last }), { step });
    expect(screen.getByText("2 files stay because you said so.")).toBeInTheDocument();
    expect(screen.queryByText(/certain copy/)).toBeNull();
    fireEvent.click(screen.getByTestId(SIMPLE_KEPT));
    expect(kept()).toEqual(["true", "true"]);
  });
});

describe("the page of pairs", () => {
  const eight = overview(Array.from({ length: 8 }, (_, at) => pair(`${at}.jpg`)));

  it("leaves a pair in its place when the user keeps it, with all numbers at once", async () => {
    show(eight, { step: "look", tab: "same_file" });
    const before = screen.getAllByTestId(SIMPLE_PAIR).map((card) => card.dataset.path);
    await act(async () => void fireEvent.click(screen.getAllByTestId(SIMPLE_KEEP)[1]));
    expect(screen.getAllByTestId(SIMPLE_PAIR).map((card) => card.dataset.path)).toEqual(before);
    expect(kept()).toEqual(["false", "true", "false", "false", "false", "false"]);
    expect(screen.getByTestId(SIMPLE_SUM)).toHaveTextContent("7 files would go");
    expect(screen.getByTestId(SIMPLE_CLEAR)).toHaveTextContent("Clear 7 files");
  });

  it("begins with the first examples, and leaves them in their place when the others arrive", async () => {
    const some = {
      ...eight,
      pairs: [eight.pairs[5], eight.pairs[2]],
      examples: [0, 1],
      rest: { videos: 0, kept: 0, kinds: { same_file: { files: 6, bytes: 6000 } } },
    };
    show(some, { step: "look", tab: "examples" });
    const names = () => screen.queryAllByTestId(SIMPLE_PAIR).map((card) => card.dataset.path?.slice(-5));
    expect(names()).toEqual(["5.jpg", "2.jpg"]);
    expect(screen.getByTestId(SIMPLE_SUM)).toHaveTextContent("8 files would go");
    act(() => useSimple.setState({ result: { ...eight, examples: [5, 2, 0, 1, 3, 4, 6, 7] } }));
    expect(names()).toEqual(["5.jpg", "2.jpg", "0.jpg", "1.jpg", "3.jpg", "4.jpg"]);
    expect(screen.getByTestId(SIMPLE_SUM)).toHaveTextContent("8 files would go");
  });

  it("does not show a part of the files of a kind as if it were all", () => {
    const rest = { videos: 0, kept: 0, kinds: { same_file: { files: 7, bytes: 7000 } } };
    show({ ...eight, pairs: [eight.pairs[5]], examples: [0], rest }, { step: "look", tab: "same_file" });
    expect(screen.queryAllByTestId(SIMPLE_PAIR)).toEqual([]);
    expect(screen.getByText("One moment…")).toBeInTheDocument();
    expect(screen.queryByText(/of 1/)).toBeNull();
    act(() => useSimple.setState({ result: eight }));
    expect(screen.getAllByTestId(SIMPLE_PAIR)).toHaveLength(6);
  });

  it("turns the page, and puts the focus on its first picture", () => {
    show(eight, { step: "look", tab: "same_file" });
    fireEvent.click(screen.getByTestId(SIMPLE_NEXT));
    const cards = screen.getAllByTestId(SIMPLE_PAIR);
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getAllByRole("button")[0]).toHaveFocus();
    expect(screen.getByTestId(SIMPLE_NEXT)).toBeDisabled();
  });

  it("closes only the large picture with Escape, then the page", () => {
    show(eight, { step: "look", tab: "same_file" });
    fireEvent.click(within(screen.getAllByTestId(SIMPLE_PAIR)[0]).getAllByRole("button")[0]);
    fireEvent.keyDown(screen.getByTestId(SIMPLE_LARGE), { key: "Escape" });
    expect(screen.queryByTestId(SIMPLE_LARGE)).toBeNull();
    expect(useSimple.getState().step).toBe("look");
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(useSimple.getState().step).toBe("found");
  });
});

describe("another window changed the list", () => {
  it("shows the new numbers when the user comes to this one", async () => {
    show(overview([pair("a.jpg"), pair("b.jpg")]), { step: "found" });
    api.getCleaning.mockResolvedValue({ found: overview([pair("b.jpg")]) });
    await act(async () => void fireEvent.focus(window));
    await vi.waitFor(() => expect(screen.getByTestId(SIMPLE_CLEAR)).toHaveTextContent("Clear 1 file"));
  });
});

describe("the end", () => {
  const cleared = { files: 5, bytes: 5000, places: {}, left: {}, left_drives: {} };

  it("asks to empty the bin only when files are in it", () => {
    show(overview([], { last: { ...cleared, places: { "J:": { kind: "nas_bin", size: null, bytes: 5000 } } } }), {
      step: "done",
    });
    expect(screen.queryByTestId(SIMPLE_OPEN_BIN)).toBeNull();
  });

  it("counts in the bin only what the bin holds", () => {
    const last = { ...cleared, places: { "D:": { kind: "bin", size: 600 * 1024, bytes: 1700 * 1024 } } } as const;
    show(overview([], { last }), { step: "done" });
    expect(screen.getByText(/600 KB/)).toBeInTheDocument();
  });

  it("leads on to what had no room in the bin", () => {
    show(overview([pair("a.jpg")], { last: { ...cleared, left: { no_room: 1 } } }), { step: "done" });
    expect(screen.getByText(/no room for them in the Recycle Bin/)).toBeInTheDocument();
    expect(screen.getByTestId(SIMPLE_GO_ON)).toHaveTextContent("Go on with 1 file");
  });

  it("says why files are left, and offers the rest", () => {
    const last = { ...cleared, left: { stopped: 1, staying_file_gone: 2 } };
    show(overview([pair("a.jpg")], { last }), { step: "done" });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("5 files");
    expect(screen.getByRole("heading", { name: /^3 files/ })).toBeInTheDocument();
    fireEvent.click(screen.getByTestId(SIMPLE_GO_ON));
    expect(useSimple.getState().isAsking).toBe(true);
  });
});
