// The lock questions of "Decide one by one". The app store has room for one, and the
// view goes on before a save has its answer, so two saves can both come back with a
// question. They are asked one after the other, each about its own group.

import type { LockConflict } from "./types";
import { useAppStore } from "./useAppStore";

/** So the second click of a double click does not answer the next one unread. */
const PAUSE_MS = 300;

interface Question<T> {
  about: T;
  conflict: LockConflict;
}

export interface LockQuestions<T> {
  /** The store has just put a question on the screen: it is about this. */
  asked(about: T): void;
  /** The one on the screen has its answer. Gives back what it was about. */
  answered(): T | null;
  /** The question of an Undo took the place: ask again when that is answered. */
  interrupted(): void;
  drop(): void;
}

/** @param isStillOpen Says no when the question has no point any more. */
export function createLockQuestions<T>(isStillOpen: (about: T) => boolean): LockQuestions<T> {
  let waiting: readonly Question<T>[] = [];
  let pause: ReturnType<typeof setTimeout> | undefined;

  function showFirst(): void {
    clearTimeout(pause);
    const { lockConflict: onScreen } = useAppStore.getState().execute;
    if (onScreen !== null && onScreen.decide?.source !== "view") {
      // The question of an Undo came in the pause: after that one.
      pause = setTimeout(showFirst, PAUSE_MS);
      return;
    }
    waiting = waiting.filter(({ about }) => isStillOpen(about));
    const lockConflict = waiting[0]?.conflict ?? null;
    if (onScreen === lockConflict) return;
    useAppStore.setState((s) => ({ ...s, execute: { ...s.execute, lockConflict } }));
  }

  return {
    asked(about) {
      const conflict = useAppStore.getState().execute.lockConflict;
      if (conflict?.decide?.source !== "view") return;
      if (waiting.some((question) => question.conflict === conflict)) return;
      waiting = [...waiting, { about, conflict }];
      // The new one lies over the one the user is reading: put that one back.
      if (waiting.length > 1) showFirst();
    },
    answered() {
      const first = waiting[0];
      waiting = waiting.slice(1);
      if (waiting.length > 0) pause = setTimeout(showFirst, PAUSE_MS);
      return first?.about ?? null;
    },
    interrupted() {
      if (waiting.length === 0) return;
      clearTimeout(pause);
      pause = setTimeout(showFirst, PAUSE_MS);
    },
    drop() {
      clearTimeout(pause);
      waiting = [];
    },
  };
}
