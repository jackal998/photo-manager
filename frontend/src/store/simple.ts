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
import { questionOf, type Agreed, type Rooms } from "@/lib/simple/question";
import type { ChosenPlaces, Clearing, Kind, Overview, Pair, Places } from "@/lib/simple/types";
import { CONNECTION_LOST_MSG } from "@/hooks/useScanSSE";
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
const BIN_POLL_MS = 2000;
/** To confirm "Empty Recycle Bin", and for Windows to do it. */
const BIN_POLLS = 45;
/** The app answers again within this time, or it is not there any more. One question is no
 *  proof: the computer may have slept since the last answer. */
const ANSWERS_WITHIN_MS = 10_000;
const MISSED_AT_LEAST = 4;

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
  /** What still fits in the Recycle Bins; null until that is known for this question. */
  rooms: Rooms | null;
  /** Paths the user kept since the page was opened, newest last. */
  keptNow: string[];
  /** Answers to "keep this one too" that are not in the list yet. */
  unsaved: number;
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
  /** Look into the Recycle Bins before the question. */
  lookAtBins(): Promise<void>;
  /** The same when the user is back from emptying one: for a while, or until everything fits. */
  followBins(): Promise<void>;
  clear(agreed: Agreed): Promise<void>;
  stopClearing(): void;
}

const textOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** What went wrong with a search, in words of this page. */
function noteOf(error: string): Note {
  if (error.startsWith("HTTP 409")) return { key: "start_busy" };
  if (error === CONNECTION_LOST_MSG) return { key: "start_lost" };
  const folder = /^Source directory not found: (.+)$/.exec(error);
  if (folder !== null) return { key: "start_away", params: { name: folder[1] } };
  return { key: "start_failed", params: { error } };
}

/** An app that was closed in the middle of a clearing first says what became of that. */
const firstStep = (result: Overview | null) => (result?.last?.interrupted ? "done" : homeOf(result));

/** The full screen, by its address: http://127.0.0.1:…/?all */
const opensAll = (): boolean => new URLSearchParams(window.location.search).has("all");

const withKept = (result: Overview, path: string, kept: boolean): Overview => ({
  ...result,
  pairs: result.pairs.map((pair) => (pair.copy.path === path ? { ...pair, kept } : pair)),
});

