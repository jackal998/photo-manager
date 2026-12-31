// Where the user is: the way back, the group, the last message, what is left.

import { useLayoutEffect, useRef, useState } from "react";

import { filesInGroupText, groupSizeText } from "@/lib/decide/counts";
import type { Round } from "@/lib/decide/listIndex";
import { restMarkedText, type Message } from "@/lib/decide/session";
import type { DecideGroup } from "@/lib/decide/types";
import { formatBytes } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useDecideView } from "@/store/decideView";
import {
  DECIDE_BACK,
  DECIDE_FILES,
  DECIDE_FREED,
  DECIDE_GROUP,
  DECIDE_HANDLED,
  DECIDE_KEEP_REST,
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
  /** How many of those "Leave the rest as is" is about, and their files marked for delete. */
  rest: number;
  restMarked: number;
  /** How much the groups left can free, and how much this one can; null: it is not left. */
  freed: number;
  groupFreed: number | null;
  round: Round;
  isSimilar: boolean;
  handled: number;
  onSeeHandled: () => void;
}

/**
 * How much has to go so that the message and the group number stay whole:
 * 1 = the small pictures, 2 = also the count of files, 3 = also the message in the middle,
 * it goes where room is, 4 = also the handled groups, 5 = also what this group can free,
 * 6 = also the words beside the number of groups left, 7 = also the one line of the message.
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
    if (element === null || shed.level >= 7) return;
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

const BUTTON =
  "inline-flex h-8 flex-shrink-0 items-center gap-2 rounded-[8px] border border-[#d8c9ae] bg-white px-2.5 " +
  "text-ink hover:bg-panel-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm";

export function TopBar({
  group,
  message,
  left,
  rest,
  restMarked,
  freed,
  groupFreed,
  round,
  isSimilar,
  handled,
  onSeeHandled,
}: TopBarProps) {
  const { say, render } = useDecideText();
  const { close, keepRest } = useDecideView.getState();
  const { bar, level } = useShed(group, message, left, rest, freed, handled, say("top.back"));
  // Nothing in a side is right-aligned: what sticks out to the left has no scrollWidth.
  const side = cn(
    "flex min-w-0 items-center gap-3 overflow-hidden whitespace-nowrap",
    level < 7 ? "flex-1" : "flex-none",
    level < 3 && "basis-0"
  );
  const leftText = say(round === "similar" ? "top.similar" : "top.left", { n: left });
  return (
    <div
      ref={bar}
      className="flex h-[52px] flex-shrink-0 items-center gap-4 overflow-hidden border-b border-group-line bg-toolbar px-3"
    >
      <div className={side}>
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
                {render(filesInGroupText(group.items, groupSizeText(group.items)))}
              </span>
            )}
            {groupFreed !== null && level < 5 && (
              <span
                data-testid={DECIDE_FREED}
                title={say("top.freed_tip")}
                className="flex-shrink-0 text-[12px] font-semibold"
              >
                {say("top.freed", { size: formatBytes(groupFreed) })}
              </span>
            )}
          </>
        )}
      </div>
      {(group !== null || message !== null) && (
        <MessageLine message={message} isSimilar={isSimilar} withPictures={level < 1} isTight={level >= 7} />
      )}
      <div className={cn(side, "text-[14px]")}>
        <span data-testid={DECIDE_LEFT} title={leftText} className="ml-auto flex flex-shrink-0 items-center gap-1.5 font-bold">
          <Sign of={round === "similar" ? "clock" : "flag"} />
          <span className={cn(level >= 6 && "sr-only")}>{leftText}</span>
          {level >= 6 && <span aria-hidden="true">{left}</span>}
        </span>
        {round === "left" && left > 1 && rest > 0 && (
          <button
            type="button"
            data-testid={DECIDE_KEEP_REST}
            title={[
              say("top.leave_rest_tip", { size: formatBytes(freed) }),
              ...(restMarked > 0 ? [render(restMarkedText(restMarked))] : []),
            ].join(" ")}
            onClick={keepRest}
            className={`${BUTTON} text-[12px]`}
          >
            {say("top.leave_rest", { n: rest })}
          </button>
        )}
        {level < 4 && (
          <button
            type="button"
            data-testid={DECIDE_HANDLED}
            onClick={onSeeHandled}
            className={`${BUTTON} text-[12px]`}
          >
            <Sign of="check" />
            {say("top.handled", { n: handled })}
          </button>
        )}
      </div>
    </div>
  );
}
