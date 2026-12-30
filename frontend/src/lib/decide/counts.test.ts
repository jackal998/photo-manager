import { describe, expect, it } from "vitest";

import { bandText, groupBands } from "./bands";
import { initialChoice, keepAll } from "./choice";
import {
  decidedMessage,
  enterText,
  filesInGroupText,
  keepAllText,
  markedTexts,
  summarize,
  summaryValueText,
} from "./counts";
import { chinese, choose, english, group, photo, video } from "./testFixtures";
import type { DecideRow, Mark } from "./types";

const live = (capture: string, over: Partial<DecideRow> = {}) =>
  photo(`${capture}.heic`, { live_capture: capture, ...over });
const clip = (capture: string, over: Partial<DecideRow> = {}) =>
  video(`${capture}.mov`, { live_capture: capture, ...over });

describe("two Live Photos, the first one kept (example of REPLY 1)", () => {
  const items = [
    live("one", { suggestion: "keep" }),
    clip("one"),
    live("two", { suggestion: "delete" }),
    clip("two"),
  ];
  const opened = group(items);
  const choice = initialChoice(opened);

  it("top bar", () => {
    const text = filesInGroupText(items, "8.2 MB");
    expect(english(text)).toBe("2 files + 2 clips");
    expect(chinese(text)).toBe("2 個檔案，另 2 段原況影片");
  });

  it("Enter and A", () => {
    const text = enterText(opened, choice);
    expect(english(text)).toBe(
      "Keep 1 file + 1 clip, mark 1 + 1 clip for delete"
    );
    expect(chinese(text)).toBe(
      "保留 1 個檔案＋1 段影片，1 個＋1 段影片標記為刪除"
    );
    expect(english(keepAllText(items))).toBe("Keep all 2 + 2 clips");
    expect(chinese(keepAllText(items))).toBe("全部保留（2 個＋2 段影片）");
  });

  it("message", () => {
    const text = decidedMessage(opened, choice);
    expect(english(text)).toBe(
      "Group 52: 1 file + 1 clip kept, 1 + 1 clip marked for delete."
    );
    expect(chinese(text)).toBe(
      "群組 52：保留 1 個檔案＋1 段影片，1 個＋1 段影片已標記為刪除。"
    );
  });

  it("bands, not saved and saved", () => {
    const bands = groupBands(opened, choice).map(bandText);
    expect(bands.map(english)).toEqual([
      "Will be kept + clip",
      "Will be marked for delete + clip",
    ]);
    const after = items.map((row, i) =>
      i < 2 ? row : { ...row, user_decision: "delete" as const }
    );
    const saved = groupBands(group(after, true), choice).map(bandText);
    expect(saved.map(chinese)).toEqual(["已保留＋影片", "已標記為刪除＋影片"]);
  });
});

describe("the text for a choice", () => {
  const plain = [photo("a.jpg"), photo("b.jpg"), photo("c.jpg")];
  const shared = [live("x"), photo("x.jpg", { live_capture: "x" }), clip("x")];

  const cases: [string, DecideRow[], Record<string, Mark>, string, string][] = [
    [
      "two kept",
      plain,
      { "c.jpg": "delete" },
      "Keep 2 files, mark 1 for delete",
      "保留 2 個檔案，1 個標記為刪除",
    ],
    ["all kept", plain, {}, "Keep all 3", "全部保留（3 個）"],
    [
      "none kept",
      plain,
      { "a.jpg": "delete", "b.jpg": "delete", "c.jpg": "delete" },
      "Keep none, mark all 3 for delete",
      "一個都不留，3 個全部標記為刪除",
    ],
    [
      "a shared clip stays: no clip in the marked part",
      shared,
      { "x.jpg": "delete" },
      "Keep 1 file + 1 clip, mark 1 for delete",
      "保留 1 個檔案＋1 段影片，1 個標記為刪除",
    ],
    [
      "none kept, with a clip",
      shared,
      { "x.heic": "delete", "x.jpg": "delete" },
      "Keep none, mark all 2 + 1 clip for delete",
      "一個都不留，2 個＋1 段影片全部標記為刪除",
    ],
  ];
  it.each(cases)("Enter: %s", (_, items, marks, en, zh) => {
    const text = enterText(group(items), choose(marks));
    expect([english(text), chinese(text)]).toEqual([en, zh]);
  });

  it("the second step of none kept", () => {
    const marks = choose({ "x.heic": "delete", "x.jpg": "delete" });
    const text = enterText(group(shared), marks, true);
    expect(english(text)).toBe(
      "Press Enter again: keep none, mark all 2 + 1 clip"
    );
    expect(chinese(text)).toBe(
      "再按一次 Enter：一個都不留，標記 2 個＋1 段影片"
    );
  });

  it("a handled group: leave it, until its clip has to follow", () => {
    const marked = photo("b.jpg", { user_decision: "delete" });
    const same = group([photo("a.jpg"), marked], true);
    expect(english(enterText(same, initialChoice(same)))).toBe(
      "Leave as it is"
    );
    const behind = group(
      [photo("a.jpg"), live("x", { user_decision: "delete" }), clip("x")],
      true
    );
    expect(english(enterText(behind, initialChoice(behind)))).toBe(
      "Keep 1 file, mark 1 + 1 clip for delete"
    );
  });

  it("messages for all kept and none kept", () => {
    expect(english(decidedMessage(group(plain), keepAll(plain)))).toBe(
      "Group 52: all 3 files kept, none marked."
    );
    expect(chinese(decidedMessage(group(shared), keepAll(shared)))).toBe(
      "群組 52：2 個檔案＋1 段影片全部保留，沒有標記。"
    );
    const none = choose({ "x.heic": "delete", "x.jpg": "delete" });
    expect(english(decidedMessage(group(shared), none))).toBe(
      "Group 52: no file kept, 2 + 1 clip marked for delete."
    );
  });

  it("top bar without clips shows the size", () => {
    expect(english(filesInGroupText([photo("a.jpg")], "4.2 MB"))).toBe(
      "1 file · 4.2 MB"
    );
  });
});

