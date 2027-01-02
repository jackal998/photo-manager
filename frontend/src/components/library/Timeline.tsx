// All photos by day. Only the rows in view are built, so a library of any size scrolls alike.

import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type Ref } from "react";

import { rowsOf, yearsOf, type Photo, type Row } from "@/lib/library/layout";
import { IN_VIEW, NEAR, VIDEO_IN_VIEW, VIDEO_NEAR } from "@/lib/library/turns";
import { LIBRARY_DAY, LIBRARY_ROWS, LIBRARY_TILE, LIBRARY_YEAR } from "@/testids";
import { SmallPicture } from "./SmallPicture";
import { useLibraryText } from "./useLibraryText";

const EMPTY_BELOW = 40;

export interface TimelineHandle {
  /** The photo is in view and has the focus. */
  goTo(at: number): void;
  goToDay(day: string): void;
}

interface TimelineProps {
  photos: readonly Photo[];
  onOpen(at: number): void;
  ref?: Ref<TimelineHandle>;
}

const rowWith = (rows: readonly Row[], at: number) =>
  rows.findIndex((row) => row.kind === "photos" && row.tiles[row.tiles.length - 1].at >= at);

const rankOf = (photo: Photo, isInView: boolean) =>
  isInView ? (photo.isVideo ? VIDEO_IN_VIEW : IN_VIEW) : photo.isVideo ? VIDEO_NEAR : NEAR;

export function Timeline({ photos, onOpen, ref }: TimelineProps) {
  const { t, day, items: itemsOf } = useLibraryText();
  const scroller = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = list.current;
    if (element === null) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const rows = useMemo(() => (width === 0 ? [] : rowsOf(photos, width)), [photos, width]);
  const years = useMemo(() => yearsOf(rows), [rows]);
  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: (at) => rows[at].height,
    overscan: 3,
    paddingEnd: EMPTY_BELOW,
  });

  // Another width, or new photos: the heights are others, and the photo that was on top stays there.
  const top = useRef<{ number: number; day: string } | null>(null);
  const shownRows = useRef(rows);
  useLayoutEffect(() => {
    if (shownRows.current === rows) return;
    shownRows.current = rows;
    virtual.measure();
    const before = top.current;
    if (before === null || (scroller.current?.scrollTop ?? 0) === 0) return;
    const at = photos.findIndex((photo) => photo.number === before.number);
    if (at >= 0) virtual.scrollToIndex(rowWith(rows, at), { align: "start" });
  }, [rows, photos, virtual]);

  const items = virtual.getVirtualItems();
  const offset = virtual.scrollOffset ?? 0;
  const bottom = offset + (virtual.scrollRect?.height ?? 0);
  const first = items.find((item) => item.end > offset + 1);
  const firstRow = first === undefined ? undefined : rows[first.index];
  useEffect(() => {
    if (firstRow?.kind === "photos") top.current = { number: firstRow.tiles[0].photo.number, day: firstRow.day };
  }, [firstRow]);
  const yearNow = firstRow?.day.slice(0, 4);

  const wanted = useRef<number | null>(null);
  useImperativeHandle(ref, () => ({
    goTo(at) {
      wanted.current = at;
      virtual.scrollToIndex(rowWith(rows, at), { align: "auto" });
    },
    goToDay(which) {
      virtual.scrollToIndex(rows.findIndex((row) => row.day === which), { align: "start" });
      scroller.current?.focus({ preventScroll: true });
    },
  }));
  // After the render, when the photo that was open is closed: as long as it is there it keeps the focus.
  function focusWanted() {
    if (wanted.current === null) return;
    const tile = list.current?.querySelector<HTMLElement>(`[data-at="${wanted.current}"]`);
    if (!tile) return;
    wanted.current = null;
    tile.focus({ preventScroll: true });
  }
  useEffect(focusWanted);

  return (
    <div className="shelf">
      <div ref={scroller} className="reel" tabIndex={0} data-testid={LIBRARY_ROWS} aria-label={t("web.library.photos", "Photos")}>
        <div ref={list} style={{ position: "relative", height: virtual.getTotalSize() }}>
          {items.map((item) => {
            const row = rows[item.index];
            const style = { height: item.size, transform: `translateY(${item.start}px)` };
            if (row === undefined) return null;
            if (row.kind === "day") {
              return (
                <div key={item.key} className="line day" style={style} data-testid={LIBRARY_DAY} data-day={row.day}>
                  <h2>{row.day === "" ? t("web.library.undated", "No date") : day(row.day)}</h2>
                  <span>{itemsOf(row.count)}</span>
                </div>
              );
            }
            const isInView = item.end > offset && item.start < bottom;
            return (
              <div key={item.key} className="line" style={style}>
                {row.tiles.map(({ photo, at, width: wide }) => (
                  <button
                    key={photo.number}
                    type="button"
                    className="tile"
                    style={{ width: wide }}
                    data-testid={LIBRARY_TILE}
                    data-at={at}
                    data-number={photo.number}
                    aria-label={
                      photo.isVideo ? t("web.library.open_video", "Open video") : t("web.library.open_photo", "Open photo")
                    }
                    onClick={() => onOpen(at)}
                  >
                    <SmallPicture photo={photo} rank={rankOf(photo, isInView)} />
                    {photo.isVideo && <span className="sign">▶</span>}
                  </button>
                ))}
              </div>
            );
          })}
        </div>
      </div>
      <nav className="years" aria-label={t("web.library.years", "Jump to a year")}>
        <h2>{t("web.library.years", "Jump to a year")}</h2>
        {years.map(({ year, row, count: inYear }) => (
          <button
            key={year}
            type="button"
            data-testid={LIBRARY_YEAR}
            data-year={year}
            aria-current={year === yearNow ? "true" : undefined}
            onClick={() => virtual.scrollToIndex(row, { align: "start" })}
          >
            {year === "" ? t("web.library.undated", "No date") : year}
            {year === "" && <small>{itemsOf(inYear)}</small>}
          </button>
        ))}
      </nav>
    </div>
  );
}
