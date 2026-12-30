// The rules of the simple way that need no page.

import { describe, expect, it } from "vitest";

import { listOf, searchedAt, size, timeLeft } from "./format";
import { STAGE_LABELS } from "@/lib/scanProgress";
import { examplesOf, ofKind } from "./looking";
import { homeOf, totalsOf } from "./numbers";
import { allPlaces, choiceOf, firstChoice, holderOf, outerPlaces } from "./places";
import { newSearch, noteStage, readOf, secondsLeft, steadyTime } from "./progress";
import { agreed, questionOf } from "./question";
import { file, GB, overview, pair, PLACES, say } from "./testFixtures";
import type { Drive, Overview } from "./types";

describe("numbers", () => {
  it("counts the clip of a Live Photo with its photo, and leaves out what the user keeps", () => {
    const totals = totalsOf(
      overview([
        pair("live.heic", { clips: [500] }),
        pair("kept.jpg", { kept: true }),
        pair("film.mp4", { copy: file("H:\\film.mp4", { video: true, bytes: 70 }), drive: "H:", why: "same_photo" }),
      ])
    );
    expect(totals).toMatchObject({ files: 3, bytes: 1570, videos: 2, kept: 1, stay: 97 });
    expect(totals.kinds.same_file).toEqual({ files: 2, bytes: 1500 });
  });

  it("says the same while only some of the pairs are here, also after one of them was kept", () => {
    const pairs = [
      pair("live.heic", { clips: [500] }),
      pair("film.mp4", { copy: file("D:\\film.mp4", { video: true, bytes: 70 }), why: "same_photo" }),
      pair("b.jpg"),
      pair("kept.jpg", { kept: true }),
    ];
    const rest: Overview["rest"] = {
      videos: 1,
      kept: 1,
      kinds: { same_photo: { files: 1, bytes: 70 }, same_file: { files: 1, bytes: 1000 } },
    };
    const some = [pairs[0]];
    expect(totalsOf(overview(some, { rest }))).toEqual(totalsOf(overview(pairs)));
    const keep = (these: typeof pairs) => these.map((one, at) => (at === 0 ? { ...one, kept: true } : one));
    expect(totalsOf(overview(keep(some), { rest }))).toEqual(totalsOf(overview(keep(pairs))));
    expect(homeOf(overview(keep(some), { rest }))).toBe("found");
  });

  it("opens on what is still open", () => {
    const last = { files: 1, bytes: 1, places: {}, left: {}, left_drives: {} };
    expect(homeOf(null)).toBe("start");
    expect(homeOf(overview([]))).toBe("nothing");
    expect(homeOf(overview([], { last }))).toBe("done");
    // Stopped half way: the rest can still go.
    expect(homeOf(overview([pair("a.jpg")], { last }))).toBe("found");
    expect(homeOf(overview([pair("a.jpg", { kept: true })]))).toBe("nothing");
  });
});

