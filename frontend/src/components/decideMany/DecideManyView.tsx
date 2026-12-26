// "Decide many at once": the whole window for a page of groups that already have a
// suggestion for every file. What the keys do is in store/decideMany.ts; this draws it.

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";

import { useWindowSize } from "@/components/decide/DecideView";
import { KeysBox, type Section } from "@/components/decide/KeysPanel";
import { MessageBox } from "@/components/decide/MessageLine";
import { KeyButton, Keycap, Sign } from "@/components/decide/parts";
import { useDecideText } from "@/components/decide/useDecideText";
import type { GetPicture } from "@/components/decide/usePictures";
import type { Size } from "@/lib/decide/arrange";
import { filesInGroupText, groupSizeText } from "@/lib/decide/counts";
import { listIndex } from "@/lib/decide/listIndex";
import type { ManyGroup } from "@/lib/decideMany/candidates";
import { rowsOfPage } from "@/lib/decideMany/layout";
import { groupBeside } from "@/lib/decideMany/places";
import {
  groupsHere,
  isOut,
  pageAt,
  pageBeside,
  type ManySession,
} from "@/lib/decideMany/session";
import { acceptText, totalsOf } from "@/lib/decideMany/totals";
import { candidatesIn, canUndoPage, mayAccept, useDecideMany } from "@/store/decideMany";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  MANY_ACCEPT,
  MANY_BACK,
  MANY_CLOSER_BTN,
  MANY_COUNTS,
  MANY_HANDLED,
  MANY_KEYS_BTN,
  MANY_NEXT,
  MANY_PAGE,
  MANY_PREVIOUS,
  MANY_TAKEN_OUT,
  MANY_UNDO,
  MANY_VIEW,
} from "@/testids";
import { Closer } from "./Closer";
import { ManySummary } from "./ManySummary";
import { PageGroup } from "./PageGroup";
import { useManyKeys } from "./useManyKeys";
import { useManyPictures, useSeen } from "./useManyPictures";

const KEYS: readonly (readonly Section[])[] = [
  [
    {
      heading: "many.keys.heading",
      rows: [
        [["Enter"], "many.keys.enter"],
        [["Space"], "many.keys.space"],
        [["U"], "many.keys.undo"],
      ],
    },
  ],
  [
    {
      heading: "keys.heading_around",
      rows: [
        [["↑ ↓ ← →"], "many.keys.arrows"],
        [["C"], "many.keys.closer"],
        [["N", "~/", "P"], "many.keys.around"],
        [["Esc"], "many.keys.esc"],
      ],
    },
  ],
];

const BAR_BUTTON =
  "inline-flex h-8 flex-shrink-0 items-center gap-2 rounded-[8px] border border-[#d8c9ae] bg-white px-2.5 " +
  "text-ink hover:bg-panel-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm";

interface TopProps {
  session: ManySession;
  /** The group of the closer look. */
  open: { group: ManyGroup; place: number; count: number } | null;
  left: number;
  handled: number;
  onSeeHandled: () => void;
}

function TopBar({ session, open, left, handled, onSeeHandled }: TopProps) {
  const { say, render } = useDecideText();
  const { back, undo } = useDecideMany.getState();
  const canUndo = useAppStore((s) => canUndoPage(session, s.groupDecision));
  const { message, page, pages } = session;
  const isMessage = open === null && message !== null;
  const words = () => {
    if (open !== null) {
      return say(isOut(session, open.group.key) ? "many.closer.note_out" : "many.closer.note");
    }
    if (message !== null) return message.texts.map(render).join(" ");
    return page === null ? "" : say("many.message.nothing_yet");
  };
  return (
    <div className="flex h-[52px] flex-shrink-0 items-center gap-4 overflow-hidden border-b border-group-line bg-toolbar px-3">
      <div className="flex min-w-0 flex-1 basis-0 items-center gap-3 overflow-hidden whitespace-nowrap">
        <button
          type="button"
          data-testid={MANY_BACK}
          onClick={back}
          className={`${BAR_BUTTON} text-[14px]`}
        >
          <Sign of="back" />
          {open === null
            ? say("top.back")
            : say("many.closer.back", { a: pages.findIndex(({ id }) => id === page) + 1 })}
          <Keycap>Esc</Keycap>
        </button>
        <h1 className="flex-shrink-0 text-[14px] font-bold">
          {open === null
            ? say("many.title")
            : say("top.group", { g: open.group.group.group_number })}
        </h1>
        {open !== null && (
          <span className="flex-shrink-0 text-[12px] text-ink-muted">
            {render(filesInGroupText(open.group.group.items, groupSizeText(open.group.group.items)))}
          </span>
        )}
      </div>
      <MessageBox
        kind={isMessage ? message.kind : null}
        words={words()}
        onUndo={isMessage && message.hasUndo && canUndo ? () => undo() : null}
      />
      <div className="flex min-w-0 flex-1 basis-0 items-center justify-end gap-3 overflow-hidden whitespace-nowrap text-[14px]">
        {open !== null ? (
          <span className="flex-shrink-0 text-[13px] font-bold">
            {say("many.closer.place", { a: open.place, b: open.count })}
          </span>
        ) : (
          <>
            <span
              data-testid={MANY_COUNTS}
              className="flex min-w-0 items-center gap-1.5 font-bold"
            >
              <Sign of="flag" />
              <span className="truncate">
                {say("many.counts", { a: groupsHere(session).length, b: left })}
              </span>
            </span>
            <button
              type="button"
              data-testid={MANY_HANDLED}
              onClick={onSeeHandled}
              className={`${BAR_BUTTON} text-[12px]`}
            >
              <Sign of="check" />
              {say("top.handled", { n: handled })}
            </button>
          </>
        )}
      </div>
    </div>
  );
}

