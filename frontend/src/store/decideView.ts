// "Decide one by one": what the keys and buttons of the view do.
//
// A store of its own, so a key press in the view renders the view and nothing
// behind it. The marks live in the app store: this one only calls decideGroup and
// undoGroupDecision there and never writes a row itself. A decision opens the next
// group at once and does not wait; its answer comes back to `settled`, also when
// the view is closed by then.

import { create } from "zustand";

import type { RowState } from "@/api/types";
import {
  isUnchanged,
  keepAll,
  needsSecondEnter,
  orderFiles,
} from "@/lib/decide/choice";
import type { Point } from "@/lib/decide/closeUp";
import { decidedMessage } from "@/lib/decide/counts";
import { followList, groupWith, movesBetween } from "@/lib/decide/followList";
import { undoneMessage } from "@/lib/decideMany/totals";
import { listedGroups } from "@/lib/listed";
import { listIndex, toDecideGroup, type ListIndex, type Round } from "@/lib/decide/listIndex";
import { firstLeft, goNext, goPrevious, nextLeft } from "@/lib/decide/navigation";
import { buildRequest, lockedThatWouldChange, withoutLocked } from "@/lib/decide/request";
import {
  afterAllText,
  canTakeBack,
  CLOSED,
  choiceIn,
  closed,
  failedText,
  forget,
  GONE,
  lacksSuggestion,
  lastDecisionText,
  lastShown,
  messageOf,
  noteOf,
  NOT_KNOWN_GONE,
  notKnownText,
  openGroup,
  openOrSummary,
  openSummary,
  remember,
  REST_CHANGED,
  REST_FAILED,
  REST_NOT_KNOWN,
  restLeftText,
  saysNotKnown,
  undoFailedText,
  undoneText,
  undoNotKnownText,
  withFailure,
  withoutNotKnown,
  type Message,
  type Session,
} from "@/lib/decide/session";
import { markOf, type Choice, type DecideGroup } from "@/lib/decide/types";
import type { GroupingWay } from "@/lib/regroup";
import { isKeysPanelClosed } from "./decideKeysPanel";
import { sameFiles } from "./decidedGroup";
import { createGoOn, type From } from "./decideGoOn";
import { createLooked, type Seen } from "./decideLooked";
import { decidedAgain, undoNow } from "./groupDecision";
import type { GroupDecision, GroupDecisionResult, GroupUndo, UndoOpts } from "./types";
import { useAppStore } from "./useAppStore";

export type LockAnswer = "unlock" | "unlocked-only" | "cancel";

/**
 * A decision on its way, or waiting for the answer to the lock question. Its group
 * is found by its files: the number may be another group's by then.
 */
interface Pressed {
  key: "enter" | "keep-all";
  manifestPath: string;
  filePaths: readonly string[];
  /** What the key stands for; the lock question can only take away from it. */
  wanted: Choice;
  /** What the pictures showed before the key: Undo brings this back. */
  shown: Choice;
  /** The server knew a lock this window did not: the view has moved on. */
  isLate: boolean;
  /** The group had a decision before this one: that holds when this is not saved. */
  wasHandled: boolean;
}

/** What was said at a decision. */
interface Said {
  id?: number;
  groupNumber: number;
  message: Message;
}

interface SaveOptions {
  confirmedLocked?: readonly string[];
  unlockedOnly?: boolean;
  lockedLeft?: number;
}

export interface DecideView {
  session: Session;
  /** The list goes to this group when the view has closed. */
  returnTo: number | null;
  /** Where "Go on with ..." was pressed. Null: not in this session of the view. */
  cameFrom: From | null;

  /** Open at this group if it is one of the round or handled, or else at the first one
   *  left. Not while a list is loading: another one may be on its way. */
  open(groupNumber: number | null, round?: Round): void;
  /** No group is left: group the list in this wider way, and open the first group of it. */
  goOnWith(way: GroupingWay): Promise<void>;
  close(): void;
  listReturned(): void;
  /** The group whose large pictures can all be seen; null when one is missing. */
  picturesVisible(seen: Seen | null): void;
  decide(key: Pressed["key"]): void;
  /** All groups left are done, and every file in them stays as it is marked now. */
  keepRest(): void;
  /** @param opts The answer to the lock question of this Undo. */
  undo(opts?: UndoOpts): void;
  next(): void;
  previous(): void;
  change(changed: (choice: Choice) => Choice): void;
  goTo(path: string): void;
  disarm(): void;
  setCloseUp(place: Point | null): void;
  answerLocks(answer: LockAnswer, lockedPaths: readonly string[]): void;
}

