import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { askForStill, videoOfUrl } from "./videoStill";

/** The elements that were asked to read a video, in that order. */
let videos: { path: string; element: HTMLVideoElement }[];
const paths = () => videos.map((one) => one.path);
const settled = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  videos = [];
  let made = 0;
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: () => `blob:${++made}`,
    revokeObjectURL: vi.fn(),
  }));
  vi.spyOn(HTMLMediaElement.prototype, "load").mockReturnValue();
  vi.spyOn(HTMLMediaElement.prototype, "src", "set").mockImplementation(function (this: HTMLVideoElement, src) {
    videos.push({ path: videoOfUrl(src) ?? "", element: this });
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done) => done(new Blob(["x"])));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("reads two at a time, the last asked first, and none that has left the page", async () => {
  // Catches: a long list opens a request for each of its videos, and what is in view waits.
  const done = vi.fn();
  const [, , left] = ["1.mov", "2.mov", "3.mov", "4.mov", "5.mov"].map((path) => askForStill(path, done));
  expect(paths()).toEqual(["1.mov", "2.mov"]);
  left();
  videos[0].element.dispatchEvent(new Event("loadeddata"));
  videos[1].element.dispatchEvent(new Event("loadeddata"));
  await settled();
  expect(done.mock.calls).toEqual([["blob:1"], ["blob:2"]]);
  expect(paths().slice(2)).toEqual(["5.mov", "4.mov"]);
  videos.slice(2).forEach(({ element }) => element.dispatchEvent(new Event("error")));
  await settled();
  expect(paths()).toHaveLength(4);
});

it("reads a video once for every place that shows it, also when it has no picture", async () => {
  const [first, second, later] = [vi.fn(), vi.fn(), vi.fn()];
  askForStill("damaged.mov", first);
  askForStill("damaged.mov", second);
  videos[0].element.dispatchEvent(new Event("error"));
  await settled();
  askForStill("damaged.mov", later);
  await settled();
  expect([first, second, later].map((done) => done.mock.calls)).toEqual([[[null]], [[null]], [[null]]]);
  expect(paths()).toEqual(["damaged.mov"]);
});
