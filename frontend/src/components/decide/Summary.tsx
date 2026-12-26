// No group is left: what the user decided, from the marks that are saved.

import { useMemo, type ReactNode } from "react";

import { GoOnToCompare, GoOnToLook, SimilarNotCounted } from "@/components/grouping/GoOn";
import { summarize, summaryValueText } from "@/lib/decide/counts";
import { toDecideGroup, type ListIndex, type Round } from "@/lib/decide/listIndex";
import { deleteTotals } from "@/lib/deleteTotals";
import { formatBytes } from "@/lib/format";
import type { GroupingWay } from "@/lib/regroup";
import { useAppStore } from "@/store/useAppStore";
import { useDecideView } from "@/store/decideView";
import {
  DECIDE_SIMILAR_NOT_COUNTED,
  DECIDE_SUMMARY,
  DECIDE_SUMMARY_BACK,
  DECIDE_SUMMARY_GO_ON,
  DECIDE_SUMMARY_HANDLED,
} from "@/testids";
import { Keycap, MarkSign } from "./parts";
import { useDecideText } from "./useDecideText";

export function SummaryRow({ label, value }: { label: ReactNode; value: string }) {
  return (
    <div className="flex justify-between border-b border-group-line py-3">
      <dt className="flex items-center gap-2">{label}</dt>
      <dd className="font-bold">{value}</dd>
    </div>
  );
}

export const SUMMARY_BUTTON =
  "inline-flex h-11 items-center gap-2 rounded-[8px] border focus:outline-none " +
  "focus-visible:ring-2 focus-visible:ring-warm focus-visible:ring-offset-2";

interface SummaryProps {
  index: ListIndex;
  round: Round;
  onSeeHandled: () => void;
  onGoOn: (way: GroupingWay) => void;
}

export function Summary({ index, round, onSeeHandled, onGoOn }: SummaryProps) {
  const { say, render } = useDecideText();
  const close = useDecideView((s) => s.close);
  const groups = useAppStore((s) => s.manifest.groups);
  const { sum, toDelete } = useMemo(
    () => ({
      sum: summarize(
        groups
          .filter((group) => index.lookOf(group.group_number) === "handled")
          .map(toDecideGroup)
      ),
      // The number on the button of the list: also groups that need no look.
      toDelete: deleteTotals(groups).count,
    }),
    [groups, index]
  );
  const marked = render(summaryValueText(sum.marked));
  return (
    <div
      data-testid={DECIDE_SUMMARY}
      className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto p-4"
    >
      <div className="flex w-[620px] max-w-full flex-col gap-5">
        <h1 className="text-[28px] font-bold leading-9">
          {say(round === "similar" ? "summary.title_similar" : "summary.title")}
        </h1>
        <dl className="flex flex-col border-t border-group-line text-[15px] leading-5">
          <SummaryRow label={say("summary.groups")} value={String(sum.groups)} />
          <SummaryRow
            label={
              <>
                <MarkSign mark="keep" />
                {say("summary.kept")}
              </>
            }
            value={render(summaryValueText(sum.kept))}
          />
          <SummaryRow
            label={
              <>
                <MarkSign mark="delete" className="text-danger-warm" />
                {say("summary.marked")}
              </>
            }
            value={sum.markedBytes > 0 ? `${marked} · ${formatBytes(sum.markedBytes)}` : marked}
          />
        </dl>
        {toDelete > 0 && (
          <p className="text-[14px] leading-[22px]">{say("summary.note", { n: toDelete })}</p>
        )}
        {round === "left" && (
          <SimilarNotCounted
            testid={DECIDE_SIMILAR_NOT_COUNTED}
            className="text-[14px] leading-[22px]"
          />
        )}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            data-testid={DECIDE_SUMMARY_BACK}
            onClick={close}
            className={`${SUMMARY_BUTTON} border-warm bg-warm pl-4 pr-3 text-[14px] font-semibold text-white hover:bg-warm-hover`}
          >
            {say("summary.back")}
            <Keycap>Esc</Keycap>
          </button>
          {round === "left" && (
            <GoOnToLook testid={DECIDE_SUMMARY_GO_ON} onPick={onGoOn} />
          )}
          <button
            type="button"
            data-testid={DECIDE_SUMMARY_HANDLED}
            onClick={onSeeHandled}
            className={`${SUMMARY_BUTTON} border-[#d8c9ae] bg-white px-3 text-[14px] hover:bg-panel-hover`}
          >
            {say("summary.see_handled")}
          </button>
        </div>
        {round === "left" && (
          <GoOnToCompare
            testid={DECIDE_SUMMARY_GO_ON}
            onPick={onGoOn}
            className="items-start"
          />
        )}
      </div>
    </div>
  );
}
