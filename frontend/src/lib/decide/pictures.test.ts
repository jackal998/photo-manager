import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { factsOf } from "./caption";
import * as videoStill from "@/lib/videoStill";
import { PictureLoader, type Picture } from "./pictureLoader";
import {
  closeUpPicture,
  largePicture,
  originalSize,
  originalUrl,
  previewUrl,
  sharpUrl,
  wantedPictures,
} from "./pictures";
import { group, photo, video } from "./testFixtures";

const ready = (width: number, height: number): Picture => ({
  state: "ready",
  size: { width, height },
});
const from = (known: Record<string, Picture>) => (url: string) =>
  known[url] ?? ({ state: "loading" } as const);

describe("which file of a picture is shown", () => {
  const row = photo("a.jpg", { thumbnail_url: "/thumb/a" });

  it("the small one at once, the sharp one when it is there", () => {
    const small = { [previewUrl(row)]: ready(512, 384) };
    expect(largePicture(row, from(small))).toMatchObject({ url: "/thumb/a" });
    const both = { ...small, [sharpUrl(row)]: ready(1600, 1200) };
    expect(largePicture(row, from(both))).toMatchObject({ url: sharpUrl(row) });
    expect(closeUpPicture(row, from(both))).toMatchObject({
      shown: { url: sharpUrl(row) },
      isLoading: true,
    });
  });

  it("the server's grey square is no picture, unless the file has that size", () => {
    const square = { [previewUrl(row)]: ready(64, 64), [sharpUrl(row)]: ready(64, 64) };
    expect(largePicture(row, from(square)).state).toBe("failed");
    const icon = photo("a.jpg", {
      thumbnail_url: "/thumb/a",
      pixel_width: 64,
      pixel_height: 64,
    });
    expect(largePicture(icon, from(square)).state).toBe("ready");
  });

  it("the size of the original is turned like the picture", () => {
    const upright = photo("a.jpg", { pixel_width: 4032, pixel_height: 3024 });
    expect(originalSize(upright, { width: 384, height: 512 })).toEqual({
      width: 3024,
      height: 4032,
    });
    expect(originalSize(upright, { width: 512, height: 384 })).toEqual({
      width: 4032,
      height: 3024,
    });
    expect(originalSize(photo("b.jpg"), { width: 512, height: 384 }).width).toBe(512);
  });
});

it("reads the open group first, then the next ones, then the one before", () => {
  const [open, next, before] = ["open", "next", "before"].map((name) =>
    group([photo(`${name}.jpg`, { thumbnail_url: `/thumb/${name}` }), video(`${name}.mp4`)])
  );
  const paths = open.items.map((row) => row.file_path);
  const urls = wantedPictures(
    { pictures: open.items, large: paths, closeUp: [paths[0]] },
    [next],
    before
  );
  const place = (url: string) => urls.indexOf(url);
  const order = [
    previewUrl(open.items[0]),
    originalUrl(open.items[0]),
    sharpUrl(open.items[0]),
    previewUrl(next.items[0]),
    previewUrl(before.items[0]),
    sharpUrl(next.items[0]),
  ].map(place);
  expect(order).toEqual([...order].sort((a, b) => a - b));
  expect(order).not.toContain(-1);
  // A video has no larger picture, and the group before is not read in full.
  expect(place(sharpUrl(open.items[1]))).toBe(-1);
  expect(place(sharpUrl(before.items[0]))).toBe(-1);
});

describe("PictureLoader", () => {
  const images: { src: string; finish: () => void }[] = [];
  beforeEach(() => {
    images.length = 0;
    vi.stubGlobal(
      "Image",
      class {
        src = "";
        naturalWidth = 512;
        naturalHeight = 384;
        finish = () => undefined as void;
        constructor() {
          images.push(this);
        }
        decode = () => new Promise<void>((done) => (this.finish = done));
      }
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads each picture once, and ends a request nobody waits for", async () => {
    const loader = new PictureLoader();
    const changed = vi.fn();
    loader.subscribe(changed);
    loader.want(["/a", "/b"]);
    loader.want(["/b", "/a"]);
    expect(images.map((image) => image.src)).toEqual(["/a", "/b"]);

    images[1].finish();
    await Promise.resolve();
    expect(loader.get("/b")).toEqual(ready(512, 384));
    expect(changed).toHaveBeenCalledTimes(1);

    loader.want(["/b"]);
    expect(images[0].src).toBe("");
    images[0].finish();
    await Promise.resolve();
    // Its late answer changes nothing.
    expect(changed).toHaveBeenCalledTimes(1);
    expect(loader.get("/a").state).toBe("loading");
    expect(images[1].src).toBe("/b");
  });
});

describe("a video that the server has no picture of", () => {
  const video = "/api/image?path=a.mov&size=512";
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("shows the picture that the browser takes from it", async () => {
    vi.stubGlobal("Image", class {
      src = "";
      naturalWidth = 512;
      naturalHeight = 288;
      decode = () => (this.src.startsWith("blob:") ? Promise.resolve() : Promise.reject(new Error("404")));
    });
    const drop = vi.fn();
    const ask = vi.spyOn(videoStill, "askForStill").mockImplementation((_, done) => {
      done("blob:taken");
      return drop;
    });
    const loader = new PictureLoader();
    loader.want([video, "/api/image?path=damaged.jpg&size=512"]);
    await vi.waitFor(() => expect(loader.getVersion()).toBe(2));
    expect(ask.mock.calls.map(([path]) => path)).toEqual(["a.mov"]);
    expect(loader.get(video)).toEqual({ ...ready(512, 288), url: "blob:taken" });
    loader.want([]);
    expect(drop).toHaveBeenCalled();
  });
});

describe("the facts under a picture", () => {
  const first = photo("a.jpg", {
    pixel_width: 400,
    pixel_height: 300,
    file_size_bytes: 1000,
    shot_date: "2026-03-01T10:15:02",
  });
  const second = { ...first, file_size_bytes: 5000, shot_date: "2026-03-01T10:15:03" };

  it("are strong where the files differ", () => {
    const facts = factsOf(first, [first, second]);
    expect(facts.pixels.strong).toBe(false);
    expect(facts.bytes.strong).toBe(true);
    expect(facts.date).toEqual({ text: "2026-03-01", strong: false });
    expect(facts.time).toEqual({ text: "10:15:02", strong: true });
  });

  it("leave an equal day out in a narrow column, never a different one", () => {
    const narrow = { withoutSameDate: true };
    expect(factsOf(first, [first, second], narrow).date).toBeNull();
    const later = { ...first, shot_date: "2026-03-02T10:15:02" };
    expect(factsOf(first, [first, later], narrow).date?.text).toBe("2026-03-01");
    const unknown = { ...first, shot_date: null };
    expect(factsOf(unknown, [unknown, first])).toMatchObject({ date: null, time: null });
  });
});
