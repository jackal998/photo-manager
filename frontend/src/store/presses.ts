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
import { clipsLeftWith } from "../lib/clipsInList";
import { accumulateConfirmed } from "../lib/confirmedLocks";
import { isGroupToast } from "./decidedGroup";
import { NOT_LOADED, textOf, type ListOnScreen, type ListWrite } from "./listOnScreen";
import { areIn, foundIn, type Found } from "./pressInList";
import { createPressMessages, type PressMessage } from "./pressMessages";
import { touch } from "./touches";
import type { AppStore, ImmerSetFn, LockConflict, UndoToast } from "./types";

export interface Press<T> extends ListWrite<T> {
  /** The files it is about. */
  files: readonly string[];
  /** Begins the message when it is not saved; without it: the number of files.
   *  @param groups the list that comes to the screen with it */
  name?: (groups?: readonly Group[]) => string;
  /**
   * The files whose marks it sets, and a word for a group it decides; with the
   * answer: those it has set. Without it no press before this one is replaced.
   */
  sets?: (answer?: T) => readonly string[];
  /** Puts the question on the screen; false: there is none. */
  ask?: (refusal: ApiConflictError) => boolean;
  /** Store changes as soon as it is known that it was not saved. */
  failed?: (state: AppStore) => void;
  /** It marks `files`. The way of grouping can have changed since the user saw them. */
  isMark?: boolean;
  /** It was saved, and only its answer got lost. */
  landed?: (state: AppStore) => void;
  /** Tells it somewhere else; false: it could not. */
  tell?: (error: unknown, said: PressMessage["said"]) => boolean;
  /** Not the user's: it follows a press by itself and leaves its message alone. */
  isTail?: boolean;
  /** The message that will offer its Undo. */
  undoId?: number;
  /** Reads what `send` has to know besides the list. When that fails nothing goes out. */
  readsFirst?: (groups: Group[]) => Promise<void>;
  /** It is a decision for the whole group of `files`. */
  isDecision?: boolean;
  /** It takes a press back, so it is none itself for a later Undo (touches.ts). */
  isUndo?: boolean;
}

/**
 * "replaced": not saved, and a later press has set all of it, or there was no need.
 * `isLast`: no later press was about it, saved or not. `later`: once known; null: never.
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
  /** A decision for a group that cannot be made now: nothing is sent, and it is told. */
  cannot(press: { list: string; files: readonly string[]; name: string; error: unknown }): void;
  /** All is as this press wants it: nothing is sent, and older messages go. */
  alreadySo(list: string): void;
  /** Ask the user, about this or (null) in a dialog of its own. */
  ask(question: LockConflict | null, also?: (state: AppStore) => void): true;
}

interface Sent {
  /** Counts the presses. */
  at: number;
  list: string;
  sets: () => ReadonlySet<string>;
  isLast: boolean;
  isUndo?: boolean;
  /** What later presses are about, saved or not. */
  over?: ReadonlySet<string>;
  /** Not saved, or not known: what no later press has set. */
  left: readonly string[];
  /** Without an answer: what the next read of the list says about it. */
  found?: Found;
  /** It was missing for longer: the list could not be read at once, or the user has
   *  pressed on without it. When it turns up, that needs a word. */
  isMissed?: boolean;
  /** The list when its request went out. An Undo's does not when the list cannot be
   *  read before it. */
  sentTo?: Group[];
}

interface Waiting {
  own: Sent;
  untilSet: boolean;
  settled: () => void;
}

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

/**
 * What an answer to Execute's question sends. A photo that is left out for its lock
 * stays, so a clip that was marked with it is left out too.
 */
export function answeredExecute(
  { paths: locked, originalPaths, agreed, forGood }: LockConflict,
  isUnlocking: boolean,
  groups: readonly Group[]
) {
  const scope = originalPaths ?? [];
  if (isUnlocking) return { scopePaths: scope, confirmedLocked: locked, agreed, forGood };
  const lockedOnes = new Set(locked);
  const left = new Set([...locked, ...clipsLeftWith(groups, lockedOnes)]);
  return { scopePaths: scope.filter((path) => !left.has(path)), agreed, forGood };
}

