// Shared by the tests of the simple way.

import { sayWith, type Say } from "./format";
import type { Overview, Pair, PhotoFile, Places } from "./types";

export const GB = 1024 ** 3;

export function file(path: string, over: Partial<PhotoFile> = {}): PhotoFile {
  return { path, bytes: 1000, width: 4000, height: 3000, date: "2026-04-01", video: false, ...over };
}

/** `name` would go and lies on D:, unless `over` says something else. */
export function pair(name: string, over: Partial<Pair> = {}): Pair {
  return {
    copy: file(`D:\\sent\\${name}`),
    stays: file(`D:\\album\\${name}`),
    why: "same_file",
    kept: false,
    drive: "D:",
    clips: [],
    unit: null,
    ...over,
  };
}

export function overview(pairs: Pair[], over: Partial<Overview> = {}): Overview {
  return {
    list_path: "C:\\data\\cleaning.sqlite",
    scanned: { folders: ["D:\\"], at: "2026-12-27T14:05:00" },
    looked_at: 100,
    unreadable: 0,
    deleted: 0,
    alike: 0,
    unsure: 0,
    not_proven: 0,
    too_large: 0,
    other_marks: 0,
    pairs,
    examples: pairs.map((_, at) => at),
    rest: null,
    drives: { "D:": { kind: "bin", size: null } },
    last: null,
    ...over,
  };
}

export const PLACES: Places = {
  list_path: "C:\\data\\cleaning.sqlite",
  folders: [
    { name: "pictures", path: "C:\\Users\\me\\Pictures" },
    { name: "downloads", path: "D:\\Downloads" },
  ],
  drives: [
    { name: "", path: "C:\\", network: false },
    { name: "Data", path: "D:\\", network: false },
    { name: "home", path: "H:\\", network: true },
  ],
};

export const say: Say = (key, params) => sayWith((_, english) => english, key, params);
