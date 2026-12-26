// Where the user is: the way back, the group, the last message, what is left.

import { useLayoutEffect, useRef, useState } from "react";

import { filesInGroupText } from "@/lib/decide/counts";
import type { Round } from "@/lib/decide/listIndex";
import type { Message } from "@/lib/decide/session";
import type { DecideGroup } from "@/lib/decide/types";
import { formatBytes } from "@/lib/format";
import { useDecideView } from "@/store/decideView";
import {
  DECIDE_BACK,
  DECIDE_FILES,
  DECIDE_GROUP,
  DECIDE_HANDLED,
  DECIDE_LEFT,
} from "@/testids";
import { MessageLine } from "./MessageLine";
import { Keycap, Sign } from "./parts";
import { useDecideText } from "./useDecideText";

interface TopBarProps {
  /** Null: the summary is shown. */
  group: DecideGroup | null;
  message: Message | null;
  left: number;
  round: Round;
  isSimilar: boolean;
  handled: number;
  onSeeHandled: () => void;
}

/**
 * How much has to go so that the message and the group number stay whole:
 * 1 = the small pictures, 2 = also the count of files.
 */
function useShed(...changes: readonly unknown[]) {
  const bar = useRef<HTMLDivElement>(null);
  const [shed, setShed] = useState({ level: 0 });
  const [seen, setSeen] = useState(changes);
  // Another text: try again with everything.
  if (seen.length !== changes.length || seen.some((value, at) => value !== changes[at])) {
    setSeen(changes);
    setShed({ level: 0 });
  }
  useLayoutEffect(() => {
    const element = bar.current;
    if (element === null || shed.level >= 2) return;
    const sides = [...element.children].filter((child) => child.scrollWidth > child.clientWidth);
    if (sides.length > 0 || element.scrollWidth > element.clientWidth) {
      setShed({ level: shed.level + 1 });
    }
  }, [shed, seen]);
  useLayoutEffect(() => {
    const again = () => setShed({ level: 0 });
    window.addEventListener("resize", again);
    return () => window.removeEventListener("resize", again);
  }, []);
  return { bar, level: shed.level };
}

const totalSize = (group: DecideGroup) =>
  formatBytes(
    group.items.reduce((sum, row) => sum + (Number(row.file_size_bytes) || 0), 0)
  );

const BUTTON =
  "inline-flex h-8 flex-shrink-0 items-center gap-2 rounded-[8px] border border-[#d8c9ae] bg-white px-2.5 " +
  "text-ink hover:bg-panel-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm";

export function TopBar({
  group,
  message,
  left,
  round,
  isSimilar,
  handled,
  onSeeHandled,
}: TopBarProps) {
  const { say, render } = useDecideText();
  const close = useDecideView((s) => s.close);
  const { bar, level } = useShed(group, message, left, handled, say("top.back"));
  return (
    <div
      ref={bar}
      className="flex h-[52px] flex-shrink-0 items-center gap-4 overflow-hidden border-b border-group-line bg-toolbar px-3"
    >
      <div className="flex min-w-0 flex-1 basis-0 items-center gap-3 overflow-hidden whitespace-nowrap">
        <button
          type="button"
          data-testid={DECIDE_BACK}
          onClick={close}
          className={`${BUTTON} text-[14px]`}
        >
          <Sign of="back" />
          {say("top.back")}
          <Keycap>Esc</Keycap>
        </button>
        {group !== null && (
          <>
            <h1 data-testid={DECIDE_GROUP} className="flex-shrink-0 text-[14px] font-bold">
              {say("top.group", { g: group.group_number })}
            </h1>
            {level < 2 && (
              <span
                data-testid={DECIDE_FILES}
                title={
                  group.items.some((row) => row.live_capture !== null)
                    ? say("top.clips_tip")
                    : undefined
                }
                className="flex-shrink-0 text-[12px] text-ink-muted"
              >
                {render(filesInGroupText(group.items, totalSize(group)))}
              </span>
            )}
          </>
        )}
      </div>
      {(group !== null || message !== null) && (
        <MessageLine message={message} isSimilar={isSimilar} withPictures={level < 1} />
      )}
      <div className="flex min-w-0 flex-1 basis-0 items-center justify-end gap-3 overflow-hidden whitespace-nowrap text-[14px]">
        <span data-testid={DECIDE_LEFT} className="flex flex-shrink-0 items-center gap-1.5 font-bold">
          <Sign of={round === "similar" ? "clock" : "flag"} />
          {say(round === "similar" ? "top.similar" : "top.left", { n: left })}
        </span>
        <button
          type="button"
          data-testid={DECIDE_HANDLED}
          onClick={onSeeHandled}
          className={`${BUTTON} text-[12px]`}
        >
          <Sign of="check" />
          {say("top.handled", { n: handled })}
        </button>
      </div>
    </div>
  );
}
