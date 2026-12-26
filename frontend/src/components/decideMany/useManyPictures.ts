// The pictures of the page, read ahead for the next two pages, and the moment from which
// the page counts as seen.

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import type { GetPicture } from "@/components/decide/usePictures";
import { closeUpPair } from "@/lib/decide/pair";
import { PictureLoader } from "@/lib/decide/pictureLoader";
import { originalUrl, previewUrl, sharpUrl, smallPicture } from "@/lib/decide/pictures";
import type { ManyGroup } from "@/lib/decideMany/candidates";
import { pageAt, type Candidates, type ManyPage, type ManySession } from "@/lib/decideMany/session";
import { useDecideMany } from "@/store/decideMany";
import { useAppStore } from "@/store/useAppStore";

/** Enter counts when the whole page was in front of the user for this long. */
const LOOK_MS = 1000;

const groupsOf = (page: ManyPage | null | undefined, known: Candidates): ManyGroup[] =>
  page?.groups.flatMap((key) => known.get(key) ?? []) ?? [];

/** The two files of the close-up of the open group. */
export function closeUpPaths({ pictures, choice }: ManyGroup, picture: string): string[] {
  const pair = closeUpPair(pictures, choice, picture);
  return pair === null ? [] : [pair.left, pair.right].filter((path) => path !== null);
}

/** What is worth reading now, the most urgent first. */
function wanted(session: ManySession, known: Candidates): string[] {
  const { pages, closer, cursor } = session;
  const small = (groups: readonly ManyGroup[]) =>
    groups.flatMap(({ pictures }) => pictures.map(previewUrl));
  const here = groupsOf(pageAt(session), known);
  const at = pages.findIndex(({ id }) => id === session.page);
  const isLeft = (page: ManyPage) => page.done === null;
  const next = [...pages.slice(at + 1), ...pages.slice(0, Math.max(at, 0))].filter(isLeft);
  const open = closer === null ? undefined : known.get(cursor);
  const beside = here[here.findIndex(({ key }) => key === cursor) + 1];
  const pair =
    open !== undefined && closer !== null && closer.closeUp !== null
      ? closeUpPaths(open, closer.picture)
      : [];
  return [
    ...small(here),
    ...(open?.pictures.filter((row) => pair.includes(row.file_path)).map(originalUrl) ?? []),
    ...(open?.pictures.map(sharpUrl) ?? []),
    ...(open === undefined ? [] : (beside?.pictures.map(sharpUrl) ?? [])),
    ...next.slice(0, 2).flatMap((page) => small(groupsOf(page, known))),
  ];
}

export function useManyPictures(session: ManySession, known: Candidates): GetPicture {
  const [loader] = useState(() => new PictureLoader());
  const version = useSyncExternalStore(loader.subscribe, loader.getVersion);
  const urls = useMemo(() => wanted(session, known), [session, known]);
  useEffect(() => loader.want(urls), [loader, urls]);
  useEffect(() => () => loader.want([]), [loader]);
  // A new function per version: what reads pictures through it renders again.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((url: string) => loader.get(url), [loader, version]);
}

const FOCUS_EVENTS = ["focus", "blur", "visibilitychange"] as const;

function subscribeToFocus(changed: () => void): () => void {
  FOCUS_EVENTS.forEach((name) => window.addEventListener(name, changed, true));
  return () => FOCUS_EVENTS.forEach((name) => window.removeEventListener(name, changed, true));
}

const isActiveNow = () => document.hasFocus() && document.visibilityState === "visible";

/**
 * Tells the store when the page counts as seen: all its pictures are painted and it was
 * in view for a second since. The clock stops while something covers the page or another
 * window is in front, and starts again with the next opening.
 *
 * @returns whether every picture of the page is there.
 */
export function useSeen(
  session: ManySession,
  groups: readonly ManyGroup[],
  getPicture: GetPicture
): boolean {
  const { opening, unshown } = session;
  const isActive = useSyncExternalStore(subscribeToFocus, isActiveNow);
  const isAsked = useAppStore((s) => s.execute.lockConflict !== null);
  const isCovered = session.closer !== null || session.isKeysOpen || isAsked;
  const spent = useRef({ opening: -1, ms: 0 });

  const states = groups.map(({ key, pictures }) => ({
    key,
    states: pictures.map((row) => smallPicture(row, getPicture).state),
  }));
  const isReady = states.every((group) => !group.states.includes("loading"));
  const failed = states
    .filter((group) => group.states.includes("failed") && !unshown.has(group.key))
    .map(({ key }) => key);
  const failedKeys = failed.join("\n");
  useEffect(() => {
    if (failedKeys !== "") useDecideMany.getState().cannotShow(failedKeys.split("\n"));
  }, [failedKeys]);

  const isRunning = isReady && isActive && !isCovered && failedKeys === "";
  useEffect(() => {
    if (spent.current.opening !== opening) spent.current = { opening, ms: 0 };
    if (!isRunning) return;
    const clock = spent.current;
    let since: number | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    // The user sees the pictures only after the browser has painted them.
    const frame = requestAnimationFrame(() => {
      since = performance.now();
      timer = setTimeout(
        () => useDecideMany.getState().lookedAt(opening),
        Math.max(0, LOOK_MS - clock.ms)
      );
    });
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      if (since !== null) clock.ms += performance.now() - since;
    };
  }, [opening, isRunning]);
  return isReady;
}