describe("the question", () => {
  const on = (drive: string, name = "a.jpg", bytes = 10 * GB) =>
    pair(name, { drive, copy: file(`${drive}\\${name}`, { bytes }) });
  const BIN: Drive = { kind: "bin", size: null };
  const NAS: Drive = { kind: "nas_bin", size: null };
  const GONE: Drive = { kind: "gone", size: null };

  it.each([
    ["bin", { "D:": BIN }],
    ["nas", { "J:": NAS }],
    ["gone", { "X:": GONE }],
    ["multi", { "D:": BIN, "J:": NAS }],
    // One Recycle Bin for the user, however many drives.
    ["bin", { "C:": BIN, "D:": BIN }],
  ] as [string, Record<string, Drive>][])("is about %s", (mode, drives) => {
    expect(questionOf({ pairs: Object.keys(drives).map((drive) => on(drive)), drives }).mode).toBe(mode);
  });

  it("takes only what fits in the bin now, and names the rest", () => {
    const pairs = [on("D:", "a.jpg"), on("D:", "large.mp4", 90 * GB), on("D:", "b.jpg"), on("E:", "c.jpg")];
    const drives: Record<string, Drive> = { "D:": { kind: "bin", size: 100 * GB }, "E:": BIN };
    const question = questionOf({ pairs, drives }, { "D:": 25 * GB });
    expect(question).toMatchObject({ mode: "bin", files: 3, bytes: 30 * GB });
    expect(question.waiting).toEqual([{ drives: ["D:"], files: 1, bytes: 90 * GB }]);
    expect(agreed(question, new Set()).paths).toEqual(["D:\\a.jpg", "D:\\b.jpg", "E:\\c.jpg"]);
  });

  it("keeps two photos together that share a clip", () => {
    const pairs = [pair("live.heic", { clips: [GB], unit: 0 }), pair("live.jpg", { unit: 0, copy: file("D:\\live.jpg", { bytes: 5 * GB }) })];
    const drives: Record<string, Drive> = { "D:": { kind: "bin", size: 9 * GB } };
    expect(questionOf({ pairs, drives }, { "D:": 2 * GB })).toMatchObject({ files: 0, waiting: [{ files: 3 }] });
    expect(questionOf({ pairs, drives }, { "D:": 7 * GB })).toMatchObject({ files: 3, waiting: [] });
  });

  it.each([[{}], [{ "D:": null }]])("takes nothing while nobody can say how much room there is: %j", (rooms) => {
    const question = questionOf({ pairs: [on("D:")], drives: { "D:": { kind: "bin", size: 90 * GB } } }, rooms);
    expect(question).toMatchObject({ files: 0, waiting: [], unknown: [{ files: 1 }] });
  });

  it("does not part a Live Photo when only the photo fits", () => {
    const live = pair("live.heic", { clips: [3 * GB] });
    const question = questionOf({ pairs: [live], drives: { "D:": { kind: "bin", size: 9 * GB } } }, { "D:": 2 * GB });
    expect(question).toMatchObject({ files: 0, waiting: [{ files: 2 }] });
  });

  it("deletes for good only where the user agreed", () => {
    const pairs = [on("D:"), on("X:"), on("Y:"), on("Y:", "kept.jpg")];
    pairs[3].kept = true;
    const question = questionOf({ pairs, drives: { "D:": BIN, "X:": GONE, "Y:": GONE } });
    expect(agreed(question, new Set())).toEqual({ files: 1, paths: ["D:\\a.jpg"], forGood: 0, goneDrives: [], awayDrives: [] });
    expect(agreed(question, new Set(["Y:"]))).toEqual({
      files: 2,
      paths: ["D:\\a.jpg", "Y:\\a.jpg"],
      forGood: 1,
      goneDrives: ["Y:"],
      awayDrives: [],
    });
  });

  it.each([
    ["does not answer", { "Q:": { kind: "away", size: null } }],
    ["it knows nothing about", {}],
  ] as [string, Record<string, Drive>][])("offers no tick for a drive that %s, and takes nothing there", (_, more) => {
    const question = questionOf({ pairs: [on("D:"), on("Q:")], drives: { "D:": BIN, ...more } });
    expect(question).toMatchObject({ mode: "bin", files: 1, gone: [], away: [{ drives: ["Q:"], files: 1 }] });
    expect(agreed(question, new Set(["Q:"]))).toEqual({ files: 1, paths: ["D:\\a.jpg"], forGood: 0, goneDrives: [], awayDrives: ["Q:"] });
  });

  it("lets nothing go on a disk that has not answered, however small it is", () => {
    const empty = pair("empty.jpg", { copy: file("E:\\empty.jpg", { bytes: 0 }), drive: "E:" });
    const drives = { "D:": { kind: "bin", size: null }, "E:": { kind: "away", size: null } } as const;
    const question = questionOf({ pairs: [pair("a.jpg"), empty], drives });
    expect(agreed(question, new Set(["E:"]))).toMatchObject({ files: 1, forGood: 0, awayDrives: ["E:"] });
    expect(question).toMatchObject({ mode: "bin", gone: [], away: [{ drives: ["E:"], files: 1 }] });
  });

  it("takes nothing from a drive it knows nothing about", () => {
    const question = questionOf({ pairs: [on("Q:")], drives: {} });
    expect(question).toMatchObject({ files: 0, gone: [], away: [{ drives: ["Q:"], files: 1 }] });
  });
});

describe("the page of pairs", () => {
  it("shows the examples in the order of the server, without what the user keeps", () => {
    const pairs = [pair("a.jpg"), pair("b.jpg", { kept: true }), pair("c.jpg")];
    const names = examplesOf({ pairs, examples: [2, 1, 0] }).map((one) => one.copy.path.split("\\").pop());
    expect(names).toEqual(["c.jpg", "a.jpg"]);
  });

  it("shows the files of a kind by name as a person counts", () => {
    const pairs = [pair("10.jpg"), pair("8.jpg", { why: "same_photo" }), pair("9.jpg")];
    const names = ofKind(pairs, "same_file").map((one) => one.copy.path.split("\\").pop());
    expect(names).toEqual(["9.jpg", "10.jpg"]);
  });
});

