// One group of the page, large. Only looking: the group can be taken out of the page or
// put back, and nothing else is decided here.

import { useMemo, useRef, type MouseEvent, type RefObject } from "react";

import { bandColors, bandDashes } from "@/components/decide/Band";
import { Relation } from "@/components/decide/Caption";
import { CloseUp, type CloseUpControls } from "@/components/decide/CloseUp";
import { DecidePicture } from "@/components/decide/DecidePicture";
import { Caret, KeyButton, MarkSign, Sign } from "@/components/decide/parts";
import { TileFrame, type TileProps } from "@/components/decide/PictureTile";
import { useDecideText } from "@/components/decide/useDecideText";
import type { GetPicture } from "@/components/decide/usePictures";
import { fitInto, type Size } from "@/lib/decide/arrange";
import { bandText, groupBands, type Band } from "@/lib/decide/bands";
import { factsOf, type Fact, type Facts } from "@/lib/decide/caption";
import { placeInWhole, type Point } from "@/lib/decide/closeUp";
import type { Arrow } from "@/lib/decide/keys";
import { largePicture } from "@/lib/decide/pictures";
import type { DecideRow } from "@/lib/decide/types";
import { hasSign, type ManyGroup } from "@/lib/decideMany/candidates";
import { columnsFor } from "@/lib/decideMany/places";
import { reasonText } from "@/lib/decideMany/totals";
import { cn } from "@/lib/utils";
import { useDecideMany } from "@/store/decideMany";
import {
  MANY_CLOSER,
  MANY_CLOSER_BACK,
  MANY_CLOSER_BTN,
  MANY_CLOSER_TOGGLE,
  MANY_KEYS_BTN,
  MANY_NEXT,
  MANY_PREVIOUS,
} from "@/testids";
import { OddMark } from "./PageGroup";
import { closeUpPaths } from "./useManyPictures";
import { useManyKeys } from "./useManyKeys";

const CENTRE: Size = { width: 1, height: 1 };

interface TextProps {
  row: DecideRow;
  group: ManyGroup;
  band: Band;
  facts: Facts;
  isCursor: boolean;
  isOut: boolean;
}

/** In place of the band and the caption of the view: nothing here can be pressed. */
function TileText({ row, group, band, facts, isCursor, isOut }: TextProps) {
  const { say, render } = useDecideText();
  const noDate: Fact = {
    text: say("many.group.no_date"),
    strong: group.pictures.some((other) => other.shot_date),
  };
  const line = [facts.pixels, facts.bytes, ...(facts.date ? [facts.date, facts.time] : [noDate])];
  return (
    <>
      <div
        className={cn(
          "flex h-8 flex-shrink-0 items-center gap-2 px-3 text-[13px] font-semibold",
          isOut
            ? "border-y border-ink-hairline bg-white"
            : [bandColors(band.mark), bandDashes(band)]
        )}
      >
        {isCursor && <Caret />}
        {isOut ? <Sign of="flag" /> : <MarkSign mark={band.mark} />}
        <span className="truncate">{isOut ? say("many.group.out") : render(bandText(band))}</span>
      </div>
      <div className="h-[66px] flex-shrink-0 overflow-hidden px-2.5 pt-1">
        <div className="flex h-[22px] min-w-0 items-center gap-2">
          <span title={row.file_path} className="min-w-0 truncate text-[13px]">
            {row.basename}
          </span>
          <Relation row={row} />
          {hasSign(group, row) && <OddMark group={group} />}
        </div>
        <div className="truncate font-mono text-[11.5px] leading-4 text-ink-muted">
          {line.map((fact, at) =>
            fact === null ? null : (
              <span key={at}>
                {at > 0 && (at === 3 ? " " : " · ")}
                <span className={cn(fact.strong && "font-bold text-ink")}>{fact.text}</span>
              </span>
            )
          )}
          <span title={row.folder}> · {row.folder}</span>
        </div>
        <p className="truncate text-[13px] leading-[22px]">{render(reasonText(row, group))}</p>
      </div>
    </>
  );
}

interface CloserProps {
  group: ManyGroup;
  picture: string;
  closeUp: Point | null;
  /** From 1, on a page of `count` groups. */
  place: number;
  count: number;
  isOut: boolean;
  isUnshown: boolean;
  window: Size;
  getPicture: GetPicture;
  root: RefObject<HTMLDivElement | null>;
}

