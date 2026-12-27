// The simple way through the app: choose places, wait, see one number, clear.
//
// It holds no list of its own: the server says what can go in a list
// (GET /api/cleaning), and the full screen shows the same list.

import { create } from "zustand";

import * as api from "@/api/client";
import type { Params } from "@/lib/simple/format";
import type { TextKey } from "@/lib/simple/english";
import { homeOf } from "@/lib/simple/numbers";
import { choiceOf, firstChoice, outerPlaces } from "@/lib/simple/places";
import { newSearch, noteStage, type SearchProgress } from "@/lib/simple/progress";
import type { Agreed } from "@/lib/simple/question";
import type { ChosenPlaces, Clearing, Kind, Overview, Pair, Places } from "@/lib/simple/types";
import { useAppStore } from "./useAppStore";

export type Step =
  | "wait"
  | "start"
  | "looking"
  | "found"
  | "nothing"
  | "look"
  | "clearing"
  | "done";

export type Tab = "examples" | Kind | "kept";

export interface Note {
  key: TextKey;
  params?: Params;
}

const POLL_MS = 400;
/** The app answers again within seconds, or it is not there any more. */
const POLLS_WITHOUT_ANSWER = 25;

interface SimpleState {
  view: "simple" | "all";
  /** The full screen is built when it is opened first, and kept from then on. */
  isAllBuilt: boolean;
  step: Step;
  tab: Tab;
  places: Places | null;
  choice: ChosenPlaces;
  result: Overview | null;
  /** The full screen does not show this result yet. */
  isNewForAll: boolean;
  search: SearchProgress | null;
  isStopping: boolean;
  clearing: Clearing | null;
  isAsking: boolean;
  /** Paths the user kept since the page was opened, newest last. */
  keptNow: string[];
  note: Note | null;

  open(): Promise<void>;
  refresh(): Promise<void>;
  toAll(options?: { similar: boolean }): Promise<void>;
  toSimple(): void;
  goTo(step: Step): void;
  goHome(): void;
  lookAt(tab: Tab): void;
  choosePlaces(choice: ChosenPlaces): void;
  otherPlaces(): void;
  startSearch(folders: readonly string[]): Promise<void>;
  stopSearch(): Promise<void>;
  keepToo(pair: Pair, keep: boolean): Promise<void>;
  ask(isAsking: boolean): void;
  clear(agreed: Agreed): Promise<void>;
  stopClearing(): void;
}

const textOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The full screen, by its address: http://127.0.0.1:…/?all */
const opensAll = (): boolean => new URLSearchParams(window.location.search).has("all");

const withKept = (result: Overview, path: string, kept: boolean): Overview => ({
  ...result,
  pairs: result.pairs.map((pair) => (pair.copy.path === path ? { ...pair, kept } : pair)),
});

