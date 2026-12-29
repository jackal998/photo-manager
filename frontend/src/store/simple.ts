// The simple way through the app: choose places, wait, see one number, clear.
//
// It holds no list of its own: the server says what can go in a list
// (GET /api/cleaning), and the full screen shows the same list.

import { create } from "zustand";

import * as api from "@/api/client";
import type { Params } from "@/lib/simple/format";
import type { TextKey } from "@/lib/simple/english";
import { homeOf, totalsOf } from "@/lib/simple/numbers";
import { choiceOf, firstChoice, outerPlaces } from "@/lib/simple/places";
import { newSearch, noteStage, type SearchProgress } from "@/lib/simple/progress";
import { questionOf, type Agreed, type Rooms } from "@/lib/simple/question";
import type { ChosenPlaces, Clearing, Kind, Overview, Pair, Part, Places } from "@/lib/simple/types";
import { CONNECTION_LOST_MSG } from "@/hooks/useScanSSE";
import { useAppStore } from "./useAppStore";

export type Step =
  | "wait"
  | "start"
  | "older"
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
/** Between two looks at a disk that is late. */
const LATE_MS = 1000;
const LATE_AT_MOST_MS = 16_000;
/** The list could not be read: it may be in use. */
const READ_AGAIN_MS = 1000;
/** The app answers again within this time, or it is not there any more. One question is no
 *  proof: the computer may have slept since the last answer. */
const ANSWERS_WITHIN_MS = 10_000;
const MISSED_AT_LEAST = 4;

/** One question, from "Clear" until it is closed. */
interface Asked {
  /** What it reads, one after the other: the list first, then the bins. */
  reading: Promise<void>;
  /** How often the user came back to it. */
  returns: number;
}

interface SimpleState {
  view: "simple" | "all";
  /** The full screen is built when it is opened first, and kept from then on. */
  isAllBuilt: boolean;
  step: Step;
  tab: Tab;
  places: Places | null;
  choice: ChosenPlaces;
  /** With the numbers of all pairs from the first moment; the long list of pairs follows. */
  result: Overview | null;
  /** The page is shown again, and its numbers may be old until the list is read. */
  isOld: boolean;
  /** The list cannot be read. One that is in use is tried again until it can. */
  unread: "busy" | "damaged" | null;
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
  /** Show the list as it is now. With all pairs here, none of them goes away for a moment. */
  refresh(part?: Part): Promise<void>;
  /** The pairs that the first answer left out. While the user is asked, the question reads them. */
  readRest(): Promise<void>;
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
  /** The user is back from emptying a Recycle Bin: look into them for a while, or until everything fits. */
  followBins(): Promise<void>;
  clear(agreed: Agreed): Promise<void>;
  stopClearing(): void;
}

const textOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

/** Then to read it again is of no use. */
const isDamaged = (error: unknown): boolean => textOf(error).includes("list_damaged");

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
const firstStep = (result: Overview | null) =>
  result?.last?.interrupted && !result.is_older ? "done" : homeOf(result);

/** The full screen, by its address: http://127.0.0.1:…/?all */
const opensAll = (): boolean => new URLSearchParams(window.location.search).has("all");

const withKept = (result: Overview, path: string, kept: boolean): Overview => ({
  ...result,
  pairs: result.pairs.map((pair) => (pair.copy.path === path ? { ...pair, kept } : pair)),
});

