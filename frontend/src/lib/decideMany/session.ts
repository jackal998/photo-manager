// What "Decide many at once" knows: its pages, what was taken out, where the frame is.
// Pure steps from one state to the next; store/decideMany.ts adds saving and the window.

import type { Size } from "@/lib/decide/arrange";
import type { Point } from "@/lib/decide/closeUp";
import type { ManyGroup } from "./candidates";
import { pagesOf } from "./layout";
import type { PageMessage, Totals } from "./totals";

/** A group is named by its key: its number can change with the list. */
export interface ManyPage {
  id: number;
  groups: readonly string[];
  /** The page is done, and this is what was accepted. */
  done: Totals | null;
}

export interface ManySession {
  isOpen: boolean;
  /** The list all of this is about. */
  listPath: string | null;
  pages: readonly ManyPage[];
  /** The id of the page on the screen; null: every page is done, the summary is shown. */
  page: number | null;
  /** The group with the frame. */
  cursor: string;
  takenOut: ReadonlySet<string>;
  /** A picture of theirs cannot be shown: they are out, and cannot be put back. */
  unshown: ReadonlySet<string>;
  /** Taken out of a page that is done: not offered here again. */
  retired: ReadonlySet<string>;
  /** The group with the frame is open large, at this picture. */
  closer: { picture: string; closeUp: Point | null } | null;
  isKeysOpen: boolean;
  message: PageMessage | null;
  /** The page U takes back. `decision` is null when nothing was accepted on it. */
  last: { page: number; cursor: string; decision: number | null } | null;
  /** The window the pages were laid out for. */
  size: Size | null;
  /** Another number each time other pictures come onto the screen. */
  opening: number;
  /** The opening that was in front of the user long enough. */
  seen: number;
  /** What the page showed at `opening`. */
  shown: string;
}

export const NO_SESSION: ManySession = {
  isOpen: false,
  listPath: null,
  pages: [],
  page: null,
  cursor: "",
  takenOut: new Set(),
  unshown: new Set(),
  retired: new Set(),
  closer: null,
  isKeysOpen: false,
  message: null,
  last: null,
  size: null,
  opening: 0,
  seen: -1,
  shown: "",
};

export type Candidates = ReadonlyMap<string, ManyGroup>;

export const pageAt = ({ pages, page }: ManySession): ManyPage | null =>
  pages.find(({ id }) => id === page) ?? null;

export const isOut = ({ takenOut, unshown }: ManySession, key: string): boolean =>
  takenOut.has(key) || unshown.has(key);

const isLeft = (page: ManyPage) => page.done === null;

/** The groups on the pages that are not done. */
export const groupsHere = ({ pages }: ManySession): string[] =>
  pages.filter(isLeft).flatMap(({ groups }) => groups);

/** The page N or P leads to. After the last one, N starts again at the first. */
export function pageBeside(
  { pages, page }: ManySession,
  to: "next" | "previous"
): number | null {
  const at = pages.findIndex(({ id }) => id === page);
  const other = (some: readonly ManyPage[]) => some.filter((one) => isLeft(one) && one.id !== page);
  if (to === "previous") return other(pages.slice(0, Math.max(at, 0))).pop()?.id ?? null;
  return (other(pages.slice(at + 1))[0] ?? other(pages)[0])?.id ?? null;
}

export const firstLeft = ({ pages }: ManySession): number | null => pages.find(isLeft)?.id ?? null;

/** What is on the page, so that a change of it is noticed. */
const contentOf = (groups: readonly string[], known: Candidates): string =>
  JSON.stringify(
    groups.map((key) => {
      const group = known.get(key);
      return group?.pictures.map((row) => [row.file_path, group.choice.get(row.file_path)]);
    })
  );

/** After every step: the frame is on the page, and other pictures count as not seen. */
export function settled(session: ManySession, known: Candidates): ManySession {
  const page = pageAt(session);
  const groups = page?.groups ?? [];
  const isThere = groups.includes(session.cursor);
  const cursor = isThere ? session.cursor : (groups[0] ?? "");
  const pictures = known.get(cursor)?.pictures ?? [];
  const isCloserThere =
    isThere && pictures.some((row) => row.file_path === session.closer?.picture);
  const shown = `${page?.id}:${contentOf(groups, known)}`;
  const isSame = shown === session.shown;
  if (isSame && isThere && (isCloserThere || session.closer === null)) return session;
  return {
    ...session,
    cursor,
    closer: isCloserThere ? session.closer : null,
    shown,
    opening: isSame ? session.opening : session.opening + 1,
  };
}

export const goToPage = (session: ManySession, page: number | null): ManySession => ({
  ...session,
  page,
  cursor: "",
  closer: null,
});

const nextId = (pages: readonly ManyPage[]) => Math.max(0, ...pages.map(({ id }) => id)) + 1;

