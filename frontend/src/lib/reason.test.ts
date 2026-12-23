// reason.ts — the badge tooltip, the decision chip and the confidence label
// (#1047). Pure functions, so no React and no store: the English fallbacks
// ARE the strings under test, the way format.test.ts drives its formatters.

import { describe, it, expect } from "vitest";

import type { FileRow } from "@/api/types";
import {
  confidenceLabel,
  rowTooltip,
  verdictChip,
  verdictChipLabel,
} from "./reason";

function makeRow(overrides: Partial<FileRow> = {}): FileRow {
  return {
    file_path: "/photos/a.jpg",
    basename: "a.jpg",
    folder: "/photos",
    action: "REVIEW_DUPLICATE",
    user_decision: "",
    is_locked: false,
    is_ref_winner: false,
    similarity: { kind: "percent", percent: 95 },
    score: null,
    file_size_bytes: 1024,
    pixel_width: null,
    pixel_height: null,
    shot_date: null,
    creation_date: null,
    phash: null,
    hamming_distance: 3,
    thumbnail_url: "",
    ...overrides,
  };
}

describe("verdictChip", () => {
  it("verdictChip prefers keep_all over burst_joined", () => {
    expect(verdictChip(makeRow({ keep_all: true, burst_joined: true }))).toBe("keep_all");
  });

  it("verdictChip prefers keep_all over low", () => {
    // A burst member that is also low-confidence: "keep all" is the decision
    // that changes what the user does, so it wins the one chip slot.
    const row = makeRow({ keep_all: true, match_confidence: "low" });
    expect(verdictChip(row)).toBe("keep_all");
  });

  it("verdictChip is null for a high-confidence row", () => {
    const row = makeRow({ match_confidence: "high", keep_all: false });
    expect(verdictChip(row)).toBeNull();
  });

  it("verdictChip is null for a pre-#1047 row that carries no fields", () => {
    expect(verdictChip(makeRow())).toBeNull();
  });
});

describe("verdictChipLabel", () => {
  it("names both chips in the English fallback", () => {
    expect(verdictChipLabel("keep_all")).toBe("Keep all · burst");
    expect(verdictChipLabel("low_confidence")).toBe("Low confidence");
  });
});

describe("rowTooltip", () => {
  it("rowTooltip puts the relation to the Ref, reason and confidence on separate lines", () => {
    const row = makeRow({
      action: "REVIEW_DUPLICATE",
      similarity: { kind: "percent", percent: 95 },
      reason: "near-duplicate (hamming=3)",
      match_confidence: "high",
    });
    expect(rowTooltip(row)).toBe(
      "Near match (95% similar). The app sees the same scene, but with a real difference. This photo may exist nowhere else.\nnear-duplicate (hamming=3)\nConfidence: high"
    );
  });

  it("rowTooltip calls only a file with the Ref's own bytes identical", () => {
    // The scanner's reason is about the member it matched, not about the Ref.
    const copy = { action: "EXACT", reason: "pixel-identical copy of b.jpg" };
    const identical = makeRow({
      ...copy,
      similarity: { kind: "percent", percent: 100 },
      same_file_as_ref: true,
    });
    expect(rowTooltip(identical)).toBe("An identical copy of the Ref, byte for byte (100%).");
    const version = makeRow({ ...copy, similarity: { kind: "percent", percent: 99 } });
    expect(rowTooltip(version)).toContain("Another version of the Ref (99% similar)");
    expect(rowTooltip(version)).not.toMatch(/identical|exact/i);
  });

  it("rowTooltip says nothing about a Ref it cannot compare with", () => {
    // The Ref is gone, or a burst joined another picture's copy to the group.
    for (const kind of ["none", "passenger"] as const) {
      const row = makeRow({
        action: "EXACT",
        similarity: { kind, percent: null },
        reason: "pixel-identical copy of gone.jpg",
        match_confidence: "high",
      });
      expect(rowTooltip(row)).toBe("Confidence: high");
    }
  });

  it("rowTooltip omits 'unique' and empty reasons", () => {
    const similarity = { kind: "ref", percent: null } as const;
    const unique = makeRow({ action: "", reason: "unique", similarity });
    expect(rowTooltip(unique)).toBe("—");
    const empty = makeRow({ action: "", reason: "", similarity });
    expect(rowTooltip(empty)).toBe("—");
  });
});

describe("rowTooltip confidence_level (PR-3)", () => {
  it("rowTooltip prefers confidence_level and labels medium", () => {
    // A REVIEW_DUPLICATE row with match_confidence "high" is medium by level.
    const row = makeRow({
      action: "REVIEW_DUPLICATE",
      match_confidence: "high",
      confidence_level: "medium",
    });
    expect(rowTooltip(row)).toContain("Confidence: medium");
    expect(rowTooltip(row)).not.toContain("Confidence: high");
  });
});

describe("confidenceLabel", () => {
  it("confidenceLabel prints an unknown level verbatim", () => {
    // A new classifier level must surface, not vanish into a blank tooltip.
    // "medium" became a real level in PR-3, so the unknown probe is a made-up one.
    expect(confidenceLabel("fuzzy")).toBe("fuzzy");
    expect(confidenceLabel("medium")).toBe("Confidence: medium");
    expect(confidenceLabel("high")).toBe("Confidence: high");
  });
});
