// What the simple way does when an answer is late, says no, or never comes.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderHook } from "@testing-library/react";

import { CONNECTION_LOST_MSG } from "@/hooks/useScanSSE";
import { totalsOf } from "@/lib/simple/numbers";
import { questionOf } from "@/lib/simple/question";
import { overview, pair, PLACES } from "@/lib/simple/testFixtures";
import type { Overview } from "@/lib/simple/types";

const api = vi.hoisted(() => ({
  getCleaning: vi.fn(),
  getPlaces: vi.fn(),
  getSettings: vi.fn(),
  patchSettings: vi.fn(),
  keepCopy: vi.fn(),
  startClearing: vi.fn(),
  getClearing: vi.fn(),
  getBinRoom: vi.fn(),
  stopClearing: vi.fn(),
  startScan: vi.fn(),
}));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), ...api }));

const { followSearch, useSimple } = await import("./simple");
const { useBeforeUnloadGuard } = await import("@/hooks/useBeforeUnloadGuard");
const { useAppStore } = await import("./useAppStore");
const { useI18nStore } = await import("@/i18n/useI18nStore");

const simpleAtFirst = useSimple.getState();
const appAtFirst = useAppStore.getState();
const LAST = { files: 2, bytes: 2000, places: {}, left: {}, left_drives: {} };
const idle = { running: false };
const OWN = overview([]).list_path;
const ended = (over = {}) => ({ running: false, list_path: OWN, total: 2, done: 2, bytes: 1, error: null, ...over });
const yes = (files: number, over = {}) => ({ files, paths: [], forGood: 0, goneDrives: [], awayDrives: [], ...over });
const pathOf = (at: number) => found!.pairs[at].copy.path;

const state = () => useSimple.getState();
const scan = (over: object) =>
  useAppStore.setState((app) => ({ scan: { ...app.scan, ...over } }) as never);
const settled = () => vi.waitFor(() => expect(state().step).not.toBe("looking"));

let found: Overview | null;

const older = (over: Partial<Overview> = {}) =>
  overview([], { is_older: true, scanned: { folders: ["H:\\"], at: "2026-11-01T10:00:00" }, ...over });

beforeEach(() => {
  vi.clearAllMocks();
  useSimple.setState(simpleAtFirst, true);
  useAppStore.setState(appAtFirst, true);
  found = overview([pair("a.jpg"), pair("b.jpg")]);
  api.getCleaning.mockImplementation(async () => ({ found }));
  api.getPlaces.mockResolvedValue(PLACES);
  api.getSettings.mockResolvedValue({});
  api.patchSettings.mockResolvedValue({ updated: 1 });
  api.keepCopy.mockResolvedValue(undefined);
  api.startClearing.mockResolvedValue(undefined);
  api.stopClearing.mockResolvedValue(undefined);
  api.getClearing.mockResolvedValue(idle);
  api.startScan.mockResolvedValue({ task_id: "t1" });
});

describe("opening", () => {
  it("shows the last result at once, though a drive is still asleep", async () => {
    let wakeUp: (places: typeof PLACES) => void = () => undefined;
    api.getPlaces.mockReturnValue(new Promise((resolve) => (wakeUp = resolve)));
    await state().open();
    expect(state().step).toBe("found");
    // Stop works while the search waits for the drive, and nothing starts afterwards.
    const search = state().startSearch(["D:\\"]);
    await state().stopSearch();
    expect(state()).toMatchObject({ step: "start", note: { key: "start_stopped" } });
    wakeUp(PLACES);
    await search;
    expect(api.startScan).not.toHaveBeenCalled();
    expect(state().places).toEqual(PLACES);
  });

  it("says that the last result is of an older version, also when its clearing was cut off", async () => {
    found = older({ last: { ...LAST, interrupted: true } });
    await state().open();
    expect(state()).toMatchObject({ step: "older", result: found });
    // The way back from the page of places, and from the full screen.
    state().otherPlaces();
    await vi.waitFor(() => expect(state().choice.chosen).toEqual(["H:\\"]));
    state().goHome();
    expect(state().step).toBe("older");
    await state().refresh();
    expect(state().step).toBe("older");
  });

  it("prefers a result that still counts to an older one of the full screen", async () => {
    useAppStore.setState((app) => ({ manifest: { ...app.manifest, path: "D:\\old.sqlite" } }));
    const old = older({ list_path: "D:\\old.sqlite" });
    api.getCleaning.mockImplementation(async (path?: string) => ({ found: path ? old : found }));
    await state().open();
    expect(state()).toMatchObject({ step: "found", result: found });
    // Both older, and no list of its own: the one that is open.
    for (found of [older(), null]) {
      await state().refresh();
      expect(state()).toMatchObject({ step: "older", result: old });
    }
  });

  it("goes on with a clearing that runs, as after the page was loaded again", async () => {
    api.getClearing
      .mockResolvedValueOnce(ended({ running: true }))
      .mockResolvedValueOnce(ended());
    found = overview([], { last: LAST });
    await state().open();
    expect(api.getClearing).toHaveBeenCalledTimes(2);
    expect(state()).toMatchObject({ step: "done", isNewForAll: true });
  });
});

