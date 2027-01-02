// What goes into the next round of a search after photos were picked, folded out, changed and taken out again.

import { describe, expect, it } from "vitest";

import { choiceOf, choose, clueOf, countOf, isAsking, newInFront, questionOf, seenBefore, settle, unfold, type Changes, type Clue } from "./rounds";

const NONE: Changes = new Map();
/** 1 has two behind it that look nearly the same. */
const GROUPS = [[1, 11, 12], [2], [3], [4]];

const pick = (clue: Clue, ...said: [number, "right" | "wrong" | "out"][]) =>
  said.reduce((changes, [photo, choice]) => choose(photo, choice, clue, changes, GROUPS), NONE);

describe("a round", () => {
  it("asks for what was typed, added and set, and for nothing when all of it is taken out", () => {
    const clue = { ...clueOf("beach"), more: ["red"], year: "2012" };
    expect(questionOf(clue, 120)).toMatchObject({ said: ["beach", "red"], year: 2012, start: 120, right: [] });
    expect(questionOf(clue)).not.toHaveProperty("text");
    expect(isAsking(clueOf(""))).toBe(false);
    expect(isAsking({ ...clueOf(""), year: "2012" })).toBe(true);
    expect(isAsking({ ...clueOf(""), kind: "video" })).toBe(true);
    expect(isAsking({ ...clueOf(""), right: [[1]] })).toBe(true);
  });

  it("takes those along that are folded behind a picked photo", () => {
    const changes = pick(clueOf("a"), [1, "right"], [3, "wrong"]);
    expect(countOf(changes, GROUPS, "right")).toBe(3);
    expect(settle(clueOf("a"), changes, GROUPS)).toMatchObject({ right: [[1, 11, 12]], wrong: [[3]], let_go: [] });
  });

  it("forgets a pick that was taken back before anybody asked again", () => {
    expect(pick(clueOf("a"), [2, "right"], [2, "out"]).size).toBe(0);
  });

  it("keeps a photo in sight that was picked once and is not wanted any more", () => {
    const clue = settle(clueOf("a"), pick(clueOf("a"), [1, "right"], [2, "right"]), GROUPS);
    const changes = pick(clue, [11, "out"], [2, "wrong"]);
    const next = settle(clue, changes, []);
    expect(next).toMatchObject({ right: [[1, 12]], wrong: [[2]], let_go: [11] });
    expect(choiceOf(12, next, NONE, [])).toBe("right");
    // Picked once more, it is no photo that was let go.
    expect(settle(next, choose(11, "right", next, NONE, []), []).let_go).toEqual([]);
  });

  it("takes as new only what the step brought, not what filled the places of the picked ones", () => {
    const before = Array.from({ length: 40 }, (_, at) => [at + 1]);
    const seen = seenBefore(before, { ...clueOf("a"), right: [[1, 11]], wrong: [[2]] });
    const filled = before.slice(2, 10).concat(before.slice(11, 27));
    expect(newInFront(filled, seen)).toEqual(new Set());
    expect(newInFront([[50], [3], [40], ...filled.slice(3)], seen)).toEqual(new Set([50, 40]));
  });

  it("shows each photo by itself once a group is opened", () => {
    expect(unfold(GROUPS, 1)).toEqual([[1], [11], [12], [2], [3], [4]]);
  });
});
