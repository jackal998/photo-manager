import { describe, expect, it } from "vitest";

import type { FileRow, Group } from "../api/types";
import { mergeGroups } from "./mergeGroups";

function group(number: number, decision: string, ...paths: string[]): Group {
  return {
    group_number: number,
    member_count: paths.length,
    items: paths.map((path) => ({ file_path: path, user_decision: decision }) as FileRow),
  };
}

const SHOWN = [group(1, "", "a", "b"), group(2, "", "c", "d"), group(3, "", "e", "f")];

describe("mergeGroups", () => {
  it("puts a touched group in its place and keeps the others", () => {
    const fresh = group(2, "delete", "d", "c");
    expect(mergeGroups(SHOWN, { groups: [fresh], groups_partial: true })).toEqual([SHOWN[0], fresh, SHOWN[2]]);
  });

  it("takes a whole list as it is, also a shorter one", () => {
    const whole = [group(1, "", "a", "b")];
    expect(mergeGroups(SHOWN, { groups: whole, groups_partial: false })).toBe(whole);
  });

  it("asks for a new load when the number means other files now", () => {
    // Another window removed the first group, so the numbers moved up by one.
    expect(mergeGroups(SHOWN, { groups: [group(1, "delete", "c", "d")], groups_partial: true })).toBeNull();
    expect(mergeGroups(SHOWN, { groups: [group(1, "delete", "a")], groups_partial: true })).toBeNull();
  });

  it("asks for a new load when a sent group is not shown at all", () => {
    expect(mergeGroups(SHOWN, { groups: [group(4, "delete", "g", "h")], groups_partial: true })).toBeNull();
  });
});
