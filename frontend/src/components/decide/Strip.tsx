// All files of a group of five or more, below the two large pictures. Beyond 12
// it scrolls sideways and follows the cursor.

import { useLayoutEffect, useRef } from "react";

import type { Band } from "@/lib/decide/bands";
import { isVideo, smallPicture } from "@/lib/decide/pictures";
import type { DecideRow } from "@/lib/decide/types";
import { cn } from "@/lib/utils";
import { DECIDE_STRIP, decideStripTestid } from "@/testids";
import { SmallBand } from "./Band";
import { DecidePicture } from "./DecidePicture";
import type { GetPicture } from "./usePictures";

interface StripProps {
  pictures: readonly DecideRow[];
  bands: readonly Band[];
  cursor: string;
  getPicture: GetPicture;
  onGoTo: (path: string) => void;
  onToggle: (path: string) => void;
}

export function Strip({ pictures, bands, cursor, getPicture, onGoTo, onToggle }: StripProps) {
  const atCursor = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    atCursor.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [cursor]);
  return (
    <div
      data-testid={DECIDE_STRIP}
      className="flex h-[118px] flex-shrink-0 gap-1.5 overflow-x-auto overflow-y-hidden p-2"
    >
      {pictures.map((row, at) => {
        const isCursor = row.file_path === cursor;
        return (
          <div
            key={row.file_path}
            ref={isCursor ? atCursor : undefined}
            data-testid={decideStripTestid(at + 1)}
            data-mark={bands[at].mark}
            data-cursor={isCursor || undefined}
            title={row.basename}
            className={cn(
              "flex min-w-[98px] flex-1 flex-col overflow-hidden rounded-[6px] border",
              isCursor ? "border-warm" : "border-[#d8c9ae]"
            )}
          >
            <div
              className="relative flex min-h-0 w-full flex-1 items-center justify-center bg-image-surround"
              onClick={() => onGoTo(row.file_path)}
            >
              <DecidePicture
                shown={smallPicture(row, getPicture)}
                alt={row.basename}
                isSmall
                className="absolute inset-0"
              />
              {isVideo(row) && (
                <span aria-hidden="true" className="relative text-[18px] text-white">
                  ▶
                </span>
              )}
            </div>
            <button
              type="button"
              // The large pictures and the number keys do the same; a dozen more
              // stops would only be in the way of Tab.
              tabIndex={-1}
              aria-label={row.basename}
              onClick={() => onToggle(row.file_path)}
              className="flex-shrink-0"
            >
              <SmallBand band={bands[at]} number={at + 1} isCursor={isCursor} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
