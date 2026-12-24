// Two pictures at the same place and the same zoom. All the arithmetic is in
// lib/decide/closeUp.ts; this turns keys and the mouse into its steps.

import {
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
  type Ref,
} from "react";

import type { Size } from "@/lib/decide/arrange";
import {
  dragBoth,
  dragOne,
  drawnAt,
  drawnSizes,
  openCloseUp,
  ringPosition,
  withoutOffset,
  zoomBy,
  type CloseUp as View,
  type Point,
  type Side,
} from "@/lib/decide/closeUp";
import type { Arrow } from "@/lib/decide/keys";
import { closeUpPicture, originalSize } from "@/lib/decide/pictures";
import { DECIDE_CLOSE_UP } from "@/testids";
import { DecidePicture } from "./DecidePicture";
import { Keycap } from "./parts";
import { TileFrame, type TileProps } from "./PictureTile";
import type { GetPicture } from "./usePictures";
import { useDecideText } from "./useDecideText";

const ZOOM_STEP = 1.25;
/** Shift + arrow, in px. */
const MOVE_STEP = 80;

export interface CloseUpControls {
  zoom(isIn: boolean): void;
  move(to: Arrow): void;
}

interface CloseUpProps {
  /** One tile only when the group has a single picture. */
  tiles: readonly TileProps[];
  place: Point;
  getPicture: GetPicture;
  controls: Ref<CloseUpControls>;
}

type Pointer = { on: Side; at: Point };

const SIDES: readonly Side[] = ["left", "right"];
const MOVES: Record<Arrow, Point> = {
  left: { x: MOVE_STEP, y: 0 },
  right: { x: -MOVE_STEP, y: 0 },
  up: { x: 0, y: MOVE_STEP },
  down: { x: 0, y: -MOVE_STEP },
};

