// The lock questions of "Decide one by one". The app store has room for one, and the
// view goes on before a save has its answer, so two saves can both come back with a
// question. They are asked one after the other, each about its own group, and only
// as long as the user has not decided that group again.

import { standingOf } from "./latestDecision";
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
  drop(): void;
}

const standing = ({ press }: LockConflict) => (press ? standingOf(press) : "latest");
const onScreen = () => useAppStore.getState().execute.lockConflict;

/** @param untold This was not saved, and it will not be asked about any more. */
export function createLockQuestions<T>(untold: (about: T) => void): LockQuestions<T> {
  let waiting: readonly Question<T>[] = [];
  let pause: ReturnType<typeof setTimeout> | undefined;

  function dropOld(): void {
    const old = waiting.filter(({ conflict }) => standing(conflict) !== "latest");
    waiting = waiting.filter((question) => !old.includes(question));
    // Of a replaced one there is nothing to say: the newer decision counts.
    old
      .filter(({ conflict }) => standing(conflict) === "passed-over")
      .forEach(({ about }) => untold(about));
  }

  function showFirst(): void {
    clearTimeout(pause);
    dropOld();
    const now = onScreen();
    // Somebody else's question comes first; this runs again when it is gone.
    if (now !== null && now.decide?.source !== "view") return;
    const lockConflict = waiting[0]?.conflict ?? null;
    if (now === lockConflict) return;
    useAppStore.setState((s) => ({ ...s, execute: { ...s.execute, lockConflict } }));
  }

  // Answered, or taken back because the group was decided again: the next one.
  useAppStore.subscribe(({ execute: now }, { execute: before }) => {
    if (now.lockConflict !== null || before.lockConflict === null) return;
    if (waiting.length === 0) return;
    clearTimeout(pause);
    pause = setTimeout(showFirst, PAUSE_MS);
  });

  return {
    asked(about) {
      const conflict = onScreen();
      if (conflict?.decide?.source !== "view") return;
      if (waiting.some((question) => question.conflict === conflict)) return;
      waiting = [...waiting, { about, conflict }];
      // The new one lies over the one the user is reading: put that one back.
      showFirst();
    },
    answered() {
      dropOld();
      const first = waiting[0];
      waiting = waiting.slice(1);
      return first?.about ?? null;
    },
    drop() {
      clearTimeout(pause);
      waiting = [];
    },
  };
}
