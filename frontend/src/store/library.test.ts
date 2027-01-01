// Which screen the app opens on, and when the photos are read again.

import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getPhotos: vi.fn(),
  getState: vi.fn(),
  getAway: vi.fn(),
  pauseSmall: vi.fn(),
}));
const cleaning = vi.hoisted(() => ({ getClearing: vi.fn(), getCleaning: vi.fn() }));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), ...cleaning }));
vi.mock("@/api/library", async (original) => ({ ...(await original<object>()), ...api }));

const SMALL = { state: "ready", done: 1, all: 1 };
const withPhotos = (changes: number, ...numbers: number[]) => ({
  changes,
  days: [["2024-05-05", numbers.map((number) => [number, 150, "v"])]],
  undated: [],
});

/** The store as it is when the page is opened at this address. */
async function openedAt(address: string) {
  window.history.replaceState(null, "", address);
  vi.resetModules();
  return (await import("./library")).useLibrary;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getPhotos.mockResolvedValue(withPhotos(3, 1, 2));
  api.getState.mockResolvedValue({ changes: 3, photos: 2, small: SMALL });
});

describe("the first screen", () => {
  it("is all photos, once there are some", async () => {
    const library = await openedAt("/");
    await library.getState().open();
    expect(library.getState()).toMatchObject({ isShown: true, changes: 3 });
    expect(library.getState().photos).toHaveLength(2);
  });

  it.each(["no photos yet", "no answer"])("is the cleanup with %s", async (what) => {
    if (what === "no answer") api.getPhotos.mockRejectedValue(new Error("409"));
    else api.getPhotos.mockResolvedValue({ changes: 0, days: [], undated: [] });
    const library = await openedAt("/");
    await library.getState().open();
    expect(library.getState().isShown).toBe(false);
  });

  it.each(["/?simple", "/?all"])("is the one of the address %s, which does not wait for the photos", async (address) => {
    const library = await openedAt(address);
    expect(library.getState().isShown).toBe(false);
    await library.getState().open();
    expect(library.getState()).toMatchObject({ isShown: false, hasPhotos: true });
    expect(api.getPhotos).not.toHaveBeenCalled();
  });
});

describe("new photos", () => {
  it("are read when the library has changed, and only then", async () => {
    const library = await openedAt("/");
    await library.getState().open();
    await library.getState().look();
    expect(api.getPhotos).toHaveBeenCalledTimes(1);

    api.getState.mockResolvedValue({ changes: 4, photos: 3, small: SMALL });
    api.getPhotos.mockResolvedValue(withPhotos(4, 1, 2, 3));
    await library.getState().look();
    expect(library.getState().photos).toHaveLength(3);
  });

  it("of a search that ran in the other screen are there when the user comes back", async () => {
    const library = await openedAt("/?simple");
    await library.getState().open();
    library.getState().show(true);
    await vi.waitFor(() => expect(library.getState().photos).toHaveLength(2));
    expect(window.location.search).toBe("");
    library.getState().show(false);
    expect(window.location.search).toBe("?simple");
  });
});

describe("the drives", () => {
  it("are not asked again before they have answered", async () => {
    const library = await openedAt("/");
    let answer: (of: { away: string[] }) => void = () => undefined;
    api.getAway.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const both = [library.getState().askDrives(), library.getState().askDrives()];
    answer({ away: ["N:"] });
    await Promise.all(both);
    expect(api.getAway).toHaveBeenCalledTimes(1);
    expect(library.getState().away).toEqual(["N:"]);

    const { tries } = library.getState();
    api.getAway.mockResolvedValue({ away: [] });
    await library.getState().askDrives();
    expect(library.getState()).toMatchObject({ away: [], tries: tries + 1 });
  });
});

describe("the last clearing", () => {
  it.each([
    ["running", { running: true }, null, "running"],
    ["cut off", { running: false }, { last: { interrupted: true }, is_older: false }, "stopped"],
    ["cut off, before another search", { running: false }, { last: { interrupted: true }, is_older: true }, null],
    ["done", { running: false }, { last: {}, is_older: false }, null],
    ["not there", { running: false }, null, null],
  ])("is %s", async (_, clearing, found, said) => {
    cleaning.getClearing.mockResolvedValue(clearing);
    cleaning.getCleaning.mockResolvedValue({ found });
    const library = await openedAt("/");
    await library.getState().askClearing();
    expect(library.getState().clearing).toBe(said);
  });
});
