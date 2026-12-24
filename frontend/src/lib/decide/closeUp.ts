// The close-up: two pictures at the same place and the same zoom.
//
// A place is a share of the width and the height (0 to 1), so two sizes of one
// picture line up. Each picture is drawn so that its own place is in the middle
// of its frame. Frames, pointers and distances are in px; a pointer counts from
// the top left corner of its frame.

import type { Size } from "./arrange";

export interface Point {
  x: number;
  y: number;
}

export type Side = "left" | "right";

export interface CloseUp {
  /** The shared place. */
  place: Point;
  /** 1 = the larger picture at 100%. */
  zoom: number;
  /** What Shift + drag added to one picture, as a share of its size. */
  offset: Readonly<Record<Side, Point>>;
}

/** Both pictures as drawn, in px. */
export type Drawn = Readonly<Record<Side, Size>>;

export const MAX_ZOOM = 8;

const MIDDLE: Point = { x: 0.5, y: 0.5 };
const NO_OFFSET: CloseUp["offset"] = {
  left: { x: 0, y: 0 },
  right: { x: 0, y: 0 },
};

const clamp = (value: number, min: number, max: number) =>
  Math.min(Math.max(value, min), max);

/** The same function for x with widths and for y with heights. */
const both = (at: (axis: "x" | "y", side: "width" | "height") => number) => ({
  x: at("x", "width"),
  y: at("y", "height"),
});

/**
 * The share of the picture under the pointer while it is shown whole, in the
 * middle of its frame. The middle of the picture when the pointer is beside it.
 */
export function placeInWhole(
  pointer: Point | null,
  frame: Size,
  shown: Size
): Point {
  if (!pointer) return MIDDLE;
  const place = both(
    (axis, side) =>
      (pointer[axis] - (frame[side] - shown[side]) / 2) / shown[side]
  );
  return isInside(place) ? place : MIDDLE;
}

const isInside = ({ x, y }: Point) => x >= 0 && x <= 1 && y >= 0 && y <= 1;

export function openCloseUp(place: Point): CloseUp {
  return { place, zoom: 1, offset: NO_OFFSET };
}

/** Another pair or another group: both pictures stand at one place again. */
export function withoutOffset(view: CloseUp): CloseUp {
  return { ...view, offset: NO_OFFSET };
}

/**
 * How large both pictures are drawn. At zoom 1 the one with more pixels is at
 * 100%; the other one is enlarged to the same size. A crop keeps its shape and
 * fits inside that size.
 */
export function drawnSizes(left: Size, right: Size, zoom: number): Drawn {
  const area = (size: Size) => size.width * size.height;
  const larger = area(right) > area(left) ? right : left;
  const draw = (size: Size): Size => {
    const scale =
      zoom *
      Math.min(larger.width / size.width, larger.height / size.height);
    return { width: size.width * scale, height: size.height * scale };
  };
  return { left: draw(left), right: draw(right) };
}

/** The place of one picture, with its offset. */
const placeOf = (view: CloseUp, side: Side): Point =>
  both((axis) => view.place[axis] + view.offset[side][axis]);

/** Where to draw one picture inside its frame. */
export function drawnAt(
  view: CloseUp,
  side: Side,
  drawn: Drawn,
  frame: Size
): Point {
  const place = placeOf(view, side);
  return both(
    (axis, length) => frame[length] / 2 - place[axis] * drawn[side][length]
  );
}

/** Neither picture may leave its frame, also with an offset. */
function moveShared(view: CloseUp, to: Point): CloseUp {
  const { left, right } = view.offset;
  return {
    ...view,
    place: both((axis) =>
      clamp(
        to[axis],
        Math.max(0, -left[axis], -right[axis]),
        Math.min(1, 1 - left[axis], 1 - right[axis])
      )
    ),
  };
}

/** Drag both pictures by `by`, as measured on the picture `on`. */
export function dragBoth(
  view: CloseUp,
  by: Point,
  on: Side,
  drawn: Drawn
): CloseUp {
  return moveShared(
    view,
    both((axis, length) => view.place[axis] - by[axis] / drawn[on][length])
  );
}

/** Shift + drag: only one picture moves, and keeps that offset. */
export function dragOne(
  view: CloseUp,
  by: Point,
  side: Side,
  drawn: Drawn
): CloseUp {
  const place = placeOf(view, side);
  const offset = both(
    (axis, length) =>
      clamp(place[axis] - by[axis] / drawn[side][length], 0, 1) -
      view.place[axis]
  );
  return { ...view, offset: { ...view.offset, [side]: offset } };
}

/**
 * Zoom by `factor`. The place under the pointer stays under it; without a
 * pointer (the + and - keys) the middle stays. Never smaller than the whole
 * larger picture in its frame, never larger than MAX_ZOOM.
 */
export function zoomBy(
  view: CloseUp,
  factor: number,
  drawn: Drawn,
  frame: Size,
  pointer?: { on: Side; at: Point }
): CloseUp {
  // Drawn sizes at zoom 1; both pictures fit when the longer sides do.
  const full = both(
    (_, length) =>
      Math.max(drawn.left[length], drawn.right[length]) / view.zoom
  );
  const whole = Math.min(1, frame.width / full.x, frame.height / full.y);
  const zoom = clamp(view.zoom * factor, whole, MAX_ZOOM);
  if (!pointer) return { ...view, zoom };

  const { on, at } = pointer;
  const grown = zoom / view.zoom;
  return moveShared(
    { ...view, zoom },
    both((axis, length) => {
      const fromMiddle = (at[axis] - frame[length] / 2) / drawn[on][length];
      return view.place[axis] + fromMiddle * (1 - 1 / grown);
    })
  );
}

/**
 * Where the ring stands in the other picture: at the same place as the pointer
 * in this one. Null when the pointer is beside its picture, or when that place
 * is not visible on the other side.
 */
export function ringPosition(
  view: CloseUp,
  pointer: { on: Side; at: Point },
  drawn: Drawn,
  frame: Size
): Point | null {
  const { on, at } = pointer;
  const other: Side = on === "left" ? "right" : "left";
  const fromMiddle = both(
    (axis, length) => (at[axis] - frame[length] / 2) / drawn[on][length]
  );
  const shareIn = (side: Side) => {
    const place = placeOf(view, side);
    return both((axis) => place[axis] + fromMiddle[axis]);
  };
  if (!isInside(shareIn(on)) || !isInside(shareIn(other))) return null;

  const ring = both(
    (axis, length) => frame[length] / 2 + fromMiddle[axis] * drawn[other][length]
  );
  const visible = isInside(
    both((axis, length) => ring[axis] / frame[length])
  );
  return visible ? ring : null;
}