export const useSimple = create<SimpleState>()((set, get) => {
  // One after the other: the last answer about a file must be the last one saved.
  let saving: Promise<void> = Promise.resolve();
  let answers = 0;
  let notSaved = 0;
  let looks = 0;
  let follows = 0;
  let readingPlaces: Promise<void> | null = null;

  /** The list of the full screen, when its scan looked for copies; otherwise the own one. */
  async function readResult(): Promise<Overview | null> {
    const { path } = useAppStore.getState().manifest;
    const shown = path === null ? null : (await api.getCleaning(path)).found;
    return shown ?? (await api.getCleaning()).found;
  }

  /** As above, with all that the user kept, also while it was read. */
  async function readSaved(): Promise<Overview | null> {
    for (;;) {
      await saving;
      const before = answers;
      const result = await readResult();
      if (answers === before) return result;
    }
  }

  /** Again only when it failed. */
  async function placesRead(): Promise<void> {
    if (get().places !== null) return;
    const read = async () => {
      const [places, settings] = await Promise.all([
        api.getPlaces(),
        // Only the ticks of the last time.
        api.getSettings().catch(() => ({}) as Awaited<ReturnType<typeof api.getSettings>>),
      ]);
      set({ places, choice: firstChoice(places, settings["simple.places"] ?? null) });
    };
    readingPlaces ??= read().finally(() => (readingPlaces = null));
    await readingPlaces;
  }

  async function follow(): Promise<void> {
    let answered = Date.now();
    let missed = 0;
    for (;;) {
      try {
        const clearing = await api.getClearing();
        answered = Date.now();
        missed = 0;
        set({ clearing });
        if (!clearing.running) return;
      } catch (error) {
        missed += 1;
        if (missed >= MISSED_AT_LEAST && Date.now() - answered > ANSWERS_WITHIN_MS) throw error;
      }
      await wait(POLL_MS);
    }
  }

  async function finishClearing(listPath: string): Promise<void> {
    // No answer, or an app that was started again since and knows of no clearing.
    const isInterrupted = await follow().then(
      () => get().clearing?.list_path !== listPath,
      () => true
    );
    const failure = get().clearing?.error ?? null;
    const read = await api.getCleaning(listPath).then(({ found }) => found, () => null);
    if (isInterrupted) {
      const now = await api.getClearing().catch(() => null);
      if (now?.running && now.list_path === listPath) return finishClearing(listPath); // it is back
      if (read?.last?.interrupted) return set({ result: read, isNewForAll: true, step: "done", note: null });
      // It had not begun, or the app is not there: what is known of a clearing is about the one before.
      const shown = read ?? get().result;
      const result = shown && { ...shown, last: null };
      set({ result, isNewForAll: true, step: homeOf(result), note: { key: "run_interrupted" } });
      return;
    }
    // An error after the first files: `last` is about this clearing and not the one before.
    const hasStopped = failure !== null && read?.last?.interrupted === true && (get().clearing?.done ?? 0) > 0;
    const noteOfEnd = (): Note | null => {
      if (failure === "list_changed") return { key: "run_changed" };
      if (failure === "no_room") return { key: "run_no_room" };
      if (failure === "room_unknown") return { key: "run_room_unknown" };
      if (hasStopped && read?.last?.past_bin) return null; // the page says it, also when it is opened again
      // As GONE_FOR_GOOD in infrastructure/delete_service.py, with the file.
      if (failure?.startsWith("gone_for_good:")) {
        return { key: "run_past_bin", params: { path: failure.slice("gone_for_good:".length) } };
      }
      if (failure !== null) return { key: hasStopped ? "start_failed" : "run_failed", params: { error: failure } };
      // The files went. Only the numbers cannot be shown.
      return read === null ? { key: "run_unread" } : null;
    };
    const isDone = hasStopped || (failure === null && read?.last != null);
    set({ result: read, isNewForAll: true, step: isDone ? "done" : homeOf(read), note: noteOfEnd() });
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
    rooms: null,
    keptNow: [],
    unsaved: 0,
    note: null,

    async open() {
      try {
        // The names of the drives may come late, when one of them is asleep.
        const places = placesRead();
        places.catch(() => undefined);
        const [result, clearing] = await Promise.all([readResult(), api.getClearing()]);
        // The page was loaded again in the middle of a clearing.
        if (clearing.running && clearing.list_path !== undefined) {
          set({ result, clearing, step: "clearing" });
          await finishClearing(clearing.list_path);
          return;
        }
        if (result === null) await places;
        // A search of the full screen may be running, before this page was opened first.
        const isLooking = useAppStore.getState().scan.status === "running";
        set({ result, isNewForAll: result !== null, step: isLooking ? "looking" : firstStep(result) });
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
      const result = await readSaved().catch(() => before);
      const home = homeOf(result);
      const isOther =
        result?.list_path !== before?.list_path || result?.scanned.at !== before?.scanned.at;
      const stays =
        !isOther &&
        (step === "start" ||
          (step === "look" && result !== null && result.pairs.length > 0) || (step === "done" && result?.last != null));
      set({ result, step: stays ? step : home });
    },

    async toAll(options) {
      const { result, isNewForAll } = get();
      set({ view: "all", isAllBuilt: true, note: null });
      await saving;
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
      const tickThoseOfTheResult = () => {
        const { result, places, choice } = get();
        const folders = result?.scanned.folders ?? [];
        if (places !== null && folders.length > 0) get().choosePlaces(choiceOf(folders, places, choice));
      };
      set({ step: "start", note: null });
      if (get().places !== null) return tickThoseOfTheResult();
      placesRead().then(tickThoseOfTheResult, (error: unknown) => set({ note: noteOf(textOf(error)) }));
    },

    async startSearch(folders) {
      const outer = outerPlaces(folders);
      if (outer.length === 0) return;
      const names = outer.map((_, at) => `place ${at + 1}`);
      const search = newSearch(Date.now());
      set({ step: "looking", search, isStopping: false, note: null });
      try {
        await placesRead();
        const { places } = get();
        if (get().search !== search || places === null) return;
        await useAppStore.getState().startScan({
          sources: Object.fromEntries(outer.map((path, at) => [names[at], path])),
          recursive_map: Object.fromEntries(names.map((name) => [name, true])),
          output_path: places.list_path,
          auto_select_enabled: true,
          auto_select_aggressive_delete: true,
          // Without these the server takes what the user has set for the full window.
          auto_select_confirm_below: "high",
          // Empty: each rule as it comes with the app.
          auto_select_rules: {},
        });
        // Stop was pressed before there was a search to stop.
        if (get().step !== "looking") await get().stopSearch();
      } catch (error) {
        set({ search: null, step: "start", note: noteOf(textOf(error)) });
      }
    },

    async stopSearch() {
      if (useAppStore.getState().scan.status !== "running") {
        set({ step: "start", search: null, note: { key: "start_stopped" } });
        return;
      }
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
        unsaved: get().unsaved + 1,
        note: null,
      });
      answers += 1;
      saving = saving.then(() =>
        api.keepCopy(result.list_path, path, keep).catch((error: unknown) => {
          notSaved += 1;
          const now = get().result;
          set({
            result: now && withKept(now, path, !keep),
            note: { key: "see_keep_failed", params: { error: textOf(error) } },
          });
        })
      ).then(() => set({ unsaved: get().unsaved - 1 }));
      await saving;
    },

    ask(isAsking) {
      set({ isAsking, rooms: null });
      if (isAsking) void get().lookAtBins();
    },

    async lookAtBins() {
      looks += 1;
      const look = looks;
      const readAgain = async () => {
        const { result: before } = get();
        const result = await readSaved().catch(() => null);
        if (look === looks && result !== null && result.list_path === before?.list_path) set({ result });
      };
      // A drive that did not answer when the page was read may be there now.
      if (Object.values(get().result?.drives ?? {}).some(({ kind }) => kind === "away")) {
        await readAgain();
        if (look !== looks) return;
      }
      const drives = Object.entries(get().result?.drives ?? {})
        .filter(([, { kind, size }]) => kind === "bin" && size !== null)
        .map(([drive]) => drive);
      if (drives.length === 0) return set({ rooms: {} });
      // Without an answer nobody knows, and nothing goes into these bins.
      const rooms = await api.getBinRoom(drives).catch(() => null);
      if (look !== looks) return;
      if (rooms !== null && drives.some((drive) => !(drive in rooms))) {
        // A bin was turned off since: then the question is another one.
        await readAgain();
        if (look !== looks) return;
      }
      set({ rooms: rooms ?? {} });
    },

    async followBins() {
      follows += 1;
      const follow = follows;
      for (let at = 0; at < BIN_POLLS; at += 1) {
        await get().lookAtBins();
        const { isAsking, result, rooms } = get();
        if (!isAsking || result === null || follow !== follows) return;
        const { waiting, unknown } = questionOf(result, rooms ?? {});
        if (waiting.length + unknown.length === 0) return;
        await wait(BIN_POLL_MS);
        if (!get().isAsking || follow !== follows) return;
      }
    },

    async clear({ files, paths, goneDrives }) {
      const { result } = get();
      if (result === null) return;
      set({
        isAsking: false,
        isStopping: false,
        step: "clearing",
        clearing: { running: true, total: files, done: 0, bytes: 0 },
        note: null,
      });
      const before = notSaved;
      try {
        await saving;
        // Not what the user agreed to, or not any more. The note about the first is there.
        if (notSaved !== before) return set({ step: homeOf(get().result) });
        if (get().isStopping) return set({ step: homeOf(get().result), note: { key: "start_stopped" } });
        await api.startClearing(result.list_path, paths, files, goneDrives);
        // Stop was pressed before there was anything to stop.
        if (get().isStopping) get().stopClearing();
        await finishClearing(result.list_path);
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
  if (status === "failed") return toStart(noteOf(error ?? ""));
  if (outputPath === null) return toStart({ key: "start_empty" });
  try {
    // A scan of the full screen that looked for no copies leaves the last result.
    const found = (await api.getCleaning(outputPath)).found ?? (await api.getCleaning()).found;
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