const currentIndex = (round = useDecideView.getState().session.round): ListIndex => {
  const { groups, confirmBelow } = useAppStore.getState().manifest;
  return listIndex(groups, confirmBelow ?? "high", round);
};

const groupOf = (groupNumber: number | null): DecideGroup | null => {
  const group = groupNumber === null ? undefined : currentIndex().find(groupNumber);
  return group === undefined ? null : toDecideGroup(group);
};

/** The group these files are in now, also when it has another number. */
const groupOfFiles = (filePaths: readonly string[]): DecideGroup | null => {
  const group = groupWith(listedGroups(useAppStore.getState().manifest.groups), filePaths);
  return group === undefined ? null : toDecideGroup(group);
};

/** The number of the group that this decision is about. Null: the list is grouped in another
 *  way now, and no group has exactly these files. */
const numberOf = ({ after, grouping }: GroupDecision): number | null => {
  const files = after.map((row) => row.file_path);
  const group = groupOfFiles(files);
  if (group === null) return null;
  const isSame =
    grouping === useAppStore.getState().manifest.grouping ||
    sameFiles(group.items.map((row) => row.file_path), files);
  return isSame ? group.group_number : null;
};

/** Where the Undo of this decision can be seen: the group with a mark that it changes, or
 *  one that it opens again. Its files can be in several groups by now, or in none. */
const groupToShow = ({ before, after, opens }: GroupDecision): DecideGroup | null => {
  const markAfter = new Map(after.map((row) => [row.file_path, row.decision]));
  const changed = before.filter((row) => markAfter.get(row.file_path) !== row.decision);
  const paths = (rows: readonly RowState[]) => rows.map((row) => row.file_path);
  return groupOfFiles(paths(changed)) ?? groupOfFiles(opens) ?? groupOfFiles(paths(after));
};

/** After a decision: the next group left, starting again at the top. In the `order` of before
 *  it, for the decision can change what the group counts for. */
const goOn = (session: Session, from: number, order = currentIndex().order): Session => {
  const list = currentIndex();
  return openOrSummary(session, list, nextLeft(order, list.isLeft, from));
};

/** The first group left, or the summary. */
const openFirstLeft = (session: Session): Session => {
  const list = currentIndex();
  return openOrSummary(session, list, firstLeft(list.order, list.isLeft));
};

const decideArgs = (pressed: Pressed, group: DecideGroup, options: SaveOptions = {}) => {
  const { key, manifestPath, filePaths, wanted } = pressed;
  const { unlockedOnly, ...rest } = options;
  const request = buildRequest(group.items, wanted, { key, unlockedOnly });
  return {
    ...rest,
    groupNumber: group.group_number,
    deletePaths: request.delete_paths,
    lockPaths: request.lock_paths,
    source: "view" as const,
    pressed: { manifestPath, filePaths },
  };
};

