// The page itself: what is asked before a file goes, and that nothing jumps under the pointer.

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { file, overview, pair, PLACES } from "@/lib/simple/testFixtures";
import type { Cleared, Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import {
  SIMPLE_AGAIN,
  SIMPLE_CLEAR,
  SIMPLE_GO_ON,
  SIMPLE_AWAY,
  SIMPLE_GONE_TICK,
  SIMPLE_KEEP,
  SIMPLE_KEPT,
  SIMPLE_LARGE,
  SIMPLE_NEXT,
  SIMPLE_NO_ROOM,
  SIMPLE_NOT_NOW,
  SIMPLE_NOTE,
  SIMPLE_OPEN_BIN,
  SIMPLE_OTHER,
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
    expect(clear).toHaveBeenLastCalledWith({ files: 1, paths: ["D:\\sent\\a.jpg"], forGood: 0, goneDrives: [], awayDrives: [] });

    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    fireEvent.click(screen.getByTestId(SIMPLE_YES));
    expect(clear).toHaveBeenLastCalledWith({
      files: 2,
      paths: ["D:\\sent\\a.jpg", "X:\\x.jpg"],
      forGood: 1,
      goneDrives: ["X:"],
      awayDrives: [],
    });
  });

  it("cannot be answered with yes while nothing would go", () => {
    show(overview([onStick], { drives }), { step: "found", isAsking: true, rooms: {} });
    expect(screen.getByTestId(SIMPLE_YES)).toBeDisabled();
  });

  it("names the files on a drive where nothing can go, with nothing to tick", () => {
    const stuck = { "X:": { kind: "away", size: null }, "D:": { kind: "missed", size: 9000 } } as const;
    show(overview([onStick, pair("a.jpg")], { drives: stuck }), { step: "found", isAsking: true, rooms: {} });
    const [away, missed] = screen.getAllByTestId(SIMPLE_AWAY);
    expect(away).toHaveTextContent("1 file is on a drive that does not answer");
    expect(missed).toHaveTextContent("1 file is on a drive whose Recycle Bin did not take a file");
    expect(screen.queryByTestId(SIMPLE_GONE_TICK)).toBeNull();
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

  it("asks again when more files would be gone for good than at the tick", async () => {
    const asleep = pair("y.jpg", { copy: file("C:\\nas\\y.jpg"), drive: "C:\\nas" });
    const silent = { ...drives, "C:\\nas": { kind: "away", size: null } } as const;
    show(overview([onStick, asleep], { drives: silent }), { step: "found", isAsking: true, rooms: {} });
    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    expect(screen.getByTestId(SIMPLE_YES)).toBeEnabled();
    // The folder answers while the question is open: it leads to the same place.
    act(() => useSimple.setState({ result: overview([onStick, { ...asleep, drive: "X:" }], { drives }) }));
    expect(screen.getByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
    expect(screen.getByTestId(SIMPLE_YES)).toBeDisabled();
  });

  it("forgets the ticks when it is closed", async () => {
    show(overview([onStick], { drives }), { step: "found", isAsking: true, rooms: {} });
    fireEvent.click(screen.getByTestId(SIMPLE_GONE_TICK));
    fireEvent.click(screen.getByTestId(SIMPLE_NOT_NOW));
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    expect(await screen.findByTestId(SIMPLE_GONE_TICK)).not.toBeChecked();
  });
});

describe("the question, while it still reads the list", () => {
  const D = { "D:": { kind: "bin", size: 5000 } } as const;
  const old = overview([pair("a.jpg"), pair("b.jpg")], { drives: D });
  const yes = () => screen.getByTestId(SIMPLE_YES);
  const soon = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 30))));

  it("does not go on with the older list when the user looks at another window meanwhile", async () => {
    let answer: () => void = () => undefined;
    const now = overview([pair("a.jpg")], { drives: D });
    show(old, { step: "found" });
    api.getBinRoom.mockResolvedValue({ "D:": 5000 });
    api.getCleaning.mockReturnValue(new Promise((resolve) => (answer = () => resolve({ found: now }))));
    fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
    fireEvent.focus(window);
    await soon();
    expect(yes()).toBeDisabled();
    answer();
    await press(SIMPLE_YES);
    expect(clear).toHaveBeenLastCalledWith(expect.objectContaining({ files: 1 }));
  });

  it("is not opened for an answer by what the question before it was still looking at", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      show(old, { step: "found" });
      api.getBinRoom.mockResolvedValue({ "D:": 1000 });
      fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
      await vi.waitFor(() => expect(yes()).toBeEnabled());
      await act(async () => void fireEvent.focus(window));
      fireEvent.click(screen.getByTestId(SIMPLE_NOT_NOW));
      api.getCleaning.mockReturnValue(new Promise(() => undefined));
      fireEvent.click(screen.getByTestId(SIMPLE_CLEAR));
      await act(async () => void (await vi.advanceTimersByTimeAsync(10_000)));
      expect(yes()).toBeDisabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("cannot be answered while a part of the list is missing", () => {
    const rest = { videos: 0, kept: 0, kinds: { same_file: { files: 1, bytes: 1000 } } };
    show(overview([pair("a.jpg")], { rest }), { step: "found", isAsking: true, rooms: {} });
    expect(yes()).toBeDisabled();
    act(() => useSimple.setState({ result: overview([pair("a.jpg")]) }));
    expect(yes()).toBeEnabled();
  });
});

