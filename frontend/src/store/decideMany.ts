// "Decide many at once": what the keys and buttons of the screen do.
//
// A store of its own, like the one of "Decide one by one": the marks live in the app
// store, and this one only calls decidePage and undoGroupDecision there. An accepted page
// opens the next one at once and does not wait; a page that was not saved is open again.

import { create } from "zustand";

import type { ConfirmBelow, Group } from "@/api/types";
import type { Size } from "@/lib/decide/arrange";
import { sameAsSuggestion } from "@/lib/decide/choice";
import type { Point } from "@/lib/decide/closeUp";
import { buildRequest } from "@/lib/decide/request";
import { choiceIn, type Session as ViewSession } from "@/lib/decide/session";
import { manyGroups, type ManyGroup } from "@/lib/decideMany/candidates";
import {
  cannotShow,
  finished,
  firstLeft,
  follow,
  goToPage,
  isOut,
  layOut,
  NO_SESSION,
  opened,
  pageAt,
  pageBeside,
  reopened,
  settled,
  toggled,
  type Candidates,
  type ManyPage,
  type ManySession,
} from "@/lib/decideMany/session";
import {
  acceptedMessage,
  failure,
  totalsOf,
  undoneMessage,
  type PageMessage,
} from "@/lib/decideMany/totals";
import { useDecideView } from "./decideView";
import { undoNow } from "./groupDecision";
import type { GroupDecision, GroupDecisionResult, UndoOpts } from "./types";
import { useAppStore } from "./useAppStore";

export interface DecideMany {
  session: ManySession;
  open(): void;
  close(): void;
  /** The window has another size: the pages that are left are laid out anew. */
  resized(): void;
  /** The pages of this opening were in front of the user long enough. */
  lookedAt(opening: number): void;
  cannotShow(keys: readonly string[]): void;
  accept(): void;
  /** @param opts The answer to the lock question of this Undo. */
  undo(opts?: UndoOpts): void;
  /** The page beside this one; in the closer look the group beside this one. */
  go(to: "next" | "previous"): void;
  goToGroup(key: string): void;
  /** Take the group out, or put it back. */
  toggle(key: string): void;
  lookCloser(key: string, picture?: string): void;
  goToPicture(path: string): void;
  setCloseUp(place: Point | null): void;
  /** One step: close-up, group, page, list. */
  back(): void;
  showKeys(isOpen: boolean): void;
}

interface UndoneAs {
  page?: ManyPage;
  was: ManySession["last"];
  said: PageMessage;
  /** The number of groups, for the message; see undoneMessage. */
  n: number | null;
}

type Remembered = Pick<ViewSession, "remembered" | "listPath">;

let last: {
  groups: readonly Group[];
  below: ConfirmBelow;
  remembered: Remembered["remembered"];
  candidates: Candidates;
} | null = null;

/** The groups that can be decided this way, by key, in the order of the screen. */
export function candidatesIn(
  groups: readonly Group[],
  below: ConfirmBelow,
  remembered: Remembered["remembered"]
): Candidates {
  if (last?.groups !== groups || last.below !== below || last.remembered !== remembered) {
    const isChosen = ({ group }: Pick<ManyGroup, "group">) =>
      remembered.has(group.group_number) &&
      !sameAsSuggestion(group.items, choiceIn({ remembered }, group));
    const found = manyGroups(groups, below, (group) => isChosen({ group }));
    const candidates = new Map(found.map((one) => [one.key, one]));
    last = { groups, below, remembered, candidates };
  }
  return last.candidates;
}

const candidatesNow = (): Candidates => {
  const { groups, confirmBelow } = useAppStore.getState().manifest;
  const { remembered } = useDecideView.getState().session;
  return candidatesIn(groups, confirmBelow ?? "high", remembered);
};

const windowNow = (): Size => ({ width: window.innerWidth, height: window.innerHeight });

/** U can take back the last page: no other decision was made since. */
export const canUndoPage = (
  { last: step }: ManySession,
  decision: GroupDecision | null
): boolean =>
  step !== null &&
  (step.decision === null || (decision?.id === step.decision && !decision.undoing));

/** All pictures of the page are drawn, were looked at, and nothing lies on top of it. */
export const mayAccept = (session: ManySession): boolean =>
  session.page !== null &&
  session.seen === session.opening &&
  session.closer === null &&
  !session.isKeysOpen;

