// Every press that writes goes through here. The window shows it before it is saved
// and the user presses on, so its answer can come when he is somewhere else. One rule:
//
//   - A lock the window had not read is asked about only when nothing was pressed
//     since. Otherwise nothing is asked, and nothing is ever sent again by itself.
//   - What was not saved is told, unless a later press that was saved has set the
//     same files.
//   - Without an answer nobody knows. The list is read then, and says whether it is
//     there. While it cannot be read either, that is told, and what can take the
//     press back stays; the next read of the list says how it was.
//
// `last` counts the presses and the questions of the whole app: no question can
// stand over something newer.

import { ApiConflictError } from "../api/client";
import type { Group } from "../api/types";
import { filesNotSaved } from "../lib/apiErrorText";
import { accumulateConfirmed } from "../lib/confirmedLocks";
import { NOT_LOADED, textOf, type ListOnScreen, type ListWrite } from "./listOnScreen";
import { createPressMessages, type PressMessage } from "./pressMessages";
import { touch } from "./touches";
import type { AppStore, ImmerSetFn, LockConflict, UndoToast } from "./types";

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
  /** Tells it somewhere else; false: it could not. */
  tell?: (error: unknown, said: PressMessage["said"]) => boolean;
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
 * press was about it, saved or not. `later`: as soon as it is known; null: never.
 */
export type Outcome =
  | { is: "saved" | "asked" | "replaced" }
  | { is: "not known"; later: Promise<Outcome> | null }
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
  /** Not saved, or not known: what no later press has set. */
  left: readonly string[];
  /** Without an answer: what the next read of the list says about it. */
  found?: Found;
  /** It was missing for longer: the list could not be read at once, or the user has
   *  pressed on without it. When it turns up, that needs a word. */
  isMissed?: boolean;
}

type Found = "here" | "not here" | "cannot tell";

