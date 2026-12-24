// The pictures of the open group, placed so that the smallest one is as large as
// possible. From five files: two large ones, and all of them in the strip.

import type { MouseEvent } from "react";

import { GroupMediaProvider } from "@/components/GroupMediaProvider";
import type { Arrangement } from "@/lib/decide/arrange";
import type { Shown } from "@/lib/decide/pictures";
import { cn } from "@/lib/utils";
import { DECIDE_STAGE } from "@/testids";
import { PictureTile, type TileProps } from "./PictureTile";
import { Strip } from "./Strip";
import type { GetPicture } from "./usePictures";

interface StageProps {
  /** One per picture of the group, in the order of the numbers. */
  tiles: readonly TileProps[];
  /** The pictures that are shown large. */
  large: readonly string[];
  shownLarge: ReadonlyMap<string, Shown>;
  arrangement: Arrangement;
  cursor: string;
  getPicture: GetPicture;
  onGoTo: (path: string) => void;
  onToggle: (path: string) => void;
  onDoubleClick: (e: MouseEvent, path: string) => void;
}

export function Stage(props: StageProps) {
  const { tiles, large, shownLarge, arrangement, cursor, getPicture, onGoTo, onToggle } = props;
  const isBeside = arrangement.kind === "two-rows";
  const placed = large
    .map((path) => tiles.findIndex((tile) => tile.row.file_path === path))
    .filter((at) => at >= 0);
  return (
    <GroupMediaProvider>
      <div
        data-testid={DECIDE_STAGE}
        data-kind={arrangement.kind}
        className={cn(
          "grid min-h-0 flex-1 gap-2 p-2",
          arrangement.kind === "pair-strip" && "pb-0"
        )}
        style={{
          gridTemplateColumns: `repeat(${Math.min(arrangement.columns, placed.length)}, minmax(0, 1fr))`,
          gridAutoRows: "minmax(0, 1fr)",
        }}
      >
        {placed.map((at) => {
          const tile = tiles[at];
          const path = tile.row.file_path;
          return (
            <PictureTile
              key={path}
              {...tile}
              shown={shownLarge.get(path) ?? { state: "loading" }}
              besideWidth={isBeside ? arrangement.pictures[at].width : undefined}
              onGoTo={() => onGoTo(path)}
              onDoubleClick={(e) => props.onDoubleClick(e, path)}
            />
          );
        })}
      </div>
      {arrangement.kind === "pair-strip" && (
        <Strip
          pictures={tiles.map((tile) => tile.row)}
          bands={tiles.map((tile) => tile.band)}
          cursor={cursor}
          getPicture={getPicture}
          onGoTo={onGoTo}
          onToggle={onToggle}
        />
      )}
    </GroupMediaProvider>
  );
}
