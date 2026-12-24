// Every press that writes goes through here. The window shows it before it is saved
// and the user presses on, so its answer can come when he is somewhere else. One rule:
//
//   - A lock the window had not read is asked about only when nothing was pressed
//     since. Otherwise nothing is asked, and nothing is ever sent again by itself.
//   - What was not saved is told, unless a later press that was saved has set the
//     same files.
//
// `last` counts the presses and the questions of the whole app: no question can
// stand over something newer.

import { ApiConflictError } from "../api/client";
import type { Group } from "../api/types";
import { ALSO, filesNotSaved } from "../lib/apiErrorText";
import { accumulateConfirmed } from "../lib/confirmedLocks";
import { NOT_LOADED, textOf, type ListOnScreen, type ListWrite } from "./listOnScreen";
import { touch } from "./touches";
import type { AppStore, ImmerSetFn, LockConflict } from "./types";

export interface Press<T> extends ListWrite<T> {
  /** The files it is about. */
  files: readonly string[];
  /** Begins the message when it is not saved; without it: the number of files. */
  name?: () => string;
  /**
   * The files whose marks it sets, and a word for a group it decides; with the
   * answer: those it has set. Without it no press before this one is replaced.
   */
  sets?: (answer?: T) => readonly string[];
  /** Puts the question on the screen; false: there is none. */
  ask?: (refusal: ApiConflictError) => boolean;
  /** Store changes as soon as it is known that it was not saved. */
  failed?: (state: AppStore) => void;
  /** It was saved, and only its answer got lost. */
  landed?: (state: AppStore) => void;
  /** Tells the failure somewhere else; false: it could not. */
  tell?: (error: unknown) => boolean;
  /** Not the user's: it follows a press by itself and leaves its message alone. */
  isTail?: boolean;
  /** The message that will offer its Undo. */
  undoId?: number;
  /** It is a decision for the whole group of `files`. */
  isDecision?: boolean;
  /** It takes a press back, so it is none itself for a later Undo (touches.ts). */
  isUndo?: boolean;
}

/**
 * "replaced": not saved, and a later press has set all of it. `isLast`: no later
 * press was about it, saved or not.
 */
export type Outcome =
  | { is: "saved" | "asked" | "replaced" }
  | { is: "failed"; error: unknown; isLast: boolean };

export interface Presses {
  send<T>(press: Press<T>): Promise<Outcome>;
  /** Count a press that is not sent here. */
  next(): number;
  last(): number;
  /** Ask the user, about this or (null) in a dialog of its own. */
  ask(question: LockConflict | null, also?: (state: AppStore) => void): true;
}

interface Sent {
  list: string;
  sets: () => ReadonlySet<string>;
  isLast: boolean;
}

interface Unsaved {
  own: Sent;
  /** What no later press has set. */
  left: readonly string[];
  settled: (left: readonly string[]) => void;
}

/** What a group decision sets besides the marks. */
export const lookAt = (filePaths: readonly string[]) => `look at ${filePaths[0]}`;

export const isLockRefusal = (error: unknown): error is ApiConflictError =>
  error instanceof ApiConflictError && error.code === "locked_paths";

/** For `LockConflict.notSaved`. */
export const stoppedByLock = (name: string) => `${name}: 409 Conflict: locked_paths`;

/** The question about a press on some files, to answer it for exactly these. */
export const aboutFiles = (
  manifestPath: string,
  files: readonly string[],
  lockedPaths: readonly string[],
  confirmedLocked: readonly string[] = []
) => ({
  // H1: rows confirmed before stay in the reopened dialog. The server names only
  // the others, so without this the next re-send would drop them.
  paths: accumulateConfirmed(confirmedLocked, files, lockedPaths),
  manifestPath,
  originalPaths: [...files],
  notSaved: stoppedByLock(filesNotSaved(files.length)),
});

/** Nobody has answered it: what it was about is not saved, and that is told. */
function dropQuestion({ manifest, execute }: AppStore): void {
  manifest.error = execute.lockConflict?.notSaved ?? manifest.error;
  execute.lockConflict = null;
  execute.prunePending = null;
}

/** Is it still what the question was about? If not, its answer may write nothing. */
export function stillStands(question: LockConflict, state: AppStore): boolean {
  const { op, manifestPath, originalPaths, undoId, undoesGroup } = question;
  if (manifestPath !== state.manifest.path) return false;
  if (op === "undo") return (undoesGroup ? state.groupDecision : state.toast)?.id === undoId;
  // The other ones are compared with the list when they are sent.
  if (op !== "decision" && op !== "remove") return true;
  return areIn(state.manifest.groups, originalPaths ?? []);
}

function areIn(groups: readonly Group[], files: readonly string[]): boolean {
  const inList = new Set(groups.flatMap((group) => group.items.map((row) => row.file_path)));
  return files.every((path) => inList.has(path));
}