export const useSimple = create<SimpleState>()((set, get) => {
  // One after the other: the last answer about a file must be the last one saved.
  let saving: Promise<void> = Promise.resolve();

  /** The list of the full screen, when its scan looked for copies; otherwise the own one. */
  async function readResult(): Promise<Overview | null> {
    const { path } = useAppStore.getState().manifest;
    const shown = path === null ? null : (await api.getCleaning(path)).found;
    return shown ?? (await api.getCleaning()).found;
  }

  async function readPlaces(): Promise<void> {
    const [places, settings] = await Promise.all([api.getPlaces(), api.getSettings()]);
    set({ places, choice: firstChoice(places, settings["simple.places"] ?? null) });
  }

  async function follow(): Promise<void> {
    let missed = 0;
    for (;;) {
      try {
        const clearing = await api.getClearing();
        missed = 0;
        set({ clearing });
        if (!clearing.running) return;
      } catch (error) {
        missed += 1;
        if (missed > POLLS_WITHOUT_ANSWER) throw error;
      }
      await wait(POLL_MS);
    }
  }

  async function finishClearing(): Promise<void> {
    await follow();
    const failure = get().clearing?.error ?? null;
    const result = await readResult();
    const isDone = failure === null && result?.last != null;
    const changed: Note = { key: "run_changed" };
    set({
      result,
      isNewForAll: true,
      step: isDone ? "done" : homeOf(result),
      note:
        failure === null
          ? null
          : failure === "list_changed"
            ? changed
            : { key: "run_failed", params: { error: failure } },
    });
  }

  return {
    view: opensAll() ? "all" : "simple",
    isAllBuilt: opensAll(),
    step: "wait",
    tab: "examples",
    places: null,
    choice: { chosen: [], added: [] },
    result: null,
    isNewForAll: false,
    search: null,
    isStopping: false,
    clearing: null,
    isAsking: false,
    keptNow: [],
    note: null,

    async open() {
      try {
        // The names of the drives may come late, when one of them is asleep.
        const placesRead = readPlaces();
        placesRead.catch(() => undefined);
        const [result, clearing] = await Promise.all([readResult(), api.getClearing()]);
        // The page was loaded again in the middle of a clearing.
        if (clearing.running) {
          set({ result, clearing, step: "clearing" });
          await finishClearing();
          return;
        }
        if (result === null) await placesRead;
        set({ result, isNewForAll: result !== null, step: homeOf(result) });
      } catch (error) {
        set({ step: "start", note: { key: "start_failed", params: { error: textOf(error) } } });
      }
    },

    async refresh() {
      if (useAppStore.getState().scan.status === "running") {
        set({ step: "looking" });
        return;
      }
      const { result: before, step } = get();
      const result = await readResult().catch(() => before);
      const home = homeOf(result);
      const isOther =
        result?.list_path !== before?.list_path || result?.scanned.at !== before?.scanned.at;
      const stays =
        !isOther &&
        (step === "start" || (step === "look" && home === "found") || (step === "done" && result?.last != null));
      set({ result, step: stays ? step : home });
    },

    async toAll(options) {
      const { result, isNewForAll } = get();
      set({ view: "all", isAllBuilt: true, note: null });
      const app = useAppStore.getState();
      if (result !== null && (isNewForAll || app.manifest.path === null)) {
        set({ isNewForAll: false });
        await app.loadManifest(result.list_path);
      }
      if (options?.similar) useAppStore.getState().setSimilarOnly(true);
    },

    toSimple() {
      set({ view: "simple" });
      if (get().step === "wait") void get().open();
      else void get().refresh();
    },

    goTo: (step) => set({ step, note: null }),

    goHome: () => {
      const { result } = get();
      set({ step: homeOf(result), note: null });
    },

    lookAt: (tab) => set({ step: "look", tab, note: null }),

    choosePlaces(choice) {
      set({ choice });
      // Only a convenience: without it the same tiles are ticked as last time.
      api.patchSettings({ "simple.places": choice }).catch(() => undefined);
    },

    otherPlaces() {
      const { result, places, choice } = get();
      const folders = result?.scanned.folders ?? [];
      if (places !== null && folders.length > 0) {
        get().choosePlaces(choiceOf(folders, places, choice));
      }
      set({ step: "start", note: null });
    },

    async startSearch(folders) {
      const { places } = get();
      const outer = outerPlaces(folders);
      if (places === null || outer.length === 0) return;
      const names = outer.map((_, at) => `place ${at + 1}`);
      set({ step: "looking", search: newSearch(Date.now()), isStopping: false, note: null });
      try {
        await useAppStore.getState().startScan({
          sources: Object.fromEntries(outer.map((path, at) => [names[at], path])),
          recursive_map: Object.fromEntries(names.map((name) => [name, true])),
          output_path: places.list_path,
          auto_select_enabled: true,
          auto_select_aggressive_delete: true,
        });
      } catch (error) {
        set({ step: "start", note: { key: "start_failed", params: { error: textOf(error) } } });
      }
    },

    async stopSearch() {
      set({ isStopping: true });
      await useAppStore
        .getState()
        .cancelScan()
        .catch(() => set({ isStopping: false }));
    },

    async keepToo(pair, keep) {
      const { path } = pair.copy;
      const { result } = get();
      if (result === null) return;
      const keptNow = get().keptNow.filter((one) => one !== path);
      set({
        result: withKept(result, path, keep),
        keptNow: keep ? [...keptNow, path] : keptNow,
        isNewForAll: true,
        note: null,
      });
      saving = saving.then(() =>
        api.keepCopy(result.list_path, path, keep).catch((error: unknown) => {
          const now = get().result;
          set({
            result: now && withKept(now, path, !keep),
            note: { key: "see_keep_failed", params: { error: textOf(error) } },
          });
        })
      );
      await saving;
    },

    ask: (isAsking) => set({ isAsking }),

    async clear({ files, goneDrives, leaveDrives }) {
      const { result } = get();
      if (result === null) return;
      // What the page shows now, whatever is saved or fails until it starts.
      const paths = result.pairs
        .filter((pair) => !pair.kept && !leaveDrives.includes(pair.drive))
        .map((pair) => pair.copy.path);
      set({
        isAsking: false,
        isStopping: false,
        step: "clearing",
        clearing: { running: true, total: files, done: 0, bytes: 0 },
        note: null,
      });
      try {
        await saving;
        await api.startClearing(result.list_path, paths, files, goneDrives);
        await finishClearing();
      } catch (error) {
        set({
          step: homeOf(get().result),
          note: { key: "run_failed", params: { error: textOf(error) } },
        });
      }
    },

    stopClearing() {
      set({ isStopping: true });
      api.stopClearing().catch(() => set({ isStopping: false }));
    },
  };
});

/** Follow the search that the store of the app runs. Returns the way to end that. */
export function followSearch(): () => void {
  return useAppStore.subscribe(({ scan }, before) => {
    if (scan === before.scan) return;
    const { search, view } = useSimple.getState();
    if (scan.status === "running") {
      const now = Date.now();
      const started = search === null || scan.taskId !== before.scan.taskId ? newSearch(now) : search;
      useSimple.setState({ search: noteStage(started, scan, now) });
      return;
    }
    if (before.scan.status !== "running") return;
    useSimple.setState({ search: null, isStopping: false });
    // In the full screen the dialog of the scan says how it ended.
    if (view === "simple") void searchEnded();
  });
}

async function searchEnded(): Promise<void> {
  const { scan, resetScan } = useAppStore.getState();
  const { status, outputPath, error } = scan;
  resetScan();
  const toStart = (note: Note) => useSimple.setState({ step: "start", note });
  if (status === "cancelled") return toStart({ key: "start_stopped" });
  if (status === "failed") return toStart({ key: "start_failed", params: { error: error ?? "" } });
  if (outputPath === null) return toStart({ key: "start_empty" });
  try {
    const { found } = await api.getCleaning(outputPath);
    useSimple.setState({
      result: found,
      isNewForAll: true,
      keptNow: [],
      tab: "examples",
      step: homeOf(found),
      note: null,
    });
  } catch (failure) {
    toStart({ key: "start_failed", params: { error: textOf(failure) } });
  }
}
