// Finding photos on the screen: what it says before it can find, and the rounds of a search.

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Answer, SearchStatus } from "@/api/search";
import type { Photo } from "@/lib/library/layout";
import { useLibrary } from "@/store/library";
import { useSearch } from "@/store/search";
import {
  LIBRARY_LARGE,
  LIBRARY_ROWS,
  SEARCH_ADD,
  SEARCH_AGAIN,
  SEARCH_ALIKE,
  SEARCH_BACK,
  SEARCH_CARD,
  SEARCH_CHIP,
  SEARCH_CLOSE,
  SEARCH_COLOUR,
  SEARCH_FIELD,
  SEARCH_GO,
  SEARCH_KEEP,
  SEARCH_KEPT,
  SEARCH_LARGER,
  SEARCH_NOT,
  SEARCH_PAUSE,
  SEARCH_PROGRESS,
  SEARCH_START,
  SEARCH_TOLD,
  SEARCH_VIEW,
  SEARCH_YEAR,
} from "@/testids";
import { PhotosView } from "./PhotosView";

const api = vi.hoisted(() => ({
  getStatus: vi.fn(),
  startSearch: vi.fn(),
  pauseSearch: vi.fn(),
  prepareSearch: vi.fn(),
  findPhotos: vi.fn(),
}));
vi.mock("@/api/search", () => api);
vi.mock("@/api/client", async (original) => ({
  ...(await original<object>()),
  getClearing: async () => ({ running: false }),
  getCleaning: async () => ({ found: null }),
}));
vi.mock("@/api/library", async (original) => ({
  ...(await original<object>()),
  getState: async () => ({ changes: 1, photos: 9, small: { state: "ready", done: 9, all: 9 } }),
  getAway: async () => ({ away: [] }),
  getPhoto: async (number: number) => ({ taken: null, files: [{ folder: "D:\\Trip", name: `${number}.jpg`, size: 1 }] }),
}));

const PHOTOS: Photo[] = Array.from({ length: 9 }, (_, at) => ({
  number: at + 1,
  ratio: 1.5,
  version: "v",
  isVideo: false,
  day: `${2012 + (at % 3)}-05-05`,
}));
const ALL = 1_227_100_162;
const status = (over: Partial<SearchStatus> = {}, model: Partial<SearchStatus["model"]> = {}): SearchStatus => ({
  on: true,
  paused: false,
  model: { state: "ready", done: ALL, all: ALL, ...model },
  photos: { state: "ready", all: 9, whole: 9, parts: 9 },
  ...over,
});
const answer = (groups: number[][], over: Partial<Answer> = {}): Answer => ({
  groups,
  next: 9,
  left: 9,
  all: 9,
  around: [],
  minutes: [],
  places: [],
  unknown_place: [],
  is_timed: false,
  is_newest: false,
  undated: 0,
  days: [],
  on_days: 0,
  ...over,
});
const library = useLibrary.getState();
const search = useSearch.getState();

beforeEach(() => {
  vi.clearAllMocks();
  useLibrary.setState({ ...library, isShown: true, photos: PHOTOS, changes: 1 }, true);
  useSearch.setState(search, true);
  // Without a size no row is in view, and only those in view are built.
  for (const [name, value] of [["clientWidth", 1200], ["offsetWidth", 1200], ["offsetHeight", 900]] as const) {
    vi.spyOn(HTMLElement.prototype, name, "get").mockReturnValue(value);
  }
  api.getStatus.mockResolvedValue(status());
  api.prepareSearch.mockResolvedValue(status());
  api.findPhotos.mockResolvedValue(answer([[1, 7], [2], [3]]));
});

const click = (element: HTMLElement) => act(async () => fireEvent.click(element));
const card = (number: number) => screen.getAllByTestId(SEARCH_CARD).find((one) => one.dataset.number === String(number))!;
const pick = (number: number) => click(within(card(number)).getByRole("button", { name: /This kind/ }));
const asked = () => api.findPhotos.mock.lastCall![0];