describe("an answer that takes long", () => {
  it.each([
    ["when the app is opened", { step: "wait", open: async () => undefined }],
    ["on the way back from All tools", { step: "found", isOld: true }],
  ] as const)("does not leave the page empty %s", async (_, over) => {
    show(overview([pair("a.jpg")]), over);
    expect(screen.queryByText("One moment…")).toBeNull();
    expect(await screen.findByText("One moment…")).toBeVisible();
    act(() => useSimple.setState({ step: "found", isOld: false }));
    expect(screen.queryByText("One moment…")).toBeNull();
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

describe("copies that are too large for the bin", () => {
  it("are named where the other files are that stay, and only when there are some", () => {
    show(overview([pair("a.jpg")], { too_large: 3 }), { step: "found" });
    expect(screen.getByText("3 copies that are too large")).toBeInTheDocument();
    expect(screen.getByText(/Windows would delete them for good at once, so they stay/)).toBeInTheDocument();
    act(() => useSimple.setState({ result: overview([pair("a.jpg")]) }));
    expect(screen.queryByText(/too large/)).toBeNull();
  });

  it("are not denied when nothing else can go", () => {
    show(overview([], { too_large: 1 }), { step: "nothing" });
    expect(screen.queryByText(/None of the 100 files is a certain copy/)).toBeNull();
    expect(screen.getByText("1 copy is too large for the Recycle Bin, so it stays.")).toBeInTheDocument();
    expect(screen.getByText("1 copy that is too large")).toBeInTheDocument();
  });
});

describe("numbers that may still change", () => {
  it("are shown with the reason, on the page of pairs too", () => {
    // Also when the disk has said something before: that may be old.
    show(overview([pair("a.jpg")], { too_large: 0, is_disk_late: true }), { step: "found" });
    expect(screen.getByTestId(SIMPLE_NOTE)).toHaveTextContent("A drive has not answered yet");
    expect(screen.queryByText(/copies that are too large/)).toBeNull();
    act(() => useSimple.setState({ step: "look" }));
    expect(screen.getByTestId(SIMPLE_NOTE)).toHaveTextContent("A drive has not answered yet");
    act(() => useSimple.setState({ result: overview([pair("a.jpg")]) }));
    expect(screen.queryByTestId(SIMPLE_NOTE)).toBeNull();
  });

  it("are not kept back when the list cannot be read, and what went wrong before comes first", () => {
    show(overview([pair("a.jpg")]), { step: "found", unread: "busy" });
    expect(screen.getByTestId(SIMPLE_NOTE)).toHaveTextContent("The last result cannot be read right now");
    act(() => useSimple.setState({ unread: "damaged" }));
    expect(screen.getByTestId(SIMPLE_NOTE)).toHaveTextContent("is damaged");
    act(() => useSimple.setState({ note: { key: "run_no_room" } }));
    expect(screen.getByTestId(SIMPLE_NOTE)).not.toHaveTextContent("cannot be read");
  });
});

describe("a result of an older version", () => {
  const startSearch = vi.fn();
  const scanned = { folders: ["D:\\", "H:\\"], at: "2026-11-01T10:00:00" };

  it("starts one new search in the places of the last one", () => {
    show(overview([], { is_older: true, scanned }), { step: "older", startSearch });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("older version of the app");
    expect(screen.getByText(/in Data \(D:\) and home \(H:\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId(SIMPLE_AGAIN));
    expect(startSearch).toHaveBeenCalledWith(["D:\\", "H:\\"]);
  });

  it("still says what became of a clearing that was cut off, and offers none of it", () => {
    const last = {
      files: 2, bytes: 4 * 1024 ** 2, places: { "D:": { kind: "bin", size: null, bytes: 4 * 1024 ** 2 } },
      left: { interrupted: 3 }, left_drives: {}, interrupted: true,
    } as const;
    show(overview([], { is_older: true, scanned, last }), { step: "older" });
    expect(screen.getByRole("heading", { name: "The clearing was interrupted. 2 files cleared" })).toBeInTheDocument();
    expect(screen.getByText("The clearing was interrupted before these were done")).toBeInTheDocument();
    expect(screen.getByTestId(SIMPLE_OPEN_BIN)).toBeInTheDocument();
    expect(screen.queryByTestId(SIMPLE_GO_ON)).toBeNull();
    expect(screen.queryByText(/A copy of each one is still there/)).toBeNull();
    expect(screen.queryByText(/then choose “Empty Recycle Bin”/)).toBeNull();
  });

  const cleared = (places: Cleared["places"], left: Cleared["left"] = {}): Cleared =>
    ({ files: 2, bytes: 4096, places, left, left_drives: {} });

  it("warns before a bin is emptied, and says what cannot be put back", () => {
    const last = cleared({
      "H:": { kind: "nas_bin", size: null, bytes: 2048 },
      "X:": { kind: "gone", size: null, bytes: 1024 },
    });
    show(overview([], { is_older: true, scanned, last }), { step: "older" });
    expect(screen.getByRole("heading", { name: "Do not empty the recycle bin yet" })).toBeInTheDocument();
    expect(screen.getByText("home (H:): 2 KB went to the recycle bin on the NAS.")).toBeInTheDocument();
    expect(screen.getByText("Drive (X:): 1 KB was deleted for good and cannot be put back.")).toBeInTheDocument();
    // The one on the desktop holds none of them.
    expect(screen.queryByTestId(SIMPLE_OPEN_BIN)).toBeNull();
  });

  it("promises no way back for files that were deleted for good", () => {
    const last = cleared({ "X:": { kind: "gone", size: null, bytes: 4096 } });
    show(overview([], { is_older: true, scanned, last }), { step: "older" });
    expect(screen.getByText(/checked less strictly/)).toBeInTheDocument();
    expect(screen.queryByText(/recycle bin/i)).toBeNull();
  });

  it("gives no advice that needs a button of another page", () => {
    show(overview([], { is_older: true, scanned, last: cleared({}, { no_room: 1, away: 2 }) }), { step: "older" });
    expect(screen.getByText("There was no room for them in the Recycle Bin")).toBeInTheDocument();
    expect(screen.getByText("Its drive or folder did not answer")).toBeInTheDocument();
  });

  it("leads to the places when nobody knows where it looked", () => {
    show(overview([], { is_older: true, scanned: { folders: [], at: null } }), { step: "older" });
    expect(screen.queryByTestId(SIMPLE_AGAIN)).toBeNull();
    expect(screen.queryByText(/Looked through/)).toBeNull();
    expect(screen.getByTestId(SIMPLE_OTHER)).toHaveClass("pri");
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

  it("names the drive whose Recycle Bin the user has to look at", () => {
    show(overview([], { last: { ...cleared, missed_drives: { "D:": 3 } } }), { step: "done" });
    expect(screen.getByText(/did not land in the Recycle Bin of .*D/)).toBeInTheDocument();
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

  it.each([
    ["room_unknown", /did not say how much room/, "Go on with 1 file"],
    ["too_large", /Larger than the Recycle Bin/, "again"],
    ["no_bin_here", /cannot put it into the Recycle Bin/, "again"],
  ])("does not tell the user to empty the bin when that does not help: %s", (reason, words, button) => {
    show(overview([pair("a.jpg")], { last: { ...cleared, left: { [reason]: 1 } } }), { step: "done" });
    expect(screen.getByText(words)).toBeInTheDocument();
    expect(screen.getByTestId(SIMPLE_GO_ON)).toHaveTextContent(new RegExp(button));
    expect(screen.queryByText(/Empty it/)).not.toBeInTheDocument();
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
