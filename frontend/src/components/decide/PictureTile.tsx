// One large picture with its band and its caption: the text below the picture,
// or beside it when the group stands in two rows.

import type { MouseEvent, ReactNode, Ref } from "react";

import { VideoTile } from "@/components/VideoTile";
import type { Band as BandData } from "@/lib/decide/bands";
import type { Facts } from "@/lib/decide/caption";
import { isVideo, type Shown } from "@/lib/decide/pictures";
import type { DecideRow } from "@/lib/decide/types";
import { cn } from "@/lib/utils";
import { decidePictureTestid } from "@/testids";
import { Band } from "./Band";
import { Caption } from "./Caption";
import { DecidePicture } from "./DecidePicture";

export interface TileProps {
  row: DecideRow;
  number: number;
  band: BandData;
  facts: Facts;
  isCursor: boolean;
  onToggle: () => void;
  /** In place of the band and the caption. */
  text?: ReactNode;
}

interface PictureTileProps extends TileProps {
  shown: Shown;
  /** Set: the text stands beside a picture of this width. */
  besideWidth?: number;
  onGoTo: () => void;
  onDoubleClick: (e: MouseEvent) => void;
}

interface TileFrameProps extends TileProps {
  besideWidth?: number;
  pictureRef?: Ref<HTMLDivElement>;
  children: ReactNode;
}

/** The frame, the band and the caption; also around the pictures of a close-up. */
export function TileFrame({ besideWidth, pictureRef, children, ...tile }: TileFrameProps) {
  const { row, number, band, facts, isCursor, onToggle, text } = tile;
  const isBeside = besideWidth !== undefined;
  return (
    <section
      aria-label={row.basename}
      data-testid={decidePictureTestid(number)}
      data-path={row.file_path}
      data-cursor={isCursor || undefined}
      className={cn(
        "flex min-h-0 min-w-0 overflow-hidden rounded-[10px] border bg-toolbar",
        isBeside ? "flex-row" : "flex-col",
        isCursor ? "border-warm" : "border-group-line"
      )}
    >
      <div
        ref={pictureRef}
        data-decide-picture={row.file_path}
        style={isBeside ? { width: besideWidth } : undefined}
        className={cn(
          "relative flex min-h-0 min-w-0 items-center justify-center overflow-hidden bg-image-surround",
          isBeside ? "flex-shrink-0" : "flex-1"
        )}
      >
        {children}
      </div>
      <div className={cn("flex min-w-0 flex-col", isBeside ? "flex-1" : "flex-shrink-0")}>
        {text ?? (
          <>
            <Band band={band} row={row} number={number} isCursor={isCursor} onToggle={onToggle} />
            <Caption row={row} facts={facts} isBeside={isBeside} />
          </>
        )}
      </div>
    </section>
  );
}

export function PictureTile({
  shown,
  besideWidth,
  onGoTo,
  onDoubleClick,
  ...tile
}: PictureTileProps) {
  const { row } = tile;
  return (
    <TileFrame {...tile} besideWidth={besideWidth}>
      {isVideo(row) ? (
        <VideoTile row={row} isWhole />
      ) : (
        <div
          className="flex h-full w-full items-center justify-center"
          onClick={onGoTo}
          onDoubleClick={onDoubleClick}
        >
          <DecidePicture shown={shown} alt={row.basename} />
        </div>
      )}
    </TileFrame>
  );
}
