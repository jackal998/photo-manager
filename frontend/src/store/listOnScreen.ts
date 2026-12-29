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
import { frozenAsOne } from "../lib/frozenAsOne";
import { isListed } from "../lib/listed";
import {
  changedHere,
  keepSameGroups,
  lockFiles,
  withoutDeletes,
  type Change,
} from "../lib/patchGroups";
import { renumberDecision } from "./decidedGroup";
import type { AppStore, ImmerSetFn, ManifestState } from "./types";
import { inOrder, saveInOrder, tasksStarted, writesOnTheirWay } from "./writeQueue";

type StoreChange = (state: AppStore) => void;

export interface ListWrite<T> {
  /** The list that is open at the press. */
  list: string;
  /** What the window shows until the answer is here. Without it: no change yet. */
  change?: Change;
  /** What the server has said already about the groups that `change` makes. */
  said?: Group[];
  /** Store changes that belong to the press. */
  pressed?: StoreChange;
  /** What it sends depends on the list: when a write before it got no answer, read first. */
  mustKnow?: boolean;
  /**
   * @param groups the list as the server has it when this request goes out
   * @param undoTo what an Undo of it may go back to: without the delete marks when the
   *   list is in doubt or closed, for the user can have cleared them
   * @param isKnown false: it is in doubt or closed. An Undo must open no lock then: the
   *   user can have set it himself
   */
  send: (groups: Group[], undoTo: Group[], isKnown: boolean) => Promise<T>;
  /**
   * The list after the write: the whole list in the answer, or else what the write did to
   * the list before it. Null when the answer does not fit the list shown, or the server
   * could not read the list.
   */
  saved: (answer: T) => Group[] | Change | null;
  /** Store changes that belong to the answer; not called when another list is open. */
  done?: (state: AppStore, answer: T) => void;
  /** Takes `pressed` back, together with the list; not called when another list is open. */
  takenBack?: StoreChange;
}

/** Waits for the next read of a list. */
export interface Look {
  list: string;
  /** What the file holds; gives what the window has to say about it at that moment. */
  read: (groups: Group[]) => StoreChange;
  /** The window will be without it for longer: a read has failed, or it was closed. */
  missed: () => void;
}

/** `besideWrites`: nothing to go back to. */
type BesideWrites<T> = Omit<
  ListWrite<T>,
  "change" | "pressed" | "takenBack" | "send" | "saved"
> & {
  send: (groups: Group[]) => Promise<T>;
  /** The whole list in the answer, or null when the server could not read it again: then
   * the list shown stays, without what `own` takes off. */
  saved: (answer: T) => Group[] | null;
  /** What this request alone did to the list. */
  own: (answer: T) => Change;
};

