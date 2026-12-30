// "Decide one by one": the whole window for one group after the other. What the
// keys do is in store/decideView.ts; this puts the open group on the screen.

import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useSyncExternalStore,
  type MouseEvent,
  type RefObject,
} from "react";

import { arrangePictures, fitInto, type Size } from "@/lib/decide/arrange";
import { groupBands } from "@/lib/decide/bands";
import { factsOf } from "@/lib/decide/caption";
import { orderFiles, toggle } from "@/lib/decide/choice";
import { placeInWhole, type Point } from "@/lib/decide/closeUp";
import { arrowTarget } from "@/lib/decide/keys";
import { freedBy, listIndex, toDecideGroup, type ListIndex } from "@/lib/decide/listIndex";
import { closeUpPair } from "@/lib/decide/pair";
import { largePaths, largePicture } from "@/lib/decide/pictures";
import { choiceIn, type Session } from "@/lib/decide/session";
import type { DecideGroup } from "@/lib/decide/types";
import { hasNothingToDo } from "@/lib/needsLook";
import type { GroupingWay } from "@/lib/regroup";
import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { DECIDE_VIEW } from "@/testids";
import { BottomBar } from "./BottomBar";
import { CloseUp, type CloseUpControls } from "./CloseUp";
import { KeysPanel } from "./KeysPanel";
import type { TileProps } from "./PictureTile";
import { Stage } from "./Stage";
import { Summary } from "./Summary";
import { TopBar } from "./TopBar";
import { useDecideKeys } from "./useDecideKeys";
import { useDecideText } from "./useDecideText";
import { usePictures } from "./usePictures";
import { usePlayerFocus } from "./usePlayerFocus";

const subscribeToWindow = (changed: () => void) => {
  window.addEventListener("resize", changed);
  return () => window.removeEventListener("resize", changed);
};

export function useWindowSize(): Size {
  const width = useSyncExternalStore(subscribeToWindow, () => window.innerWidth);
  const height = useSyncExternalStore(subscribeToWindow, () => window.innerHeight);
  return useMemo(() => ({ width, height }), [width, height]);
}

/** Everything about the open group that follows from the list and the session. */
function useOpenGroup(session: Session, index: ListIndex) {
  const { group: number, cursor, remembered } = session;
  const listed = number === null ? undefined : index.find(number);
  const group = listed === undefined ? null : toDecideGroup(listed);
  return useMemo(() => {
    if (group === null) return null;
    const choice = choiceIn({ remembered }, group);
    const pictures = orderFiles(group.items);
    const pair = closeUpPair(pictures, choice, cursor);
    return {
      group,
      choice,
      pictures,
      bands: groupBands(group, choice),
      large: largePaths(pictures, choice, cursor),
      closeUpPaths:
        pair === null ? [] : [pair.left, pair.right].filter((path) => path !== null),
    };
  }, [group, remembered, cursor]);
}

const NOTHING: readonly never[] = [];

/** Where in a picture the pointer is, for the close-up. */
function placeUnder(pointer: Point | null, sizeOf: (path: string) => Size | null): Point {
  const element =
    pointer && document.elementFromPoint?.(pointer.x, pointer.y)?.closest("[data-decide-picture]");
  const size = element ? sizeOf(element.getAttribute("data-decide-picture") ?? "") : null;
  if (!pointer || !element || !size) return placeInWhole(null, size ?? ONE, ONE);
  const box = element.getBoundingClientRect();
  const frame = { width: box.width, height: box.height };
  return placeInWhole(
    { x: pointer.x - box.left, y: pointer.y - box.top },
    frame,
    fitInto(size, frame)
  );
}
const ONE: Size = { width: 1, height: 1 };

interface GroupViewProps {
  open: NonNullable<ReturnType<typeof useOpenGroup>>;
  session: Session;
  index: ListIndex;
  isSimilar: boolean;
  root: RefObject<HTMLDivElement | null>;
}

