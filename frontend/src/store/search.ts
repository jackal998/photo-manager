// Finding photos by words: whether it can be done, and the rounds of the search that is open.

import { create } from "zustand";

import * as api from "@/api/search";
import type { Answer, SearchStatus } from "@/api/search";
import { choose, clueOf, isAsking, questionOf, seenBefore, settle, unfold, type Changes, type Choice, type Clue } from "@/lib/library/rounds";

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
  /** The steps to go back to. */
  past: readonly Clue[];
  isFinding: boolean;
  hasFailed: boolean;

  look(): Promise<void>;
  start(): Promise<void>;
  pause(isPaused: boolean): Promise<void>;
  /** Somebody is about to type. */
  prepare(): void;

  /** Another topic. */
  begin(text: string): void;
  /** The next round: what was picked counts, and ``change`` is made as well. */
  step(change?: (clue: Clue) => Partial<Clue>): void;
  back(): void;
  close(): void;
  choose(photo: number, choice: Choice): void;
  forget(): void;
  unfold(lead: number): void;
  more(): Promise<void>;
}

const NOTHING = {
  clue: null,
  found: null,
  before: null,
  changes: new Map<number, Choice>(),
  past: [],
  isFinding: false,
  hasFailed: false,
};

export const useSearch = create<SearchState>()((set, get) => {
  /** The number of the last question: an answer to one before it comes too late. */
  let turn = 0;
  let isReadingMore = false;

  async function find(clue: Clue, past: readonly Clue[]): Promise<void> {
    const mine = ++turn;
    const last = get().found;
    const before = past.length > 0 && last !== null ? seenBefore(last.groups, clue) : null;
    set({ clue, past, changes: new Map(), hasFailed: false, isFinding: isAsking(clue) });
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
  const shown = () => [...(get().found?.around ?? []), ...(get().found?.groups ?? [])];

  return {
    status: null,
    ...NOTHING,

    look: () => told(api.getStatus),
    start: () => told(api.startSearch),
    pause: (isPaused) => told(() => api.pauseSearch(isPaused)),
    prepare: () => void told(api.prepareSearch),

    begin: (text) => void find(clueOf(text), []),

    step(change = () => ({})) {
      const { clue, changes, past } = get();
      if (clue === null) return;
      const settled = settle(clue, changes, shown());
      void find({ ...settled, ...change(settled) }, [...past, clue]);
    },

    back() {
      const past = [...get().past];
      const clue = past.pop();
      if (clue !== undefined) void find(clue, past);
    },

    close() {
      turn += 1;
      set(NOTHING);
    },

    choose(photo, choice) {
      const { clue, changes } = get();
      if (clue !== null) set({ changes: choose(photo, choice, clue, changes, shown()) });
    },

    forget: () => set({ changes: new Map() }),

    unfold(lead) {
      const { found } = get();
      if (found !== null) set({ found: { ...found, groups: unfold(found.groups, lead) } });
    },

    async more() {
      const { clue, found, isFinding } = get();
      if (isReadingMore || isFinding || clue === null || found === null || found.next >= found.left) return;
      const mine = turn;
      isReadingMore = true;
      try {
        const next = await api.findPhotos(questionOf(clue, found.next));
        const now = get().found;
        if (mine === turn && now !== null) {
          const groups = [...now.groups, ...next.groups];
          set({ found: { ...now, groups, next: next.next, unknown_place: [...now.unknown_place, ...next.unknown_place] } });
        }
      } catch {
        // The end of the page asks again when it comes near.
      } finally {
        isReadingMore = false;
      }
    },
  };
});
