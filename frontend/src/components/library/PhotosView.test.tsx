// What the screen says while something is missing, and one photo with the keyboard.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Photo } from "@/lib/library/layout";
import { useLibrary } from "@/store/library";
import { LIBRARY_AWAY, LIBRARY_FOLDER, LIBRARY_LARGE, LIBRARY_PAUSE, LIBRARY_PHOTO, LIBRARY_READING } from "@/testids";
import { PhotosView } from "./PhotosView";
import { PhotoView } from "./PhotoView";

const api = vi.hoisted(() => ({
  getPhotos: vi.fn(),
  getState: vi.fn(),
  getAway: vi.fn(),
  getPhoto: vi.fn(),
  openFolder: vi.fn(),
  pauseSmall: vi.fn(),
}));
vi.mock("@/api/library", async (original) => ({ ...(await original<object>()), ...api }));

const photo = (number: number, over: Partial<Photo> = {}): Photo => ({
  number,
  ratio: 1.5,
  version: "v",
  isVideo: false,
  day: "2024-05-05",
  ...over,
});
const PHOTOS = [photo(1), photo(2), photo(3, { isVideo: true, day: "2024-05-04" })];
const atFirst = useLibrary.getState();

beforeEach(() => {
  vi.clearAllMocks();
  useLibrary.setState({ ...atFirst, isShown: true, photos: PHOTOS, changes: 1 }, true);
  api.getAway.mockResolvedValue({ away: false });
  api.getPhoto.mockImplementation(async (number: number) => ({
    taken: "2024-05-05T14:32:00",
    files: [{ folder: "D:\\Trip", name: number === 3 ? "film.mp4" : `${number}.jpg`, size: 1 }],
  }));
});

const small = (state: string, done = 5) => ({ changes: 1, photos: 3, small: { state, done, all: 20 } });

describe("the screen", () => {
  it("tells how far the small pictures are, and can pause them", async () => {
    api.getState.mockResolvedValue(small("working"));
    api.pauseSmall.mockResolvedValue({ small: { state: "paused", done: 5, all: 20 } });
    render(<PhotosView />);
    expect(await screen.findByTestId(LIBRARY_READING)).toHaveTextContent("5 of 20");
    api.getState.mockResolvedValue(small("paused"));
    await act(async () => fireEvent.click(screen.getByTestId(LIBRARY_PAUSE)));
    expect(api.pauseSmall).toHaveBeenCalledWith(true);
    expect(screen.getByTestId(LIBRARY_PAUSE)).toHaveTextContent("Go on");
  });

  it("says that the drive is away until it is back", async () => {
    api.getState.mockResolvedValue(small("away"));
    api.getAway.mockResolvedValue({ away: true });
    render(<PhotosView />);
    expect(await screen.findByTestId(LIBRARY_AWAY)).toHaveTextContent("Nothing is lost");
    expect(screen.queryByTestId(LIBRARY_READING)).toBeNull();
    api.getAway.mockResolvedValue({ away: false });
    await act(async () => fireEvent.click(screen.getByText("Try again")));
    expect(screen.queryByTestId(LIBRARY_AWAY)).toBeNull();
  });
});

describe("one photo", () => {
  const onMove = vi.fn();
  const show = (at: number) =>
    render(<PhotoView photos={PHOTOS} at={at} onMove={onMove} onClose={vi.fn()} onSameDay={vi.fn()} />);

  it("keeps the small picture and says why when the large one does not come", async () => {
    show(0);
    expect(await screen.findByText(/2024.*14:32/)).toBeInTheDocument();
    fireEvent.error(screen.getByTestId(LIBRARY_LARGE));
    expect(screen.getByTestId(LIBRARY_PHOTO)).toHaveTextContent("Only the small picture can be shown now");
    expect(screen.getByTestId(LIBRARY_PHOTO).querySelector(".whole img")).toHaveAttribute("src", expect.stringContaining("/1/small"));
  });

  it("goes on with the arrows and stops at the ends", () => {
    show(0);
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(onMove).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onMove).toHaveBeenCalledWith(1);
  });

  it("plays a video as it is, then the one the app makes, then says that it cannot", async () => {
    show(2);
    const first = await screen.findByTestId(LIBRARY_LARGE);
    expect(first.getAttribute("src")).toMatch(/\/3\/video$/);
    fireEvent.error(first);
    const second = screen.getByTestId(LIBRARY_LARGE);
    expect(second.getAttribute("src")).toContain("transcode=h264");
    fireEvent.error(second);
    expect(screen.getByTestId(LIBRARY_PHOTO)).toHaveTextContent("cannot be played now");
  });

  it("says so when the folder cannot be opened", async () => {
    api.openFolder.mockRejectedValue(new Error("503"));
    show(0);
    await act(async () => fireEvent.click(screen.getByTestId(LIBRARY_FOLDER)));
    expect(screen.getByTestId(LIBRARY_PHOTO)).toHaveTextContent("The folder cannot be opened now");
  });
});
