// SimilarityLegend — the similarity states, named, pinned to the bottom of the
// preview pane (layout slice E; audit row P8).
//
// The badge is a code whose meaning lived only in a hover tooltip on the cell. A
// legend that scrolls away with the metadata is a legend nobody finds at the
// moment they need it, so this sits OUTSIDE the pane's scroller (PreviewPane
// mounts it as the flex row's last, non-shrinking child) and is visible whether
// or not a file is selected.
//
// Every row draws the SAME component as the row cell and the pane's own badge,
// so the legend cannot keep describing a vocabulary the table no longer uses.

import { useT } from "@/i18n/useT";
import { SimilarityBadge } from "@/components/SimilarityBadge";
import { similarityBadgeState, type BadgeRow } from "@/lib/similarityBadge";
import { PREVIEW_LEGEND } from "@/testids";

/**
 * One representative row per visual state, plus the phrase that says
 * what the state MEANS. The percentages are examples — the legend explains the shape of the cell,
 * not any particular row's number.
 */
const LEGEND_ROWS: (BadgeRow & { key: string; fallback: string })[] = [
  {
    similarity: { kind: "ref", percent: null },
    action: "",
    key: "web.preview.legend_ref",
    fallback: "chosen keeper",
  },
  {
    similarity: { kind: "percent", percent: 100 },
    action: "EXACT",
    same_file_as_ref: true,
    key: "web.preview.legend_identical",
    fallback: "Identical to the Ref",
  },
  {
    similarity: { kind: "percent", percent: 99 },
    action: "EXACT",
    key: "web.preview.legend_version",
    fallback: "Another version, different file",
  },
  {
    similarity: { kind: "percent", percent: 95 },
    action: "REVIEW_DUPLICATE",
    key: "web.preview.legend_near",
    fallback: "Near match",
  },
  {
    similarity: { kind: "passenger", percent: 95 },
    action: "",
    key: "web.preview.legend_indirect",
    fallback: "linked indirectly",
  },
  {
    similarity: { kind: "none", percent: null },
    action: "",
    key: "web.preview.legend_none",
    fallback: "video / no image",
  },
];

export function SimilarityLegend() {
  const t = useT();
  return (
    <div
      data-testid={PREVIEW_LEGEND}
      className="flex-shrink-0 border-t border-hairline-soft px-4 pb-4 pt-[15px]"
    >
      <div className="mb-[9px] text-[10px] font-bold uppercase tracking-[.05em] text-ink-muted select-none">
        {t("web.preview.legend_title", "Similarity legend")}
      </div>
      <div className="flex flex-col gap-[7px] text-[11.5px] text-ink-muted">
        {LEGEND_ROWS.map((row) => {
          const state = similarityBadgeState(row);
          return (
            <div key={state} className="flex items-center gap-[9px]">
              {/* The one place the badge takes a min-width: pills in a column
                  read as a key only when their left and right edges line up.
                  In a ROW the badge still sizes to its content. */}
              <SimilarityBadge
                row={row}
                data-legend-state={state}
                className="min-w-[74px] flex-shrink-0 justify-center"
              />
              <span>{t(row.key, row.fallback)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
