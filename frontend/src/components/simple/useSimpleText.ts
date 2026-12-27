// The texts of the simple way, with numbers and names written as design ruled.

import { useMemo } from "react";

import { useI18nStore } from "@/i18n/useI18nStore";
import { translate } from "@/i18n/useT";
import { listOf, sayWith, searchedAt, type Say } from "@/lib/simple/format";
import { REASONS } from "@/lib/simple/looking";
import { driveName, placeName } from "@/lib/simple/places";
import type { Pair } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";

export interface SimpleTexts {
  say: Say;
  /** "Data (D:)" */
  drive(drive: string): string;
  drives(drives: readonly string[]): string;
  /** "Pictures, Downloads and Data (D:)" */
  searched(folders: readonly string[]): string;
  at(iso: string | null): string;
}

export function useSimpleText(): SimpleTexts {
  const catalog = useI18nStore((s) => s.catalog);
  const locale = useI18nStore((s) => s.locale);
  const places = useSimple((s) => s.places);
  return useMemo(() => {
    const text = (key: string, fallback: string) => translate(catalog, key, fallback);
    const say: Say = (key, params) => sayWith(text, key, params);
    const drive = (name: string) => driveName(name, places, say);
    return {
      say,
      drive,
      drives: (names) => listOf(names.map(drive), say),
      searched: (folders) => listOf(folders.map((folder) => placeName(folder, places, say)), say),
      at: (iso) => searchedAt(iso, locale),
    };
  }, [catalog, locale, places]);
}

/** Why a file can go, in words. */
export function useReason(): (pair: Pair) => string {
  const { say } = useSimpleText();
  return (pair) =>
    pair.clips.length > 0 ? `${say(REASONS[pair.why])}${say("list_sep")}${say("see_clip")}` : say(REASONS[pair.why]);
}
