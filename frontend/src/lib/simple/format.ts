// How numbers, times and names are written (design, 2026-12-27, section 6).

import { interpolate } from "@/i18n/useT";
import { ENGLISH, type TextKey } from "./english";

export type Params = Record<string, string | number>;
export type Say = (key: TextKey, params?: Params) => string;

const COUNT = new Intl.NumberFormat("en-US");

/** 12,600: with separators, never rounded. */
export const count = (n: number): string => COUNT.format(n);

/** A text with its numbers written out. With one thing it takes the text for one. */
export function sayWith(
  text: (key: string, fallback: string) => string,
  key: TextKey,
  params?: Params
): string {
  const one = `web.simple.${key}_one`;
  const full =
    params?.n === 1 && one in ENGLISH ? (one as keyof typeof ENGLISH) : (`web.simple.${key}` as const);
  const written = Object.fromEntries(
    Object.entries(params ?? {}).map(([name, value]) => [
      name,
      typeof value === "number" ? count(value) : value,
    ])
  );
  return interpolate(text(full, ENGLISH[full]), written);
}

const UNITS = ["KB", "MB", "GB", "TB"];

/** As Windows counts: 153 GB, 9.6 GB, 310 KB. */
export function size(bytes: number, round: (n: number) => number = Math.round): string {
  let value = bytes / 1024;
  let unit = 0;
  while (round(value) >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  if (bytes > 0 && unit === 0) value = Math.max(value, 1);
  const shown = value >= 9.95 || unit === 0 ? round(value) : round(value * 10) / 10;
  return `${count(shown)} ${UNITS[unit]}`;
}

/** What can be put back is rounded down. */
export const sizeAtMost = (bytes: number): string => size(bytes, Math.floor);

function hoursAndMinutes(minutes: number, say: Say): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return say("time_min", { n: rest });
  const inHours = say("time_hour", { n: hours });
  return rest === 0 ? inHours : `${inHours} ${say("time_min", { n: rest })}`;
}

/** Coarser the longer it is, as it is only an estimate. */
export function timeLeft(seconds: number, say: Say): string {
  const minutes = seconds / 60;
  if (minutes < 1) return say("time_less");
  const step = minutes <= 10 ? 1 : minutes <= 60 ? 5 : minutes <= 180 ? 10 : 60;
  return hoursAndMinutes(Math.round(minutes / step) * step, say);
}

export function timeSoFar(seconds: number, say: Say): string {
  const minutes = Math.floor(seconds / 60);
  return minutes < 1 ? say("time_less") : hoursAndMinutes(minutes, say);
}

/** "27 Dec, 14:05"; with the year when it is not this one. */
export function searchedAt(iso: string | null, locale: string, now = new Date()): string {
  const at = iso === null ? null : new Date(iso);
  if (at === null || Number.isNaN(at.getTime())) return "";
  const isChinese = locale.startsWith("zh");
  const isThisYear = at.getFullYear() === now.getFullYear();
  const time = `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
  if (isChinese) {
    const year = isThisYear ? "" : `${at.getFullYear()}年`;
    return `${year}${at.getMonth() + 1}月${at.getDate()}日 ${time}`;
  }
  const month = at.toLocaleString("en-GB", { month: "short" });
  return `${at.getDate()} ${month}${isThisYear ? "" : ` ${at.getFullYear()}`}, ${time}`;
}

/** "A, B and C", or "A, B and 3 more places". */
export function listOf(names: readonly string[], say: Say): string {
  if (names.length <= 1) return names[0] ?? "";
  if (names.length > 3) {
    return say("list_more", { names: names.slice(0, 2).join(say("list_sep")), n: names.length - 2 });
  }
  return names.slice(0, -1).join(say("list_sep")) + say("list_last") + names[names.length - 1];
}

export function splitPath(path: string): { folder: string; name: string } {
  const at = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return { folder: path.slice(0, at), name: path.slice(at + 1) };
}
