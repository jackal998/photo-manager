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
  SEARCH_MORE,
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
  undated_out: 0,
  undated_last: 0,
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

async function find(text = "beach", isOpen = false) {
  if (!isOpen) render(<PhotosView />);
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
  it("gets ready by itself soon after the photos are shown, so that the first answer comes at once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<PhotosView />);
      await screen.findByTestId(SEARCH_FIELD);
      expect(api.prepareSearch).not.toHaveBeenCalled();
      await act(async () => vi.advanceTimersByTime(3000));
      expect(api.prepareSearch).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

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
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("New in front after this step: 3");
    expect([2, 4, 5, 6].filter((one) => within(card(one)).queryByText("New here"))).toEqual([4, 5, 6]);
    expect(screen.getByTestId(SEARCH_KEPT)).toHaveTextContent("You picked 2, and 1 you do not want");

    // As it was before the step, at once: what was picked waits to be used again.
    const questions = api.findPhotos.mock.calls.length;
    await click(screen.getByTestId(SEARCH_BACK));
    expect(api.findPhotos.mock.calls.length).toBe(questions);
    expect([1, 2, 3].map((one) => card(one).dataset.choice)).toEqual(["right", "out", "wrong"]);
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
    expect(asked()).toMatchObject({ said: ["beach", "sunset"], year: 2013 });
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

  it("keeps the year, the colour and the added lines when the same is looked for again", async () => {
    await find();
    await click(screen.getAllByTestId(SEARCH_COLOUR)[0]);
    api.findPhotos.mockRejectedValueOnce(new Error("500"));
    await act(async () => fireEvent.change(screen.getByTestId(SEARCH_YEAR), { target: { value: "2013" } }));
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("did not work");
    fireEvent.change(screen.getByTestId(SEARCH_ADD), { target: { value: "sunset" } });
    await click(screen.getByTestId(SEARCH_GO));
    expect(asked()).toMatchObject({ said: ["beach", "sunset"], year: 2013, colour: "red" });
    expect(screen.getByTestId(SEARCH_ADD)).toHaveValue("");
    await click(screen.getByTestId(SEARCH_BACK)); // the step that failed is none to go back to
    expect(screen.getByTestId(SEARCH_YEAR)).toHaveValue("");
    expect(screen.getAllByTestId(SEARCH_COLOUR)[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("goes back to the picked photos after another topic, and after a filter that was a mistake", async () => {
    await find();
    await pick(2);
    await click(screen.getAllByTestId(SEARCH_COLOUR)[0]);
    await click(screen.getByTestId(SEARCH_BACK));
    expect(card(2).dataset.choice).toBe("right");
    fireEvent.change(screen.getByTestId(SEARCH_FIELD), { target: { value: "beaches" } });
    await click(screen.getByTestId(SEARCH_GO));
    expect(asked()).toMatchObject({ said: ["beaches"], right: [] });
    await click(screen.getByTestId(SEARCH_BACK));
    expect(card(2).dataset.choice).toBe("right");
    expect(screen.getByTestId(SEARCH_FIELD)).toHaveValue("beach");
  });

  it("brings a photo back that was taken out by mistake", async () => {
    await find();
    await pick(2);
    await click(screen.getByTestId(SEARCH_AGAIN));
    await click(within(screen.getByTestId(SEARCH_KEPT)).getByTitle("Take this out"));
    expect(asked()).toMatchObject({ right: [] });
    await click(screen.getByTestId(SEARCH_BACK));
    await click(screen.getAllByTestId(SEARCH_COLOUR)[0]);
    expect(asked()).toMatchObject({ right: [[2]], colour: "red" });
  });

  it("takes out a whole group also while the next answer is on its way", async () => {
    await find();
    await pick(1);
    api.findPhotos.mockReturnValueOnce(new Promise(() => {}));
    await click(screen.getByTestId(SEARCH_AGAIN));
    expect(asked()).toMatchObject({ right: [[1, 7]] });
    await click(within(screen.getByTestId(SEARCH_KEPT)).getByTitle("Take this out"));
    expect(asked()).toMatchObject({ right: [], let_go: [1, 7] });
  });

  it("makes no step of the same once more", async () => {
    await find();
    await click(screen.getByTestId(SEARCH_GO));
    expect(api.findPhotos).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId(SEARCH_BACK)).toBeNull();
  });

  it("does not lose what is typed when another line is taken out", async () => {
    await find();
    for (const typed of ["sunset", "sand"]) {
      fireEvent.change(screen.getByTestId(SEARCH_ADD), { target: { value: typed } });
      if (typed === "sunset") await act(async () => fireEvent.submit(screen.getByTestId(SEARCH_ADD)));
    }
    await click(screen.getAllByTestId(SEARCH_CHIP).find((one) => one.textContent === "sunset")!);
    expect(asked().said).toEqual(["beach", "sand"]);
  });

  it("keeps a photo open that is among the picked ones in the next answer, and closes one that is not there", async () => {
    await find();
    await pick(2);
    let come: (found: Answer) => void = () => {};
    const isOpen = () => screen.queryByRole("dialog") !== null;
    const openWhileItLooks = async (number: number, go: string) => {
      api.findPhotos.mockReturnValueOnce(new Promise((done) => (come = done)));
      await click(screen.getByTestId(go));
      await click(within(card(number)).getByTestId(SEARCH_LARGER));
      expect(isOpen()).toBe(true);
      await act(async () => come(answer([[1]])));
    };
    await openWhileItLooks(2, SEARCH_AGAIN);
    expect(isOpen()).toBe(true);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await click(screen.getByTestId(SEARCH_BACK));
    await openWhileItLooks(3, SEARCH_AGAIN);
    expect(isOpen()).toBe(false);
    await click(screen.getByTestId(SEARCH_BACK));
    expect(isOpen()).toBe(false);
  });

  it("says of each photo of an opened group how far apart it was taken", async () => {
    api.findPhotos.mockResolvedValue(answer([[1]], { around: [[4, 5], [6]], minutes: [[3, 40], [7]] }));
    await find();
    await click(within(card(4)).getByTestId(SEARCH_ALIKE));
    expect([4, 5, 6].map((one) => /(\d+) min/.exec(card(one).textContent)?.[1])).toEqual(["3", "40", "7"]);
  });

  it("does not wait for an answer when nothing is looked for any more", async () => {
    await find();
    fireEvent.change(screen.getByTestId(SEARCH_ADD), { target: { value: "sunset" } });
    await act(async () => fireEvent.submit(screen.getByTestId(SEARCH_ADD)));
    for (const words of ["beach", "sunset"]) {
      await click(screen.getAllByTestId(SEARCH_CHIP).find((one) => one.textContent === words)!);
    }
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("Nothing yet");
  });

  it("says how many cannot be found, and why", async () => {
    api.findPhotos.mockResolvedValue(answer([[1]], { all: PHOTOS.length - 2, undated_out: 5 }));
    await find("dinner in 2024");
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("so left out: 5");
    expect(screen.getByTestId(SEARCH_TOLD)).toHaveTextContent("cannot be searched yet: 2");
  });

  it("offers to try again when the next photos do not come", async () => {
    let isNear: (seen: { isIntersecting: boolean }[]) => void = () => {};
    vi.stubGlobal("IntersectionObserver", class {
      constructor(tell: typeof isNear) {
        isNear = tell;
      }
      observe() {}
      disconnect() {}
    });
    api.findPhotos.mockResolvedValue(answer([[1]], { next: 1, left: 2 }));
    await find();
    api.findPhotos.mockRejectedValueOnce(new Error("500"));
    await act(async () => isNear([{ isIntersecting: true }]));
    api.findPhotos.mockResolvedValue(answer([[2]], { next: 2, left: 2 }));
    await click(screen.getByTestId(SEARCH_MORE));
    expect(asked().start).toBe(1);
    expect(card(2)).toBeInTheDocument();
    expect(screen.queryByTestId(SEARCH_MORE)).toBeNull();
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

  it("loses no pick when a picked group is opened, and shows what is said of a folded one", async () => {
    await find();
    await pick(1);
    await click(within(card(1)).getByTestId(SEARCH_ALIKE));
    expect([1, 7].map((one) => card(one).dataset.choice)).toEqual(["right", "right"]);
    await click(screen.getByTestId(SEARCH_CLOSE));
    await find("beach", true);
    await click(within(card(1)).getByTestId(SEARCH_LARGER));
    const large = screen.getByRole("dialog");
    fireEvent.keyDown(large, { key: "ArrowRight" });
    await click(within(large).getByRole("button", { name: "Not this kind" }));
    fireEvent.keyDown(large, { key: "Escape" });
    expect([1, 7].map((one) => card(one).dataset.choice)).toEqual(["out", "wrong"]);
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
