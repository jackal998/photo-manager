// Under or beside a picture: its name, how it stands to the Ref, and its facts.

import { SimilarityBadge } from "@/components/SimilarityBadge";
import { useT } from "@/i18n/useT";
import type { Fact, Facts } from "@/lib/decide/caption";
import type { DecideRow } from "@/lib/decide/types";
import { similarityBadgeState } from "@/lib/similarityBadge";
import { cn } from "@/lib/utils";

interface CaptionProps {
  row: DecideRow;
  facts: Facts;
  /** The text stands in a column beside the picture, one fact per line. */
  isBeside: boolean;
}

/** How the file stands to the Ref. */
export function Relation({ row }: { row: DecideRow }) {
  const t = useT();
  return similarityBadgeState(row) === "ref" ? (
    <span className="flex-shrink-0 text-[12px] font-semibold leading-[18px] text-warm">
      ★ {t("web.format.similarity_ref", "Ref")}
    </span>
  ) : (
    <SimilarityBadge row={row} className="flex-shrink-0" />
  );
}

function FactLine({ line }: { line: readonly Fact[] }) {
  return line.map((fact, at) => (
    <span key={at} className="whitespace-nowrap">
      {at > 0 && " "}
      <span className={cn(fact.strong && "font-bold text-ink")}>{fact.text}</span>
    </span>
  ));
}

export function Caption({ row, facts, isBeside }: CaptionProps) {
  const isRef = similarityBadgeState(row) === "ref";
  const lines: Fact[][] = [
    [facts.pixels],
    [facts.bytes],
    [facts.date, facts.time].filter((fact) => fact !== null),
  ].filter((line) => line.length > 0);
  return (
    <div
      className={cn(
        "min-w-0 flex-shrink-0",
        isBeside
          ? "flex flex-col gap-1.5 p-2.5"
          : "h-[46px] overflow-hidden px-2.5 pt-1"
      )}
    >
      <div
        className={cn(
          "flex min-w-0",
          isBeside ? "flex-col items-start gap-1.5" : "h-[22px] items-center gap-2"
        )}
      >
        <span
          title={row.file_path}
          className={cn(
            "min-w-0 max-w-full text-[13px] leading-[18px]",
            isBeside ? "[overflow-wrap:anywhere]" : "truncate",
            isRef && "font-semibold"
          )}
        >
          {row.basename}
        </span>
        <Relation row={row} />
      </div>
      <div
        className={cn(
          "font-mono text-[11.5px] leading-4 text-ink-muted",
          isBeside ? "flex flex-col" : "truncate"
        )}
      >
        {lines.map((line, at) => (
          <span key={at}>
            {!isBeside && at > 0 && " · "}
            <FactLine line={line} />
          </span>
        ))}
      </div>
    </div>
  );
}
