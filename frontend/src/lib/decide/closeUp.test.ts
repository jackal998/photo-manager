import { describe, expect, it } from "vitest";

import type { Size } from "./arrange";
import {
  dragBoth,
  dragOne,
  drawnAt,
  drawnSizes,
  MAX_ZOOM,
  openCloseUp,
  placeInWhole,
  ringPosition,
  withoutOffset,
  zoomBy,
  type CloseUp,
  type Drawn,
  type Point,
  type Side,
} from "./closeUp";

const FRAME: Size = { width: 600, height: 480 };
const FULL: Size = { width: 4000, height: 3000 };
/** The same picture at half the size. */
const HALF: Size = { width: 2000, height: 1500 };
/** The left part of FULL. */
const CROP: Size = { width: 3000, height: 3000 };

/** The share of a picture that stands at a place of its frame. */
function shareAt(view: CloseUp, side: Side, drawn: Drawn, at: Point): Point {
  const origin = drawnAt(view, side, drawn, FRAME);
  return {
    x: (at.x - origin.x) / drawn[side].width,
    y: (at.y - origin.y) / drawn[side].height,
  };
}

function expectPoint(actual: Point | null, x: number, y: number) {
  expect(actual).not.toBeNull();
  expect(actual!.x).toBeCloseTo(x, 6);
  expect(actual!.y).toBeCloseTo(y, 6);
}

describe("two sizes of one picture", () => {
  it.each<[string, Size, Size]>([
    ["larger one left", FULL, HALF],
    ["larger one right", HALF, FULL],
  ])("%s: the larger is at 100%%, both show the same place", (_, left, right) => {
    const drawn = drawnSizes(left, right, 1);
    expect(drawn).toEqual({ left: FULL, right: FULL });

    const view = openCloseUp({ x: 0.3, y: 0.7 });
    const corner = { x: 10, y: 20 };
    const place = shareAt(view, "left", drawn, corner);
    expectPoint(shareAt(view, "right", drawn, corner), place.x, place.y);
    expectPoint(shareAt(view, "left", drawn, { x: 300, y: 240 }), 0.3, 0.7);
  });

  it("a crop keeps its shape and is not blown up", () => {
    expect(drawnSizes(FULL, CROP, 1).right).toEqual(CROP);
  });
});

describe("the place the close-up opens at", () => {
  const shown: Size = { width: 600, height: 450 };

  it("is the place under the pointer of the whole picture", () => {
    expectPoint(placeInWhole({ x: 150, y: 15 }, FRAME, shown), 0.25, 0);
  });

  it("is the middle without a pointer, or when it is beside the picture", () => {
    expectPoint(placeInWhole(null, FRAME, shown), 0.5, 0.5);
    expectPoint(placeInWhole({ x: 150, y: 5 }, FRAME, shown), 0.5, 0.5);
  });
});

describe("moving", () => {
  const drawn = drawnSizes(FULL, HALF, 1);
  const start = openCloseUp({ x: 0.5, y: 0.5 });

  it("a drag moves both, and the picture stays under the pointer", () => {
    const from = { x: 100, y: 100 };
    const held = shareAt(start, "right", drawn, from);
    const moved = dragBoth(start, { x: 80, y: -30 }, "right", drawn);
    const to = shareAt(moved, "right", drawn, { x: 180, y: 70 });
    expectPoint(to, held.x, held.y);
    expectPoint(shareAt(moved, "left", drawn, { x: 180, y: 70 }), held.x, held.y);
  });

  it("does not lose the pictures past their edge", () => {
    const far = dragBoth(start, { x: 99999, y: -99999 }, "left", drawn);
    expect(far.place).toEqual({ x: 0, y: 1 });
  });

  it("Shift + drag moves one picture, and the offset stays with later drags", () => {
    const middle = { x: 300, y: 240 };
    const alone = dragOne(start, { x: 400, y: 0 }, "right", drawn);
    expectPoint(shareAt(alone, "left", drawn, middle), 0.5, 0.5);
    expectPoint(shareAt(alone, "right", drawn, middle), 0.4, 0.5);

    const together = dragBoth(alone, { x: 200, y: 0 }, "left", drawn);
    expectPoint(shareAt(together, "left", drawn, middle), 0.45, 0.5);
    expectPoint(shareAt(together, "right", drawn, middle), 0.35, 0.5);
  });

  it("a new pair starts without the offset, at the same place and zoom", () => {
    const alone = dragOne(start, { x: 400, y: 0 }, "right", drawn);
    expect(withoutOffset(alone)).toEqual(start);
  });
});

describe("zooming", () => {
  const drawn = drawnSizes(FULL, HALF, 1);
  const start = openCloseUp({ x: 0.5, y: 0.5 });

  it("keeps the place under the pointer, in both pictures", () => {
    const at = { x: 450, y: 60 };
    const held = shareAt(start, "right", drawn, at);
    const view = zoomBy(start, 2, drawn, FRAME, { on: "right", at });
    const larger = drawnSizes(FULL, HALF, view.zoom);
    expect(view.zoom).toBe(2);
    expectPoint(shareAt(view, "right", larger, at), held.x, held.y);
    expectPoint(shareAt(view, "left", larger, at), held.x, held.y);
  });

  it("the + key keeps the middle", () => {
    expect(zoomBy(start, 2, drawn, FRAME).place).toEqual(start.place);
  });

  it("stops at the whole picture and at the largest zoom", () => {
    expect(zoomBy(start, 0.001, drawn, FRAME).zoom).toBeCloseTo(600 / 4000);
    expect(zoomBy(start, 1000, drawn, FRAME).zoom).toBe(MAX_ZOOM);
  });

  it("zooming out does not enlarge pictures that are smaller than the frame", () => {
    const tiny = { width: 200, height: 100 };
    const both = drawnSizes(tiny, tiny, 1);
    expect(zoomBy(start, 0.5, both, FRAME).zoom).toBe(1);
  });
});

describe("the ring in the other picture", () => {
  const at = { x: 216, y: 225 };

  it("stands at the same spot for two sizes of one picture", () => {
    const drawn = drawnSizes(FULL, HALF, 1);
    const view = openCloseUp({ x: 0.5, y: 0.5 });
    expectPoint(ringPosition(view, { on: "left", at }, drawn, FRAME), 216, 225);
  });

  it("marks the same share of a crop, which is drawn narrower", () => {
    const drawn = drawnSizes(FULL, CROP, 1);
    const view = openCloseUp({ x: 0.5, y: 0.5 });
    const ring = ringPosition(view, { on: "left", at }, drawn, FRAME);
    const place = shareAt(view, "left", drawn, at);
    const marked = shareAt(view, "right", drawn, ring!);
    expectPoint(marked, place.x, place.y);
    expect(ring!.x).not.toBeCloseTo(at.x, 0);
  });

  it("is not drawn beside a picture or outside the frame", () => {
    const drawn = drawnSizes(FULL, CROP, 1);
    const edge = openCloseUp({ x: 0, y: 0.5 });
    expect(ringPosition(edge, { on: "left", at }, drawn, FRAME)).toBeNull();

    const right = { on: "right" as const, at: { x: 590, y: 240 } };
    const middle = openCloseUp({ x: 0.5, y: 0.5 });
    expect(ringPosition(middle, right, drawn, FRAME)).toBeNull();
  });
});
