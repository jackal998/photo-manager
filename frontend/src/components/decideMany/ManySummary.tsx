// Every page is done: what was accepted on this round, and where to go from here.

import { useMemo } from "react";

import { Keycap, MarkSign, Sign } from "@/components/decide/parts";
import { SUMMARY_BUTTON, SummaryRow } from "@/components/decide/Summary";
import { useDecideText } from "@/components/decide/useDecideText";
import { summaryValueText } from "@/lib/decide/counts";
import { addTotals, NO_TOTALS } from "@/lib/decideMany/totals";
import { deleteTotals } from "@/lib/deleteTotals";
import { formatBytes } from "@/lib/format";
import { useDecideMany } from "@/store/decideMany";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  MANY_SUMMARY,
  MANY_SUMMARY_BACK,
  MANY_SUMMARY_GO_ON,
  MANY_SUMMARY_HANDLED,
} from "@/testids";

interface ManySummaryProps {
  /** Groups of the list that still need a look. */
  left: number;
  onSeeHandled: () => void;
}

export function ManySummary({ left, onSeeHandled }: ManySummaryProps) {
  const { say, render } = useDecideText();
  const close = useDecideMany((s) => s.close);
  const pages = useDecideMany((s) => s.session.pages);
  const groups = useAppStore((s) => s.manifest.groups);
  const sum = useMemo(
    () => pages.reduce((all, { done }) => (done === null ? all : addTotals(all, done)), NO_TOTALS),
    [pages]
  );
  // The number on the button of the list: also what was marked elsewhere.
  const toDelete = useMemo(() => deleteTotals(groups).count, [groups]);
  const marked = render(summaryValueText(sum.marked));
  const notes = [
    ...(toDelete > 0 ? [say("many.summary.note", { n: toDelete })] : []),
    ...(left > 0
      ? [say(left === 1 ? "many.summary.left_singular" : "many.summary.left_plural", { n: left })]
      : []),
  ];
  const goOn = () => {
    close();
    useDecideView.getState().open(null);
  };
  return (
    <div
      data-testid={MANY_SUMMARY}
      className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto p-4"
    >
      <div className="flex w-[640px] max-w-full flex-col gap-5">
        <h1 className="text-[28px] font-bold leading-9">{say("many.summary.title")}</h1>
        <dl className="flex flex-col border-t border-group-line text-[15px] leading-5">
          <SummaryRow
            label={
              <>
                <Sign of="check" />
                {say("many.summary.accepted")}
              </>
            }
            value={String(sum.groups)}
          />
          <SummaryRow
            label={
              <>
                <Sign of="flag" />
                {say("many.summary.taken_out")}
              </>
            }
            value={String(sum.takenOut)}
          />
          <SummaryRow
            label={
              <>
                <MarkSign mark="keep" />
                {say("many.summary.kept")}
              </>
            }
            value={render(summaryValueText(sum.kept))}
          />
          <SummaryRow
            label={
              <>
                <MarkSign mark="delete" className="text-danger-warm" />
                {say("many.summary.marked")}
              </>
            }
            value={sum.bytes > 0 ? `${marked} · ${formatBytes(sum.bytes)}` : marked}
          />
        </dl>
        {notes.length > 0 && <p className="text-[14px] leading-[22px]">{notes.join(" ")}</p>}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            data-testid={MANY_SUMMARY_BACK}
            onClick={close}
            className={`${SUMMARY_BUTTON} border-warm bg-warm pl-4 pr-3 text-[14px] font-semibold text-white hover:bg-warm-hover`}
          >
            {say("summary.back")}
            <Keycap>Esc</Keycap>
          </button>
          {left > 0 && (
            <button
              type="button"
              data-testid={MANY_SUMMARY_GO_ON}
              onClick={goOn}
              className={`${SUMMARY_BUTTON} border-[#d8c9ae] bg-white px-3 text-[14px] hover:bg-panel-hover`}
            >
              {say("many.summary.go_on")}
            </button>
          )}
          <button
            type="button"
            data-testid={MANY_SUMMARY_HANDLED}
            onClick={onSeeHandled}
            className={`${SUMMARY_BUTTON} border-[#d8c9ae] bg-white px-3 text-[14px] hover:bg-panel-hover`}
          >
            {say("summary.see_handled")}
          </button>
        </div>
      </div>
    </div>
  );
}
