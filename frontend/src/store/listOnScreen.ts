// The list on the screen.
//
// The window shows a mark before the server has saved it, and Execute deletes by
// what the server saved. So the two may differ only while a write is waiting. One
// rule keeps it so:
//
//     shown = what the server last said + every write still waiting, in order
//
// An answer or a reload changes the first part. A write that has its answer, good
// or bad, leaves the second. The picture is then made again from both, so no
// place has to know which older or newer write its answer could be in the way of.
// Every write belongs to the list it was pressed in; once another list is open it
// changes nothing on the screen.
//
// Nothing else may write `manifest.groups`.

import { ApiConflictError, getManifest } from "../api/client";
import type { Group, ManifestResponse } from "../api/types";
import { keepSameGroups, lockFiles, type Change } from "../lib/patchGroups";
import type { AppStore, ImmerSetFn } from "./types";
import { inOrder, tasksStarted, writesOnTheirWay } from "./writeQueue";

type StoreChange = (state: AppStore) => void;

export interface ListWrite<T> {
  /** The list that is open at the press. */
  list: string;
  /** What the window shows until the answer is here. Without it: no change yet. */
  change?: Change;
  /** Store changes that belong to the press. */
  pressed?: StoreChange;
  /** What it sends depends on the list: when a write before it got no answer, read first. */
  mustKnow?: boolean;
  /** @param groups the list as the server has it when this request goes out */
  send: (groups: Group[]) => Promise<T>;
  /** The list after the write; null when the answer does not fit the list shown. */
  saved: (answer: T, groups: Group[]) => Group[] | null;
  /** Store changes that belong to the answer; not called when another list is open. */
  done?: (state: AppStore, answer: T) => void;
}

export interface ListOnScreen {
  isOpen(list: string): boolean;
  /**
   * After a failure other than a refusal nobody knows whether the write landed: the
   * server may have saved it and then failed to answer. The caller reads again.
   */
  write<T>(args: ListWrite<T>): Promise<T>;
  /** Open a list. When several are asked for, the last one wins. */
  load(
    list: string,
    opened: (state: AppStore, data: ManifestResponse) => void
  ): Promise<void>;
  /** Read the open list again; the view stays as it is. False: it could not be read. */
  reread(list: string): Promise<boolean>;
  /** A request that must not wait for the writes before it, or hold up later ones. */
  besideWrites<T>(args: Omit<ListWrite<T>, "change" | "pressed">): Promise<T>;
  /** Put a failure on the screen, and say so when it is about another list. */
  report(list: string, error: unknown): void;
}

export const textOf = (error: unknown) =>
  error instanceof Error ? error.message : String(error);

/** The write has landed, but the list could not be read after it. */
export const NOT_LOADED = "409 Conflict: list_not_loaded";

/** lib/apiErrorText.ts turns this into words. */
export const inOtherList = (message: string) => `Other list: ${message}`;

/** Windows knows one file by many spellings: C:\\x.db is c:/X.db. */
const inOneSpelling = (list: string) =>
  /^([a-z]:|[\\/]{2})/i.test(list) ? list.replace(/\\/g, "/").toLowerCase() : list;

