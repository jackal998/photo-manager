import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { thumbnailUrl } from "@/api/client";
import { file } from "@/lib/simple/testFixtures";
import { LargePicture, useReadAhead } from "./Pictures";

afterEach(() => vi.unstubAllGlobals());

it("shows the small picture until the large one is read", () => {
  const { container } = render(<LargePicture file={file("a.heic")} />);
  const seen = () =>
    [...container.querySelectorAll("img")]
      .filter((image) => image.style.visibility !== "hidden")
      .map((image) => image.getAttribute("src"));
  expect(seen()).toEqual([thumbnailUrl("a.heic", 512)]);
  fireEvent.load(container.querySelectorAll("img")[1]);
  expect(seen()).toEqual([thumbnailUrl("a.heic", 1600)]);
});

it("reads the next ones only when those in view are there, two at a time", async () => {
  // Catches: what is in view waits behind what may never be looked at.
  const images: { src: string; onload(): void }[] = [];
  vi.stubGlobal("Image", class {
    src = "";
    onload = () => undefined;
    constructor() {
      images.push(this);
    }
  });
  const names = () => images.map((image) => new URL(image.src, "http://x").searchParams.get("path"));
  const here = [file("a.jpg"), file("b.jpg")];
  const ahead = ["c.jpg", "d.jpg", "e.jpg"].map((name) => file(name));
  function Page() {
    useReadAhead(here, ahead, 512);
    return null;
  }
  const { unmount } = render(<Page />);
  const finish = (at: number) => act(async () => images[at].onload());
  await finish(0);
  expect(names()).toEqual(["a.jpg", "b.jpg"]);
  await finish(1);
  expect(names()).toEqual(["a.jpg", "b.jpg", "c.jpg", "d.jpg"]);
  await finish(3);
  expect(names()).toHaveLength(5);
  unmount();
  expect(images[2].src).toBe("");
  expect(images[3].src).not.toBe("");
});
