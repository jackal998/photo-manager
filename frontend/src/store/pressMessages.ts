// What the user is told about his presses that have no good answer. Three things, told
// apart: "not saved", "not known" (no read of the list could tell yet), and "saved
// after all", when a later read finds what was not known before.
//
// A press clears what the ones before it had to say. Only "not known" stays, until the
// list has been read: nobody may meet a mark that no message has ever explained.

import { ALSO, filesNotSaved, saidOf } from "../lib/apiErrorText";
import { inOtherList, textOf } from "./listOnScreen";
import type { AppStore, LockConflict } from "./types";

type Said = "not saved" | "not known" | "saved after all";

export interface PressMessage {
  /** The press, or the question, that it is about. */
  about: object;
  list: string | null;
  said: Said;
  /** "Group 1 not saved"; without it: the number of files. */
  name?: string;
  files?: readonly string[];
  error?: unknown;
  /** It stays when the user presses on. */
  isOpen?: boolean;
}

/** A question about files is counted together with the other files, so it has no name. */
function leftOpen({ notSaved, originalPaths }: LockConflict): Partial<PressMessage> {
  const files = [...(originalPaths ?? [])]; // The state it is from is only a draft.
  const [what, error] = [`${filesNotSaved(files.length)}: `, notSaved ?? ""];
  return error.startsWith(what) ? { files, error: error.slice(what.length) } : { name: error };
}

export function createPressMessages() {
  let all: readonly PressMessage[] = [];
  /** What stands on the screen, when it is from here. */
  let shown: string | null = null;

  function text(): string | null {
    const lines = new Map<string, string>();
    for (const { said, name, error } of all) {
      const files = all
        .filter((one) => one.name === undefined && one.said === said)
        .flatMap((one) => one.files ?? []);
      const what = saidOf(name ?? filesNotSaved(new Set(files).size), said);
      lines.set(
        name === undefined ? said : what,
        error === undefined ? what : `${what}: ${textOf(error)}`
      );
    }
    return all.length > 0 ? [...lines.values()].join(ALSO) : null;
  }

  function show(state: AppStore, list: string | null): void {
    const now = text();
    shown = now !== null && state.manifest.path !== list ? inOtherList(now) : now;
    state.manifest.error = shown;
  }

  const stillOpen = (list: string | null) =>
    all.filter((one) => one.isOpen === true && one.list === list);

  return {
    /** The user presses: `question` is one that he has left without an answer. */
    startAgain(state: AppStore, list: string | null, question: LockConflict | null): void {
      all = stillOpen(list);
      if (question?.notSaved !== undefined) {
        all = [...all, { about: {}, list, said: "not saved", ...leftOpen(question) }];
      }
      show(state, list);
    },

    say(state: AppStore, message: PressMessage): void {
      if (state.manifest.error === null) all = stillOpen(state.manifest.path);
      all = [...all.filter((one) => one.about !== message.about), message];
      show(state, message.list);
    },

    /** There is nothing to say about this press any more. */
    drop(state: AppStore, about: object): void {
      const isShown = shown !== null && state.manifest.error === shown;
      all = all.filter((one) => one.about !== about);
      if (isShown) show(state, all.at(-1)?.list ?? null);
    },
  };
}
