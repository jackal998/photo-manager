// The ways into "Decide many at once": the line above the list while "Needs your look" is
// on, which says how many of these groups can be decided so, and the View menu.

import { useMemo } from "react";

import { Sign } from "@/components/decide/parts";
import { useDecideText } from "@/components/decide/useDecideText";
import { FEWEST_GROUPS } from "@/lib/decideMany/candidates";
import { listIndex } from "@/lib/decide/listIndex";
import { candidatesIn, canUndoPage, useDecideMany } from "@/store/decideMany";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_MANY_NOTE, MAIN_MANY_OPEN } from "@/testids";

/** How many groups the screen would show now; 0 when it is not worth opening. */
export function useManyOffer(): number {
  const groups = useAppStore((s) => s.manifest.groups);
  const below = useAppStore((s) => s.manifest.confirmBelow ?? "high");
  // The screen does not open then: these groups may be about to go.
  const isLoading = useAppStore((s) => s.manifest.loading);
  const remembered = useDecideView((s) => s.session.remembered);
  const retired = useDecideMany((s) => s.session.retired);
  return useMemo(() => {
    if (isLoading) return 0;
    const keys = [...candidatesIn(groups, below, remembered).keys()];
    const count = keys.filter((key) => !retired.has(key)).length;
    return count < FEWEST_GROUPS ? 0 : count;
  }, [groups, below, isLoading, remembered, retired]);
}

/** The View menu also leads back to the last accepted page, as long as U can undo it. */
export function useCanOpenMany(): boolean {
  const isWorthIt = useManyOffer() > 0;
  const isLoading = useAppStore((s) => s.manifest.loading);
  const decision = useAppStore((s) => s.groupDecision);
  const canUndo = useDecideMany((s) => canUndoPage(s.session, decision));
  return isWorthIt || (canUndo && !isLoading);
}

export function ManyNote() {
  const { say } = useDecideText();
  const isOn = useAppStore((s) => s.resultView.needsLookOnly ?? false);
  const groups = useAppStore((s) => s.manifest.groups);
  const below = useAppStore((s) => s.manifest.confirmBelow ?? "high");
  const open = useDecideMany((s) => s.open);
  const n = useManyOffer();
  if (!isOn || n === 0) return null;
  return (
    <div
      data-testid={MAIN_MANY_NOTE}
      className="flex min-h-11 flex-shrink-0 items-center gap-2.5 border-b border-group-line bg-white py-1 pl-3.5 pr-3 text-[13px] leading-5 text-ink"
    >
      <Sign of="many" />
      <span className="min-w-0 flex-1">
        {say("many.list_line", { n, b: listIndex(groups, below).left })}
      </span>
      <button
        type="button"
        data-testid={MAIN_MANY_OPEN}
        onClick={open}
        className="inline-flex h-7 flex-shrink-0 items-center whitespace-nowrap rounded-[8px] border border-warm bg-white px-2.5 text-[12px] font-semibold text-warm-hover hover:bg-panel-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm"
      >
        {say("many.title")}
      </button>
    </div>
  );
}