function BottomBar({
  session,
  groups,
  isReady,
}: {
  session: ManySession;
  groups: readonly ManyGroup[];
  isReady: boolean;
}) {
  const { say, render } = useDecideText();
  const { accept, undo, go, lookCloser, showKeys } = useDecideMany.getState();
  const canUndo = useAppStore((s) => canUndoPage(session, s.groupDecision));
  const accepted = groups.filter(({ key }) => !isOut(session, key));
  const totals = totalsOf(accepted, groups.length - accepted.length);
  return (
    <div className="flex h-[60px] flex-shrink-0 items-center gap-2 border-t border-group-line bg-toolbar px-3">
      <KeyButton
        cap="Enter"
        tone="primary"
        className="flex-shrink-0 whitespace-nowrap"
        disabled={!mayAccept(session)}
        data-testid={MANY_ACCEPT}
        onClick={accept}
      >
        {isReady ? render(acceptText(totals)) : say("many.loading")}
      </KeyButton>
      {totals.takenOut > 0 && (
        <span
          data-testid={MANY_TAKEN_OUT}
          className="ml-2 inline-flex min-w-0 items-center gap-1.5 whitespace-nowrap text-[13px] font-semibold"
        >
          <Sign of="flag" />
          <span className="truncate">{say("many.taken_out", { n: totals.takenOut })}</span>
        </span>
      )}
      <span className="min-w-0 flex-1" />
      <KeyButton cap="U" disabled={!canUndo} data-testid={MANY_UNDO} onClick={() => undo()}>
        {say("button.undo")}
      </KeyButton>
      <KeyButton cap="C" data-testid={MANY_CLOSER_BTN} onClick={() => lookCloser(session.cursor)}>
        {say("many.button.closer")}
      </KeyButton>
      <KeyButton
        cap="P"
        disabled={pageBeside(session, "previous") === null}
        data-testid={MANY_PREVIOUS}
        onClick={() => go("previous")}
      >
        {say("many.button.previous")}
      </KeyButton>
      <span data-testid={MANY_PAGE} className="whitespace-nowrap px-1 text-[13px]">
        {say("many.page", {
          a: session.pages.findIndex(({ id }) => id === session.page) + 1,
          b: session.pages.length,
        })}
      </span>
      <KeyButton
        cap="N"
        disabled={pageBeside(session, "next") === null}
        data-testid={MANY_NEXT}
        onClick={() => go("next")}
      >
        {say("many.button.next")}
      </KeyButton>
      <KeyButton cap="?" tone="quiet" data-testid={MANY_KEYS_BTN} onClick={() => showKeys(true)}>
        {say("button.keys")}
      </KeyButton>
    </div>
  );
}

interface PageProps {
  session: ManySession;
  groups: readonly ManyGroup[];
  isReady: boolean;
  window: Size;
  getPicture: GetPicture;
  root: RefObject<HTMLDivElement | null>;
}