describe("a list that cannot be read for a while", () => {
  const busy = new Error("HTTP 503: list_unreadable");
  let stop: () => void = () => undefined;
  beforeEach(() => void vi.useFakeTimers());
  afterEach(async () => {
    stop();
    useSimple.setState({ unread: null });
    await vi.advanceTimersByTimeAsync(5000); // nothing waits any more
    vi.useRealTimers();
  });

  it("is told, and shown as soon as it can be read: nobody is asked to start all over", async () => {
    found = overview([pair("a.jpg")], { last: { ...LAST, interrupted: true } });
    api.getCleaning.mockRejectedValueOnce(busy).mockRejectedValueOnce(busy);
    await state().open();
    expect(state()).toMatchObject({ step: "start", unread: "busy", places: PLACES, note: null });
    await vi.advanceTimersByTimeAsync(5000);
    expect(state()).toMatchObject({ step: "done", unread: null, isNewForAll: true, result: found });
    expect(api.getCleaning).toHaveBeenCalledTimes(3);
  });

  it("leaves the search alone that the user started instead", async () => {
    api.getCleaning.mockRejectedValue(busy);
    await state().open();
    await state().startSearch(["D:\\"]);
    api.getCleaning.mockImplementation(async () => ({ found }));
    await vi.advanceTimersByTimeAsync(5000);
    expect(state().step).toBe("looking");
  });

  it("does not leave the last numbers there without a word", async () => {
    await state().open();
    api.getCleaning.mockRejectedValueOnce(busy);
    await state().refresh();
    expect(state()).toMatchObject({ step: "found", unread: "busy", result: found });
    found = overview([pair("b.jpg")]);
    await vi.advanceTimersByTimeAsync(5000);
    expect(state()).toMatchObject({ step: "found", unread: null, result: found });
  });

  it("does not make a search that has ended look like one that failed", async () => {
    stop = followSearch();
    await state().open();
    await state().startSearch(["D:\\"]);
    found = overview([pair("new.jpg")], { scanned: { folders: ["D:\\"], at: "2026-12-28T00:00:00" } });
    api.getCleaning.mockRejectedValueOnce(busy).mockRejectedValueOnce(busy);
    scan({ status: "finished", outputPath: PLACES.list_path });
    await vi.advanceTimersByTimeAsync(10);
    expect(state()).toMatchObject({ step: "start", unread: "busy", note: null });
    await vi.advanceTimersByTimeAsync(5000);
    expect(state()).toMatchObject({ step: "found", unread: null, isNewForAll: true, result: found });
  });

  it("is not read again and again when it is damaged", async () => {
    await state().open();
    api.getCleaning.mockRejectedValue(new Error('HTTP 422: {"code":"list_damaged"}'));
    for (const read of [() => state().refresh(), () => state().open()]) {
      await read();
      // Its last numbers are of no use: nothing can be cleared from it.
      expect(state()).toMatchObject({ unread: "damaged", step: "start", result: null, note: null });
      const calls = api.getCleaning.mock.calls.length;
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.getCleaning.mock.calls.length).toBe(calls);
    }
  });

  it("closes the question with the same words", async () => {
    await state().open();
    api.getCleaning.mockRejectedValueOnce(busy);
    state().ask(true);
    await vi.advanceTimersByTimeAsync(10);
    expect(state()).toMatchObject({ step: "found", isAsking: false, unread: "busy", note: null });
  });

  it("still leads to a clearing that runs", async () => {
    api.getCleaning.mockRejectedValueOnce(busy);
    api.getClearing.mockResolvedValueOnce(ended({ running: true })).mockResolvedValueOnce(ended());
    found = overview([], { last: LAST });
    await state().open();
    expect(state()).toMatchObject({ step: "done", unread: null });
  });
});

