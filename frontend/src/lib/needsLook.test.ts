import { describe, it, expect } from "vitest";

import { countLook, groupNeedsLook, rowNeedsLook } from "./needsLook";
import type { FileRow, Group } from "@/api/types";

function row(confidence_level: FileRow["confidence_level"]): FileRow {
  return { basename: "x.jpg", folder: "/p", confidence_level } as FileRow;
}

function group(n: number, levels: FileRow["confidence_level"][]): Group {
  return {
    group_number: n,
    member_count: levels.length,
    items: levels.map((l) => row(l)),
  };
}

describe("needsLook", () => {
  it("medium needs a look below high", () => {
    expect(rowNeedsLook(row("medium"), "high")).toBe(true);
  });

  it("medium needs no look below medium", () => {
    expect(rowNeedsLook(row("medium"), "medium")).toBe(false);
  });

  it("an unrated row never needs a look", () => {
    expect(rowNeedsLook(row(null), "high")).toBe(false);
  });

  it("an unknown level needs a look", () => {
    const odd = { confidence_level: "weird" } as unknown as FileRow;
    expect(rowNeedsLook(odd, "medium")).toBe(true);
  });

  it("countLook counts groups, not rows", () => {
    const groups = [
      group(1, ["medium", "medium", "high"]),
      group(2, ["high", "high"]),
      group(3, [null, "medium"]),
    ];
    expect(countLook(groups, "high")).toMatchObject({ left: 2, handled: 0 });
    expect(groupNeedsLook(groups[1], "high")).toBe(false);
  });

  it("a handled group is no longer left, and one that needs no look counts nowhere", () => {
    const groups = [
      { ...group(1, ["medium"]), handled: true },
      { ...group(2, ["high"]), handled: true },
      group(3, ["low"]),
    ];
    expect(countLook(groups, "high")).toMatchObject({ left: 1, handled: 1 });
    // The user lowers the threshold: group 1 is not in question any more.
    expect(countLook(groups, "medium")).toMatchObject({ left: 1, handled: 0 });
  });
});