function Page({ session, groups, isReady, window, getPicture, root }: PageProps) {
  const rows = useMemo(() => rowsOfPage(groups, window), [groups, window]);
  const { goToGroup } = useDecideMany.getState();
  useManyKeys(root, {
    goInDirection: (to) => goToGroup(groupBeside(rows, session.cursor, to)),
    toggleCloseUp: () => undefined,
    closeUp: null,
  });
  return (
    <>
      <main className="flex min-h-0 flex-1 flex-col gap-2.5 px-3 py-2">
        {rows.map((row) => (
          <div key={row[0].key} className="flex min-h-0 flex-1 basis-0 gap-2.5">
            {row.map((group) => (
              <PageGroup
                key={group.key}
                group={group}
                place={groups.indexOf(group) + 1}
                isCursor={group.key === session.cursor}
                isOut={isOut(session, group.key)}
                isUnshown={session.unshown.has(group.key)}
                getPicture={getPicture}
              />
            ))}
          </div>
        ))}
      </main>
      <BottomBar session={session} groups={groups} isReady={isReady} />
    </>
  );
}

const NOTHING_OPEN = {
  goInDirection: () => undefined,
  toggleCloseUp: () => undefined,
  closeUp: null,
};

function SummaryKeys({ root }: { root: RefObject<HTMLDivElement | null> }) {
  useManyKeys(root, NOTHING_OPEN);
  return null;
}

function OpenMany() {
  const { say } = useDecideText();
  const session = useDecideMany((s) => s.session);
  const { close, resized, showKeys } = useDecideMany.getState();
  const manifest = useAppStore((s) => s.manifest.groups);
  const below = useAppStore((s) => s.manifest.confirmBelow ?? "high");
  const remembered = useDecideView((s) => s.session.remembered);
  const known = candidatesIn(manifest, below, remembered);
  const index = listIndex(manifest, below);
  const page = pageAt(session);
  const groups = useMemo(
    () => page?.groups.flatMap((key) => known.get(key) ?? []) ?? [],
    [page, known]
  );
  const getPicture = useManyPictures(session, known);
  const isReady = useSeen(session, groups, getPicture);
  const root = useRef<HTMLDivElement>(null);

  const window = useWindowSize();
  const [laidFor, setLaidFor] = useState(window);
  useEffect(() => {
    if (laidFor === window) return;
    setLaidFor(window);
    resized();
  }, [laidFor, window, resized]);

  useLayoutEffect(() => {
    root.current?.focus();
    // The list is only hidden: a video of the preview would play on unseen.
    document.querySelectorAll("video").forEach((video) => video.pause());
  }, []);

  const seeHandled = () => {
    useAppStore.getState().setHandledOnly(true);
    close();
  };
  const { closer } = session;
  const inCloser = closer === null ? undefined : groups.find(({ key }) => key === session.cursor);
  const open =
    inCloser === undefined
      ? null
      : { group: inCloser, place: groups.indexOf(inCloser) + 1, count: groups.length };
  return (
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label={say("many.title")}
      tabIndex={-1}
      data-testid={MANY_VIEW}
      data-page={page === null ? "none" : session.pages.indexOf(page) + 1}
      data-accepts={mayAccept(session)}
      className="fixed inset-0 z-40 flex flex-col bg-titlebar text-[14px] text-ink outline-none"
      onMouseDown={(e) => {
        // A button that was only clicked does not keep the focus: Enter goes on
        // to mean "accept this page".
        if ((e.target as Element).closest("button")) e.preventDefault();
        root.current?.focus();
      }}
    >
      <TopBar
        session={session}
        open={open}
        left={index.left}
        handled={index.handled}
        onSeeHandled={seeHandled}
      />
      {page === null ? (
        <>
          <ManySummary left={index.left} onSeeHandled={seeHandled} />
          <SummaryKeys root={root} />
        </>
      ) : closer !== null && open !== null ? (
        <Closer
          {...open}
          picture={closer.picture}
          closeUp={closer.closeUp}
          isOut={isOut(session, open.group.key)}
          isUnshown={session.unshown.has(open.group.key)}
          window={window}
          getPicture={getPicture}
          root={root}
        />
      ) : (
        <Page
          session={session}
          groups={groups}
          isReady={isReady}
          window={window}
          getPicture={getPicture}
          root={root}
        />
      )}
      {session.isKeysOpen && (
        <KeysBox
          title="many.keys.title"
          intro="many.keys.intro"
          columns={KEYS}
          close="keys.close"
          onClose={() => showKeys(false)}
        />
      )}
    </div>
  );
}

export function DecideManyView() {
  const isOpen = useDecideMany((s) => s.session.isOpen);
  return isOpen ? <OpenMany /> : null;
}