describe("a disk that answers late", () => {
  it("is asked again after a pause, and less often the longer it takes", async () => {
    vi.useFakeTimers();
    try {
      const whole = overview([pair("a.jpg")], { too_large: 1 });
      let now = overview([pair("a.jpg"), pair("b.jpg")], { too_large: null, is_disk_late: true });
      api.getCleaning.mockImplementation(async () => ({ found: now }));
      await state().open();
      await vi.advanceTimersByTimeAsync(500);
      expect(api.getCleaning).toHaveBeenCalledTimes(1);
      api.getCleaning.mockClear();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.getCleaning.mock.calls.length).toBeLessThan(15);
      now = whole;
      await vi.advanceTimersByTimeAsync(20_000);
      expect(state().result).toEqual(whole);
      // The whole list is read only once, when there is something new to show.
      const asked = api.getCleaning.mock.calls.map(([, part]) => part);
      expect(asked.filter((part) => part !== "first")).toEqual(["all"]);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.getCleaning.mock.calls.length).toBe(asked.length);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("while nobody looks at the page", () => {
  const cannot = async () => Promise.reject(new Error('HTTP 503: {"code":"list_unreadable"}'));
  const late = async () => ({ found: overview([pair("a.jpg")], { is_disk_late: true }) });
  const inPart = async (_path: unknown, part: unknown) => {
    if (part === "all") throw new Error('HTTP 503: {"code":"list_unreadable"}');
    return { found: overview([pair("a.jpg")], { rest: { videos: 0, kept: 0, kinds: {} } }) };
  };
  const hide = (isHidden: boolean) =>
    Object.defineProperty(document, "hidden", { value: isHidden, configurable: true });
  const useAll = (isAll: boolean) => useSimple.setState({ view: isAll ? "all" : "simple" });
  afterEach(() => {
    hide(false);
    useAll(false);
  });

  it.each([
    ["a list in use", "another window", cannot, hide],
    ["a list in use", "All tools", cannot, useAll],
    ["a disk that is late", "another window", late, hide],
    ["a disk that is late", "All tools", late, useAll],
    ["the rest of a list", "another window", inPart, hide],
  ])("does not go on asking about %s behind %s, but as soon as the user is back", async (_, __, answer, leave) => {
    vi.useFakeTimers();
    try {
      api.getCleaning.mockImplementation(answer as never);
      await state().open();
      leave(true);
      await vi.advanceTimersByTimeAsync(20_000); // what was asked before that is over
      api.getCleaning.mockClear();
      await vi.advanceTimersByTimeAsync(3600_000);
      expect(api.getCleaning).not.toHaveBeenCalled();
      api.getCleaning.mockImplementation(async () => ({ found }));
      leave(false);
      await vi.advanceTimersByTimeAsync(2000);
      expect(state()).toMatchObject({ unread: null, result: found });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("a long list, which comes in two pieces", () => {
  const REST = { videos: 0, kept: 0, kinds: { same_file: { files: 1, bytes: 1000 } } };
  /** Only the first pair of `whole`, and the sums of the others. */
  const firstOf = (whole: Overview): Overview => ({ ...whole, pairs: whole.pairs.slice(0, 1), examples: [0], rest: REST });
  const asked = () => api.getCleaning.mock.calls.map(([, part]) => part);
  let bring: (whole: Overview | null) => void;
  const later = () => new Promise((resolve) => (bring = (whole) => resolve({ found: whole })));

  beforeEach(() => {
    api.getCleaning.mockImplementation((_path, part) =>
      part === "all"
        ? later()
        : Promise.resolve({ found: part === "question" ? found : found && firstOf(found) })
    );
  });
  afterEach(async () => {
    api.getCleaning.mockResolvedValue({ found: null });
    bring(null); // nothing waits any more
    await vi.waitFor(() => expect(state().result?.rest ?? null).toBeNull());
  });

  it("opens on the first piece, with the numbers of the whole list, and fetches the rest", async () => {
    await state().open();
    expect(state().step).toBe("found");
    expect(state().result?.pairs).toHaveLength(1);
    const before = totalsOf(state().result!);
    bring(found);
    await vi.waitFor(() => expect(state().result).toEqual(found));
    expect(totalsOf(state().result!)).toEqual(before);
    expect(before.files).toBe(2);
  });

  it("asks nothing, and clears nothing, before the whole list is here", async () => {
    await state().open();
    let answer: () => void = () => undefined;
    api.getCleaning.mockImplementation((_path, part) =>
      part === "question" ? new Promise((resolve) => (answer = () => resolve({ found }))) : later()
    );
    state().ask(true);
    await state().clear(yes(1, { paths: [pathOf(0)] }));
    expect(api.startClearing).not.toHaveBeenCalled();
    expect(state()).toMatchObject({ isAsking: true, rooms: null });
    await vi.waitFor(() => expect(asked()).toContain("question"));
    answer();
    await vi.waitFor(() => expect(state().rooms).toEqual({}));
    expect(state().result).toEqual(found);
  });

  it("asks about the list as it is when the user asks", async () => {
    await state().open();
    bring(found);
    await vi.waitFor(() => expect(state().result?.rest).toBeNull());
    found = overview([pair("only this one is left.jpg")]);
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({}));
    expect(state().result).toEqual(found);
  });

  it("closes the question when nothing is left to clear, or the list cannot be read", async () => {
    await state().open();
    const list = found;
    found = overview([]);
    state().ask(true);
    await vi.waitFor(() => expect(state().isAsking).toBe(false));
    expect(state()).toMatchObject({ step: "nothing", note: { key: "run_changed" } });
    useSimple.setState({ result: list, step: "found" });
    api.getCleaning.mockRejectedValue(new Error("locked database"));
    state().ask(true);
    await vi.waitFor(() => expect(state().isAsking).toBe(false));
    expect(state()).toMatchObject({ step: "found", unread: "busy", note: null });
    api.getCleaning.mockResolvedValue({ found: list });
    await vi.waitFor(() => expect(state().unread).toBeNull(), 3000);
  });

  it("does not put a part of the list in the place of the whole one while it asks", async () => {
    await state().open();
    let late: () => void = () => undefined;
    const part = firstOf(found!);
    api.getCleaning.mockImplementationOnce(() => new Promise((resolve) => (late = () => resolve({ found: part }))));
    const refreshed = state().refresh("first");
    await vi.waitFor(() => expect(api.getCleaning.mock.lastCall?.[1]).toBe("first"));
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({}));
    late();
    await refreshed;
    expect(state().result?.rest).toBeNull();
    state().ask(false);
  });

  it("does not go back to an older list when the question was closed", async () => {
    await state().open();
    let late: () => void = () => undefined;
    const old = found;
    api.getCleaning.mockImplementation(
      (_path, part) => part === "question" ? new Promise((resolve) => (late = () => resolve({ found: old }))) : later()
    );
    state().ask(true);
    await vi.waitFor(() => expect(asked()).toContain("question"));
    state().ask(false);
    const other = overview([pair("new.jpg")], { list_path: "D:\\other.sqlite" });
    useSimple.setState({ result: other });
    late(); // it read the list that is not shown any more, and does so once more
    await vi.waitFor(() => expect(asked().filter((part) => part === "question")).toHaveLength(2));
    late();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(state().result).toBe(other);
  });

  it("does not let the rest that comes late bring back what the user kept meanwhile", async () => {
    await state().open();
    await vi.waitFor(() => expect(asked()).toContain("all"));
    const old = structuredClone(found!);
    const late = bring;
    await state().keepToo(state().result!.pairs[0], true);
    found = { ...old, pairs: [{ ...old.pairs[0], kept: true }, old.pairs[1]] };
    late(old);
    await vi.waitFor(() => expect(bring).not.toBe(late));
    expect(state().result?.pairs[0].kept).toBe(true);
    bring(found);
    await vi.waitFor(() => expect(state().result).toEqual(found));
  });

  it("fetches the rest again when that failed", async () => {
    vi.useFakeTimers();
    try {
      let tries = 0;
      api.getCleaning.mockImplementation(async (_path, part) => {
        if (part !== "all") return { found: firstOf(found!) };
        tries += 1;
        if (tries === 1) throw new Error("locked database");
        return { found };
      });
      await state().open();
      await vi.advanceTimersByTimeAsync(5000);
      expect(state().result).toEqual(found);
      expect(tries).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("the search", () => {
  let stop: () => void;
  beforeEach(async () => {
    stop = followSearch();
    await state().open();
    await state().startSearch(["D:\\", "D:\\Downloads", "H:\\"]);
  });
  afterEach(() => stop());

  it("looks in each place once, and marks copies by itself", () => {
    expect(state().step).toBe("looking");
    const [request] = api.startScan.mock.calls[0];
    expect(Object.values(request.sources)).toEqual(["D:\\", "H:\\"]);
    expect(request).toMatchObject({
      output_path: PLACES.list_path,
      auto_select_enabled: true,
      auto_select_aggressive_delete: true,
    });
    // Catches: a rule switched off in the full window changed what this page calls a copy.
    expect(request.auto_select_confirm_below).toBe("high");
    expect(request.auto_select_rules).toEqual({});
  });

  it("asks for the scan log in the language of the page, also after a change (#945)", async () => {
    useI18nStore.setState({ locale: "zh_TW" });
    await state().startSearch(["D:\\"]);
    useI18nStore.setState({ locale: "en" });
    await state().startSearch(["D:\\"]);
    const asked = api.startScan.mock.calls.slice(-2).map(([request]) => request.locale);
    expect(asked).toEqual(["zh_TW", "en"]);
  });

  it("opens the new result", async () => {
    found = overview([pair("new.jpg")], { scanned: { folders: ["D:\\"], at: "2026-12-28T00:00:00" } });
    scan({ status: "finished", outputPath: PLACES.list_path });
    await settled();
    expect(state()).toMatchObject({ step: "found", isNewForAll: true, note: null });
    expect(state().result?.pairs[0].copy.path).toContain("new.jpg");
    // The full screen must not open its own window for the same scan later.
    expect(useAppStore.getState().scan.status).toBe("idle");
  });

  it("keeps the last result when a scan of the full screen looked for no copies", async () => {
    api.getCleaning.mockImplementation(async (path?: string) => ({ found: path ? null : found }));
    scan({ status: "finished", outputPath: "D:\\other.sqlite" });
    await settled();
    expect(state()).toMatchObject({ step: "found", result: found });
  });

  it.each([
    ["start_stopped", { status: "cancelled" }],
    ["start_failed", { status: "failed", error: "no room" }],
    ["start_away", { status: "failed", error: "Source directory not found: H:\\" }],
    ["start_lost", { status: "failed", error: CONNECTION_LOST_MSG }],
    // No photo in these places: there is no list.
    ["start_empty", { status: "finished", outputPath: null }],
  ])("goes back to the places with %s", async (key, end) => {
    scan(end);
    await settled();
    expect(state()).toMatchObject({ step: "start", note: { key } });
  });
});

describe("the room in the Recycle Bin", () => {
  const D = { "D:": { kind: "bin", size: 5000 } } as const;

  it("is asked for each question anew, and only of drives whose bin has a known size", async () => {
    found = overview([pair("a.jpg")], { drives: { ...D, "E:": { kind: "bin", size: null }, "X:": { kind: "gone", size: null } } });
    await state().open();
    api.getBinRoom.mockResolvedValueOnce({ "D:": 10 }).mockResolvedValueOnce({ "D:": 4000 });
    state().ask(true);
    expect(state().rooms).toBeNull();
    await vi.waitFor(() => expect(state().rooms).toEqual({ "D:": 10 }));
    expect(api.getBinRoom).toHaveBeenCalledWith(["D:"]);
    state().ask(false);
    state().ask(true);
    expect(state().rooms).toBeNull();
    await vi.waitFor(() => expect(state().rooms).toEqual({ "D:": 4000 }));
    expect(api.getCleaning.mock.lastCall).toEqual([OWN, "question"]);
  });

  it("reads the list again when a bin was turned off since", async () => {
    found = overview([pair("a.jpg")], { drives: D });
    await state().open();
    const off = overview([pair("a.jpg")], { drives: { "D:": { kind: "gone", size: null } } });
    api.getCleaning.mockResolvedValueOnce({ found }).mockResolvedValueOnce({ found: off });
    api.getBinRoom.mockResolvedValueOnce({});
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({}));
    expect(state().result?.drives["D:"].kind).toBe("gone");
  });

  it("reads the list again when a drive did not answer, which may be there now", async () => {
    found = overview([pair("a.jpg")], { drives: { "D:": { kind: "away", size: null } } });
    await state().open();
    found = overview([pair("a.jpg")], { drives: D });
    api.getBinRoom.mockResolvedValueOnce({ "D:": 4000 });
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({ "D:": 4000 }));
    expect(state().result?.drives["D:"].kind).toBe("bin");
  });

  /** The question is open, and has said that "a.jpg" with its 1000 bytes has no room. */
  async function askAboutAFullBin(): Promise<void> {
    found = overview([pair("a.jpg")], { drives: D });
    await state().open();
    api.getBinRoom.mockResolvedValue({ "D:": 0 });
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({ "D:": 0 }));
    api.getBinRoom.mockClear();
  }

  it("looks until Windows is done with emptying the bin", async () => {
    await askAboutAFullBin();
    vi.useFakeTimers();
    try {
      // Twice the same answer does not mean that Windows is done.
      for (const room of [0, 0, 4900]) api.getBinRoom.mockResolvedValueOnce({ "D:": room });
      const followed = state().followBins();
      await vi.runAllTimersAsync();
      await followed;
      expect(state().rooms).toEqual({ "D:": 4900 });
      expect(api.getBinRoom).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks one thing after the other, so that no old answer comes late", async () => {
    await askAboutAFullBin();
    let answer: (rooms: object) => void = () => undefined;
    api.getBinRoom.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    void state().followBins();
    await vi.waitFor(() => expect(api.getBinRoom).toHaveBeenCalledTimes(1));
    const second = state().followBins();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(api.getBinRoom).toHaveBeenCalledTimes(1);
    answer({ "D:": 1 });
    await vi.waitFor(() => expect(api.getBinRoom).toHaveBeenCalledTimes(2));
    answer({ "D:": 4000 });
    await second;
    expect(state().rooms).toEqual({ "D:": 4000 });
  });

  it("reads the list again when the user is back and a disk had been late", async () => {
    const late = overview([pair("a.jpg")], { drives: { "D:": { kind: "away", size: null } }, is_disk_late: true });
    await state().open();
    api.getCleaning.mockResolvedValueOnce({ found: late });
    state().ask(true);
    await vi.waitFor(() => expect(state().rooms).toEqual({}));
    expect(questionOf(state().result!, state().rooms!)).toMatchObject({ files: 0, gone: [], away: [{ files: 1 }] });
    found = overview([pair("a.jpg")], { drives: D });
    api.getBinRoom.mockResolvedValue({ "D:": 4000 });
    await state().followBins();
    expect(questionOf(state().result!, state().rooms!)).toMatchObject({ files: 1, away: [] });
  });
});

describe("a search that cannot start", () => {
  it("says that another window is looking", async () => {
    await state().open();
    api.startScan.mockRejectedValue(new Error("HTTP 409: A scan is already running (task_id=1)"));
    await state().startSearch(["D:\\"]);
    expect(state()).toMatchObject({ step: "start", note: { key: "start_busy" } });
  });
});

describe("keep this one too", () => {
  beforeEach(() => state().open());

  it("shows it at once, and takes it back when it was not saved", async () => {
    api.keepCopy.mockRejectedValue(new Error("locked database"));
    const [first] = state().result!.pairs;
    const saved = state().keepToo(first, true);
    expect(state().result!.pairs[0].kept).toBe(true);
    await saved;
    expect(state().result!.pairs[0].kept).toBe(false);
    expect(state().note).toMatchObject({ key: "see_keep_failed" });
  });

  it("is saved before the clearing starts", async () => {
    let save = () => undefined as void;
    api.keepCopy.mockReturnValue(new Promise<void>((resolve) => (save = resolve)));
    void state().keepToo(state().result!.pairs[0], true);
    const cleared = state().clear(yes(1, { paths: [pathOf(1)] }));
    await Promise.resolve();
    expect(api.startClearing).not.toHaveBeenCalled();
    save();
    await cleared;
    expect(api.startClearing).toHaveBeenCalledWith(found!.list_path, [pathOf(1)], 1, [], []);
  });
});

describe("keep this one too, and an answer that comes late", () => {
  let finish: (how: "saved" | "failed") => void;
  let saved: Promise<void>;
  beforeEach(async () => {
    await state().open();
    api.keepCopy.mockReturnValue(
      new Promise<void>((resolve, reject) => {
        finish = (how) => (how === "saved" ? resolve() : reject(new Error("locked database")));
      })
    );
    saved = state().keepToo(state().result!.pairs[0], true);
  });

  it("asks before the page is left", async () => {
    const { unmount } = renderHook(() => useBeforeUnloadGuard());
    const leave = () => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
    expect(leave()).toBe(true);
    finish("saved");
    await saved;
    expect(leave()).toBe(false);
    unmount();
  });

  it("clears nothing when Stop was pressed while it was saved", async () => {
    const cleared = state().clear(yes(1));
    state().stopClearing();
    finish("saved");
    await cleared;
    expect(api.startClearing).not.toHaveBeenCalled();
    expect(state()).toMatchObject({ step: "found", note: { key: "start_stopped" } });
  });

  it("clears nothing when it was not saved", async () => {
    const cleared = state().clear(yes(1));
    finish("failed");
    await cleared;
    expect(api.startClearing).not.toHaveBeenCalled();
    expect(state()).toMatchObject({ step: "found", note: { key: "see_keep_failed" } });
  });

  it("is not undone by a result that was read before", async () => {
    finish("saved");
    await saved;
    api.keepCopy.mockResolvedValue(undefined);
    const old = structuredClone(found!);
    const second = state().result!.pairs[1];
    api.getCleaning.mockImplementationOnce(async () => {
      void state().keepToo(second, true);
      found = { ...old, pairs: old.pairs.map((pair) => ({ ...pair, kept: true })) };
      return { found: old };
    });
    await state().refresh();
    expect(state().result!.pairs.map((pair) => pair.kept)).toEqual([true, true]);
  });

  it("is in the list before the full screen reads it", async () => {
    const loadManifest = vi.fn(async () => undefined);
    useAppStore.setState({ loadManifest } as never);
    const shown = state().toAll();
    await Promise.resolve();
    expect(loadManifest).not.toHaveBeenCalled();
    finish("saved");
    await shown;
    expect(loadManifest).toHaveBeenCalledTimes(1);
  });
});

describe("clearing", () => {
  beforeEach(async () => {
    api.getClearing.mockResolvedValueOnce(idle);
    await state().open();
    api.getClearing.mockResolvedValue(ended());
  });

  it("tells the app to stop, also when Stop was pressed before it had started", async () => {
    let started = () => undefined as void;
    api.startClearing.mockReturnValue(new Promise<void>((resolve) => (started = resolve)));
    const cleared = state().clear(yes(2));
    await vi.waitFor(() => expect(api.startClearing).toHaveBeenCalled());
    state().stopClearing();
    started();
    await cleared;
    expect(api.stopClearing).toHaveBeenCalledTimes(2);
  });

  it("shows the list that was cleared, though the full screen has another one open", async () => {
    useAppStore.setState((app) => ({ manifest: { ...app.manifest, path: "D:\\other.sqlite" } }));
    const cleared = overview([], { last: LAST });
    api.getCleaning.mockImplementation(async (path?: string) => ({
      found: path === OWN ? cleared : overview([pair("other.jpg")]),
    }));
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "done", result: cleared });
  });

  it("does not show the last numbers as those of a clearing that was cut off", async () => {
    api.getClearing.mockResolvedValue(idle);
    found = overview([pair("b.jpg")], { last: LAST });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_interrupted" } });
    expect(state().result).toEqual({ ...found, last: null });
    found = overview([], { last: LAST });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "nothing", note: { key: "run_interrupted" } });
  });

  it("says what went when the app was closed in the middle, also after it was started again", async () => {
    const last = { ...LAST, left: { interrupted: 1 }, interrupted: true };
    api.getClearing.mockResolvedValue(idle);
    found = overview([pair("b.jpg")], { last });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "done", note: null, result: found });
    useSimple.setState({ step: "wait", result: null });
    await state().open();
    expect(state()).toMatchObject({ step: "done", result: found });
  });

  it("goes on when the app is late after the computer has slept, or for longer", async () => {
    vi.useFakeTimers();
    try {
      let isBack = false;
      api.getClearing.mockResolvedValueOnce(ended({ running: true })).mockImplementation(async () => {
        if (!isBack) throw new Error("refused");
        return ended({ running: true, done: 5 });
      });
      // The list says "interrupted" for as long as a clearing runs.
      api.getCleaning.mockImplementation(async () => {
        isBack = true;
        return { found: overview([], { last: { ...LAST, interrupted: true } }) };
      });
      const cleared = state().clear(yes(2));
      await vi.advanceTimersByTimeAsync(0);
      vi.setSystemTime(Date.now() + 3_600_000);
      await vi.advanceTimersByTimeAsync(500);
      expect(api.getCleaning).toHaveBeenCalledTimes(1); // only when the page was opened
      await vi.advanceTimersByTimeAsync(20_000);
      expect(state()).toMatchObject({ step: "clearing", note: null, clearing: { done: 5 } });
      api.getClearing.mockResolvedValue(ended());
      await vi.advanceTimersByTimeAsync(1000);
      await cleared;
      expect(state().step).toBe("done");
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not wait a minute for an app that is gone, when each question takes seconds to fail", async () => {
    vi.useFakeTimers();
    try {
      api.getClearing.mockImplementation(async () => {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        throw new Error("refused");
      });
      api.getCleaning.mockRejectedValue(new Error("refused"));
      const cleared = state().clear(yes(2));
      await vi.advanceTimersByTimeAsync(16_000);
      expect(state().note).toEqual({ key: "run_interrupted" });
      await cleared;
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ["no answer", () => Promise.reject(new Error("HTTP 500"))],
    ["no list", () => Promise.resolve({ found: null })],
  ])("says that the files went when only the result cannot be read: %s", async (_, answer) => {
    api.getCleaning.mockImplementation(answer as never);
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "start", result: null, note: { key: "run_unread" } });
  });

  it("ends on the result", async () => {
    const onStick = pair("x.jpg", { drive: "X:" });
    const onOther = pair("y.jpg", { drive: "Y:" });
    found = overview([pair("a.jpg"), onStick, onOther]);
    await state().refresh();
    const agreedTo = [pathOf(0), pathOf(1)];
    found = overview([], { last: LAST });
    await state().clear(yes(2, { paths: agreedTo, forGood: 1, goneDrives: ["X:"], awayDrives: ["Y:"] }));
    expect(api.startClearing).toHaveBeenCalledWith(found.list_path, agreedTo, 2, ["X:"], ["Y:"]);
    expect(state()).toMatchObject({ step: "done", note: null, isNewForAll: true });
  });

  it("asks again when the list is another one by now", async () => {
    api.getClearing.mockResolvedValue(ended({ error: "list_changed" }));
    found = overview([pair("a.jpg")], { last: LAST });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_changed" } });
  });

  it.each(["no_room", "room_unknown"])("says what is with the bin when that stopped it: %s", async (error) => {
    api.getClearing.mockResolvedValue(ended({ error }));
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: `run_${error}` } });
  });

  it("names the file that did not land in the Recycle Bin", async () => {
    api.getClearing.mockResolvedValue(ended({ error: "gone_for_good:C:/Pictures/a.jpg" }));
    found = overview([pair("a.jpg")], { last: { ...LAST, interrupted: true } });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "done", note: { key: "run_past_bin", params: { path: "C:/Pictures/a.jpg" } } });

    found = overview([pair("a.jpg")], { last: { ...LAST, interrupted: true, past_bin: "C:/Pictures/a.jpg" } });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "done", note: null });
  });

  it("shows what went when an error stopped it, and the error", async () => {
    api.getClearing.mockResolvedValue(ended({ error: "disk I/O error" }));
    found = overview([pair("a.jpg")], { last: { ...LAST, interrupted: true } });
    await state().clear(yes(2));
    expect(state()).toMatchObject({
      step: "done",
      note: { key: "start_failed", params: { error: "disk I/O error" } },
    });
  });

  it("does not show the clearing before this one when an error came before the first file", async () => {
    api.getClearing.mockResolvedValue(ended({ done: 0, error: "disk I/O error" }));
    found = overview([pair("a.jpg")], { last: { ...LAST, interrupted: true } });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_failed" } });
  });

  it("says so when it could not start", async () => {
    api.startClearing.mockRejectedValue(new Error("busy"));
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_failed" } });
  });
});