export const useDecideView = create<DecideView>()((set, get) => {
  const looked = createLooked();
  /** What the lock question on the screen is about, when the view asked it. */
  let asked: Pressed | null = null;
  /** What the pictures showed before the last decision, for its Undo. */
  let undoable: { id: number; choice: Choice } | null = null;
  /** Nobody knows yet whether this decision was saved. */
  let unsureId: number | null = null;

  const session = () => get().session;
  const step = (change: (now: Session) => Session) => {
    const before = session();
    const after = change(before);
    if (after.opening !== before.opening) looked.startAgain();
    if (after !== before) set({ session: after });
  };

  const mayDecide = (group: DecideGroup) =>
    isKeysPanelClosed() &&
    looked.isLongEnough({
      list: useAppStore.getState().manifest.path,
      files: group.items.map((row) => row.file_path),
    });

  function press(key: Pressed["key"], group: DecideGroup, wanted: Choice): void {
    const { path } = useAppStore.getState().manifest;
    if (path === null) return;
    const pressed: Pressed = {
      key,
      manifestPath: path,
      filePaths: group.items.map((row) => row.file_path),
      wanted,
      shown: choiceIn(session(), group),
      isLate: false,
      wasHandled: group.handled,
    };
    if (lockedThatWouldChange(group.items, wanted).length === 0) {
      save(pressed, group);
      return;
    }
    // The store opens the question and saves nothing. See answerLocks.
    void useAppStore.getState().decideGroup(decideArgs(pressed, group));
    asked = pressed;
  }

  /** The question has gone without an answer, for a press in the list. */
  function questionGone(about: Pressed): void {
    asked = null;
    const isDecidedAgain = groupOfFiles(about.filePaths)?.handled && !about.wasHandled;
    if (about.isLate && !isDecidedAgain) takeBack(about);
  }

  function save(pressed: Pressed, group: DecideGroup, options: SaveOptions = {}): void {
    const { wanted, shown } = pressed;
    const groupNumber = group.group_number;
    set({ cameFrom: null }); // From here on Undo is about decisions.
    const saved = options.unlockedOnly ? withoutLocked(group.items, wanted) : wanted;
    const idBefore = useAppStore.getState().groupDecision?.id;
    const { order } = currentIndex();
    const answer = useAppStore.getState().decideGroup(decideArgs(pressed, group, options));
    const id = useAppStore.getState().groupDecision?.id;
    if (id !== undefined && id !== idBefore) undoable = { id, choice: shown };

    const message = messageOf(
      "decided",
      decidedMessage(group, saved, options.lockedLeft),
      orderFiles(group.items).map((row) => ({ row, mark: markOf(saved, row.file_path) }))
    );
    step((now) => {
      const told: Session = { ...forget(now, groupNumber), message, note: null };
      return now.isOpen && now.group === groupNumber ? goOn(told, groupNumber, order) : told;
    });
    void answer.then((result) => settled(pressed, result, { id, groupNumber, message }));
  }

  function settled(pressed: Pressed, result: GroupDecisionResult, said: Said): void {
    if (result.ok || result.reason === "replaced") return;
    // Another list by now: its own message is on the screen.
    if (pressed.manifestPath !== useAppStore.getState().manifest.path) return;
    if (result.reason === "locked") asked = { ...pressed, isLate: true };
    else if (result.reason === "not_known") notKnown(pressed, result, said);
    else takeBack(pressed, result);
  }

  /** Nobody knows whether it was saved. Its Undo stays, and the list will tell. */
  function notKnown(
    pressed: Pressed,
    { later }: { later?: Promise<GroupDecisionResult> },
    said: Said
  ): void {
    const g = groupOfFiles(pressed.filePaths)?.group_number;
    if (g === undefined) return step((now) => withFailure(now, NOT_KNOWN_GONE));
    unsureId = said.id ?? null;
    step((now) => stillLeft(withFailure(now, notKnownText("save", g)), g));
    void later?.then((result) => {
      if (unsureId === said.id) unsureId = null;
      if (pressed.manifestPath !== useAppStore.getState().manifest.path) return;
      const group = groupOfFiles(pressed.filePaths);
      if (group === null) return;
      const found = group.group_number;
      const isSame = sameFiles(group.items.map((row) => row.file_path), pressed.filePaths);
      step((now) => withoutNotKnown(now, found, ["save"]));
      if (!result.ok) return settled(pressed, result, said);
      // Its Undo has been pressed, and says what became of that.
      if (saysNotKnown(session(), found, ["undo"])) return;
      const isLast = useAppStore.getState().groupDecision?.id === said.id;
      step((now) =>
        isLast && now.message === null && isSame && found === said.groupNumber
          ? { ...now, message: said.message }
          : withFailure(now, afterAllText(found))
      );
    });
  }

  /** "No group is left" would not be true any more. */
  const stillLeft = (now: Session, groupNumber: number): Session =>
    now.isOpen && now.group === null ? openGroup(now, currentIndex(), groupNumber) : now;

  /** Not saved: say so, and bring back what the user had chosen. */
  function takeBack(
    { filePaths, shown, wasHandled }: Pressed,
    { isLast = true, isLocked = true }: { isLast?: boolean; isLocked?: boolean } = {}
  ): void {
    step((now) => {
      const group = groupOfFiles(filePaths);
      if (group === null) return withFailure(now, GONE);
      const groupNumber = group.group_number;
      // Pressed again since, decided in another window, or chosen again: the newer one
      // counts. And a choice for other files than the group has now is no choice for it.
      const isNewer =
        !isLast ||
        (group.handled && !wasHandled) ||
        now.remembered.has(groupNumber) ||
        group.items.length !== filePaths.length ||
        !group.items.every((row) => filePaths.includes(row.file_path));
      const told = withFailure(
        isNewer ? now : remember(now, group, shown),
        failedText(group.handled ? "handled" : "left", groupNumber, isLocked)
      );
      return stillLeft(told, groupNumber);
    });
  }

  /** "Leave the rest as is" was not saved, or nobody knows yet. */
  function restSettled(
    asked: { listPath: string; said: Message; opened: number | null },
    result: GroupDecisionResult
  ): void {
    const { listPath, said, opened } = asked;
    if (listPath !== useAppStore.getState().manifest.path) return;
    // The summary, or the group that was opened as the only one left, is not the next one any
    // more. Where the user went since stays on the screen.
    const open = (now: Session) =>
      now.isOpen && (now.group === null || now.group === opened) ? openFirstLeft(now) : now;
    if (result.ok) {
      // The list file can have other marks than this window showed.
      const { groupDecision } = useAppStore.getState();
      const isLast = groupDecision?.source === "rest";
      const marked = groupDecision?.after.filter((row) => row.decision === "delete").length ?? 0;
      const told = isLast
        ? messageOf("decided", restLeftText(groupDecision.groups?.length ?? 0, marked))
        : said;
      step((now) => {
        if (now.message === said) return { ...now, message: told };
        if (!saysNotKnown(now, null, ["rest"])) return now;
        const isDone = now.isOpen && !currentIndex().isLeft(now.group ?? 0);
        const settled = withoutNotKnown(isDone ? openFirstLeft(now) : now, null, ["rest"]);
        return { ...settled, message: told };
      });
    } else if (result.reason === "not_known") {
      step((now) => withFailure(open(now), REST_NOT_KNOWN));
      void result.later?.then((later) => restSettled(asked, later));
    } else if (result.reason !== "replaced") {
      const why = result.reason === "group_changed" ? REST_CHANGED : REST_FAILED;
      step((now) => withFailure(withoutNotKnown(open(now), null, ["rest"]), why));
    }
  }

  function undoRest(decision: GroupDecision, opts?: UndoOpts): void {
    const { manifest, undoGroupDecision } = useAppStore.getState();
    const isOtherWay = decision.grouping !== manifest.grouping;
    const n = isOtherWay ? null : (decision.groups?.length ?? 0);
    const words = (does: GroupUndo) => messageOf("undone", undoneMessage(n, does).texts);
    const answer = undoGroupDecision(opts);
    const said = words(undoNow(decision, manifest, opts?.excludePaths));
    step((now) => ({ ...openFirstLeft(now), message: said, note: null }));
    const tell = (result: GroupDecisionResult): void => {
      if (manifest.path !== useAppStore.getState().manifest.path) return;
      if (result.ok) {
        const done = result.undo ? words(result.undo) : said;
        step((now) => (now.message === said || saysNotKnown(now, null) ? { ...now, message: done } : now));
      } else if (result.reason === "not_known") {
        step((now) => withFailure(now, undoNotKnownText(null)));
        void result.later?.then(tell);
      } else if (result.reason !== "nothing" && result.reason !== "replaced") {
        step((now) => withFailure(now, undoFailedText(null, result.isLocked)));
      }
    };
    void answer.then(tell);
  }

  /** All the view knows is about the list that was open until now. */
  function leaveList(): void {
    asked = null;
    undoable = null;
    set({ returnTo: null, cameFrom: null });
    step((now) => ({ ...CLOSED, opening: now.opening + 1 }));
  }

  const wider = createGoOn({
    session,
    step,
    open: (groupNumber, round) => get().open(groupNumber, round),
    close: () => get().close(),
    index: currentIndex,
    openFirstLeft,
    cameFrom: () => get().cameFrom,
    setCameFrom: (cameFrom) => set({ cameFrom }),
  });

  // Before anything is drawn: the numbers here are always those of the list shown.
  useAppStore.subscribe(({ manifest: now, groupDecision }, { manifest: before }) => {
    if (now.path !== before.path) return leaveList();
    if (now.groups === before.groups || session().listPath !== now.path) return;
    const [had, has] = [listedGroups(before.groups), listedGroups(now.groups)];
    const moves = movesBetween(had, has);
    const { returnTo } = get();
    if (moves !== null && returnTo !== null) {
      set({ returnTo: moves.near(returnTo, () => true) });
    }
    step((view) => {
      const shown = followList(view, had, has, currentIndex(), moves);
      const { message } = view;
      const isSplit = groupDecision?.source === "view" && groupDecision.groupNumber === null;
      if (now.grouping === before.grouping || message?.kind !== "decided" || !isSplit) return shown;
      return { ...shown, message: { ...message, texts: [lastDecisionText(groupDecision)] } };
    });
  });
  useAppStore.subscribe(({ execute: now }, { execute: before }) => {
    const isGone = before.lockConflict !== null && now.lockConflict !== before.lockConflict;
    if (isGone && asked !== null) questionGone(asked);
  });

  return {
    session: CLOSED,
    returnTo: null,
    cameFrom: null,

    open(groupNumber, round = "left") {
      const { manifest, groupDecision } = useAppStore.getState();
      if (manifest.path === null || manifest.loading) return;
      const list = currentIndex(round);
      const isWanted =
        groupNumber !== null && [round, "handled"].includes(list.lookOf(groupNumber));
      set({ returnTo: null });
      step((now) => {
        // The list may have decided a group since: then this is not the last one.
        const isLast = 
          now.message?.kind === "decided" && ["view", "rest"].includes(groupDecision?.source ?? "");
        // It came while the view was closed; see `closed`.
        const isUntold = now.message?.kind === "failed";
        const opened = openOrSummary(
          {
            ...now,
            isOpen: true,
            round,
            history: now.round === round ? now.history : null,
            listPath: manifest.path,
            message: isLast || isUntold ? now.message : null,
          },
          list,
          isWanted ? groupNumber : firstLeft(list.order, list.isLeft)
        );
        return isUntold ? { ...opened, note: null } : opened;
      });
    },

    goOnWith: wider.goOnWith,

    close() {
      set({ returnTo: lastShown(session()), cameFrom: null });
      step(closed);
    },

    listReturned() {
      set({ returnTo: null });
    },

    picturesVisible: looked.drawn,

    decide(key) {
      const group = groupOf(session().group);
      if (group === null || !mayDecide(group)) return;
      if (key === "enter" && lacksSuggestion(session(), group)) {
        step((now) => ({ ...now, note: noteOf("message.no_suggestion") }));
        void useAppStore.getState().readSuggestions();
        return;
      }
      const shown = choiceIn(session(), group);
      const wanted = key === "enter" ? shown : keepAll(group.items);
      if (isUnchanged(group, wanted)) {
        const files = group.items.map((row) => row.file_path);
        set({ cameFrom: null });
        decidedAgain(useAppStore.getState(), files);
        step((now) => goOn(forget(now, group.group_number), group.group_number));
      } else if (key === "enter" && needsSecondEnter(group, wanted) && !session().isArmed) {
        step((now) => ({ ...now, isArmed: true }));
      } else {
        press(key, group, wanted);
      }
    },

    keepRest() {
      const { path } = useAppStore.getState().manifest;
      const list = currentIndex("left");
      // One in which every file is marked would lose them all, so it still asks.
      const rest = list.rest.map((groupNumber) => toDecideGroup(list.find(groupNumber)!));
      if (path === null || rest.length === 0) return;
      set({ cameFrom: null });
      const said = messageOf("decided", restLeftText(rest.length, list.restMarked));
      const answer = useAppStore.getState().keepRestAsMarked(
        path,
        rest.map(({ items }) => items.map((row) => row.file_path))
      );
      const from = session().group;
      step((now) => ({ ...openFirstLeft(now), message: said, note: null }));
      const { group } = session();
      const opened = group === from ? null : group;
      void answer.then((result) => restSettled({ listPath: path, said, opened }, result));
    },

    undo(opts) {
      if (wider.undo()) return;
      const { groupDecision, undoGroupDecision } = useAppStore.getState();
      if (!canTakeBack(groupDecision)) return;
      if (groupDecision.source === "rest") return undoRest(groupDecision, opts);
      const { id, manifestPath } = groupDecision;
      const { excludePaths = [] } = opts ?? {};
      const wasUnsure = unsureId === id;
      const does = undoNow(groupDecision, useAppStore.getState().manifest, excludePaths);
      const answer = undoGroupDecision(opts);
      const locked = excludePaths.length;
      step((now) => {
        const g = numberOf(groupDecision);
        const told = {
          note: null,
          message: wasUnsure
            ? messageOf("failed", [undoNotKnownText(g)])
            : messageOf("undone", [undoneText(g, does, locked)]),
        };
        const group = groupToShow(groupDecision);
        // Its files are in no group: the user stays where they are.
        if (group === null) return { ...now, ...told };
        const groupNumber = group.group_number;
        // The choice of before is not for files that were touched since.
        const known =
          undoable?.id === id && does.left === 0
            ? remember(now, group, undoable.choice)
            : forget(now, groupNumber);
        return { ...openGroup(known, currentIndex(), groupNumber), ...told };
      });
      const { message: said } = session();
      const tell = (result: GroupDecisionResult): void => {
        if (manifestPath !== useAppStore.getState().manifest.path) return;
        const g = numberOf(groupDecision);
        if (result.ok) {
          // A file can have changed between the press and the sending.
          const done = messageOf("undone", [undoneText(g, result.undo ?? does, locked)]);
          step((now) =>
            now.message === said || saysNotKnown(now, g) ? { ...now, message: done } : now
          );
          return;
        }
        if (result.reason === "nothing" || result.reason === "replaced") {
          step((now) => withoutNotKnown(now, g));
          return;
        }
        if (result.reason === "not_known") {
          step((now) => withFailure(now, undoNotKnownText(g)));
          void result.later?.then(tell);
          return;
        }
        // "locked": the decision holds until the question is answered. Then this
        // runs again with the answer.
        const isLocked = result.reason === "locked" || result.isLocked;
        step((now) => withFailure(now, undoFailedText(g, isLocked)));
      };
      void answer.then(tell);
    },

    next() {
      step((now) => {
        if (now.group === null || now.history === null) return now;
        const list = currentIndex();
        const to = goNext(now.history, list.order, list.isLeft);
        if (to) return openGroup(now, list, to.group, to.history);
        return list.isLeft(now.group)
          ? { ...now, isArmed: false, note: noteOf("message.last_group") }
          : openSummary(now);
      });
    },

    previous() {
      step((now) => {
        if (now.history === null) return now;
        const last = lastShown(now);
        // From the summary: back to the group that was open before it.
        const to =
          now.group !== null || last === null
            ? goPrevious(now.history)
            : { history: now.history, group: last };
        return to === null
          ? { ...now, isArmed: false, note: noteOf("message.no_earlier") }
          : openGroup(now, currentIndex(), to.group, to.history);
      });
    },

    change(changed) {
      step((now) => {
        const group = groupOf(now.group);
        if (group === null) return now;
        const shown = choiceIn(now, group);
        const choice = changed(shown);
        return choice === shown
          ? now
          : { ...remember(now, group, choice), isArmed: false };
      });
    },

    goTo(path) {
      step((now) => (now.cursor === path ? now : { ...now, cursor: path, isArmed: false }));
    },

    disarm() {
      step((now) => (now.isArmed ? { ...now, isArmed: false } : now));
    },

    setCloseUp(place) {
      step((now) => ({ ...now, closeUp: place }));
    },

    answerLocks(answer, lockedPaths) {
      const pressed = asked;
      asked = null;
      useAppStore.setState((s) => ({ execute: { ...s.execute, lockConflict: null } }));
      if (pressed === null) return;
      const group = groupOfFiles(pressed.filePaths);
      if (answer === "cancel" || group === null) {
        if (pressed.isLate || group === null) takeBack(pressed);
        return;
      }
      if (answer === "unlock") {
        save(pressed, group, { confirmedLocked: lockedPaths });
        return;
      }
      // A lock the window had not read yet counts as one here.
      const locked = new Set(lockedPaths);
      const asLocked: DecideGroup = {
        ...group,
        items: group.items.map((row) =>
          locked.has(row.file_path) ? { ...row, is_locked: true } : row
        ),
      };
      save(pressed, asLocked, {
        unlockedOnly: true,
        lockedLeft: lockedThatWouldChange(asLocked.items, pressed.wanted).length,
      });
    },
  };
});