/** The inner size of the picture frames; both are the same size. */
function useFrame() {
  const ref = useRef<HTMLDivElement>(null);
  const [frame, setFrame] = useState<Size>({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (element === null) return;
    const measure = () =>
      setFrame({ width: element.clientWidth, height: element.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return { ref, frame };
}

const pointIn = (element: Element, e: { clientX: number; clientY: number }): Point => {
  const box = element.getBoundingClientRect();
  return { x: e.clientX - box.left, y: e.clientY - box.top };
};

function Ring({ at }: { at: Point | null }) {
  if (at === null) return null;
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 44 44"
      className="pointer-events-none absolute h-11 w-11"
      style={{ left: at.x - 22, top: at.y - 22 }}
      fill="none"
    >
      <circle cx="22" cy="22" r="14" stroke="#000" strokeWidth="4" />
      <circle cx="22" cy="22" r="14" stroke="#fff" strokeWidth="2" />
    </svg>
  );
}

function Hint() {
  const { say } = useDecideText();
  return (
    <p className="flex h-10 flex-shrink-0 items-center justify-center gap-4 text-[13px] text-ink-muted">
      <span>{say("close_up.hint")}</span>
      <span className="inline-flex items-center gap-1.5">
        <Keycap>−</Keycap>
        <Keycap>+</Keycap>
        {say("close_up.zoom")}
      </span>
      <span className="inline-flex items-center gap-1.5">
        <Keycap>Shift</Keycap>
        <Keycap>↑ ↓ ← →</Keycap>
        {say("close_up.move")}
      </span>
    </p>
  );
}

export function CloseUp({ tiles, place, getPicture, controls }: CloseUpProps) {
  const { say } = useDecideText();
  const { ref, frame } = useFrame();
  const area = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View>(() => openCloseUp(place));
  const [pointer, setPointer] = useState<Pointer | null>(null);
  const dragFrom = useRef<Point | null>(null);

  // Another pair: the same place in both again.
  const pair = tiles.map(({ row }) => row.file_path).join("\n");
  const [shownPair, setShownPair] = useState(pair);
  if (shownPair !== pair) {
    setShownPair(pair);
    setView(withoutOffset(view));
  }

  const pictures = tiles.map(({ row }) => {
    const { shown, isLoading } = closeUpPicture(row, getPicture);
    const size = shown.state === "ready" ? originalSize(row, shown.size) : null;
    return { shown, isLoading, size };
  });
  const [left, right = left] = pictures.map(
    ({ size }) => size ?? { width: 4, height: 3 }
  );
  const drawn = drawnSizes(left, right, view.zoom);

  const zoom = (factor: number, at?: Pointer) =>
    setView((now) =>
      zoomBy(now, factor, drawnSizes(left, right, now.zoom), frame, at)
    );
  useImperativeHandle(controls, () => ({
    zoom: (isIn) => zoom(isIn ? ZOOM_STEP : 1 / ZOOM_STEP),
    move: (to) => setView((now) => dragBoth(now, MOVES[to], "left", drawn)),
  }));

  const pointerIn = (e: { clientX: number; clientY: number; target: EventTarget | null }) => {
    const element = (e.target as Element | null)?.closest("[data-side]");
    if (!element) return null;
    return { on: element.getAttribute("data-side") as Side, at: pointIn(element, e) };
  };

  // Not onWheel: React listens passively, and Ctrl + wheel would zoom the page.
  const zoomRef = useRef(zoom);
  useLayoutEffect(() => {
    zoomRef.current = zoom;
  });
  useEffect(() => {
    const element = area.current;
    if (element === null) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      zoomRef.current(e.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP, pointerIn(e) ?? undefined);
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, []);

  const onPointerDown = (e: PointerEvent) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    dragFrom.current = { x: e.clientX, y: e.clientY };
  };
  const onPointerMove = (side: Side) => (e: PointerEvent) => {
    const from = dragFrom.current;
    if (from === null) {
      setPointer({ on: side, at: pointIn(e.currentTarget, e) });
      return;
    }
    const by = { x: e.clientX - from.x, y: e.clientY - from.y };
    dragFrom.current = { x: e.clientX, y: e.clientY };
    setPointer(null);
    setView((now) =>
      e.shiftKey ? dragOne(now, by, side, drawn) : dragBoth(now, by, side, drawn)
    );
  };
  const endDrag = () => {
    dragFrom.current = null;
  };

  const ring =
    pointer === null || tiles.length < 2 ? null : ringPosition(view, pointer, drawn, frame);
  return (
    <div data-testid={DECIDE_CLOSE_UP} className="flex min-h-0 flex-1 flex-col">
      <div
        ref={area}
        className="grid min-h-0 flex-1 gap-2 p-2 pb-0"
        style={{ gridTemplateColumns: `repeat(${tiles.length}, minmax(0, 1fr))` }}
      >
        {tiles.map((tile, at) => {
          const side = SIDES[at];
          const { shown, isLoading, size } = pictures[at];
          const corner = drawnAt(view, side, drawn, frame);
          return (
            <TileFrame key={side} {...tile} pictureRef={at === 0 ? ref : undefined}>
              <div
                data-side={side}
                className="absolute inset-0 cursor-grab touch-none overflow-hidden active:cursor-grabbing"
                onPointerDown={onPointerDown}
                onPointerMove={onPointerMove(side)}
                onPointerUp={endDrag}
                onPointerCancel={endDrag}
                onPointerLeave={() => setPointer(null)}
              >
                {size === null ? (
                  <span className="flex h-full items-center justify-center">
                    <DecidePicture shown={shown} alt={tile.row.basename} />
                  </span>
                ) : (
                  <span
                    data-zoomed
                    className="absolute left-0 top-0 block"
                    style={{
                      width: drawn[side].width,
                      height: drawn[side].height,
                      transform: `translate(${corner.x}px, ${corner.y}px)`,
                    }}
                  >
                    <DecidePicture shown={shown} alt={tile.row.basename} className="object-fill" />
                  </span>
                )}
                {pointer !== null && pointer.on !== side && <Ring at={ring} />}
                <span className="pointer-events-none absolute left-2.5 top-2.5 flex h-7 items-center rounded-[6px] bg-image-surround px-2.5 text-[12px] font-semibold text-white">
                  {Math.round(view.zoom * 100)}%
                  {isLoading && <> · {say("close_up.loading")}</>}
                </span>
              </div>
            </TileFrame>
          );
        })}
      </div>
      <Hint />
    </div>
  );
}
