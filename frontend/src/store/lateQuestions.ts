// The app has room for one lock question. A press is shown before it is saved, so a
// refusal can come back while the user reads a question about something else. The
// late one waits here until that one is gone.

import { ApiConflictError } from "../api/client";
import { lastFilesOf, standingOf, type Press } from "./latestDecision";
import { textOf } from "./listOnScreen";
import type { AppStore } from "./types";

/** So the second click of a double click does not answer the next one unread. */
const PAUSE_MS = 300;

type Subscribe = (changed: (now: AppStore, before: AppStore) => void) => () => void;

export interface LateQuestions {
  /**
   * Resolves when a question can be put on the screen: at once when none is open.
   * Much can have happened by then, so look again whether there is one to ask.
   * @param isFromView "Decide one by one" has its own order for its own questions.
   */
  turn(isFromView?: boolean): Promise<void>;
}

export const isLockRefusal = (error: unknown): error is ApiConflictError =>
  error instanceof ApiConflictError && error.code === "locked_paths";

/** An Undo that a lock stopped and that is not asked about. See lib/apiErrorText.ts. */
export const undoNotSaved = (error: unknown) =>
  isLockRefusal(error) ? `Undo not saved: ${textOf(error)}` : error;

export function createLateQuestions(get: () => AppStore, subscribe: Subscribe): LateQuestions {
  let waiting: readonly (() => void)[] = [];
  let pause: ReturnType<typeof setTimeout> | undefined;
  let isListening = false;

  const open = () => get().execute.lockConflict;

  function soon(): void {
    clearTimeout(pause);
    if (waiting.length > 0) pause = setTimeout(next, PAUSE_MS);
  }

  function next(): void {
    // Runs again when the question on the screen is gone.
    if (open() !== null) return;
    const [first, ...rest] = waiting;
    waiting = rest;
    first?.();
    // The first one may have nothing to ask any more.
    soon();
  }

  function listen(): void {
    if (isListening) return;
    isListening = true;
    subscribe(({ execute: now }, { execute: before }) => {
      if (now.lockConflict === null && before.lockConflict !== null) soon();
    });
  }

  return {
    turn(isFromView = false) {
      const isFree = open() === null || (isFromView && open()?.decide?.source === "view");
      if (isFree) return Promise.resolve();
      listen();
      return new Promise((resolve) => {
        waiting = [...waiting, resolve];
      });
    },
  };
}

/** What is left of a refused mark: a file the user has pressed for again is not its any more. */
export function leftToMark(press: Press, refusal: ApiConflictError) {
  const files = lastFilesOf(press);
  const isLeft = new Set(files);
  return { files, locked: (refusal.lockedPaths ?? []).filter((path) => isLeft.has(path)) };
}

/** A question about files the user has pressed for again must not be answered any more. */
export function dropOldQuestion(state: AppStore): void {
  const press = state.execute.lockConflict?.press;
  if (press && standingOf(press) !== "latest") state.execute.lockConflict = null;
}