export const useSimple = create<SimpleState>()((set, get, store) => {
  // One after the other: the last answer about a file must be the last one saved.
  let saving: Promise<void> = Promise.resolve();
  let notSaved = 0;
  /** The question on the page. What was read for another one counts for nothing. */
  let asked: Asked | null = null;
  let returns = 0;
  let isReadingRest = false;
  let isTryingAgain = false;
  let isWaitingForDisk = false;
  let readingPlaces: Promise<void> | null = null;

  /** The list of the full screen, when its scan looked for copies; otherwise the own one. One of
   *  an older version only when the other does not count either. */
  async function readResult(part?: Part): Promise<Overview | null> {
    const { path } = useAppStore.getState().manifest;
    const shown = path === null ? null : (await api.getCleaning(path, part)).found;
    if (shown !== null && !shown.is_older) return shown;
    const own = (await api.getCleaning(undefined, part)).found;
    return own?.is_older ? (shown ?? own) : (own ?? shown);
  }

  /** Read, and apply the answer; but read again when the user, or another answer, has changed
   *  the result meanwhile. So an old answer never takes the place of a newer one. */
  async function update(read: () => Promise<Overview | null>, apply: (now: Overview | null) => void): Promise<void> {
    for (;;) {
      await saving;
      const { result } = get();
      const now = await read();
      if (get().result === result) return apply(now);
    }
  }

  /** All numbers at once, on the step where the user is as long as that has something to show. */
  function show(result: Overview | null, isSearchOver = false): void {
    const { result: before, step } = get();
    const { files, kept } = result === null ? { files: 0, kept: 0 } : totalsOf(result);
    const isOther =
      result?.list_path !== before?.list_path || result?.scanned.at !== before?.scanned.at;
    const stays =
      step === "clearing" ||
      (step === "looking" && !isSearchOver) ||
      (!isOther &&
        (step === "start" || (step === "look" && files + kept > 0) || (step === "done" && result?.last != null)));
    const home = before === null ? firstStep(result) : homeOf(result);
    set({ result, unread: null, step: stays ? step : home });
  }

  /** Before something is asked again by itself. While nobody looks at the page, nothing is. */
  async function pause(ms: number): Promise<void> {
    await wait(ms);
    while (get().view !== "simple" || document.hidden) await wait(READ_AGAIN_MS);
  }

  /** The page says so. A list in use is shown as soon as it can be read. */
  async function cannotRead(error: unknown): Promise<void> {
    if (isDamaged(error)) return leaveDamaged();
    set({ unread: "busy" });
    if (isTryingAgain) return;
    isTryingAgain = true;
    while (get().unread === "busy") {
      await pause(READ_AGAIN_MS);
      const { unread, step, search } = get();
      // A search or a clearing reads the list when it ends.
      if (unread === "busy" && step !== "clearing" && search === null) await get().refresh();
    }
    isTryingAgain = false;
  }

  /** Nothing can be cleared from a damaged list, so its last numbers go. */
  function leaveDamaged(): void {
    const { step } = get();
    const isBusy = step === "looking" || step === "clearing"; // these end by themselves
    set({ unread: "damaged", result: null, step: isBusy ? step : "start", note: null });
    placesRead().catch((error: unknown) => set({ note: noteOf(textOf(error)) }));
  }

  /** A disk has not answered. Less and less often: it may never do so. */
  async function waitForDisk(): Promise<void> {
    if (isWaitingForDisk) return;
    isWaitingForDisk = true;
    for (let ms = LATE_MS; get().result?.is_disk_late; ms = Math.min(2 * ms, LATE_AT_MOST_MS)) {
      await pause(ms);
      const { result, unread, step, search, isAsking } = get();
      const isFree = unread === null && step !== "clearing" && search === null && !isAsking;
      if (!isFree || !result?.is_disk_late) continue;
      // The short answer tells whether there is anything new to show.
      const now = await readResult("first").catch(() => null);
      if (now !== null && !now.is_disk_late) await get().refresh();
    }
    isWaitingForDisk = false;
  }

  /** The numbers of the page may be old: it shows none until the list is read. */
  async function readAgain(): Promise<void> {
    returns += 1;
    const at = returns;
    set({ isOld: true });
    await get().refresh("first");
    if (at === returns) set({ isOld: false });
  }

  /** The complete list as it is now, and every drive of it: what the question is about.
   *  False when the question is closed by then, or there is nothing to ask. */
  async function readForQuestion(mine: Asked): Promise<boolean> {
    const { result: before } = get();
    let now: Overview | null = null;
    try {
      const read = async () => (await api.getCleaning(before?.list_path, "question")).found;
      await update(read, (found) => {
        now = found;
        if (asked === mine) show(found);
      });
    } catch (error) {
      if (asked !== mine) return false;
      get().ask(false);
      set({ note: null }); // an older one would stand in front of this
      void cannotRead(error);
      return false;
    }
    if (asked !== mine) return false;
    if (now !== null && totalsOf(now).files > 0) return true;
    get().ask(false);
    set({ note: { key: "run_changed" } });
    return false;
  }

  /** How much room is in each bin whose size is known. */
  async function lookAtBins(mine: Asked): Promise<void> {
    if (asked !== mine) return;
    const drives = Object.entries(get().result?.drives ?? {})
      .filter(([, { kind, size }]) => kind === "bin" && size !== null)
      .map(([drive]) => drive);
    // Without an answer nobody knows, and nothing goes into these bins.
    const rooms = drives.length === 0 ? {} : await api.getBinRoom(drives).catch(() => null);
    if (asked !== mine) return;
    if (rooms !== null && drives.some((drive) => !(drive in rooms))) {
      // A bin was turned off since: then the question is another one.
      if (!(await readForQuestion(mine))) return;
    }
    set({ rooms: rooms ?? {} });
  }

  /** The list for the question once more, when a drive was away: it may have answered by now. */
  async function readAwayDrives(mine: Asked): Promise<void> {
    const isAway = Object.values(get().result?.drives ?? {}).some(({ kind }) => kind === "away");
    if (asked === mine && isAway) await readForQuestion(mine);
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

  store.subscribe(({ result }, before) => {
    if (result === before.result || result === null) return;
    if (result.rest !== null) void get().readRest();
    if (result.is_disk_late) void waitForDisk();
  });

  return {
    view: opensAll() ? "all" : "simple",
    isAllBuilt: opensAll(),
    step: "wait",
    tab: "examples",
    places: null,
    choice: { chosen: [], added: [] },
    result: null,
    isOld: false,
    unread: null,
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
        let failure: unknown = null;
        const reading = readResult().catch((error: unknown) => {
          failure = error;
          return null;
        });
        const [result, clearing] = await Promise.all([reading, api.getClearing()]);
        // The page was loaded again in the middle of a clearing.
        if (clearing.running && clearing.list_path !== undefined) {
          set({ result, clearing, step: "clearing" });
          await finishClearing(clearing.list_path);
          return;
        }
        if (result === null && failure === null) await places;
        // A search of the full screen may be running, before this page was opened first.
        const isLooking = useAppStore.getState().scan.status === "running";
        set({
          result,
          isNewForAll: failure !== null || (result !== null && !result.is_older),
          step: isLooking ? "looking" : firstStep(result),
        });
        if (failure === null) return;
        void cannotRead(failure);
        await places;
      } catch (error) {
        set({ step: "start", note: { key: "start_failed", params: { error: textOf(error) } } });
      }
    },

    async refresh(part = get().result?.rest === null ? "all" : "first") {
      if (useAppStore.getState().scan.status === "running") {
        set({ step: "looking" });
        return;
      }
      // A search that ended while the full screen was shown.
      const isSearchOver = get().step === "looking";
      try {
        await update(() => readResult(part), (now) => {
          // The question has read the list later than this.
          if (!get().isAsking) show(now, isSearchOver);
        });
      } catch (error) {
        // The last numbers stay: there are no others.
        if (isSearchOver) set({ step: "start" });
        void cannotRead(error);
      }
    },

    async readRest() {
      if (isReadingRest) return;
      isReadingRest = true;
      const isWanted = () => (get().result?.rest ?? null) !== null && !get().isAsking;
      while (isWanted()) {
        try {
          await saving;
          const { result } = get();
          const { found } = await api.getCleaning(result?.list_path, "all");
          if (get().result === result && isWanted()) show(found);
        } catch (error) {
          if (isDamaged(error)) {
            void cannotRead(error);
            break;
          }
          await pause(READ_AGAIN_MS);
        }
      }
      isReadingRest = false;
    },

    async toAll(options) {
      const { result, isNewForAll } = get();
      set({ view: "all", isAllBuilt: true, note: null });
      await saving;
      const app = useAppStore.getState();
      // The marks in a list of an older version ask for less proof: nobody gets them unasked.
      if (result !== null && !result.is_older && (isNewForAll || app.manifest.path === null)) {
        set({ isNewForAll: false });
        await app.loadManifest(result.list_path);
      }
      if (options?.similar) useAppStore.getState().setSimilarOnly(true);
    },

    toSimple() {
      if (get().step === "wait") {
        set({ view: "simple" });
        void get().open();
        return;
      }
      set({ view: "simple" });
      void readAgain();
    },

    goTo: (step) => set({ step, note: null }),

    goHome: () => {
      const { result, step } = get();
      set({ step: homeOf(result), note: null });
      if (step === "start") void readAgain(); // the user may have been there for long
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
      asked = null;
      set({ isAsking, rooms: null });
      if (!isAsking) return void get().readRest();
      const mine: Asked = { reading: Promise.resolve(), returns: 0 };
      asked = mine;
      mine.reading = readForQuestion(mine).then((isOpen) => (isOpen ? lookAtBins(mine) : undefined));
    },

    async followBins() {
      const mine = asked;
      if (mine === null) return;
      mine.returns += 1;
      const at = mine.returns;
      const isOver = () => asked !== mine || at !== mine.returns;
      mine.reading = mine.reading.then(() => readAwayDrives(mine));
      for (let polls = 0; polls < BIN_POLLS; polls += 1) {
        mine.reading = mine.reading.then(() => lookAtBins(mine));
        await mine.reading;
        const { result, rooms } = get();
        if (isOver() || result === null) return;
        const { waiting, unknown } = questionOf(result, rooms ?? {});
        // A drive that is still away is not asked each time: that would wake a NAS again and again.
        if (waiting.length + unknown.length === 0) return;
        await wait(BIN_POLL_MS);
        if (isOver()) return;
      }
    },

    async clear({ files, paths, goneDrives, awayDrives }) {
      const { result } = get();
      // Never on a part of the list.
      if (result === null || result.rest !== null) return;
      asked = null;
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
        await api.startClearing(result.list_path, paths, files, goneDrives, awayDrives);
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
      unread: null,
      note: null,
    });
  } catch {
    // The search is over. Only its result cannot be read yet.
    useSimple.setState({ result: null, isNewForAll: true, keptNow: [], tab: "examples", step: "start", note: null });
    void useSimple.getState().refresh();
  }
}
