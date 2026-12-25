// The band of a picture: kept or marked, and dashed as long as it is not saved.
// A click switches it, like the number key.

import { bandText, type Band as BandData } from "@/lib/decide/bands";
import type { DecideRow, Mark } from "@/lib/decide/types";
import { cn } from "@/lib/utils";
import { decideBandTestid } from "@/testids";
import { Keycap, MarkSign, Sign } from "./parts";
import { useDecideText } from "./useDecideText";

interface SmallBandProps {
  band: BandData;
  number: number;
  isCursor: boolean;
}

interface BandProps extends SmallBandProps {
  row: DecideRow;
  onToggle: () => void;
}

const colors = (mark: Mark) =>
  mark === "keep" ? "bg-dec-keep-bg text-ink" : "bg-dec-delete-bg text-white";

const dashes = ({ saved, mark }: BandData) =>
  !saved &&
  cn(
    "outline-1 -outline-offset-4 outline-dashed",
    mark === "keep" ? "outline-dec-keep-ink" : "outline-white"
  );

function Caret() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 8 12"
      className="-mr-0.5 h-3 w-2 flex-shrink-0 fill-current"
    >
      <path d="M0 0l8 6-8 6z" />
    </svg>
  );
}

/** The number, drawn as a key when there is a key for it. */
function PictureNumber({ number, className }: { number: number; className?: string }) {
  return number <= 9 ? (
    <Keycap className={className}>{number}</Keycap>
  ) : (
    <span className="font-mono text-[12px] font-semibold">{number}</span>
  );
}

export function Band({ band, row, number, isCursor, onToggle }: BandProps) {
  const { say, render } = useDecideText();
  return (
    <button
      type="button"
      data-testid={decideBandTestid(number)}
      data-mark={band.mark}
      data-saved={band.saved}
      onClick={onToggle}
      className={cn(
        // Two lines on a narrow picture: the words are never cut off.
        "flex min-h-8 w-full flex-shrink-0 items-center gap-2 px-3 py-0.5 text-left text-[13px] font-semibold leading-[14px]",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-warm",
        colors(band.mark),
        dashes(band)
      )}
    >
      {isCursor && <Caret />}
      <PictureNumber number={number} className="h-5 min-w-5 px-[5px]" />
      <MarkSign mark={band.mark} />
      <span className="min-w-0">{render(bandText(band))}</span>
      {row.is_locked && (
        <span className="ml-auto flex flex-shrink-0 items-center gap-1 text-[12px] font-normal">
          <Sign of="lock" className={cn(band.mark === "keep" && "text-warm")} />
          {say("band.locked")}
        </span>
      )}
    </button>
  );
}

/** The band in the strip: only the number and the sign. */
export function SmallBand({ band, number, isCursor }: SmallBandProps) {
  return (
    <span
      className={cn(
        "flex h-7 w-full items-center justify-center gap-2 text-[13px]",
        colors(band.mark)
      )}
    >
      {isCursor && <Caret />}
      <PictureNumber number={number} />
      <MarkSign mark={band.mark} />
    </span>
  );
}