export function createListOnScreen(set: ImmerSetFn, get: () => AppStore): ListOnScreen {
  interface Waiting {
    list: string;
    change: Change;
  }
  let waiting: readonly Waiting[] = [];
  /** What the server last said about the open list, while a write is waiting. */
  let confirmed: Group[] = [];
  let loads = 0;
  const rereads = new Map<string, Promise<boolean>>();
  /** Lists that were not read since a write that may or may not have landed. */
  const inDoubt = new Set<string>();

  const isOpen = (list: string) => get().manifest.path === list;
  const waitingFor = (list: string) => waiting.filter((write) => write.list === list);
  const withWaiting = (list: string, groups: Group[]) =>
    waitingFor(list).reduce((shown, write) => write.change(shown), groups);

  function serverHas(list: string): Group[] {
    return waitingFor(list).length > 0 ? confirmed : get().manifest.groups;
  }

  function show(groups: Group[], also?: StoreChange): void {
    const isNew = groups !== get().manifest.groups;
    if (!isNew && also === undefined) return;
    set((state) => {
      if (isNew) state.manifest.groups = groups;
      also?.(state);
    });
  }

  /** The server has said something about the open list. */
  function learn(list: string, groups: Group[], also?: StoreChange): void {
    confirmed = groups;
    show(keepSameGroups(get().manifest.groups, withWaiting(list, groups)), also);
  }

  /** `write` has its answer: the list is `groups` now, without a word it is as before. */
  function settle(write: Waiting, groups?: Group[], also?: StoreChange): void {
    const before = serverHas(write.list);
    waiting = waiting.filter((other) => other !== write);
    if (isOpen(write.list)) learn(write.list, groups ?? before, also);
  }

  /** The locks that stopped a write are known from here on. */
  function withLocksOf(error: unknown, groups: Group[]): Group[] {
    const locked = error instanceof ApiConflictError ? (error.lockedPaths ?? []) : [];
    return locked.length > 0 ? lockFiles(locked, true)(groups) : groups;
  }

  async function groupsAgain(list: string): Promise<Group[]> {
    try {
      return (await getManifest(list)).groups;
    } catch {
      throw new Error(NOT_LOADED);
    }
  }

  /** Read the list after a write that got no answer. */
  async function readAgain(list: string): Promise<Group[]> {
    const { groups } = await getManifest(list);
    inDoubt.delete(list);
    if (isOpen(list)) learn(list, groups);
    return groups;
  }

  async function write<T>(args: ListWrite<T>): Promise<T> {
    const { list, change = (groups) => groups, mustKnow = false, send, saved, done } = args;
    const shown = get().manifest.groups;
    const entry: Waiting = { list, change };
    confirmed = serverHas(list);
    waiting = [...waiting, entry];
    show(change(shown), args.pressed);
    return inOrder(list, async () => {
      try {
        const known =
          mustKnow && inDoubt.has(list)
            ? await readAgain(list)
            : isOpen(list)
              ? serverHas(list)
              : shown;
        const answer = await send(known);
        const groups = isOpen(list)
          ? (saved(answer, serverHas(list)) ?? (await groupsAgain(list)))
          : undefined;
        settle(entry, groups, (state) => done?.(state, answer));
        if (inDoubt.has(list)) void reread(list);
        return answer;
      } catch (error) {
        settle(entry, withLocksOf(error, serverHas(list)));
        if (inDoubt.has(list)) void reread(list);
        if (!(error instanceof ApiConflictError)) inDoubt.add(list);
        throw error;
      }
    });
  }

  async function load(
    asked: string,
    opened: (state: AppStore, data: ManifestResponse) => void
  ): Promise<void> {
    // Go on with the spelling in use, or the writes on their way would seem to
    // belong to another list.
    const inUse = [get().manifest.path, ...waiting.map((write) => write.list)];
    const list =
      inUse.find((other) => other !== null && inOneSpelling(other) === inOneSpelling(asked)) ??
      asked;
    loads += 1;
    const turn = loads;
    try {
      // After the writes before it: an older answer would take back what they saved.
      await inOrder(list, async () => {
        if (turn !== loads) return;
        const data = await getManifest(list);
        if (turn !== loads) return;
        const { manifest_path: path, groups } = data;
        const isOther = !isOpen(path);
        inDoubt.delete(path);
        confirmed = groups;
        show(withWaiting(path, groups), (state) => {
          state.manifest.path = path;
          if (isOther) leaveList(state);
          opened(state, data);
        });
      });
    } catch (error) {
      if (turn === loads) throw error;
    }
  }

  function reread(list: string): Promise<boolean> {
    const waits = rereads.get(list); // it will see it all
    if (waits !== undefined) return waits;
    const read = inOrder(list, async () => {
      await Promise.resolve(); // `rereads` has it first
      rereads.delete(list);
      if (!isOpen(list)) return false;
      try {
        await readAgain(list);
        return isOpen(list);
      } catch {
        // The next write tries again. What led here is on the screen already, and
        // Execute compares the list with the file before it deletes anything.
        inDoubt.add(list);
        return false;
      }
    });
    rereads.set(list, read);
    return read;
  }

  async function besideWrites<T>(args: Omit<ListWrite<T>, "change" | "pressed">): Promise<T> {
    const { list, send, saved, done } = args;
    const isBusy = () => writesOnTheirWay(list) !== null;
    const [wasBusy, started] = [isBusy(), tasksStarted()];
    try {
      const answer = await send(serverHas(list));
      if (isOpen(list)) {
        const groups = saved(answer, serverHas(list)) ?? serverHas(list);
        learn(list, groups, (state) => done?.(state, answer));
      }
      // This answer and the one of a write next to it can each miss the other.
      if (wasBusy || isBusy() || tasksStarted() !== started) void reread(list);
      return answer;
    } catch (error) {
      if (inDoubt.has(list) || !(error instanceof ApiConflictError)) void reread(list);
      throw error;
    }
  }

  function report(list: string, error: unknown): void {
    const message = isOpen(list) ? textOf(error) : inOtherList(textOf(error));
    set((state) => {
      state.manifest.error = message;
    });
  }

  return { isOpen, write, load, reread, besideWrites, report };
}

/** Questions, messages and Undo are about the list that was open until now. */
function leaveList(state: AppStore): void {
  state.manifest.error = state.execute.lockConflict?.notSaved ?? state.manifest.error;
  state.toast = null;
  state.groupDecision = null;
  state.execute.lockConflict = null;
  state.execute.prunePrompt = null;
  state.execute.prunePending = null;
  if (state.manifest.error !== null) state.manifest.error = inOtherList(state.manifest.error);
}
