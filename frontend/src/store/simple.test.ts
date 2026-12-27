// What the simple way does when an answer is late, says no, or never comes.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
  stopClearing: vi.fn(),
  startScan: vi.fn(),
}));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), ...api }));

const { followSearch, useSimple } = await import("./simple");
const { useAppStore } = await import("./useAppStore");

const simpleAtFirst = useSimple.getState();
const appAtFirst = useAppStore.getState();
const LAST = { files: 2, bytes: 2000, places: {}, left: {}, left_drives: {} };
const idle = { running: false };
const yes = (files: number, over = {}) => ({ files, forGood: 0, goneDrives: [], leaveDrives: [], ...over });
const pathOf = (at: number) => found!.pairs[at].copy.path;

const state = () => useSimple.getState();
const scan = (over: object) =>
  useAppStore.setState((app) => ({ scan: { ...app.scan, ...over } }) as never);
const settled = () => vi.waitFor(() => expect(state().step).not.toBe("looking"));

let found: Overview | null;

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
  api.getClearing.mockResolvedValue(idle);
  api.startScan.mockResolvedValue({ task_id: "t1" });
});

describe("opening", () => {
  it("shows the last result at once, though a drive is still asleep", async () => {
    api.getPlaces.mockReturnValue(new Promise(() => undefined));
    await state().open();
    expect(state().step).toBe("found");
  });

  it("goes on with a clearing that runs, as after the page was loaded again", async () => {
    api.getClearing.mockResolvedValueOnce({ running: true, total: 2, done: 1, bytes: 1 });
    found = overview([], { last: LAST });
    await state().open();
    expect(api.getClearing).toHaveBeenCalledTimes(2);
    expect(state()).toMatchObject({ step: "done", isNewForAll: true });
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

  it.each([
    ["start_stopped", { status: "cancelled" }],
    ["start_failed", { status: "failed", error: "no room" }],
    // No photo in these places: there is no list.
    ["start_empty", { status: "finished", outputPath: null }],
  ])("goes back to the places with %s", async (key, end) => {
    scan(end);
    await settled();
    expect(state()).toMatchObject({ step: "start", note: { key } });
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
    const cleared = state().clear(yes(1));
    await Promise.resolve();
    expect(api.startClearing).not.toHaveBeenCalled();
    save();
    await cleared;
    expect(api.startClearing).toHaveBeenCalledWith(found!.list_path, [pathOf(1)], 1, []);
  });
});

describe("clearing", () => {
  beforeEach(() => state().open());

  it("ends on the result", async () => {
    const onStick = pair("x.jpg", { drive: "X:" });
    const onOther = pair("y.jpg", { drive: "Y:" });
    found = overview([pair("a.jpg"), onStick, onOther]);
    await state().refresh();
    const agreedTo = [pathOf(0), pathOf(1)];
    found = overview([], { last: LAST });
    await state().clear(yes(2, { forGood: 1, goneDrives: ["X:"], leaveDrives: ["Y:"] }));
    expect(api.startClearing).toHaveBeenCalledWith(found.list_path, agreedTo, 2, ["X:"]);
    expect(state()).toMatchObject({ step: "done", note: null, isNewForAll: true });
  });

  it("asks again when the list is another one by now", async () => {
    api.getClearing.mockResolvedValue({ running: false, error: "list_changed" });
    found = overview([pair("a.jpg")], { last: LAST });
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_changed" } });
  });

  it("says so when it could not start", async () => {
    api.startClearing.mockRejectedValue(new Error("busy"));
    await state().clear(yes(2));
    expect(state()).toMatchObject({ step: "found", note: { key: "run_failed" } });
  });
});

describe("the full screen", () => {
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