interface Waiting {
  own: Sent;
  untilSet: boolean;
  settled: () => void;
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

/** Nobody has answered it: what it was about is not saved. The caller tells that. */
function closeQuestion({ execute }: AppStore): void {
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

/** The message on the screen that offers this Undo. A decision has a new one when it is
 *  pressed again. */
function toastOf({ toast, groupDecision }: AppStore, undoId?: number): UndoToast | null {
  if (toast === null || undoId === undefined || toast.kind === "undone") return null;
  const isAboutGroup = toast.groupNumber !== null && groupDecision?.id === undoId;
  return toast.id === undoId || isAboutGroup ? toast : null;
}

/** Is it in the list? Only what no later press has set (`left`) can tell. */
function foundIn<T>(
  groups: Group[],
  { change, files, sets }: Press<T>,
  left: readonly string[]
): Found {
  if (change === undefined || !areIn(groups, files)) return "cannot tell";
  const wanted = change(groups);
  if (wanted === groups) return "here";
  if (sets === undefined) return "not here";
  const mustBe = new Set(left);
  const isHere = groups.every((group, i) => {
    const want = wanted[i];
    if (want === group) return true;
    const isLooked = group.items.some((row) => mustBe.has(lookAt([row.file_path])));
    if (isLooked && (want.handled ?? false) !== (group.handled ?? false)) return false;
    return group.items.every(
      (row, at) =>
        !mustBe.has(row.file_path) || want.items[at].user_decision === row.user_decision
    );
  });
  return isHere ? "here" : "not here";
}

export function createPresses(set: ImmerSetFn, listOnScreen: ListOnScreen): Presses {
  let last = 0;
  /** Without an answer, oldest first. */
  let onTheirWay: readonly Sent[] = [];
  /** With an error for an answer, until it is known what became of them. */
  let unsaved: readonly Sent[] = [];
  /** Those of them that wait for a later press. */
  let waiting: readonly Waiting[] = [];
  const messages = createPressMessages();

  const next = () => (last += 1);
  const hasSome = ({ sets }: Sent, files: readonly string[]) =>
    files.length > 0 && files.some((file) => sets().has(file));

  /** A later press was saved and has set all that this one did. */
  const isReplaced = (own: Sent) => own.left.length === 0 && own.sets().size > 0;

  /** A press has its answer: what was not saved before it may be known for good now. */
  function answered(own: Sent, nowSet: readonly string[]): void {
    onTheirWay = onTheirWay.filter((other) => other !== own);
    if (unsaved.length === 0) return;
    const now = new Set(nowSet);
    for (const one of unsaved) {
      if (one.list === own.list) one.left = one.left.filter((file) => !now.has(file));
    }
    const waits = ({ own: one, untilSet }: Waiting) =>
      untilSet
        ? !isReplaced(one)
        : onTheirWay.some((other) => other.list === one.list && hasSome(other, one.left));
    const settled = waiting.filter((one) => !waits(one));
    waiting = waiting.filter(waits);
    settled.forEach((one) => one.settled());
  }

  /** @param untilSet wait for a later press that sets it all, however long that takes */
  const laterOnes = (own: Sent, untilSet = false) =>
    new Promise<void>((settled) => {
      waiting = [...waiting, { own, untilSet, settled }];
      answered(own, []);
    });

  function say<T>(args: Press<T>, own: Sent, said: PressMessage["said"], error?: unknown) {
    const { list, name, files, sets } = args;
    const isOpen = said === "not known" && own.found === undefined;
    const [what, about] = [name?.(), sets ? own.left : files];
    set((state) =>
      messages.say(state, { about: own, list, said, name: what, files: about, error, isOpen })
    );
  }

  /**
   * The list has been read after a press that got no answer. What it says about the
   * press is on the screen together with the marks: the Undo of the press, or a message.
   */
  function lookFor<T>(args: Press<T>, own: Sent, error: unknown, groups: Group[]) {
    const { list, name, files, sets, undoId, isUndo, failed, landed, tell } = args;
    const found = foundIn(groups, args, own.left);
    own.found = found;
    const isToldThere = found === "cannot tell" && !isReplaced(own) && tell?.(error, "not known");
    const [what, about] = [name?.(), sets ? own.left : files];
    const message = { about: own, list, name: what, files: about };
    return (state: AppStore) => {
      const before = state.toast?.id;
      if (found === "not here" && isUndo !== true) failed?.(state);
      if (found === "here" || (found === "cannot tell" && isUndo !== true)) landed?.(state);
      const toast = toastOf(state, undoId);
      if (toast !== null) toast.isUnsure = false;
      if (found === "cannot tell" && isToldThere !== true && !isReplaced(own)) {
        messages.say(state, { ...message, said: "not known", error });
      }
      if (own.isMissed !== true || found !== "here") return;
      if (toast !== null || (state.toast !== null && state.toast.id !== before)) {
        messages.drop(state, own);
      } else {
        messages.say(state, { ...message, said: "saved after all" });
      }
    };
  }

  async function notSaved<T>(args: Press<T>, own: Sent, error: unknown): Promise<Outcome> {
    own.left = args.sets?.() ?? [];
    unsaved = [...unsaved, own];
    const isDone = () => void (unsaved = unsaved.filter((one) => one !== own));
    if (error instanceof ApiConflictError) {
      await laterOnes(own);
      isDone();
      return notHere(args, own, error);
    }
    const outcome = await lookAgain(args, own, error);
    if (outcome.is === "not known" && outcome.later !== null) void outcome.later.then(isDone);
    else isDone();
    return outcome;
  }

  /** Only the list can say what became of a press without an answer. */
  async function lookAgain<T>(args: Press<T>, own: Sent, error: unknown): Promise<Outcome> {
    const { list, undoId, isUndo, change, failed, tell } = args;
    let wasRead = () => {};
    const read = new Promise<void>((resolve) => (wasRead = resolve));
    const stop = listOnScreen.onceRead({
      list,
      read: (groups) => {
        wasRead();
        return lookFor(args, own, error, groups);
      },
      failed: () => void (own.isMissed = true),
    });
    const tried = listOnScreen.reread(list);
    await laterOnes(own);
    await Promise.race([read, tried]);
    // What can take it back stays, and so does the message.
    const mayRetry = isUndo === true || change === undefined;
    if (own.found !== undefined || isReplaced(own)) {
      stop();
      if (failed && mayRetry && own.found === "cannot tell") set(failed);
      return known(args, own, error);
    }
    set((state) => {
      if (mayRetry) failed?.(state);
      const toast = toastOf(state, undoId);
      if (toast !== null) toast.isUnsure = true;
    });
    if (tell?.(error, "not known") !== true) say(args, own, "not known", error);
    const later = Promise.race([read, laterOnes(own, true)]).then(() => {
      stop();
      waiting = waiting.filter((one) => one.own !== own);
      return known(args, own, error);
    });
    return { is: "not known", later };
  }

  /** The list has been read, or a later press has set it all. */
  async function known<T>(args: Press<T>, own: Sent, error: unknown): Promise<Outcome> {
    if (own.found === "here" && !isReplaced(own)) return { is: "saved" };
    await laterOnes(own);
    return own.found !== "cannot tell" || isReplaced(own)
      ? notHere(args, own, error)
      : { is: "not known", later: null };
  }

  function notHere<T>(args: Press<T>, own: Sent, error: unknown): Outcome {
    // A refusal has done this at once.
    if (args.failed && !(error instanceof ApiConflictError)) set(args.failed);
    if (isReplaced(own)) {
      set((state) => {
        const toast = toastOf(state, args.undoId);
        if (toast !== null) toast.isUnsure = false;
        messages.drop(state, own);
      });
      return { is: "replaced" };
    }
    if (args.tell?.(error, "not saved") !== true) say(args, own, "not saved", error);
    return { is: "failed", error, isLast: own.isLast };
  }

  async function send<T>(args: Press<T>): Promise<Outcome> {
    const mine = next();
    const { list, files, sets = () => [], ask, failed, pressed, isTail = false } = args;
    if (!isTail && args.isUndo !== true && files.length > 0) touch(list, files, args);
    let mySets: ReadonlySet<string> | undefined;
    const own: Sent = {
      list,
      sets: () => (mySets ??= new Set(sets())),
      isLast: true,
      left: [],
    };
    for (const other of [...onTheirWay, ...unsaved]) {
      if (other.list !== list || !hasSome(other, sets())) continue;
      other.isLast = false;
      if (args.isUndo !== true && unsaved.includes(other)) other.isMissed = true;
    }
    onTheirWay = [...onTheirWay, own];
    try {
      const answer = await listOnScreen.write({
        ...args,
        pressed: (state) => {
          // An error of an earlier press must not stand next to this one (#718).
          if (!isTail) {
            messages.startAgain(state, list, state.execute.lockConflict?.notSaved);
            closeQuestion(state);
          }
          pressed?.(state);
        },
      });
      answered(own, sets(answer));
      return { is: "saved" };
    } catch (error) {
      // Only a refusal is sure to have saved nothing; for the others see `lookFor`.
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
        const notSaved = state.execute.lockConflict?.notSaved;
        if (notSaved !== undefined) messages.startAgain(state, state.manifest.path, notSaved);
        closeQuestion(state);
        state.execute.lockConflict = question;
        also?.(state);
      });
      return true;
    },
  };
}
