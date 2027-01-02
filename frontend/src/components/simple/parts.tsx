// Small parts that every step of the simple way uses.

import { useEffect, useRef, type ReactNode } from "react";

import { useSimpleText } from "./useSimpleText";
import type { Pair } from "@/lib/simple/types";
import { useLibrary } from "@/store/library";
import { useSimple, type Note } from "@/store/simple";
import { SIMPLE_ALL_TOOLS, SIMPLE_HEADING, SIMPLE_NOTE, SIMPLE_PHOTOS } from "@/testids";

/** Drawn by design in a box of 14 or 22. */
const GLYPHS = {
  all: [14, "M2 2h4v4H2zM8 2h4v4H8zM2 8h4v4H2zM8 8h4v4H8z"],
  close: [14, "M3.5 3.5l7 7M10.5 3.5l-7 7"],
  plus: [14, "M7 2.5v9M2.5 7h9"],
  tick: [14, "M2 7.5 5.5 11 12 3.5"],
  ring: [14, "M7 1.8a5.2 5.2 0 1 1-5.2 5.2"],
  again: [14, "M11.6 7a4.6 4.6 0 1 1-1.4-3.3M11.8 1.6v2.6H9.2"],
  eye: [14, "M1.2 7S3.4 3 7 3s5.8 4 5.8 4-2.2 4-5.8 4S1.2 7 1.2 7zM5.3 7a1.7 1.7 0 1 0 3.4 0a1.7 1.7 0 1 0-3.4 0"],
  go: [14, "M1.4 7a5.6 5.6 0 1 0 11.2 0a5.6 5.6 0 1 0-11.2 0M4.8 4.8l4.4 4.4M9.2 4.8 4.8 9.2"],
  right: [14, "M5.5 3l4 4-4 4"],
  play: [14, "M4.5 2.8v8.4L11 7z"],
  left: [14, "M8.5 3 4.5 7l4 4"],
  folder: [22, "M2.5 6.5v11a1.5 1.5 0 0 0 1.5 1.5h14a1.5 1.5 0 0 0 1.5-1.5v-9A1.5 1.5 0 0 0 18 7h-7L9 4.5H4A1.5 1.5 0 0 0 2.5 6z"],
  drive: [22, "M4.5 6h13a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM6 12.5h6M15.5 12.5h.6"],
  nas: [22, "M6.5 2.5h9a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2zM4.5 8.5h13M8 5.5h.6M8 11.5h.6M11 14.5v4M5 18.5h12"],
  bin: [22, "M4 6h14M8.5 6V3.5h5V6M5.5 6l1 13h9l1-13M9 9.5v6M13 9.5v6"],
  photos: [22, "M4 6h10a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 14 18H4a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 4 6zM6.5 6V3.5h13v12h-4M2.5 15l4-4 3.5 3.5 2-2 3.5 3.5"],
  info: [22, "M2.5 11a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0-17 0M11 10v5.5M11 6.8v.2"],
} as const;

export function Glyph({ name, size = 14 }: { name: keyof typeof GLYPHS | "waiting"; size?: number }) {
  const [box, path] = name === "waiting" ? [14, ""] : GLYPHS[name];
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox={`0 0 ${box} ${box}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={name === "tick" ? 2 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {name === "waiting" ? <circle cx="7" cy="7" r="4.6" strokeDasharray="1.6 2.6" /> : <path d={path} />}
    </svg>
  );
}

/** The heading has the focus when a step opens: a stray Enter then presses nothing. */
export function Heading({ children, className = "h1" }: { children: ReactNode; className?: string }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({ preventScroll: true }), []);
  return (
    <h1 ref={heading} tabIndex={-1} className={className} data-testid={SIMPLE_HEADING}>
      {children}
    </h1>
  );
}

/** `left` stands in place of the name. */
export function TopBar({ left, hasAll = true }: { left?: ReactNode; hasAll?: boolean }) {
  const { say } = useSimpleText();
  const toAll = useSimple((s) => s.toAll);
  const hasPhotos = useLibrary((s) => s.hasPhotos);
  const showLibrary = useLibrary((s) => s.show);
  return (
    <header className="top">
      {left ?? <b>{say("top_title")}</b>}
      {hasPhotos && (
        <button type="button" className="bt sm" data-testid={SIMPLE_PHOTOS} onClick={() => showLibrary(true)}>
          <Glyph name="photos" size={16} />
          {say("top_photos")}
        </button>
      )}
      <span className="sp" />
      {hasAll && (
        <button
          type="button"
          className="bt sm"
          title={say("top_all_tip")}
          data-testid={SIMPLE_ALL_TOOLS}
          onClick={() => void toAll()}
        >
          <Glyph name="all" />
          {say("top_all")}
        </button>
      )}
    </header>
  );
}

/** What went wrong or was stopped, or why the numbers may still change, above the heading of a step. */
export function NoteLine() {
  const { say } = useSimpleText();
  const note = useSimple(noteOfPage);
  return (
    <div role="status" className={note === null ? "contents" : undefined}>
      {note !== null && (
        <p className="note" data-testid={SIMPLE_NOTE}>
          {say(note.key, note.params)}
        </p>
      )}
    </div>
  );
}

const UNREAD: Record<"busy" | "damaged", Note> = { busy: { key: "unread" }, damaged: { key: "damaged" } };
const DISK_LATE: Note = { key: "disk_late" };

function noteOfPage({ note, unread, result, step }: ReturnType<typeof useSimple.getState>): Note | null {
  if (note !== null) return note;
  if (unread !== null) return UNREAD[unread];
  return result?.is_disk_late && step !== "start" ? DISK_LATE : null;
}

/** Below a picture: what happens to it. */
export function Band({ pair, side }: { pair: Pair; side: "stays" | "copy" }) {
  const { say } = useSimpleText();
  const isGoing = side === "copy" && !pair.kept;
  return (
    <div className={isGoing ? "bn d" : "bn k"}>
      <Glyph name={isGoing ? "go" : "tick"} />
      {say(isGoing ? "see_go" : side === "copy" ? "see_too" : "see_stay")}
    </div>
  );
}

export function Sure({ children, className = "ok" }: { children: ReactNode; className?: string }) {
  return (
    <div className={className}>
      <Glyph name="tick" size={16} />
      <span>{children}</span>
    </div>
  );
}

export function Bar({ share, isThick = false, testId }: { share: number; isThick?: boolean; testId?: string }) {
  const percent = Math.min(100, Math.max(0, share * 100));
  return (
    <div
      className={isThick ? "track thick" : "track"}
      style={isThick ? undefined : { flex: "1 1 100%" }}
      role="progressbar"
      aria-valuenow={Math.floor(percent)}
      aria-valuemin={0}
      aria-valuemax={100}
      data-testid={testId}
    >
      <div style={{ width: `${percent}%` }} />
    </div>
  );
}