async function find(text = "beach") {
  render(<PhotosView />);
  fireEvent.change(await screen.findByTestId(SEARCH_FIELD), { target: { value: text } });
  await click(screen.getByTestId(SEARCH_GO));
}

describe("before photos can be found", () => {
  it("fetches nothing until the user says so, and tells how much it is", async () => {
    api.getStatus.mockResolvedValue(status({ on: false }, { state: "missing", done: 0 }));
    api.startSearch.mockImplementation(async () => {
      const now = status({}, { state: "fetching", done: ALL / 2 });
      api.getStatus.mockResolvedValue(now);
      return now;
    });
    render(<PhotosView />);
    expect(await screen.findByTestId(SEARCH_PROGRESS)).toHaveTextContent("1.1 GB");
    expect(screen.queryByTestId(SEARCH_FIELD)).toBeNull();
    expect(api.startSearch).not.toHaveBeenCalled();
    await click(screen.getByTestId(SEARCH_START));
    expect(screen.getByTestId(SEARCH_PROGRESS)).toHaveTextContent("585 MB of 1.1 GB");
    api.pauseSearch.mockResolvedValue(status({ paused: true }, { state: "missing" }));
    await click(screen.getByTestId(SEARCH_PAUSE));
    expect(api.pauseSearch).toHaveBeenCalledWith(true);
    expect(screen.getByTestId(SEARCH_PAUSE)).toHaveTextContent("Go on");
  });

  it.each([
    ["offline", "no way to the internet"],
    ["no_room", "too full"],
    ["no_place", "cannot be kept"],
    ["broken", "not the right file"],
  ] as const)("says why it stopped: %s, and can try again", async (state, why) => {
    api.getStatus.mockResolvedValue(status({}, { state }));
    api.startSearch.mockResolvedValue(status({}, { state: "fetching" }));
    render(<PhotosView />);
    expect(await screen.findByTestId(SEARCH_PROGRESS)).toHaveTextContent(why);
    await click(screen.getByTestId(SEARCH_START));
    expect(screen.queryByText(new RegExp(why))).toBeNull();
  });

  it("can be used while the other photos are still looked at", async () => {
    api.getStatus.mockResolvedValue(status({ photos: { state: "working", all: 9, whole: 4, parts: 0 } }));
    await find();
    expect(screen.getAllByTestId(SEARCH_CARD)).toHaveLength(3);
    await click(screen.getByTestId(SEARCH_CLOSE));
    expect(screen.getByTestId(SEARCH_PROGRESS)).toHaveTextContent("4 of 9 looked at");
  });
});