export interface ListOnScreen {
  isOpen(list: string): boolean;
  /** The open list as the user sees it. */
  shown(): readonly Group[];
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
  /** @returns to take it back */
  onceRead(look: Look): () => void;
  /** A request that must not wait for the writes before it, or hold up later ones. */
  besideWrites<T>(args: BesideWrites<T>): Promise<T>;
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
    said?: Group[];
  }
  let waiting: readonly Waiting[] = [];
  /** What the server last said about the open list, while a write is waiting. */
  let confirmed: Group[] = [];
  let loads = 0;
  const rereads = new Map<string, Promise<boolean>>();
  /** Lists that were not read since a write that may or may not have landed. */
  const inDoubt = new Set<string>();
  let looks: readonly Look[] = [];

  const isOpen = (list: string) => get().manifest.path === list;
  const waitingFor = (list: string) => waiting.filter((write) => write.list === list);
  const withWaiting = (list: string, groups: Group[]) =>
    waitingFor(list).reduce(
      (shown, { change, said }) => changedHere(shown, change, said),
      groups
    );

  function serverHas(list: string): Group[] {
    return waitingFor(list).length > 0 ? confirmed : get().manifest.groups;
  }

  function show(groups: Group[], also?: StoreChange): void {
    const isNew = groups !== get().manifest.groups;
    if (!isNew && also === undefined) return;
    frozenAsOne(groups);
    set((state) => {
      if (isNew) {
        Object.assign(state.manifest, { groups, ...totalsOf(groups) });
        // Every group after one that has left the list has another number now.
        renumberDecision(state, groups);
      }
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

  const missed = (list: string) =>
    looks.filter((one) => one.list === list).forEach((one) => one.missed());

  async function readList(list: string): Promise<ManifestResponse> {
    try {
      return await getManifest(list);
    } catch (error) {
      missed(list);
      throw error;
    }
  }

  async function groupsAgain(list: string): Promise<ManifestResponse> {
    try {
      return await getManifest(list);
    } catch {
      throw new Error(NOT_LOADED);
    }
  }

  function onceRead(look: Look): () => void {
    looks = [...looks, look];
    return () => void (looks = looks.filter((other) => other !== look));
  }

  /** The list has been read: nothing about it is in doubt any more. */
  function wasRead(list: string, groups: Group[]): StoreChange | undefined {
    inDoubt.delete(list);
    const mine = looks.filter((one) => one.list === list);
    if (mine.length === 0) return undefined;
    looks = looks.filter((one) => one.list !== list);
    const changes = mine.map((one) => one.read(groups));
    return (state) => changes.forEach((change) => change(state));
  }

  /** Read the list after a write that got no answer. */
  async function readAgain(list: string): Promise<Group[]> {
    const data = await readList(list);
    const { groups } = data;
    const also = wasRead(list, groups);
    if (isOpen(list)) {
      learn(list, groups, (state) => {
        headOf(data)(state);
        also?.(state);
      });
    }
    else if (also !== undefined) set(also);
    return groups;
  }

  const listAfter = (list: string, saved: Group[] | Change | null) =>
    typeof saved === "function" ? changedHere(serverHas(list), saved) : saved;

  async function write<T>(args: ListWrite<T>): Promise<T> {
    const { list, change = (groups) => groups, mustKnow = false, send, saved, done } = args;
    const shown = get().manifest.groups;
    const entry: Waiting = { list, change, said: args.said };
    confirmed = serverHas(list);
    waiting = [...waiting, entry];
    show(changedHere(shown, change, args.said), args.pressed);
    return saveInOrder(list, async () => {
      try {
        // Of a list that was closed meanwhile nobody has kept what the server said.
        const isRead = mustKnow && (inDoubt.has(list) || !isOpen(list));
        const isKnown = isRead || (isOpen(list) && !inDoubt.has(list));
        const known = isRead ? await readAgain(list) : isOpen(list) ? serverHas(list) : shown;
        const answer = await send(known, isKnown ? known : withoutDeletes(known), isKnown);
        const after = isOpen(list) ? listAfter(list, saved(answer)) : undefined;
        const again = after === null ? await groupsAgain(list) : null;
        settle(entry, again?.groups ?? after ?? undefined, (state) => {
          if (again !== null) headOf(again)(state);
          done?.(state, answer);
        });
        if (inDoubt.has(list)) void reread(list);
        return answer;
      } catch (error) {
        settle(entry, withLocksOf(error, serverHas(list)), args.takenBack);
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
        const data = await readList(list);
        if (turn !== loads) return;
        const { manifest_path: path, groups } = data;
        const isOther = !isOpen(path);
        if (isOther) missed(path);
        const also = wasRead(path, groups);
        confirmed = groups;
        show(withWaiting(path, groups), (state) => {
          state.manifest.path = path;
          if (isOther) leaveList(state);
          opened(state, data);
          also?.(state);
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

  async function besideWrites<T>(args: BesideWrites<T>): Promise<T> {
    const { list, send, saved, own, done } = args;
    const isBusy = () => writesOnTheirWay(list) !== null;
    const [wasBusy, started] = [isBusy(), tasksStarted()];
    try {
      const answer = await send(serverHas(list));
      // This answer and the one of a write next to it can each miss the other. So only
      // what it did itself goes to the screen: the list in it can be older than a mark
      // that was saved meanwhile, and would hide that until the next read.
      const isCrossed = wasBusy || isBusy() || tasksStarted() !== started;
      const said = saved(answer);
      if (isOpen(list)) {
        const groups =
          isCrossed || said === null
            ? changedHere(serverHas(list), own(answer), said ?? undefined)
            : said;
        learn(list, groups, (state) => done?.(state, answer));
      }
      if (said === null || isCrossed) inDoubt.add(list);
      // Without a list in the answer the caller reads it again: it tells when that fails.
      if (said !== null && isCrossed) void reread(list);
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

  const shown = () => get().manifest.groups;

  return { isOpen, shown, write, load, reread, onceRead, besideWrites, report };
}

/** Counted here and not taken from an answer, so no write can leave an old number. */
function totalsOf(groups: readonly Group[]): Pick<ManifestState, "totalGroups" | "totalFiles"> {
  const listed = groups.filter(isListed);
  return {
    totalGroups: listed.length,
    totalFiles: listed.reduce((count, group) => count + group.items.length, 0),
  };
}

/** What a read says about the list as a whole. */
export const headOf =
  ({ grouping }: ManifestResponse): StoreChange =>
  ({ manifest }) => {
    manifest.grouping = grouping;
  };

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
