// Zustand store for locale + translation catalog.
// Follows the same immer+create pattern as useAppStore.
//
// Actions:
//   initI18n()       — called once on boot; reads ui.locale from settings, or takes
//                       the language of the browser when nobody chose one, fetches the catalog, populates store.
//   setLocale(code)  — persist locale via PATCH /api/settings, re-fetch catalog.

import { create } from "zustand";
import { immer } from "zustand/middleware/immer";

import { getI18n, getSettings, patchSettings } from "../api/client";

// ---------------------------------------------------------------------------
// State + action types
// ---------------------------------------------------------------------------

export interface I18nState {
  locale: string;
  catalog: Record<string, string>;
}

export interface I18nActions {
  initI18n(): Promise<void>;
  setLocale(code: string): Promise<void>;
}

export type I18nStore = I18nState & I18nActions;

/** The first language of the browser that the app has. There is one Chinese catalog, which a
 *  reader of either script gets along with better than with English. */
function browserLocale(): string {
  for (const language of navigator.languages) {
    if (/^zh\b/i.test(language)) return "zh_TW";
    if (/^en\b/i.test(language)) return "en";
  }
  return "en";
}

/** Counts the wishes for a language: an answer to an older one comes too late. */
let wishes = 0;

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

export const useI18nStore = create<I18nStore>()(
  immer((set) => ({
    locale: "en",
    catalog: {},

    async initI18n() {
      wishes += 1;
      const wish = wishes;
      let locale = browserLocale();
      try {
        const settings = await getSettings();
        const settingsLocale = settings["ui.locale"];
        if (typeof settingsLocale === "string" && settingsLocale.length > 0) {
          locale = settingsLocale;
        }
      } catch {
        // As if nobody had chosen one.
      }

      try {
        const response = await getI18n(locale);
        if (wish !== wishes) return;
        set((state) => {
          state.locale = response.locale;
          state.catalog = response.strings;
        });
      } catch {
        if (wish !== wishes) return;
        // Fall back: keep default "en" with empty catalog (fallbacks serve en text).
        set((state) => {
          state.locale = locale;
          state.catalog = {};
        });
      }
    },

    async setLocale(code: string) {
      wishes += 1;
      const wish = wishes;
      // Persist to settings first — best-effort. A failure here (e.g. a 422
      // on disk write) does NOT block the in-session switch, but it must NOT
      // be swallowed silently: an unlogged failure means the next reload
      // quietly forgets the choice with no trace (peer review B3).
      try {
        await patchSettings({ "ui.locale": code });
      } catch (err) {
        console.warn("Failed to persist ui.locale; switch is session-only:", err);
      }

      try {
        const response = await getI18n(code);
        if (wish !== wishes) return;
        set((state) => {
          state.locale = response.locale;
          state.catalog = response.strings;
        });
      } catch (err) {
        // If the locale fetch fails, flip the locale code with an empty catalog
        // (fallbacks render English) and surface the failure for traceability.
        console.warn("Failed to load catalog for locale", code, err);
        if (wish !== wishes) return;
        set((state) => {
          state.locale = code;
          state.catalog = {};
        });
      }
    },
  }))
);