export function Closer(props: CloserProps) {
  const { group, picture, closeUp, place, count, isOut, isUnshown, window, getPicture, root } = props;
  const { say } = useDecideText();
  const { goToPicture, setCloseUp, toggle, back, go, showKeys } = useDecideMany.getState();
  const controls = useRef<CloseUpControls>(null);
  const pointer = useRef<Point | null>(null);
  const { pictures } = group;
  const bands = useMemo(() => groupBands(group.group, group.choice), [group]);
  const shown = new Map(pictures.map((row) => [row.file_path, largePicture(row, getPicture)]));
  const sizeOf = (path: string): Size | null => {
    const large = shown.get(path);
    return large?.state === "ready" ? large.size : null;
  };

  /** The close-up opens at the place under the pointer. */
  const openCloseUp = () => {
    const at = pointer.current;
    const element =
      at && document.elementFromPoint?.(at.x, at.y)?.closest("[data-decide-picture]");
    const size = element && sizeOf(element.getAttribute("data-decide-picture") ?? "");
    if (!at || !element || !size) return setCloseUp(placeInWhole(null, CENTRE, CENTRE));
    const box = element.getBoundingClientRect();
    const frame = { width: box.width, height: box.height };
    setCloseUp(
      placeInWhole({ x: at.x - box.left, y: at.y - box.top }, frame, fitInto(size, frame))
    );
  };
  const toggleCloseUp = () => (closeUp === null ? openCloseUp() : setCloseUp(null));

  useManyKeys(root, {
    goInDirection: (to: Arrow) => {
      const at = pictures.findIndex((row) => row.file_path === picture);
      const next = pictures[at + (to === "left" || to === "up" ? -1 : 1)];
      if (next !== undefined) goToPicture(next.file_path);
    },
    toggleCloseUp,
    get closeUp() {
      return controls.current;
    },
  });

  const tiles: TileProps[] = pictures.map((row, at) => {
    const facts = factsOf(row, pictures);
    const isCursor = row.file_path === picture;
    const band = bands.find(({ path }) => path === row.file_path)!;
    return {
      row,
      number: at + 1,
      band,
      facts,
      isCursor,
      onToggle: () => undefined,
      text: (
        <TileText
          row={row}
          group={group}
          band={band}
          facts={facts}
          isCursor={isCursor}
          isOut={isOut}
        />
      ),
    };
  });
  const columns = columnsFor(
    pictures.map((row) => sizeOf(row.file_path)),
    window
  );
  return (
    <div
      data-testid={MANY_CLOSER}
      data-group={group.group.group_number}
      className="flex min-h-0 flex-1 flex-col"
      onPointerMove={(e) => {
        pointer.current = { x: e.clientX, y: e.clientY };
      }}
    >
      {closeUp !== null ? (
        <CloseUp
          key={group.key}
          tiles={closeUpPaths(group, picture).map(
            (path) => tiles.find((tile) => tile.row.file_path === path)!
          )}
          place={closeUp}
          getPicture={getPicture}
          controls={controls}
        />
      ) : (
        <div
          className="grid min-h-0 flex-1 gap-2 p-2"
          style={{
            gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
            gridAutoRows: "minmax(0, 1fr)",
          }}
        >
          {tiles.map((tile) => (
            <TileFrame key={tile.row.file_path} {...tile}>
              <div
                className="absolute inset-0 flex items-center justify-center"
                onClick={() => goToPicture(tile.row.file_path)}
                onDoubleClick={(e: MouseEvent) => {
                  pointer.current = { x: e.clientX, y: e.clientY };
                  openCloseUp();
                }}
              >
                <DecidePicture
                  shown={shown.get(tile.row.file_path) ?? { state: "loading" }}
                  alt={tile.row.basename}
                />
              </div>
            </TileFrame>
          ))}
        </div>
      )}
      <div className="flex h-[60px] flex-shrink-0 items-center gap-2 border-t border-group-line bg-toolbar px-3">
        <KeyButton
          cap="Space"
          className="font-semibold"
          disabled={isUnshown}
          data-testid={MANY_CLOSER_TOGGLE}
          onClick={() => toggle(group.key)}
        >
          {say(isOut ? "many.closer.put_back" : "many.closer.take_out")}
        </KeyButton>
        <KeyButton cap="Esc" data-testid={MANY_CLOSER_BACK} onClick={back}>
          {say(closeUp === null ? "many.closer.to_page" : "button.whole")}
        </KeyButton>
        <span className="min-w-0 flex-1" />
        <KeyButton cap="C" data-testid={MANY_CLOSER_BTN} onClick={toggleCloseUp}>
          {say(closeUp === null ? "button.close_up" : "button.whole")}
        </KeyButton>
        <KeyButton
          cap="P"
          disabled={place === 1}
          data-testid={MANY_PREVIOUS}
          onClick={() => go("previous")}
        >
          {say("many.closer.previous")}
        </KeyButton>
        <KeyButton
          cap="N"
          disabled={place === count}
          data-testid={MANY_NEXT}
          onClick={() => go("next")}
        >
          {say("many.closer.next")}
        </KeyButton>
        <KeyButton cap="?" tone="quiet" data-testid={MANY_KEYS_BTN} onClick={() => showKeys(true)}>
          {say("button.keys")}
        </KeyButton>
      </div>
    </div>
  );
}
