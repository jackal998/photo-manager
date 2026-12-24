// Rules that must hold for every group and every choice, checked on many small
// generated groups: a mistake here marks a wrong file for deletion.

import { describe, expect, it } from "vitest";

import { groupBands } from "./bands";
import { keepAll, orderFiles, suggestedChoice } from "./choice";
import { clipMarks, splitClips } from "./clips";
import { tally } from "./counts";
import { buildRequest, lockedThatWouldChange } from "./request";
import { group, photo, video } from "./testFixtures";
import type { Choice, DecideRow, Mark } from "./types";
import { savedMark } from "./types";

/** A small seeded random generator (mulberry32), so a failure repeats. */
function seeded(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomGroup(random: () => number): DecideRow[] {
  const pick = <T>(values: readonly T[]): T =>
    values[Math.floor(random() * values.length)] as T;
  const size = 2 + Math.floor(random() * 6);
  return Array.from({ length: size }, (_, i) => {
    const make = random() < 0.45 ? video : photo;
    return make(`file-${i}`, {
      folder: pick(["/a", "/b", "/c"]),
      live_capture: pick([null, "x", "x", "y"]),
      suggestion: pick([null, "keep", "delete", "delete"]),
      user_decision: pick(["", "", "delete", "ignore"]),
      is_locked: random() < 0.25,
    });
  });
}

/** Every choice of the group's pictures. */
function everyChoice(items: readonly DecideRow[]): Choice[] {
  const paths = orderFiles(items).map((row) => row.file_path);
  return Array.from(
    { length: 2 ** paths.length },
    (_, bits) =>
      new Map(
        paths.map((path, i): [string, Mark] => [
          path,
          bits & (1 << i) ? "delete" : "keep",
        ])
      )
  );
}

const random = seeded(20261224);
const CASES = Array.from({ length: 400 }, () => randomGroup(random)).flatMap(
  (items) => everyChoice(items).map((choice) => ({ items, choice }))
);

/** Runs `check` on every case; a failure shows the group and the choice. */
function forEachCase(check: (items: DecideRow[], choice: Choice) => boolean) {
  const broken = CASES.find(({ items, choice }) => !check(items, choice));
  expect(broken).toBeUndefined();
}

const captureKept = (items: DecideRow[], capture: string, choice: Choice) =>
  items.some(
    (row) =>
      row.media_type === "image" &&
      row.live_capture === capture &&
      choice.get(row.file_path) === "keep"
  );

describe("every choice of many generated groups", () => {
  it("a kept Live Photo keeps a clip if any of its clips may stay", () => {
    let spared = 0;
    forEachCase((items, choice) => {
      const split = splitClips(items);
      const marks = clipMarks(split, choice);
      return ["x", "y"].every((capture) => {
        const clips = split.clips.filter(
          ({ row }) => row.live_capture === capture
        );
        // A clip that is locked and marked cannot be saved by any choice.
        const canStay = clips.filter(
          ({ row }) => !(row.is_locked && row.user_decision === "delete")
        );
        if (canStay.length === 0) return true;
        if (!captureKept(items, capture, choice)) return true;
        spared += 1;
        const videos = items.filter(
          (row) => row.media_type === "video" && row.live_capture === capture
        );
        return videos.some(
          ({ file_path: path }) =>
            (marks.get(path) ?? choice.get(path)) === "keep"
        );
      });
    });
    expect(spared).toBeGreaterThan(1000);
  });

  it("a clip is marked only when all photos in its folder are", () => {
    forEachCase((items, choice) => {
      const split = splitClips(items);
      const marks = clipMarks(split, choice);
      return split.clips.every(
        ({ row, photoPaths }) =>
          row.is_locked ||
          marks.get(row.file_path) === "keep" ||
          photoPaths.every((path) => choice.get(path) === "delete")
      );
    });
  });

  it("counts every row exactly once", () => {
    forEachCase((items, choice) => {
      const { kept, marked } = tally(items, choice);
      return (
        kept.files + kept.clips + marked.files + marked.clips === items.length
      );
    });
  });

  it("the button and the request agree on how many files are marked", () => {
    forEachCase((items, choice) => {
      const { marked } = tally(items, choice);
      const { delete_paths } = buildRequest(items, choice, { key: "enter" });
      return delete_paths.length === marked.files + marked.clips;
    });
  });

  it("names every clip that is not locked on one band with its result", () => {
    forEachCase((items, choice) => {
      const marks = clipMarks(splitClips(items), choice);
      const bands = groupBands(group(items), choice);
      return splitClips(items).clips.every(
        ({ row }) =>
          row.is_locked ||
          bands.some(
            (band) => band.clip && band.mark === marks.get(row.file_path)
          )
      );
    });
  });

  it("changes a locked row only when the lock question names it", () => {
    const changes = (
      items: DecideRow[],
      choice: Choice,
      unlockedOnly: boolean
    ) => {
      const request = buildRequest(items, choice, {
        key: "enter",
        unlockedOnly,
      });
      return items.filter((row) => {
        const path = row.file_path;
        const wanted = request.delete_paths.includes(path) ? "delete" : "keep";
        return row.is_locked && wanted !== savedMark(row);
      });
    };
    forEachCase((items, choice) => {
      const asked = lockedThatWouldChange(items, choice);
      return (
        changes(items, choice, false).every((row) => asked.includes(row)) &&
        changes(items, choice, true).length === 0
      );
    });
  });

  it("never locks a file that it also marks", () => {
    const groups = new Set(CASES.map(({ items }) => items));
    for (const items of groups) {
      for (const choice of [suggestedChoice(items), keepAll(items)]) {
        for (const unlockedOnly of [false, true]) {
          const request = buildRequest(items, choice, {
            key: "enter",
            unlockedOnly,
          });
          const twice = request.lock_paths.filter((path) =>
            request.delete_paths.includes(path)
          );
          expect(twice).toEqual([]);
        }
      }
    }
  });
});