export const useDecideMany = create<DecideMany>()((set, get) => {
  const session = () => get().session;
  const step = (change: (now: ManySession) => ManySession) => {
    const before = session();
    const after = settled(change(before), candidatesNow());
    if (after !== before) set({ session: after });
  };
  const isThisList = (listPath: string) => useAppStore.getState().manifest.path === listPath;
  /** Another message has taken its place: this one is not said any more. */
  const say = (message: PageMessage, instead?: PageMessage | null) =>
    step((now) =>
      instead === undefined || now.message === instead ? { ...now, message } : now
    );

  /** Not saved: its groups are to be decided again, and nothing of it can be undone. */
  function takeBack(page: ManyPage, decision: number | undefined, isLocked: boolean): void {
    step((now) => {
      const open = reopened(now, page);
      return {
        ...follow(
          open.page === null ? { ...open, page: page.id } : open,
          candidatesNow(),
          windowNow()
        ),
        last: now.last?.decision === decision ? null : now.last,
        message: failure(isLocked ? "save_locked" : "save"),
      };
    });
  }

  function saved(
    listPath: string,
    page: ManyPage,
    decision: number | undefined,
    result: GroupDecisionResult
  ): void {
    if (!isThisList(listPath) || result.ok || result.reason === "replaced") return;
    if (result.reason !== "not_known") {
      takeBack(page, decision, result.isLocked === true);
      return;
    }
    const unsure = failure("save_not_known");
    say(unsure);
    void result.later?.then((later) => {
      if (!isThisList(listPath)) return;
      if (later.ok) say(failure("saved_after_all"), unsure);
      else saved(listPath, page, decision, later);
    });
  }

  function undone(
    listPath: string,
    { page, was, said, n }: UndoneAs,
    result: GroupDecisionResult
  ): void {
    if (!isThisList(listPath)) return;
    if (result.ok) {
      if (result.undo) say(undoneMessage(n, result.undo), said);
      return;
    }
    if (result.reason === "nothing" || result.reason === "replaced") return;
    if (result.reason === "not_known") {
      say(failure("undo_not_known"));
      void result.later?.then((later) => undone(listPath, { page, was, said, n }, later));
      return;
    }
    // The page is decided as before. "locked": until the question is answered.
    const isLocked = result.reason === "locked" || result.isLocked === true;
    step((now) => {
      const told = { ...now, last: was, message: failure(isLocked ? "undo_locked" : "undo") };
      if (page === undefined) return told;
      const others = now.pages.filter(({ id }) => id !== page.id);
      const isOpen = now.page === page.id || now.page === null;
      const back = {
        ...told,
        pages: [...others, page].sort((a, b) => a.id - b.id),
        retired: new Set([...now.retired, ...page.groups.filter((key) => isOut(now, key))]),
      };
      return isOpen ? goToPage(back, firstLeft(back)) : back;
    });
  }

  useAppStore.subscribe(({ manifest: now }, { manifest: before }) => {
    if (now.path !== before.path) {
      set({ session: { ...NO_SESSION, opening: session().opening + 1 } });
      return;
    }
    if (now.groups === before.groups || !session().isOpen) return;
    step((view) => follow(view, candidatesNow(), windowNow()));
  });

  return {
    session: NO_SESSION,

    open() {
      const { manifest, groupDecision } = useAppStore.getState();
      const { path } = manifest;
      const canUndo = canUndoPage(session(), groupDecision);
      if (path === null || manifest.loading) return;
      if (candidatesNow().size === 0 && !canUndo) return;
      step((now) => {
        const isTold = now.message?.kind === "failed" || canUndo;
        return {
          ...opened(now, candidatesNow(), { listPath: path, window: windowNow(), canUndo }),
          message: isTold ? now.message : null,
          // What was seen counts for one stay on the screen only.
          opening: now.opening + 1,
        };
      });
    },

    close() {
      step((now) => ({ ...now, isOpen: false, closer: null, isKeysOpen: false }));
    },

    resized() {
      step((now) => ({
        ...layOut(now, candidatesNow(), windowNow()),
        opening: now.opening + 1,
      }));
    },

    lookedAt(opening) {
      step((now) => (now.seen === opening ? now : { ...now, seen: opening }));
    },

    cannotShow(keys) {
      step((now) => cannotShow(now, keys));
    },

    accept() {
      const now = session();
      const { path } = useAppStore.getState().manifest;
      const page = pageAt(now);
      if (page === null || path === null || !mayAccept(now)) return;
      const known = candidatesNow();
      const groups = page.groups
        .filter((key) => !isOut(now, key))
        .flatMap((key) => known.get(key) ?? []);
      const totals = totalsOf(groups, page.groups.length - groups.length);
      // First the page is done: its groups leave the list of what is to be decided here.
      step((view) => ({
        ...finished(view, page, totals),
        message: acceptedMessage(totals),
        last: { page: page.id, cursor: now.cursor, decision: null },
      }));
      if (groups.length === 0) return;
      const idBefore = useAppStore.getState().groupDecision?.id;
      const answer = useAppStore.getState().decidePage(
        path,
        groups.map(({ group, choice }) => {
          const request = buildRequest(group.items, choice, { key: "enter" });
          return {
            filePaths: group.items.map((row) => row.file_path),
            deletePaths: request.delete_paths,
            lockPaths: request.lock_paths,
          };
        })
      );
      const id = useAppStore.getState().groupDecision?.id;
      const decision = id === idBefore ? undefined : id;
      step((view) => ({
        ...view,
        last:
          decision === undefined ? null : { page: page.id, cursor: now.cursor, decision },
      }));
      void answer.then((result) => saved(path, page, decision, result));
    },

    undo(opts) {
      const { manifest, groupDecision, undoGroupDecision } = useAppStore.getState();
      const { last: was, pages } = session();
      if (was === null || manifest.path === null) return;
      if (!canUndoPage(session(), groupDecision)) return;
      const page = pages.find(({ id }) => id === was.page);
      const open = (message: PageMessage) =>
        step((now) => {
          const back = page === undefined ? now : reopened(now, page);
          return {
            ...follow(
              { ...goToPage(back, page?.id ?? now.page), cursor: was.cursor },
              candidatesNow(),
              windowNow()
            ),
            message,
            last: null,
            isKeysOpen: false,
          };
        });
      if (was.decision === null || groupDecision === null) {
        const n = page?.groups.length ?? 0;
        open(undoneMessage(n, { restored: 0, left: 0, isReopened: true }));
        return;
      }
      const does = undoNow(groupDecision, manifest, opts?.excludePaths);
      const isOtherWay = groupDecision.grouping !== manifest.grouping;
      const n = isOtherWay ? null : (page?.groups.length ?? groupDecision.groups?.length ?? 0);
      const answer = undoGroupDecision(opts);
      const said = undoneMessage(n, does);
      open(said);
      const listPath = manifest.path;
      void answer.then((result) => undone(listPath, { page, was, said, n }, result));
    },

    go(to) {
      step((now) => {
        if (now.closer === null) {
          const page = pageBeside(now, to);
          return page === null ? now : goToPage(now, page);
        }
        const groups = pageAt(now)?.groups ?? [];
        const key = groups[groups.indexOf(now.cursor) + (to === "next" ? 1 : -1)];
        const picture = candidatesNow().get(key ?? "")?.pictures[0].file_path;
        return key === undefined || picture === undefined
          ? now
          : { ...now, cursor: key, closer: { picture, closeUp: null } };
      });
    },

    goToGroup(key) {
      step((now) => (now.cursor === key ? now : { ...now, cursor: key }));
    },

    toggle(key) {
      step((now) => toggled(now, key));
    },

    lookCloser(key, picture) {
      const first = candidatesNow().get(key)?.pictures[0].file_path;
      if (first === undefined) return;
      step((now) => ({
        ...now,
        cursor: key,
        closer: { picture: picture ?? first, closeUp: null },
      }));
    },

    goToPicture(picture) {
      step((now) =>
        now.closer === null || now.closer.picture === picture
          ? now
          : { ...now, closer: { ...now.closer, picture } }
      );
    },

    setCloseUp(closeUp) {
      step((now) =>
        now.closer === null ? now : { ...now, closer: { ...now.closer, closeUp } }
      );
    },

    back() {
      const { closer } = session();
      if (closer === null) get().close();
      else if (closer.closeUp !== null) get().setCloseUp(null);
      else step((now) => ({ ...now, closer: null }));
    },

    showKeys(isKeysOpen) {
      step((now) => (now.isKeysOpen === isKeysOpen ? now : { ...now, isKeysOpen }));
    },
  };
});