describe("a search", () => {
  it("shows what was found in place of all photos, and leads back to them", async () => {
    await find();
    expect(asked()).toMatchObject({ said: ["beach"], start: 0 });
    expect(screen.getByTestId(SEARCH_VIEW)).toBeInTheDocument();
    expect(screen.queryByTestId(LIBRARY_ROWS)).toBeNull();
    await click(screen.getByTestId(SEARCH_CLOSE));
    expect(screen.queryByTestId(SEARCH_VIEW)).toBeNull();
    expect(screen.getByTestId(LIBRARY_ROWS)).toBeInTheDocument();
  });

  it("finds again with what was picked, tells what is new, and goes one step back", async () => {
    await find();
    expect(screen.getByTestId(SEARCH_AGAIN)).toBeDisabled();
    await pick(1);
    await click(within(card(3)).getByTestId(SEARCH_NOT));
    api.findPhotos.mockResolvedValue(answer([[2], [4], [5], [6]]));
    await click(screen.getByTestId(SEARCH_AGAIN));
    expect(asked()).toMatchObject({ said: ["beach"], right: [[1, 7]], wrong: [[3]] });
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("brought 3 new");
    expect([2, 4, 5, 6].filter((one) => within(card(one)).queryByText("New here"))).toEqual([4, 5, 6]);
    expect(screen.getByTestId(SEARCH_KEPT)).toHaveTextContent("You picked 2, and 1 you do not want");

    await click(screen.getByTestId(SEARCH_BACK));
    expect(asked()).toMatchObject({ right: [], wrong: [] });
    expect(screen.queryByTestId(SEARCH_KEPT)).toBeNull();
    expect(screen.queryByTestId(SEARCH_BACK)).toBeNull();
  });

  it("loses no pick when something else is changed first", async () => {
    await find();
    await pick(2);
    await click(screen.getAllByTestId(SEARCH_COLOUR)[0]);
    expect(asked()).toMatchObject({ right: [[2]], colour: "red" });
    fireEvent.change(screen.getByTestId(SEARCH_ADD), { target: { value: " sunset " } });
    await act(async () => fireEvent.submit(screen.getByTestId(SEARCH_ADD)));
    expect(asked()).toMatchObject({ said: ["beach", "sunset"], right: [[2]], colour: "red" });
    await act(async () => fireEvent.change(screen.getByTestId(SEARCH_YEAR), { target: { value: "2013" } }));
    expect(asked().said).toEqual(["beach", "sunset", "2013"]);
  });

  it("lets the user say whether other words are another topic", async () => {
    await find();
    await pick(2);
    fireEvent.change(screen.getByTestId(SEARCH_FIELD), { target: { value: "harbour" } });
    await click(screen.getByTestId(SEARCH_KEEP));
    expect(asked()).toMatchObject({ said: ["harbour"], right: [[2]] });
    fireEvent.change(screen.getByTestId(SEARCH_FIELD), { target: { value: "dinner" } });
    expect(screen.getByTestId(SEARCH_GO)).toHaveTextContent("new topic");
    await click(screen.getByTestId(SEARCH_GO));
    expect(asked()).toMatchObject({ said: ["dinner"], right: [] });
  });

  it("names the place it kept to, and looks elsewhere too when told to", async () => {
    api.findPhotos.mockResolvedValue(answer([[1], [2]], { places: [{ name: "Japan", only: true, photos: 1 }], unknown_place: [2] }));
    await find("scenery in Japan");
    expect(card(2)).toHaveTextContent("place unknown");
    expect(card(1)).not.toHaveTextContent("place unknown");
    const place = screen.getAllByTestId(SEARCH_CHIP).find((one) => one.textContent!.includes("Japan"))!;
    expect(place).toHaveAttribute("aria-pressed", "true");
    await click(place);
    expect(asked().places).toEqual({ Japan: false });
  });

  it("opens what is folded, and a photo large, where it can be picked too", async () => {
    await find();
    await click(within(card(1)).getByTestId(SEARCH_ALIKE));
    expect(card(7)).toBeInTheDocument();
    await click(within(card(7)).getByTestId(SEARCH_LARGER));
    expect(screen.getByTestId(LIBRARY_LARGE)).toBeInTheDocument();
    const large = screen.getByRole("dialog");
    await click(within(large).getByRole("button", { name: "This kind" }));
    fireEvent.keyDown(large, { key: "Escape" });
    expect(card(7).dataset.choice).toBe("right");
    expect(card(1).dataset.choice).toBe("out");
  });

  it("does not show an answer that comes after the next question", async () => {
    await find();
    let late: (found: Answer) => void = () => {};
    api.findPhotos.mockReturnValueOnce(new Promise<Answer>((done) => (late = done)));
    await click(screen.getAllByTestId(SEARCH_COLOUR)[0]);
    api.findPhotos.mockResolvedValue(answer([[5]]));
    await click(screen.getAllByTestId(SEARCH_COLOUR)[1]);
    await act(async () => late(answer([[6]])));
    expect(screen.getAllByTestId(SEARCH_CARD).map((one) => one.dataset.number)).toEqual(["5"]);
  });

  it("says when it did not work, and when nothing fits", async () => {
    api.findPhotos.mockRejectedValue(new Error("409"));
    await find();
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("did not work");
    api.findPhotos.mockResolvedValue(answer([], { left: 0 }));
    await click(screen.getByTestId(SEARCH_GO));
    expect(screen.getByTestId(SEARCH_VIEW)).toHaveTextContent("Nothing fits all of that");
  });
});
