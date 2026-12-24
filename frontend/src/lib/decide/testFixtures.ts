// Shared by the tests of this folder: rows, groups and the texts as approved.

import { interpolate } from "@/i18n/useT";

import { renderText, type Text } from "./text";
import type { Choice, DecideGroup, DecideRow, Mark } from "./types";

/** A picture. The path is folder + name, so one name can exist in two folders. */
export function photo(name: string, over: Partial<DecideRow> = {}): DecideRow {
  const folder = over.folder ?? "/fake";
  return {
    basename: name,
    folder,
    file_path: `${folder}/${name}`,
    user_decision: "",
    is_locked: false,
    file_size_bytes: 1000,
    media_type: "image",
    suggestion: null,
    live_capture: null,
    ...over,
  } as DecideRow;
}

export function video(name: string, over: Partial<DecideRow> = {}): DecideRow {
  return photo(name, { media_type: "video", ...over });
}

export function group(items: DecideRow[], handled = false): DecideGroup {
  return { group_number: 52, member_count: items.length, items, handled };
}

/** A choice from file names in the folder /fake. */
export function choose(marks: Record<string, Mark>): Choice {
  return new Map(
    Object.entries(marks).map(([name, mark]) => [`/fake/${name}`, mark])
  );
}

export const names = (rows: readonly DecideRow[]) =>
  rows.map((row) => row.basename);

type Catalog = Readonly<Record<string, readonly [en: string, zh: string]>>;

const CATALOG: Catalog = {
  "web.decide.files_singular": ["{n} file", "{n} 個檔案"],
  "web.decide.files_plural": ["{n} files", "{n} 個檔案"],
  "web.decide.clips_singular": ["{n} clip", "{n} 段影片"],
  "web.decide.clips_plural": ["{n} clips", "{n} 段影片"],
  "web.decide.count": ["{n}", "{n} 個"],
  "web.decide.with_clips": ["{items} + {clips}", "{items}＋{clips}"],
  "web.decide.enter.split": [
    "Keep {kept}, mark {marked} for delete",
    "保留 {kept}，{marked}標記為刪除",
  ],
  "web.decide.keep_all": ["Keep all {count}", "全部保留（{count}）"],
  "web.decide.enter.none": [
    "Keep none, mark all {count} for delete",
    "一個都不留，{count}全部標記為刪除",
  ],
  "web.decide.enter.none_again": [
    "Press Enter again: keep none, mark all {count}",
    "再按一次 Enter：一個都不留，標記 {count}",
  ],
  "web.decide.enter.leave": ["Leave as it is", "維持原樣"],
  "web.decide.message.split": [
    "Group {g}: {kept} kept, {marked} marked for delete.",
    "群組 {g}：保留 {kept}，{marked}已標記為刪除。",
  ],
  "web.decide.message.all_kept": [
    "Group {g}: all {kept} kept, none marked.",
    "群組 {g}：{kept}全部保留，沒有標記。",
  ],
  "web.decide.message.none_kept": [
    "Group {g}: no file kept, {marked} marked for delete.",
    "群組 {g}：沒有保留檔案，{marked}已標記為刪除。",
  ],
  "web.decide.message.locked_singular": [
    "{n} locked file not changed.",
    "{n} 個鎖定的檔案未變更。",
  ],
  "web.decide.message.locked_plural": [
    "{n} locked files not changed.",
    "{n} 個鎖定的檔案未變更。",
  ],
  "web.decide.top.files": ["{files} · {size}", "{files} · {size}"],
  "web.decide.top.files_with_clips": ["{files} + {clips}", "{files}，另 {clips}"],
  "web.decide.top.clips_singular": ["{n} clip", "{n} 段原況影片"],
  "web.decide.top.clips_plural": ["{n} clips", "{n} 段原況影片"],
  "web.decide.summary.number": ["{n}", "{n}"],
  "web.decide.band.unsaved_keep": ["Will be kept", "會保留"],
  "web.decide.band.unsaved_keep_clip": ["Will be kept + clip", "會保留＋影片"],
  "web.decide.band.unsaved_delete": ["Will be marked for delete", "會標記為刪除"],
  "web.decide.band.unsaved_delete_clip": [
    "Will be marked for delete + clip",
    "會標記為刪除＋影片",
  ],
  "web.decide.band.saved_keep": ["Kept", "已保留"],
  "web.decide.band.saved_keep_clip": ["Kept + clip", "已保留＋影片"],
  "web.decide.band.saved_delete": ["Marked for delete", "已標記為刪除"],
  "web.decide.band.saved_delete_clip": [
    "Marked for delete + clip",
    "已標記為刪除＋影片",
  ],
};

const render = (value: Text | Text[], locale: 0 | 1, between: string) =>
  [value]
    .flat()
    .map((part) =>
      renderText(part, (key, params) => {
        const entry = CATALOG[key];
        if (!entry) throw new Error(`no text for ${key}`);
        return interpolate(entry[locale], params);
      })
    )
    .join(between);

export const english = (value: Text | Text[]) => render(value, 0, " ");
export const chinese = (value: Text | Text[]) => render(value, 1, "");