describe("the full screen", () => {
  it("leaves no old number on the page: what was marked there is not in the list any more", async () => {
    await state().open();
    let answer: () => void = () => undefined;
    useSimple.setState({ view: "all" });
    api.getCleaning.mockReturnValue(new Promise((resolve) => (answer = () => resolve({ found: overview([pair("b.jpg")]) }))));
    state().toSimple();
    expect(state()).toMatchObject({ view: "simple", isOld: true });
    await vi.waitFor(() => expect(api.getCleaning).toHaveBeenCalledTimes(2));
    answer();
    await vi.waitFor(() => expect(state().isOld).toBe(false));
    expect(state().result?.pairs).toHaveLength(1);
  });

  it("is not read again when it shows the list that counts, after an older result", async () => {
    const loadManifest = vi.fn();
    useAppStore.setState({ loadManifest });
    const current = overview([pair("a.jpg")], { list_path: "D:\\now.sqlite" });
    api.getCleaning.mockImplementation(async (path?: string) => ({ found: path ? current : older() }));
    await state().open();
    await state().toAll();
    useAppStore.setState((app) => ({ manifest: { ...app.manifest, path: "D:\\now.sqlite" } }));
    state().toSimple();
    await vi.waitFor(() => expect(state().result).toBe(current));
    await state().toAll();
    expect(loadManifest).not.toHaveBeenCalled();
  });

  it("is not given a list by itself whose marks an older version set", async () => {
    const loadManifest = vi.fn();
    useAppStore.setState({ loadManifest });
    found = older();
    await state().open();
    await state().toAll();
    expect(loadManifest).not.toHaveBeenCalled();
  });

  it("reads the list only when it does not show it yet", async () => {
    const loadManifest = vi.fn(async (path: string) =>
      useAppStore.setState((app) => ({ manifest: { ...app.manifest, path } }))
    );
    useAppStore.setState({ loadManifest } as never);
    await state().open();
    await state().toAll();
    expect(loadManifest).toHaveBeenCalledTimes(1);
    state().toSimple();
    await vi.waitFor(() => expect(state().view).toBe("simple"));
    await state().toAll();
    expect(loadManifest).toHaveBeenCalledTimes(1);
  });
});
