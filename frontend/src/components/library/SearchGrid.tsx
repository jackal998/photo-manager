// The cards of what was found. Only the rows in view are built, so the last of 31,000 photos comes as fast as the first.

import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode, type Ref, type RefObject } from "react";

import { SEARCH_FOUND } from "@/testids";
import { useWidth } from "./useWidth";

const NARROWEST = 228;
const GAP = 14;
/** What a card has below its picture, until it is measured. */
const BELOW = 84;

export interface GridHandle {
  /** The card that shows the photo is in view and has the focus. */
  goTo(photo: number): void;
}

interface SearchGridProps {
  groups: readonly number[][];
  card(group: number[]): ReactNode;
  /** What scrolls. All that stands above the grid in it is in the one element before it. */
  page: RefObject<HTMLElement | null>;
  ref?: Ref<GridHandle>;
}

export function SearchGrid({ groups, card, page, ref }: SearchGridProps) {
  const list = useRef<HTMLDivElement>(null);
  const width = useWidth(list);
  const columns = Math.max(1, Math.floor((width + GAP) / (NARROWEST + GAP)));
  const [above, setAbove] = useState(0);
  // What stands above it grows and shrinks with every round.
  useLayoutEffect(() => {
    const before = list.current?.previousElementSibling;
    if (!before) return;
    const measure = () => setAbove(list.current?.offsetTop ?? 0);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(before);
    return () => observer.disconnect();
  }, []);
  const virtual = useVirtualizer({
    count: width === 0 ? 0 : Math.ceil(groups.length / columns),
    getScrollElement: () => page.current,
    estimateSize: () => (((width + GAP) / columns - GAP) * 2) / 3 + BELOW,
    gap: GAP,
    overscan: 2,
    scrollMargin: above,
  });
  useLayoutEffect(() => virtual.measure(), [width, virtual]);

  const wanted = useRef<number | null>(null);
  useImperativeHandle(ref, () => ({
    goTo(photo) {
      const at = groups.findIndex((group) => group.includes(photo));
      if (at < 0) return;
      wanted.current = groups[at][0];
      virtual.scrollToIndex(Math.floor(at / columns), { align: "auto" });
    },
  }));
  useEffect(() => {
    if (wanted.current === null) return;
    const shot = list.current?.querySelector<HTMLElement>(`[data-number="${wanted.current}"] .shot`);
    if (!shot) return;
    wanted.current = null;
    shot.focus({ preventScroll: true });
  });

  return (
    <div ref={list} className="found" style={{ height: virtual.getTotalSize() }} data-testid={SEARCH_FOUND}>
      {virtual.getVirtualItems().map(({ key, index, start }) => (
        <div
          key={key}
          ref={virtual.measureElement}
          data-index={index}
          className="hits"
          style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, transform: `translateY(${start - above}px)` }}
        >
          {groups.slice(index * columns, (index + 1) * columns).map(card)}
        </div>
      ))}
    </div>
  );
}