describe("places", () => {
  it("names them as Windows does", () => {
    const names = allPlaces(PLACES, ["E:\\Old photos\\", "d:"], say).map((place) => place.name);
    // "d:" is the drive that is there already.
    expect(names).toEqual(["Pictures", "Downloads", "Drive (C:)", "Data (D:)", "home (H:)", "Old photos"]);
  });

  it("does not search a folder twice", () => {
    expect(outerPlaces(["D:\\Downloads", "D:\\", "d:\\", "C:\\Users\\me\\Pictures"])).toEqual([
      "D:\\",
      "C:\\Users\\me\\Pictures",
    ]);
    expect(holderOf("D:\\Downloads", ["D:\\"])).toBe("D:\\");
    // The beginning of a name is not a folder around it.
    expect(holderOf("D:\\Downloads 2", ["D:\\Downloads"])).toBeUndefined();
  });

  it("starts with Pictures, and later as the user left it", () => {
    expect(firstChoice(PLACES, null).chosen).toEqual(["C:\\Users\\me\\Pictures"]);
    expect(firstChoice(PLACES, { chosen: [], added: [] }).chosen).toEqual([]);
  });

  it("ticks what was searched, also a folder that has no tile", () => {
    expect(choiceOf(["d:\\", "E:\\Old"], PLACES, { chosen: [], added: [] })).toEqual({
      chosen: ["d:\\", "E:\\Old"],
      added: ["E:\\Old"],
    });
  });
});

describe("the search", () => {
  const at = (stageName: string, completed = 0, total = 0) => ({ stageName, completed, total });

  it("tells reading and ExifTool as one, however their messages mix", () => {
    let search = noteStage(newSearch(0), at("WALK", 1000), 1000);
    expect(search).toMatchObject({ stage: 1, found: 1000 });
    search = noteStage(search, at("HASH", 400, 1000), 2000);
    search = noteStage(search, at("EXIFTOOL", 100, 300), 3000);
    search = noteStage(search, at("HASH", 500, 1000), 4000);
    // 200 of the 500 still wait for ExifTool.
    expect(readOf(search)).toEqual({ done: 300, total: 1000 });
    expect(search.stageAt).toBe(2000);
    expect(secondsLeft(search, 32_000)).toBeCloseTo(70);
  });

  // Real failure mode: "less than a minute left" for as long as the videos were read.
  it("knows every stage of a scan", () => {
    const reading = noteStage(newSearch(0), at("HASH", 9, 9), 0);
    const stages = Object.keys(STAGE_LABELS).map((name) => [name, noteStage(reading, at(name, 1, 9), 1).stage]);
    const later = Object.fromEntries(stages.filter(([, stage]) => stage !== 2));
    expect(later).toEqual({ VIDEO: 3, CLASSIFY: 3, SCORE: 3, SIMILARITY: 3, TWO_SHOTS: 3, WRITE: 4 });
  });

  it("never goes back", () => {
    const search = noteStage(newSearch(0), at("SIMILARITY", 1, 2), 1000);
    expect(noteStage(search, at("HASH", 1, 2), 2000)).toBe(search);
    expect(noteStage(search, at("SCORE", 0, 0), 2000).compared).toBe(search.compared);
  });

  it("says no time while nobody can know it", () => {
    const search = noteStage(newSearch(0), at("HASH", 5, 1000), 0);
    expect(secondsLeft(search, 5000)).toBeNull();
    expect(secondsLeft(noteStage(newSearch(0), at("HASH", 0, 1000), 0), 60_000)).toBeNull();
  });

  it("keeps the time calm", () => {
    const shown = steadyTime(null, 100, 0);
    expect(steadyTime(shown, 50, 5000).seconds).toBe(100);
    expect(steadyTime(shown, 50, 10_000).seconds).toBe(50);
    expect(steadyTime(shown, 105, 10_000).seconds).toBe(100);
    expect(steadyTime(shown, 150, 10_000).seconds).toBe(150);
  });
});

describe("how it is written", () => {
  it("writes sizes as Windows does", () => {
    expect([0, 1, 310 * 1024, 9.6 * GB, 153 * GB, 1023.7 * 1024 ** 2].map((bytes) => size(bytes))).toEqual([
      "0 KB",
      "1 KB",
      "310 KB",
      "9.6 GB",
      "153 GB",
      "1 GB",
    ]);
    // A promise about what can come back is never rounded up.
  });

  it("writes an estimate coarser the longer it is", () => {
    const written = [30, 200, 23 * 60, 100 * 60, 400 * 60].map((seconds) => timeLeft(seconds, say));
    expect(written).toEqual(["less than a minute", "3 minutes", "25 minutes", "1 hour 40 minutes", "7 hours"]);
  });

  it("uses the text for one, and separators for many", () => {
    expect(say("found_go", { n: 1 })).toBe("Clear 1 file…");
    expect(say("found_go", { n: 12600 })).toBe("Clear 12,600 files…");
  });

  it("lists names", () => {
    expect(listOf(["A", "B", "C"], say)).toBe("A, B and C");
    expect(listOf(["A", "B", "C", "D", "E"], say)).toBe("A, B and 3 more places");
  });

  it("writes when the search was, with the year only if it is another one", () => {
    const now = new Date("2026-12-31T00:00:00");
    expect(searchedAt("2026-12-27T14:05:00", "zh_TW", now)).toBe("12月27日 14:05");
    expect(searchedAt("2025-12-27T14:05:00", "en", now)).toBe("27 Dec 2025, 14:05");
    expect(searchedAt(null, "en", now)).toBe("");
  });
});
