import { describe, expect, it } from "vitest";

import type { Group, RegroupedResponse } from "../api/types";
import { closedAfter, fileAfter, inOtherWay, newSimilar } from "./regroup";

const group = (group_number: number, ...names: string[]) =>
  ({
    group_number,
    member_count: names.length,
    items: names.map((file_path) => ({ file_path })),
  }) as Group;
const read = (groups: readonly Group[] | null) =>
  groups?.map((g) => `${g.group_number}: ${g.items.map((row) => row.file_path).join(" ")}`);

const WIDE = [group(1, "a", "b"), group(2, "c", "d", "e", "f"), group(3, "x", "y")];
const toStrict: RegroupedResponse = {
  grouping: "look_alikes",
  groups: [group(2, "c", "d"), group(3, "e", "f")],
  replaced: ["c", "d", "e", "f"],
  total_groups: 4,
  total_files: 8,
};

describe("the list in the other way", () => {
  it("puts the new groups at their numbers and counts the others on", () => {
    expect(read(inOtherWay(WIDE, toStrict))).toEqual(["1: a b", "2: c d", "3: e f", "4: x y"]);
  });

  it("keeps the groups that stay as they are, so they are not drawn again", () => {
    expect(inOtherWay(WIDE, toStrict)![0]).toBe(WIDE[0]);
  });

  it("puts marked files that no group has at the end, and takes them out again", () => {
    const answer = {
      ...toStrict,
      groups: [group(2, "c", "d"), group(-1, "e")],
      total_groups: 3,
      total_files: 6,
    };
    const strict = inOtherWay(WIDE, answer)!;
    expect(read(strict)).toEqual(["1: a b", "2: c d", "3: x y", "-1: e"]);

    const back = { ...toStrict, groups: [WIDE[1]], total_groups: 3, total_files: 8 };
    expect(read(inOtherWay(strict, back))).toEqual(read(WIDE));
  });

  it.each([
    ["a group has left the list", WIDE.slice(0, 2), toStrict],
    ["a file has left a group that stays", [group(1, "a", "b", "z"), ...WIDE.slice(1)], toStrict],
    ["two groups have one number", WIDE, { ...toStrict, groups: [group(2, "c", "d"), group(2, "e", "f")] }],
  ])("does not guess when %s", (_, groups, answer) => {
    expect(inOtherWay(groups, answer)).toBeNull();
  });
});

describe("the groups that only the wider way brings together", () => {
  const similar = (number: number, ...names: string[]) =>
    ({ ...group(number, ...names), question: null, other_moments: true }) as Group;
  const numbers = (now: readonly Group[], wider: readonly Group[]) =>
    newSimilar(now, wider, "high").map((g) => g.group_number);

  it("are those with files of two groups, or with a file that had none", () => {
    const now = [group(1, "a", "b"), group(2, "c", "d"), group(3, "e", "f")];
    const wider = [similar(1, "a", "b", "c", "d"), similar(2, "e", "f"), similar(3, "x", "y")];
    expect(numbers(now, wider)).toEqual([1, 3]);
    expect(numbers(now, [similar(1, "e", "f", "x")])).toEqual([1]);
    expect(numbers(now, [similar(1, "x", "e", "f")])).toEqual([1]);
  });
});

describe("what was kept by number", () => {
  const strict = inOtherWay(WIDE, toStrict)!;

  it("closes a group only when all its files were in closed groups", () => {
    expect(closedAfter(WIDE, new Set([2]), strict)).toEqual(new Set([2, 3]));
    expect(closedAfter(strict, new Set([2]), WIDE)).toEqual(new Set());
    expect(closedAfter(strict, new Set([2, 3, 4]), WIDE)).toEqual(new Set([2, 3]));
  });

  it("stays at the file, or goes to the next one that is in a group", () => {
    const after = [group(1, "a", "b"), group(2, "e", "f")];
    expect(fileAfter(WIDE, "f", after)).toBe("f");
    expect(fileAfter(WIDE, "c", after)).toBe("e");
    expect(fileAfter(WIDE, "x", after)).toBe("f");
    expect(fileAfter(WIDE, "x", [])).toBeNull();
  });
});
