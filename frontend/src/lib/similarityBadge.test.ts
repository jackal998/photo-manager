// Unit tests for the Daylight 5-state similarity badge spec (#878).
//
// The bug these catch is the one the UX baseline audit filed in the first
// place: five distinct meanings collapsing into visuals a user cannot tell
// apart. A future edit that gives two states the same shape cues — or that
// routes a backend kind to the wrong state — restores exactly that defect,
// and no render test would notice because both states still "render".

import { describe, it, expect } from "vitest";

import type { Similarity, SimilarityKind } from "@/api/types";
import {
  SIMILARITY_BADGE,
  similarityBadgeState,
  similarityBadgeBorderClass,
  type SimilarityBadgeState,
} from "./similarityBadge";

const STATES: SimilarityBadgeState[] = [
  "ref",
  "identical",
  "version",
  "near",
  "indirect",
  "none",
];

describe("similarity badge spec", () => {
  it("gives each state a UNIQUE (glyph, border, weight) triple", () => {
    // Grayscale / colour-blind safety: hue must never be the only carrier of
    // the state. Two states sharing this triple are indistinguishable to a
    // user who cannot separate the hues.
    const triples = STATES.map((s) => {
      const spec = SIMILARITY_BADGE[s];
      return `${spec.glyph}|${spec.border}|${spec.weight}`;
    });
    expect(new Set(triples).size).toBe(STATES.length);
  });

  it("differs from every other state in at least one non-colour cue", () => {
    // Stronger than the set-size check above: it names the offending pair.
    for (const a of STATES) {
      for (const b of STATES) {
        if (a === b) continue;
        const x = SIMILARITY_BADGE[a];
        const y = SIMILARITY_BADGE[b];
        const differs =
          x.glyph !== y.glyph ||
          x.border !== y.border ||
          x.weight !== y.weight;
        expect(differs, `${a} and ${b} share every non-colour cue`).toBe(true);
      }
    }
  });

  it("maps each border style to a literal Tailwind class", () => {
    // An interpolated `border-${style}` compiles to nothing in Tailwind v4 —
    // the border cue would silently vanish from the built CSS.
    expect(similarityBadgeBorderClass("solid")).toBe("border-solid");
    expect(similarityBadgeBorderClass("dashed")).toBe("border-dashed");
    expect(similarityBadgeBorderClass("dotted")).toBe("border-dotted");
  });
});

describe("similarityBadgeState", () => {
  const cases: [Similarity, string, SimilarityBadgeState][] = [
    [{ kind: "ref", percent: null }, "", "ref"],
    // EXACT without the same bytes: another file, at 99 % and at 74 % alike.
    [{ kind: "percent", percent: 99 }, "EXACT", "version"],
    [{ kind: "percent", percent: 74 }, "EXACT", "version"],
    [{ kind: "percent", percent: 95 }, "REVIEW_DUPLICATE", "near"],
    [{ kind: "near_dup", percent: null }, "REVIEW_DUPLICATE", "near"],
    [{ kind: "passenger", percent: 92 }, "", "indirect"],
    [{ kind: "none", percent: null }, "", "none"],
  ];

  it.each(cases)(
    "maps %o (action %s) to its badge state",
    (similarity, action, expected) => {
      expect(similarityBadgeState({ similarity, action })).toBe(expected);
    }
  );

  it("maps a file with the Ref's own bytes to identical, whatever its kind", () => {
    // A Live Photo clip or a second scored copy is a passenger, not EXACT.
    for (const kind of ["percent", "passenger", "none"] as const) {
      expect(
        similarityBadgeState({
          similarity: { kind, percent: null },
          action: "",
          same_file_as_ref: true,
        })
      ).toBe("identical");
    }
  });

  it("never calls a file identical because its number is 100", () => {
    // An older manifest gives every EXACT row 100 %.
    expect(
      similarityBadgeState({
        similarity: { kind: "percent", percent: 100 },
        action: "EXACT",
        same_file_as_ref: false,
      })
    ).toBe("version");
  });

  it("maps a REVIEW row at Hamming 0 to near (#1047)", () => {
    // A near-duplicate at distance 0 reads 100% but is another photo.
    expect(
      similarityBadgeState({
        similarity: { kind: "percent", percent: 100 },
        action: "REVIEW_DUPLICATE",
      })
    ).toBe("near");
  });

  it("covers every SimilarityKind the API can send", () => {
    // The API contract (api/types.ts, mirroring review_view.compute_similarity)
    // — a kind added there without a case here would throw at render time on a
    // real manifest.
    const kinds: SimilarityKind[] = [
      "percent",
      "ref",
      "passenger",
      "near_dup",
      "none",
    ];
    for (const kind of kinds) {
      expect(() =>
        similarityBadgeState({ similarity: { kind, percent: 50 }, action: "" })
      ).not.toThrow();
    }
  });
});
