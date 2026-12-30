// What "Keep best" would do is about the files the server saw together in a group. A
// change that the window makes by itself must not carry it over to other files, whatever
// kind of change it is.

import { describe, expect, it } from "vitest";
import type { FileRow, Group } from "../api/types";
import { changedHere, keepSameGroups, markFiles, withoutFiles, type Change } from "./patchGroups";

const row = (name: string, suggestion: FileRow["suggestion"], over: Partial<FileRow> = {}) =>
  ({ file_path: `/${name}`, suggestion, user_decision: "", is_locked: false, ...over }) as FileRow;
const group = (n: number, items: FileRow[]): Group => ({
  group_number: n,
  member_count: items.length,
  handled: false,
  items,
});
const list = () => [
  group(1, [row("best1", "keep"), row("a1", "delete"), row("b1", "delete")]),
  group(2, [row("best2", "keep"), row("a2", "delete")]),
];
const says = ({ items, isSuggestionOld = false }: Group) =>
  `${items.map((one) => `${one.file_path.slice(1)}:${one.suggestion}`).join(" ")}${isSuggestionOld ? " old" : ""}`;

const intoOne: Change = (groups) => [group(1, groups.flatMap((one) => one.items))];
const addOne: Change = ([first, ...others]) => [
  { ...first, items: [...first.items, row("new", "keep")] },
  ...others,
];

describe("another read of the list", () => {
  it("draws only the groups again that say something else", () => {
    const read = (percent: number) => [
      group(1, [row("a", "keep", { similarity: { kind: "near_dup", percent: 95 } })]),
      group(2, [row("b", "keep", { similarity: { kind: "near_dup", percent } })]),
    ];
    const shown = read(90);
    expect(keepSameGroups(shown, read(90))).toBe(shown);
    const next = keepSameGroups(shown, read(80));
    expect([next[0] === shown[0], next[1] === shown[1]]).toEqual([true, false]);
  });
});

describe("a change that the window makes by itself", () => {
  it("leaves a group of other files without a suggestion, whatever the change was", () => {
    const after = (change: Change) => says(changedHere(list(), change)[0]);
    expect([after(withoutFiles(["/best1"])), after(intoOne), after(addOne)]).toEqual([
      "a1:null b1:null old",
      "best1:null a1:null b1:null best2:null a2:null old",
      "best1:null a1:null b1:null new:null old",
    ]);
  });

  it("keeps the suggestion of a group with the same files, also when it moves up", () => {
    const marked = changedHere(list(), markFiles(["/a1"], "delete"));
    expect(marked.map(says)).toEqual(list().map(says));
    const groups = list();
    expect(changedHere(groups, withoutFiles(["/a1", "/b1"]))).toEqual([groups[1]]);
  });

  it("keeps the suggestions of two groups that begin with the same file", () => {
    const groups = [
      group(1, [row("both", "keep"), row("a1", "delete")]),
      group(2, [row("both", "keep"), row("a2", "delete")]),
    ];
    const marked = changedHere(groups, markFiles(["/a1", "/a2"], "delete"));
    expect(marked.map(says)).toEqual(groups.map(says));
  });

  it("goes on without one after the next change, until the list is read", () => {
    const left = changedHere(list(), withoutFiles(["/best1"]));
    expect(says(changedHere(left, markFiles(["/a1"], "delete"))[0])).toBe("a1:null b1:null old");
  });

  it("takes what an answer of the server says about exactly these files, not the marks in it", () => {
    const mark = { user_decision: "delete" } as const;
    const answer = [group(7, [row("a1", "keep", mark), row("b1", "delete", mark)])];
    const [first] = changedHere(list(), withoutFiles(["/best1"]), answer);
    expect(says(first)).toBe("a1:keep b1:delete");
    expect(first.group_number).toBe(1);
    expect(first.items.map((one) => one.user_decision)).toEqual(["", ""]);

    const other = [group(1, [row("a1", "keep"), row("c1", "delete")])];
    expect(says(changedHere(list(), withoutFiles(["/best1"]), other)[0])).toBe(
      "a1:null b1:null old"
    );
  });
});