export function createPresses(
  set: ImmerSetFn,
  get: () => AppStore,
  listOnScreen: ListOnScreen
): Presses {
  let last = 0;
  /** Without an answer, oldest first. */
  let onTheirWay: readonly Sent[] = [];
  let unsaved: readonly Unsaved[] = [];
  /** The messages on the screen, and the files that one of them counts. */
  let told: ReadonlyMap<string, string> = new Map();
  let toldFiles: ReadonlySet<string> = new Set();

  const next = () => (last += 1);
  const hasSome = ({ sets }: Sent, files: readonly string[]) =>
    files.length > 0 && files.some((file) => sets().has(file));

  /** A press has its answer: what was not saved before it may be known for good now. */
  function answered(own: Sent, nowSet: readonly string[]): void {
    onTheirWay = onTheirWay.filter((other) => other !== own);
    if (unsaved.length === 0) return;
    const now = new Set(nowSet);
    const all = unsaved.map((one) =>
      one.own.list === own.list ? { ...one, left: one.left.filter((f) => !now.has(f)) } : one
    );
    const waits = ({ own: { list }, left }: Unsaved) =>
      onTheirWay.some((other) => other.list === list && hasSome(other, left));
    unsaved = all.filter(waits);
    all.filter((one) => !waits(one)).forEach((one) => one.settled(one.left));
  }

  function tell<T>({ list, files, name, sets, tell }: Press<T>, left: readonly string[], error: unknown) {
    if (tell?.(error)) return;
    if (get().manifest.error === null) [told, toldFiles] = [new Map(), new Set()];
    if (name === undefined) toldFiles = new Set([...toldFiles, ...(sets ? left : files)]);
    const what = name?.() ?? filesNotSaved(toldFiles.size);
    told = new Map(told).set(name ? what : "files", `${what}: ${textOf(error)}`);
    listOnScreen.report(list, [...told.values()].join(ALSO));
  }

  async function notSaved<T>(args: Press<T>, own: Sent, error: unknown): Promise<Outcome> {
    const { list, change, sets = () => [], failed, landed } = args;
    const isRefused = error instanceof ApiConflictError;
    const read = isRefused ? undefined : listOnScreen.reread(list);
    const left = await new Promise<readonly string[]>((settled) => {
      unsaved = [...unsaved, { own, left: sets(), settled }];
      answered(own, []);
    });
    const isReplaced = left.length === 0 && sets().length > 0;
    if (!isReplaced && (await read)) {
      const { path, groups } = get().manifest;
      const isThere = change && path === list && areIn(groups, args.files);
      if (isThere && change(groups) === groups) {
        if (landed) set(landed);
        return { is: "saved" };
      }
    }
    if (failed && !isRefused) set(failed);
    if (isReplaced) return { is: "replaced" };
    tell(args, left, error);
    return { is: "failed", error, isLast: own.isLast };
  }

  async function send<T>(args: Press<T>): Promise<Outcome> {
    const mine = next();
    const { list, files, sets = () => [], ask, failed, pressed, isTail = false } = args;
    if (!isTail && args.isUndo !== true && files.length > 0) touch(list, files, args);
    let mySets: ReadonlySet<string> | undefined;
    const own: Sent = { list, sets: () => (mySets ??= new Set(sets())), isLast: true };
    for (const other of [...onTheirWay, ...unsaved.map((one) => one.own)]) {
      if (other.list === list && hasSome(other, sets())) other.isLast = false;
    }
    onTheirWay = [...onTheirWay, own];
    try {
      const answer = await listOnScreen.write({
        ...args,
        pressed: (state) => {
          // An error of an earlier press must not stand next to this one (#718).
          if (!isTail) {
            state.manifest.error = null;
            dropQuestion(state);
          }
          pressed?.(state);
        },
      });
      answered(own, sets(answer));
      return { is: "saved" };
    } catch (error) {
      // Only a refusal is sure to have saved nothing; for the others see `notSaved`.
      if (failed && error instanceof ApiConflictError) set(failed);
      if (textOf(error) === NOT_LOADED) {
        answered(own, sets());
        void listOnScreen.reread(list);
        listOnScreen.report(list, error);
        return { is: "saved" };
      }
      const mayAsk = last === mine && isLockRefusal(error) && listOnScreen.isOpen(list);
      if (!mayAsk || !ask?.(error)) return notSaved(args, own, error);
      answered(own, []);
      return { is: "asked" };
    }
  }

  return {
    send,
    next,
    last: () => last,
    ask(question, also) {
      next();
      // Asked before anything was sent. The other questions are about a press that was.
      if (question?.op === "decision" || question?.op === "decide-group") {
        const isDecision = question.op === "decide-group";
        touch(question.manifestPath, question.originalPaths, { isDecision });
      }
      set((state) => {
        dropQuestion(state);
        state.execute.lockConflict = question;
        also?.(state);
      });
      return true;
    },
  };
}