describe("a locked clip in the texts", () => {
  const locked = (mark: "" | "delete") => [
    photo("a.jpg"),
    live("x"),
    clip("x", { is_locked: true, user_decision: mark }),
  ];

  it("counts where it stays and is reported as not changed", () => {
    const items = locked("");
    const choice = choose({ "a.jpg": "keep", "x.heic": "delete" });
    expect(english(decidedMessage(group(items), choice))).toBe(
      "Group 52: 1 file + 1 clip kept, 1 marked for delete. " +
        "1 locked file not changed."
    );
  });

  it("adds the locked photos the user left alone", () => {
    const items = locked("");
    const choice = choose({ "a.jpg": "keep", "x.heic": "delete" });
    expect(chinese(decidedMessage(group(items), choice, 1))).toMatch(
      /2 個鎖定的檔案未變更。$/
    );
  });

  it("never says that nothing is marked while its mark stays", () => {
    const items = locked("delete");
    const opened = group(items);
    expect(english(enterText(opened, keepAll(items)))).toBe(
      "Keep 2 files, mark 0 + 1 clip for delete"
    );
    expect(english(decidedMessage(opened, keepAll(items)))).toBe(
      "Group 52: 2 files kept, 0 + 1 clip marked for delete. " +
        "1 locked file not changed."
    );
  });
});

describe("the buttons of a group of similar photos that holds marks", () => {
  const marked = { user_decision: "delete" as const };
  const unmarks = (items: DecideRow[]) =>
    markedTexts(group(items), keepAll(items))?.keepAll?.params?.n ?? null;

  it("counts only the marks that Keep all takes off", () => {
    expect(unmarks([photo("a.jpg"), photo("b.jpg", marked)])).toBe(1);
    expect(unmarks([photo("a.jpg"), live("x", marked), clip("x", marked)])).toBe(2);
    // The clip is locked and its photo stays: its mark stays too.
    expect(
      unmarks([photo("a.jpg", marked), live("x"), clip("x", { ...marked, is_locked: true })])
    ).toBe(1);
    expect(unmarks([live("x"), clip("x", { ...marked, is_locked: true })])).toBeNull();
  });

  it("does not say Done when every file is marked", () => {
    const items = [photo("a.jpg", marked), photo("b.jpg", marked)];
    const asSaved = choose({ "a.jpg": "delete", "b.jpg": "delete" });
    expect(markedTexts(group(items), asSaved)?.enter).toBeNull();
  });
});

describe("the summary", () => {
  const marked = { user_decision: "delete" as const };

  it("adds up the saved marks of all groups, with the size of the clips", () => {
    const summary = summarize([
      group([live("x"), clip("x"), live("y", marked), clip("y", marked)], true),
      group([photo("a.jpg"), photo("b.jpg", marked)], true),
    ]);
    expect(summary).toEqual({
      groups: 2,
      kept: { files: 2, clips: 1 },
      marked: { files: 2, clips: 1 },
      markedBytes: 3000,
    });
    expect(chinese(summaryValueText(summary.kept))).toBe("2 個＋1 段影片");
  });

  it("counts a clip as it is saved, not as it would follow", () => {
    const { marked: part } = summarize([
      group([photo("a.jpg"), live("x", marked), clip("x")], true),
    ]);
    expect(part).toEqual({ files: 1, clips: 0 });
    expect(chinese(summaryValueText(part))).toBe("1");
  });
});
