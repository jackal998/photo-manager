// Similarity-badge specs — the web port of the Daylight similarity badge (#878).
//
// The UX baseline audit found the Similarity column overloading distinct
// meanings — Ref / 100% / N% / N*% / "—" — as undifferentiated plain text,
// decodable only via a hover tooltip. Each state gets a pill whose colour,
// BORDER STYLE and FONT WEIGHT differ, plus (where the row text does not
// already carry one) a marker glyph.
//
// Grayscale / colour-blind safety is the load-bearing property here: the
// `(glyph, border, weight)` triple of every state is unique, so hue is never
// the only carrier of meaning. `similarityBadge.test.ts` asserts that.
//
// `components/SimilarityBadge.tsx` draws the badge; the glyph is `aria-hidden`.

import type { FileRow } from "@/api/types";

/** What the badge reads from a row. */
export type BadgeRow = Pick<FileRow, "similarity" | "action" | "same_file_as_ref">;

/** The visual states of the Similarity column. */
export type SimilarityBadgeState =
  | "ref"
  | "identical"
  | "version"
  | "near"
  | "indirect"
  | "none";

export interface SimilarityBadgeSpec {
  /** The marker the badge displays: a character, or the name of a drawn one. */
  glyph: "★" | "—" | "equals" | "squares" | "waves";
  /** True when the badge must render `glyph` itself. False means the glyph
   *  arrives inside `similarityLabel()`. */
  prefixGlyph: boolean;
  /** Border style — the shape cue that survives a grayscale render. */
  border: "solid" | "dashed" | "dotted" | "none";
  /** Tailwind font-weight utility — the third, colour-free cue. */
  weight: string;
  /** Tailwind colour utilities (text / background / border), all three from
   *  `@theme` tokens in index.css. */
  colors: string;
}

/**
 * Per-state styling. Every `(glyph, border, weight)` triple below is unique
 * and every PAIR of states differs in at least one of those three — do not
 * "simplify" two states onto the same triple, that is the whole point.
 *
 *   ref      ★ Ref   gold, solid, semibold   the group's chosen keeper
 *   identical = Ref  purple, solid, bold     the same bytes as the Ref
 *   version  ▫ 99%   blue, DASHED, semibold  the same picture in another file
 *   near     ≈ 95%   blue, no border, normal direct near-match (a REVIEW row, even at 100%)
 *   indirect ★ 92%   gray, DASHED, medium    transitive / indirect member
 *   none     —       muted, DOTTED, normal   no comparable image
 *
 * Purple means only "the same bytes as the Ref"; blue means another file.
 */
export const SIMILARITY_BADGE: Record<
  SimilarityBadgeState,
  SimilarityBadgeSpec
> = {
  ref: {
    glyph: "★",
    prefixGlyph: true,
    border: "solid",
    weight: "font-semibold",
    colors: "text-sim-ref-ink bg-sim-ref-bg border-sim-ref-line",
  },
  identical: {
    glyph: "equals",
    prefixGlyph: true,
    border: "solid",
    weight: "font-bold",
    colors: "text-sim-exact-ink bg-sim-exact-bg border-sim-exact-ink",
  },
  version: {
    glyph: "squares",
    prefixGlyph: true,
    border: "dashed",
    weight: "font-semibold",
    colors: "text-sim-near-ink bg-sim-near-bg border-sim-near-ink",
  },
  near: {
    glyph: "waves",
    prefixGlyph: true,
    border: "none",
    weight: "font-normal",
    colors: "text-sim-near-ink bg-sim-near-bg",
  },
  indirect: {
    // The glyph is already the first character of `similarityLabel()`'s
    // "★ 92%" (lib/format.ts) — the badge must not prepend a second one.
    glyph: "★",
    prefixGlyph: false,
    border: "dashed",
    weight: "font-medium",
    colors:
      "text-sim-indirect-ink bg-sim-indirect-bg border-sim-indirect-line",
  },
  none: {
    // Likewise: the label IS the em dash.
    glyph: "—",
    prefixGlyph: false,
    border: "dotted",
    weight: "font-normal",
    colors: "text-sim-none-ink bg-sim-none-bg border-sim-none-line",
  },
};

/** Border style → Tailwind utility. Written out as literals because Tailwind
 *  v4 scans source text for class names: an interpolated `border-${style}`
 *  compiles to nothing. */
const BORDER_CLASS: Record<SimilarityBadgeSpec["border"], string> = {
  solid: "border-solid",
  dashed: "border-dashed",
  dotted: "border-dotted",
  none: "border-transparent", // keeps the 1px, so nothing shifts
};

export function similarityBadgeBorderClass(
  border: SimilarityBadgeSpec["border"]
): string {
  return BORDER_CLASS[border];
}

/**
 * Map a row onto a badge state.
 *
 * The backend's `similarity.kind` splits on "was a percentage computable" while
 * the design splits on "what KIND of duplicate relationship is this":
 *
 *   ref                       → ref        this row is the group's Ref winner
 *   same_file_as_ref          → identical  the same bytes as the Ref, whatever the kind
 *   percent, action EXACT     → version    the same picture, another file
 *   percent, any other action → near       REVIEW_DUPLICATE with a distance —
 *                                          a distance of 0 stays near (#1047)
 *   near_dup                  → near       REVIEW_DUPLICATE, distance unknown
 *   passenger                 → indirect   Ref-tier passenger (#536), starred
 *   none                      → none       no comparable pHash (Live Photo MOV)
 */
export function similarityBadgeState(row: BadgeRow): SimilarityBadgeState {
  const { similarity, action } = row;
  if (similarity.kind !== "ref" && row.same_file_as_ref === true) return "identical";
  switch (similarity.kind) {
    case "ref":
      return "ref";
    case "percent":
      return action === "EXACT" ? "version" : "near";
    case "near_dup":
      return "near";
    case "passenger":
      return "indirect";
    case "none":
      return "none";
    default: {
      // Exhaustiveness guard, same shape as lib/format.ts: adding a
      // SimilarityKind without a case here is a compile error.
      const exhaustive: never = similarity.kind;
      throw new Error(`Unhandled similarity kind: ${String(exhaustive)}`);
    }
  }
}