/** The groups that are not decided, in new pages behind those that are done. */
export function layOut(session: ManySession, known: Candidates, window: Size): ManySession {
  const done = session.pages.filter((page) => !isLeft(page));
  const onDone = new Set(done.flatMap(({ groups }) => groups));
  const wasHere = new Set(groupsHere(session));
  const left = [...known.values()].filter(
    ({ key }) => wasHere.has(key) || (!onDone.has(key) && !session.retired.has(key))
  );
  const first = nextId(session.pages);
  const pages: ManyPage[] = pagesOf(left, window).map((groups, at) => ({
    id: first + at,
    groups: groups.map(({ key }) => key),
    done: null,
  }));
  const at = pages.find(({ groups }) => groups.includes(session.cursor)) ?? pages[0];
  return { ...session, pages: [...done, ...pages], page: at?.id ?? null, size: window };
}

/** The list has changed: what is no longer to be decided here leaves its page. */
export function follow(session: ManySession, known: Candidates, window: Size): ManySession {
  const onPages = new Set(session.pages.flatMap(({ groups }) => groups));
  const isNew = (key: string) => !onPages.has(key) && !session.retired.has(key);
  if ([...known.keys()].some(isNew)) return layOut(session, known, window);
  if (groupsHere(session).every((key) => known.has(key))) return session;
  const pages = session.pages.flatMap((page) => {
    if (!isLeft(page)) return page;
    const groups = page.groups.filter((key) => known.has(key));
    return groups.length === 0 ? [] : { ...page, groups };
  });
  const now = { ...session, pages };
  if (pageAt(now) !== null) return now;
  const at = session.pages.findIndex(({ id }) => id === session.page);
  const after = session.pages.slice(at + 1).map(({ id }) => id);
  const next = pages.find((page) => isLeft(page) && after.includes(page.id));
  return { ...now, page: next?.id ?? firstLeft(now) };
}

/** The screen opens: where the user left it, or a new round when that one was finished. */
export function opened(
  session: ManySession,
  known: Candidates,
  { listPath, window, canUndo }: { listPath: string; window: Size; canUndo: boolean }
): ManySession {
  const onPages = new Set(session.pages.flatMap(({ groups }) => groups));
  const hasNew = [...known.keys()].some(
    (key) => !onPages.has(key) && !session.retired.has(key)
  );
  // A round that is over opens at its summary while its last page can be taken back.
  const isGoingOn = groupsHere(session).length > 0 || (canUndo && !hasNew);
  const round = isGoingOn ? session : { ...session, pages: [], page: null, cursor: "" };
  // A group accepted here can be open again since, for a press in the list.
  const staysDone = (key: string) => !known.has(key) || session.retired.has(key);
  const pages = round.pages.map((page) =>
    isLeft(page) ? page : { ...page, groups: page.groups.filter(staysDone) }
  );
  const now = { ...round, pages, listPath, isOpen: true, closer: null, isKeysOpen: false };
  const isSameSize = now.size?.width === window.width && now.size.height === window.height;
  // Their pictures are asked for again, and those that fail are named again.
  const open = { ...now, unshown: new Set<string>() };
  return isSameSize ? follow(open, known, window) : layOut(open, known, window);
}

export function toggled(session: ManySession, key: string): ManySession {
  if (session.unshown.has(key) || !pageAt(session)?.groups.includes(key)) return session;
  const takenOut = new Set(session.takenOut);
  if (!takenOut.delete(key)) takenOut.add(key);
  return { ...session, takenOut };
}

export function cannotShow(session: ManySession, keys: readonly string[]): ManySession {
  if (keys.every((key) => session.unshown.has(key))) return session;
  return { ...session, unshown: new Set([...session.unshown, ...keys]) };
}

const inPlaceOf = (pages: readonly ManyPage[], page: ManyPage) =>
  pages.map((one) => (one.id === page.id ? page : one));

/** The page is decided, and the next one opens. */
export function finished(session: ManySession, page: ManyPage, done: Totals): ManySession {
  const next = pageBeside(session, "next");
  return goToPage(
    {
      ...session,
      pages: inPlaceOf(session.pages, { ...page, done }),
      retired: new Set([...session.retired, ...page.groups.filter((key) => isOut(session, key))]),
    },
    next
  );
}

/** The page is to be decided again, with the same groups taken out. */
export function reopened(session: ManySession, page: ManyPage): ManySession {
  const isKnown = session.pages.some(({ id }) => id === page.id);
  const open = { ...page, done: null };
  const own = new Set(page.groups);
  return {
    ...session,
    pages: isKnown ? inPlaceOf(session.pages, open) : [open, ...session.pages],
    retired: new Set([...session.retired].filter((key) => !own.has(key))),
  };
}
