// SimilarityBadge — the pill of the Similarity column, the preview pane and the
// legend. One component, so the three cannot drift apart. Which state a row has
// and how that state looks: lib/similarityBadge.ts.

import type { ComponentPropsWithoutRef } from "react";

import { useT } from "@/i18n/useT";
import { similarityLabel } from "@/lib/format";
import { similarityBadgeName } from "@/lib/reason";
import {
  SIMILARITY_BADGE,
  similarityBadgeBorderClass,
  similarityBadgeState,
  type BadgeRow,
  type SimilarityBadgeSpec,
} from "@/lib/similarityBadge";
import { cn } from "@/lib/utils";

/** The drawn glyphs (design REPLY "exact copies in the review list", section 3). */
function Glyph({ glyph }: { glyph: SimilarityBadgeSpec["glyph"] }) {
  if (glyph === "★" || glyph === "—") {
    return (
      <span aria-hidden="true" className="text-[12px] leading-none">
        {glyph}
      </span>
    );
  }
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 12 12"
      className="h-3 w-3 flex-shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={glyph === "equals" ? 2 : 1.5}
      strokeLinecap="round"
    >
      {glyph === "equals" && <path d="M2 4h8M2 8h8" />}
      {glyph === "squares" && (
        <>
          <rect x="1" y="1" width="7.5" height="7.5" rx="1" />
          <rect x="6" y="6" width="5.5" height="5.5" rx="1" fill="currentColor" stroke="none" />
        </>
      )}
      {glyph === "waves" && (
        <path d="M1.5 4.25c1.5-1.6 3-1.6 4.5 0s3 1.6 4.5 0M1.5 8.25c1.5-1.6 3-1.6 4.5 0s3 1.6 4.5 0" />
      )}
    </svg>
  );
}

type SimilarityBadgeProps = { row: BadgeRow } & ComponentPropsWithoutRef<"span">;

export function SimilarityBadge({ row, className, ...rest }: SimilarityBadgeProps) {
  const t = useT();
  const state = similarityBadgeState(row);
  const badge = SIMILARITY_BADGE[state];
  // A screen reader hears what the glyph and the border say to the eye.
  const name = similarityBadgeName(row, t);
  return (
    <span
      {...(name !== null ? { role: "img", "aria-label": name } : {})}
      {...rest}
      className={cn(
        // REPLY §"Similarity badge (R13)": padding 2px 8px, radius 5px, 11px
        // text, gap 5px, 1px border.
        "inline-flex items-center gap-[5px] rounded-[5px] border px-2 py-[2px] text-[11px]",
        similarityBadgeBorderClass(badge.border),
        badge.weight,
        badge.colors,
        className
      )}
    >
      {badge.prefixGlyph && <Glyph glyph={badge.glyph} />}
      <span>
        {state === "identical"
          ? t("web.format.similarity_ref", "Ref")
          : similarityLabel(row.similarity, t)}
      </span>
    </span>
  );
}
