// Finding photos by words: whether it can be done, and the rounds of the search that is open.

import { create } from "zustand";

import * as api from "@/api/search";
import type { Answer, SearchStatus } from "@/api/search";
import {
  choose,
  clueOf,
  isAsking,
  questionOf,
  seenBefore,
  settle,
  unfold,
  unfoldChanges,
  withLine,
  type Changes,
  type Choice,
  type Clue,
} from "@/lib/library/rounds";

/** What was on the screen before a step, with what was picked and not used yet. ``found`` is null when it never came. */
interface Step {
  clue: Clue;
  found: Answer | null;
  changes: Changes;
}

interface SearchState {
  /** Null until it is known. */
  status: SearchStatus | null;
  /** Null while no search is open. */
  clue: Clue | null;
  found: Answer | null;
  /** The photos in front before the last step. */
  before: ReadonlySet<number> | null;
  /** What was picked since the last answer. */
  changes: Changes;
  past: readonly Step[];
  /** What stands in the field for one more line. */
  adding: string;
  isFinding: boolean;
  hasFailed: boolean;
  /** The photos behind the last one did not come. */
  isMoreMissing: boolean;

  look(): Promise<void>;
  start(): Promise<void>;
  pause(isPaused: boolean): Promise<void>;
  /** Somebody is about to type. */
  prepare(): void;

  /** Another topic. The year, the kind and the colour stand beside the field, so they stay as they are. */
  begin(text: string): void;
  /** The next round: what was picked counts, and ``change`` is made as well. */
  step(change?: (clue: Clue) => Partial<Clue>): void;
  /** Photos that were picked earlier are taken out again, and the next round starts at once. */
  drop(group: readonly number[]): void;
  back(): void;
  close(): void;
  choose(photo: number, choice: Choice): void;
  forget(): void;
  unfold(lead: number): void;
  add(typed: string): void;
  more(): Promise<void>;
}

const NOTHING = {
  clue: null,
  found: null,
  before: null,
  changes: new Map<number, Choice>(),
  past: [],
  adding: "",
  isFinding: false,
  hasFailed: false,
  isMoreMissing: false,
};

export const useSearch = create<SearchState>()((set, get) => {
  /** The number of the last question: an answer to one before it comes too late. */
  let turn = 0;
  let isReadingMore = false;

  async function find(clue: Clue, past: readonly Step[], isSameTopic: boolean, changes: Changes = new Map()): Promise<void> {
    const mine = ++turn;
    const last = get().found;
    const before = isSameTopic && last !== null ? seenBefore(last.groups, clue) : null;
    set({ clue, past, changes, hasFailed: false, isMoreMissing: false, isFinding: isAsking(clue) });
    if (!isAsking(clue)) return set({ found: null, before: null });
    try {
      const found = await api.findPhotos(questionOf(clue));
      if (mine === turn) set({ found, before, isFinding: false });
    } catch {
      if (mine === turn) set({ hasFailed: true, isFinding: false });
    }
  }

  /** And of the last question about the state: what was true before a click does not come back after it. */
  let stateTurn = 0;
  const told = async (ask: () => Promise<SearchStatus>) => {
    const mine = ++stateTurn;
    const status = await ask().catch(() => null);
    if (status !== null && mine === stateTurn) set({ status });
  };
  /** The steps to go back to, once another one is made. One that failed showed nothing. */
  function pastNow(): readonly Step[] {
    const { clue, found, changes, past, isFinding, hasFailed } = get();
    return clue === null || hasFailed ? past : [...past, { clue, found: isFinding ? null : found, changes }];
  }
  const shown = () => [...(get().found?.around ?? []), ...(get().found?.groups ?? [])];
  function goOn(changes: Changes, change: (clue: Clue) => Partial<Clue> = () => ({})): void {
    const { clue, adding, past } = get();
    if (clue === null) return;
    const settled = settle(clue, changes, shown());
    const next = { ...settled, more: withLine(settled, adding.trim()) };
    const then = { ...next, ...change(next) };
    // The same once more is no step: going back from it would show no difference.
    void find(then, JSON.stringify(then) === JSON.stringify(clue) ? past : pastNow(), true);
    set({ adding: "" });
  }

  return {
    status: null,
    ...NOTHING,

    look: () => told(api.getStatus),
    start: () => told(api.startSearch),
    pause: (isPaused) => told(() => api.pauseSearch(isPaused)),
    prepare: () => void told(api.prepareSearch),

    begin(text) {
      const { clue, adding } = get();
      const fresh = clueOf(text);
      const kept = clue === null ? {} : { year: clue.year, kind: clue.kind, colour: clue.colour };
      void find({ ...fresh, ...kept, more: withLine(fresh, adding.trim()) }, pastNow(), false);
      set({ adding: "" });
    },

    step: (change = () => ({})) => goOn(get().changes, change),

    drop(group) {
      const { clue, changes } = get();
      if (clue === null) return;
      goOn(group.reduce((now, one) => choose(one, "out", clue, now, shown()), changes));
    },

    back() {
      const past = [...get().past];
      const step = past.pop();
      if (step === undefined) return;
      if (step.found === null) return void find(step.clue, past, false, step.changes);
      turn += 1;
      set({ ...NOTHING, ...step, past });
    },

    close() {
      turn += 1;
      set(NOTHING);
    },

    choose(photo, choice) {
      const { clue } = get();
      if (clue === null) return;
      // A photo of which something else is said than of the one before it has to be seen.
      const lead = shown().find((group) => group.includes(photo))?.[0];
      if (lead !== undefined && lead !== photo) get().unfold(lead);
      set({ changes: choose(photo, choice, clue, get().changes, shown()) });
    },

    forget: () => set({ changes: new Map() }),

    unfold(lead) {
      const { found, changes } = get();
      if (found === null) return;
      set({
        changes: unfoldChanges(changes, shown(), lead),
        found: {
          ...found,
          groups: unfold(found.groups, lead),
          around: unfold(found.around, lead),
          minutes: found.minutes.flatMap((apart, at) => (found.around[at][0] === lead ? apart.map((one) => [one]) : [apart])),
        },
      });
    },

    add: (adding) => set({ adding }),

    async more() {
      const { clue, found, isFinding, hasFailed } = get();
      if (isReadingMore || isFinding || hasFailed || clue === null || found === null || found.next >= found.left) return;
      const mine = turn;
      isReadingMore = true;
      set({ isMoreMissing: false });
      try {
        const next = await api.findPhotos(questionOf(clue, found.next));
        const now = get().found;
        if (mine === turn && now !== null) {
          const groups = [...now.groups, ...next.groups];
          set({ found: { ...now, groups, next: next.next, unknown_place: [...now.unknown_place, ...next.unknown_place] } });
        }
      } catch {
        if (mine === turn) set({ isMoreMissing: true });
      } finally {
        isReadingMore = false;
      }
    },
  };
});
