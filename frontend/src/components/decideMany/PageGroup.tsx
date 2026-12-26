// One group on the page: its pictures, what would happen to each, and the facts that the
// pictures cannot show.

import type { MouseEvent } from "react";

import { bandColors, bandDashes } from "@/components/decide/Band";
import { Relation } from "@/components/decide/Caption";
import { DecidePicture } from "@/components/decide/DecidePicture";
import { Caret, Keycap, MarkSign, Sign } from "@/components/decide/parts";
import { useDecideText } from "@/components/decide/useDecideText";
import type { GetPicture } from "@/components/decide/usePictures";
import { smallPicture } from "@/lib/decide/pictures";
import { markOf, type DecideRow } from "@/lib/decide/types";
import type { ManyGroup } from "@/lib/decideMany/candidates";
import { formatBytes, formatDims } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useDecideMany } from "@/store/decideMany";
import { manyGroupTestid, manyPicturesTestid, manyToggleTestid } from "@/testids";

/** Why the group deserves a second look. */
export function OddMark({ group }: { group: ManyGroup }) {
  const { say } = useDecideText();
  if (group.sign === null) return null;
  const isShape = group.sign === "shape";
  return (
    <span
      title={say(isShape ? "many.group.other_shape_tip" : "many.group.less_alike_tip", {
        n: group.percent ?? "—",
      })}
      className="inline-flex h-5 flex-shrink-0 items-center gap-1 rounded-[5px] border border-ink bg-white px-1.5 text-[11px] font-semibold text-ink"
    >
      <Sign of="look" className="h-3 w-3" />
      {say(isShape ? "many.group.other_shape" : "many.group.less_alike")}
    </span>
  );
}

function Bands({ group, isOut }: { group: ManyGroup; isOut: boolean }) {
  const { say } = useDecideText();
  if (isOut) {
    return (
      <div className="flex h-6 flex-shrink-0 items-center gap-1.5 border-y border-ink-hairline bg-white px-2.5 text-[12px] font-semibold">
        <Sign of="flag" className="h-3 w-3" />
        <span className="truncate">{say("many.group.out")}</span>
      </div>
    );
  }
  return (
    <div className="flex h-6 flex-shrink-0 gap-0.5 bg-image-surround">
      {group.pictures.map((row) => {
        const mark = markOf(group.choice, row.file_path);
        return (
          <div
            key={row.file_path}
            data-mark={mark}
            className={cn(
              "flex min-w-0 flex-1 basis-0 items-center gap-1.5 px-2.5 text-[12px] font-semibold",
              bandColors(mark),
              bandDashes({ saved: false, mark }),
              "-outline-offset-3"
            )}
          >
            <MarkSign mark={mark} className="h-3 w-3" />
            <span className="truncate">{say(`many.group.${mark}`)}</span>
          </div>
        );
      })}
    </div>
  );
}

function FactsOf({ row }: { row: DecideRow }) {
  const { say } = useDecideText();
  return (
    <div className="min-w-0 flex-1 basis-0 overflow-hidden whitespace-nowrap pl-2 pt-[3px] font-mono text-[11px] leading-4 text-ink-muted">
      <div>
        {formatDims(row.pixel_width, row.pixel_height)} · {formatBytes(row.file_size_bytes)}
      </div>
      <div className="flex items-center gap-1.5">
        {row.shot_date?.slice(0, 10) ?? say("many.group.no_date")}
        <span className="flex font-sans [&_span]:py-0">
          <Relation row={row} />
        </span>
      </div>
    </div>
  );
}

interface PageGroupProps {
  group: ManyGroup;
  /** From 1, in the order of the page. */
  place: number;
  isCursor: boolean;
  isOut: boolean;
  /** A picture of it cannot be shown, so it cannot be put back. */
  isUnshown: boolean;
  getPicture: GetPicture;
}

export function PageGroup({ group, place, isCursor, isOut, isUnshown, getPicture }: PageGroupProps) {
  const { say } = useDecideText();
  const { goToGroup, toggle, lookCloser } = useDecideMany.getState();
  const { key, pictures } = group;
  const g = group.group.group_number;
  const look = (e: MouseEvent) => {
    e.stopPropagation();
    const at = (e.target as Element).closest("[data-path]")?.getAttribute("data-path");
    lookCloser(key, at ?? undefined);
  };
  const ground = isOut ? "bg-[#f1ece2]" : "bg-toolbar";
  return (
    <section
      aria-label={say("top.group", { g })}
      data-testid={manyGroupTestid(place)}
      data-group={g}
      data-out={isOut}
      data-cursor={isCursor || undefined}
      onClick={() => goToGroup(key)}
      style={{ flex: `${pictures.length} ${pictures.length} 0` }}
      className={cn(
        "flex min-w-0 flex-col overflow-hidden rounded-[10px] border",
        isCursor ? "border-warm" : "border-[#d8c9ae]",
        ground
      )}
    >
      <div className="flex h-8 flex-shrink-0 items-center gap-2 pl-2.5 pr-1 text-[12px]">
        {isCursor && <Caret className="text-warm" />}
        <b className="min-w-0 truncate">{say("top.group", { g })}</b>
        <OddMark group={group} />
        <span className="flex-1" />
        <button
          type="button"
          data-testid={manyToggleTestid(place)}
          aria-pressed={isOut}
          disabled={isUnshown}
          onClick={(e) => {
            e.stopPropagation();
            goToGroup(key);
            toggle(key);
          }}
          className={cn(
            "inline-flex h-6 flex-shrink-0 items-center gap-1.5 rounded-[6px] border border-[#d8c9ae] bg-white px-2 text-[12px] font-semibold",
            "hover:bg-panel-hover disabled:bg-transparent disabled:text-ink-muted",
            "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm"
          )}
        >
          {say(isOut ? "many.group.put_back" : "many.group.take_out")}
          {isCursor && !isUnshown && (
            <Keycap className="h-4 min-w-4 rounded-[4px] px-1 text-[10.5px]">Space</Keycap>
          )}
        </button>
      </div>
      <button
        type="button"
        data-testid={manyPicturesTestid(place)}
        aria-label={say("many.group.look_closer", { g })}
        onClick={look}
        className="flex min-h-0 flex-1 cursor-zoom-in gap-0.5 bg-image-surround focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-warm"
      >
        {pictures.map((row) => (
          <span
            key={row.file_path}
            data-path={row.file_path}
            title={row.file_path}
            className="relative flex h-full min-w-0 flex-1 basis-0 items-center justify-center overflow-hidden"
          >
            <span className="absolute inset-0 flex items-center justify-center">
              <DecidePicture shown={smallPicture(row, getPicture)} alt={row.basename} />
            </span>
          </span>
        ))}
      </button>
      <Bands group={group} isOut={isOut} />
      <div className="flex h-[38px] flex-shrink-0 gap-0.5">
        {pictures.map((row) => (
          <FactsOf key={row.file_path} row={row} />
        ))}
      </div>
    </section>
  );
}