/**
 * What an answer to the question about marks, about a Skip or about its Undo sends
 * (`setDecisions`, `removeFromList`, `restoreToReview`): the files that the user has
 * chosen. Their clips go along again by themselves, except the locked ones when only the
 * unlocked files are to change.
 */
export function answeredMarks(question: LockConflict, isUnlocking: boolean) {
  const { paths: locked, originalPaths, clipPaths = [], pendingDecision = "" } = question;
  const left = new Set(isUnlocking ? clipPaths : [...clipPaths, ...locked]);
  return {
    paths: (originalPaths ?? []).filter((path) => !left.has(path)),
    decision: pendingDecision,
    opts: isUnlocking ? { confirmedLocked: [...locked] } : { leftForLock: [...locked] },
  };
}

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

/** The message on the screen that offers this Undo. A decision has a new one when it is
 *  pressed again. */
function toastOf({ toast, groupDecision }: AppStore, undoId?: number): UndoToast | null {
  if (toast === null || undoId === undefined || toast.kind === "undone") return null;
  const isAboutGroup = isGroupToast(toast) && groupDecision?.id === undoId;
  return toast.id === undoId || isAboutGroup ? toast : null;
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
  /** An error of an earlier press must not stand next to this one (#718). */
  function startAgain(state: AppStore, list: string): void {
    messages.startAgain(state, list, state.execute.lockConflict);
    closeQuestion(state);
  }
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

  /** The files a message counts: without the words for groups, all when only these are left. */
  function filesIn(left: readonly string[], files: readonly string[]): readonly string[] {
    const all = new Set(files);
    const some = left.filter((one) => all.has(one));
    return some.length > 0 ? some : files;
  }

  function say<T>(args: Press<T>, own: Sent, said: PressMessage["said"], error?: unknown) {
    const { list, name, files, sets } = args;
    const isOpen = said === "not known" && own.found === undefined;
    const [what, about] = [name?.(), sets ? filesIn(own.left, files) : files];
    set((state) =>
      messages.say(state, { about: own, list, said, name: what, files: about, error, isOpen })
    );
  }

  /** What the list says about a press, and of which files (`left`). */
  function lookedUp<T>(args: Press<T>, own: Sent, groups: Group[]) {
    const isSetBy = (others: readonly Sent[], file: string) =>
      others.some((one) => one.list === own.list && one.at > own.at && one.sets().has(file));
    // The user has pressed something else on it, and that was not saved.
    const isBack = (file: string) => own.over?.has(file) === true && !isSetBy(onTheirWay, file);
    if (own.left.some(isBack)) own.isMissed = true;
    // What a later one has set, that nobody knows about either, says nothing about this.
    const sent = unsaved.filter((other) => other.sentTo !== undefined);
    const sure = own.left.filter((file) => !isSetBy(sent, file));
    const left = sure.length > 0 ? sure : own.left;
    const inList = foundIn(groups, args, left, own.sentTo, own.left);
    const neverLeft: Found = inList === "here" ? "no need" : "not here";
    return { found: own.sentTo !== undefined ? inList : neverLeft, left };
  }

  /**
   * The list has been read after a press that got no answer. What it says about the
   * press is on the screen together with the marks: the Undo of the press, or a message.
   */
  function lookFor<T>(args: Press<T>, own: Sent, error: unknown, groups: Group[]) {
    const { list, name, files, sets, undoId, isUndo, failed, landed, tell } = args;
    const { found, left } = lookedUp(args, own, groups);
    own.found = found;
    const isToldThere = found === "cannot tell" && !isReplaced(own) && tell?.(error, "not known");
    const [what, about] = [name?.(groups), sets ? filesIn(left, files) : files];
    const message = { about: own, list, name: what, files: about };
    // Their answers can put another Undo in the place of this one at any time.
    const hasOthers = [...onTheirWay, ...unsaved].some(
      (other) => other !== own && other.isUndo !== true
    );
    return (state: AppStore) => {
      const before = state.toast?.id;
      if (found === "not here" && isUndo !== true) failed?.(state);
      if (found === "here" || (found === "cannot tell" && isUndo !== true)) landed?.(state);
      const toast = toastOf(state, undoId);
      if (toast !== null) toast.isUnsure = false;
      if (found === "no need" || isToldThere === true || isReplaced(own)) {
        messages.drop(state, own);
      } else if (found === "cannot tell") {
        messages.say(state, { ...message, said: "not known", error });
      }
      // In a list that was closed meanwhile it comes up later, without its Undo.
      const isMissed = own.isMissed === true || state.manifest.path !== list;
      if (!isMissed || found !== "here" || isReplaced(own)) return;
      const isNew = state.toast !== null && state.toast.id !== before;
      if (!hasOthers && (toast !== null || isNew)) {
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
    // The list could not be read before it, so it never went out. The screen is without it
    // already, and older marks can be back there: do not wait for one more read.
    const isUnsent = own.sentTo === undefined;
    if (isUnsent && tell?.(error, "not known") !== true) say(args, own, "not known", error);
    let wasRead = () => {};
    const read = new Promise<void>((resolve) => (wasRead = resolve));
    const stop = listOnScreen.onceRead({
      list,
      read: (groups) => {
        wasRead();
        return lookFor(args, own, error, groups);
      },
      missed: () => void (own.isMissed = true),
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
    // When its list is open again, that read is the first one.
    own.isMissed = true;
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
    if (own.found === "no need") {
      if (args.failed) set(args.failed);
      return { is: "replaced" };
    }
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

  function isAnyNotShown(files: readonly string[]): boolean {
    const missing = new Set(files);
    for (const { items } of listOnScreen.shown()) {
      for (const row of items) missing.delete(row.file_path);
      if (missing.size === 0) return false;
    }
    return missing.size > 0;
  }

  async function send<T>(args: Press<T>): Promise<Outcome> {
    const mine = next();
    const { list, files, sets = () => [], ask, failed, pressed, isTail = false } = args;
    if (!isTail && args.isUndo !== true && files.length > 0) {
      const { undoId, isDecision } = args;
      const action = undoId === undefined ? undefined : { undoId, shown: listOnScreen.shown() };
      touch(list, files, { action, isDecision });
    }
    let mySets: ReadonlySet<string> | undefined;
    const own: Sent = {
      at: mine,
      list,
      sets: () => (mySets ??= new Set(sets())),
      isLast: true,
      isUndo: args.isUndo,
      left: [],
    };
    for (const other of [...onTheirWay, ...unsaved]) {
      if (other.list !== list || !hasSome(other, sets())) continue;
      other.isLast = false;
      other.over = new Set([...(other.over ?? []), ...sets()]);
      if (args.isUndo !== true && unsaved.includes(other)) other.isMissed = true;
    }
    onTheirWay = [...onTheirWay, own];
    try {
      const answer = await listOnScreen.write({
        ...args,
        send: async (groups, ...undo) => {
          if (args.readsFirst) await args.readsFirst(groups);
          own.sentTo = groups;
          return args.send(groups, ...undo);
        },
        pressed: (state) => {
          if (!isTail) startAgain(state, list);
          pressed?.(state);
        },
      });
      answered(own, sets(answer));
      // The list has a marked file also when it is in no group, but it has to be read for it.
      if (args.isMark && isAnyNotShown(files)) void listOnScreen.reread(list);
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
    cannot({ list, files, name, error }) {
      next();
      touch(list, files, { isDecision: true });
      set((state) => {
        startAgain(state, list);
        messages.say(state, { about: {}, list, said: "not saved", name, error });
      });
    },
    alreadySo: (list) => set((state) => startAgain(state, list)),
    ask(question, also) {
      next();
      // Asked before anything was sent. The other questions are about a press that was.
      if (question?.op === "decision" || question?.op === "decide-group") {
        const isDecision = question.op === "decide-group";
        touch(question.manifestPath, question.originalPaths, { isDecision });
      }
      set((state) => {
        const left = state.execute.lockConflict;
        if (left?.notSaved !== undefined) messages.startAgain(state, state.manifest.path, left);
        closeQuestion(state);
        state.execute.lockConflict = question;
        also?.(state);
      });
      return true;
    },
  };
}