function GroupView({ open, session, index, isSimilar, root }: GroupViewProps) {
  const { group, choice, pictures, bands, large, closeUpPaths } = open;
  const { cursor, opening, listPath } = session;
  const { change, goTo, setCloseUp, picturesVisible } = useDecideView.getState();
  const isCloseUp = session.closeUp !== null;
  const window = useWindowSize();
  const controls = useRef<CloseUpControls>(null);
  const pointer = useRef<Point | null>(null);

  const getPicture = usePictures({
    index,
    groupNumber: group.group_number,
    history: session.history,
    pictures,
    large,
    closeUp: isCloseUp ? closeUpPaths : NOTHING,
  });
  const shownLarge = useMemo(
    () => new Map(pictures.map((row) => [row.file_path, largePicture(row, getPicture)])),
    [pictures, getPicture]
  );
  const sizeOf = (path: string): Size | null => {
    const shown = shownLarge.get(path);
    return shown?.state === "ready" ? shown.size : null;
  };

  const arrangement = useMemo(
    () =>
      arrangePictures(
        window,
        pictures.map((row) => {
          const shown = shownLarge.get(row.file_path);
          if (shown?.state === "ready") return shown.size;
          const { pixel_width: width, pixel_height: height } = row;
          return width && height ? { width, height } : null;
        })
      ),
    [window, pictures, shownLarge]
  );

  // A missing picture counts at once, one that is there only after the browser
  // has painted, when the user can see it.
  const visible = isCloseUp ? closeUpPaths : large;
  const isReady = visible.every((path) => shownLarge.get(path)?.state !== "loading");
  useEffect(() => {
    if (!isReady) return picturesVisible(null);
    const seen = { list: listPath, files: group.items.map((row) => row.file_path) };
    const frame = requestAnimationFrame(() => picturesVisible(seen));
    return () => cancelAnimationFrame(frame);
  }, [isReady, opening, listPath, group, picturesVisible]);

  const onToggle = (path: string) => change((now) => toggle(now, path));
  const withoutSameDate = arrangement.kind === "one-row" && arrangement.columns >= 3;
  const tiles: TileProps[] = pictures.map((row, at) => ({
    row,
    number: at + 1,
    band: bands[at],
    facts: factsOf(row, pictures, { withoutSameDate }),
    isCursor: row.file_path === cursor,
    onToggle: () => onToggle(row.file_path),
  }));

  const canCloseUp = closeUpPaths.length > 0;
  const openCloseUp = () => {
    if (canCloseUp) setCloseUp(placeUnder(pointer.current, sizeOf));
  };
  const toggleCloseUp = () => (isCloseUp ? setCloseUp(null) : openCloseUp());

  useDecideKeys(root, {
    paths: pictures.map((row) => row.file_path),
    goInDirection: (to) => {
      const at = pictures.findIndex((row) => row.file_path === cursor);
      const rows = arrangement.kind === "two-rows" ? 2 : 1;
      const columns = arrangement.columns;
      goTo(pictures[arrowTarget(at, to, { count: pictures.length, columns, rows })].file_path);
    },
    toggleCloseUp,
    // Read when a key comes, not now: the close-up may have opened since.
    get closeUp() {
      return controls.current;
    },
  });

  return (
    <div
      className="flex min-h-0 flex-1 flex-col"
      data-ready={isReady}
      onPointerMove={(e) => {
        pointer.current = { x: e.clientX, y: e.clientY };
      }}
    >
      {isCloseUp && session.closeUp !== null && canCloseUp ? (
        <CloseUp
          key={opening}
          tiles={closeUpPaths.map((path) => tiles.find((tile) => tile.row.file_path === path)!)}
          place={session.closeUp}
          getPicture={getPicture}
          controls={controls}
        />
      ) : (
        <Stage
          tiles={tiles}
          large={large}
          shownLarge={shownLarge}
          arrangement={arrangement}
          cursor={cursor}
          getPicture={getPicture}
          onGoTo={goTo}
          onToggle={onToggle}
          onDoubleClick={(e: MouseEvent) => {
            pointer.current = { x: e.clientX, y: e.clientY };
            openCloseUp();
          }}
        />
      )}
      <BottomBar
        group={group}
        choice={choice}
        isSimilar={isSimilar}
        onCloseUp={canCloseUp ? toggleCloseUp : null}
      />
    </div>
  );
}

const NO_GROUP = {
  paths: NOTHING,
  goInDirection: () => undefined,
  toggleCloseUp: () => undefined,
  closeUp: null,
};

function SummaryKeys({ root }: { root: RefObject<HTMLDivElement | null> }) {
  useDecideKeys(root, NO_GROUP);
  return null;
}

function OpenView() {
  const { say } = useDecideText();
  const session = useDecideView((s) => s.session);
  const close = useDecideView((s) => s.close);
  const groups = useAppStore((s) => s.manifest.groups);
  const below = useAppStore((s) => s.manifest.confirmBelow ?? "high");
  const index = listIndex(groups, below, session.round);
  const open = useOpenGroup(session, index);
  const root = useRef<HTMLDivElement>(null);
  usePlayerFocus(root);

  useLayoutEffect(() => {
    root.current?.focus();
    // The list is only hidden: a video of the preview would play on unseen.
    document.querySelectorAll("video").forEach((video) => video.pause());
    void useDecideKeysPanel.getState().begin();
  }, []);

  const seeHandled = () => {
    useAppStore.getState().setHandledOnly(true);
    close();
  };
  const goOn = (way: GroupingWay) => {
    void useDecideView.getState().goOnWith(way);
    // The button goes away, and the keys of the group are read here.
    root.current?.focus();
  };
  const group: DecideGroup | null = open?.group ?? null;
  const inList = group === null ? undefined : index.find(group.group_number);
  const isSimilar = inList !== undefined && hasNothingToDo(inList);
  return (
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label={say("list.open")}
      tabIndex={-1}
      data-testid={DECIDE_VIEW}
      data-group={group?.group_number ?? "none"}
      className="fixed inset-0 z-40 flex flex-col bg-titlebar text-[14px] text-ink outline-none"
      onMouseDown={(e) => {
        // A button that was only clicked does not keep the focus: Enter goes on
        // to mean "save this choice".
        if ((e.target as Element).closest("button")) e.preventDefault();
        root.current?.focus();
      }}    >
      <TopBar
        group={group}
        message={session.note ?? session.message}
        left={index.left}
        rest={index.rest.length}
        restMarked={index.restMarked}
        freed={index.freed}
        groupFreed={inList !== undefined && index.lookOf(inList.group_number) === "left" ? freedBy(inList) : null}
        round={session.round}
        isSimilar={isSimilar}
        handled={index.handled}
        onSeeHandled={seeHandled}
      />
      {open === null ? (
        <>
          <Summary index={index} round={session.round} onSeeHandled={seeHandled} onGoOn={goOn} />
          <SummaryKeys root={root} />
        </>
      ) : (
        <GroupView open={open} session={session} index={index} isSimilar={isSimilar} root={root} />
      )}
      <KeysPanel />
    </div>
  );
}

export function DecideView() {
  const isOpen = useDecideView((s) => s.session.isOpen);
  return isOpen ? <OpenView /> : null;
}
