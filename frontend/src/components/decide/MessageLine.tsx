// What just happened, in the middle of the top bar, with its Undo.

import { Undo2 } from "lucide-react";
import type { ReactNode } from "react";

import { StillImage } from "@/components/StillImage";
import { isNotKnown, type Message } from "@/lib/decide/session";
import { cn } from "@/lib/utils";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { DECIDE_MESSAGE, DECIDE_MESSAGE_UNDO } from "@/testids";
import { Keycap, MarkSign, Sign } from "./parts";
import { useCanUndo } from "./useCanUndo";
import { useDecideText } from "./useDecideText";

/** Small pictures say which file was kept, up to this many files. */
const MOST_PICTURES = 3;

function SmallPictures({ message }: { message: Message }) {
  return (
    <span className="flex flex-shrink-0 gap-1" data-small-pictures>
      {message.pictures.map(({ row, mark }) => (
        <span
          key={row.file_path}
          className="flex h-[26px] overflow-hidden rounded-[4px] border border-[#d8c9ae]"
        >
          <StillImage
            src={row.thumbnail_url}
            alt=""
            draggable={false}
            className="h-full w-[34px] bg-image-surround object-contain"
          />
          <span
            className={cn(
              "flex w-[18px] items-center justify-center text-[12px]",
              mark === "keep" ? "bg-dec-keep-bg" : "bg-dec-delete-bg text-white"
            )}
          >
            <MarkSign mark={mark} className="h-3 w-3" />
          </span>
        </span>
      ))}
    </span>
  );
}

const ICONS = {
  decided: <Sign of="check" />,
  before: <Sign of="check" />,
  regrouped: <Sign of="check" />,
  undone: <Undo2 aria-hidden="true" className="h-4 w-4 flex-shrink-0 text-warm" />,
  failed: (
    <span aria-hidden="true" className="flex-shrink-0 font-bold text-danger-warm">
      !
    </span>
  ),
  note: null,
};

interface MessageBoxProps {
  /** Null: nothing happened yet. */
  kind: Message["kind"] | null;
  pictures?: ReactNode;
  words: string;
  /** Null: there is nothing to take back. */
  onUndo: (() => void) | null;
  /** There is no room for it in one line. */
  isTight?: boolean;
}

/** The box in the middle of the top bar; also of "Decide many at once". */
export function MessageBox({ kind, pictures, words, onUndo, isTight = false }: MessageBoxProps) {
  const { say } = useDecideText();
  const isQuiet = kind === null || kind === "note";
  return (
    // The live region stays; only its words change, so they are read out.
    <div
      role="status"
      data-testid={DECIDE_MESSAGE}
      data-kind={kind ?? "nothing"}
      className={cn(
        "flex h-9 items-center gap-2.5 rounded-[8px] border pl-3 pr-1.5",
        isTight ? "min-w-0 flex-1 text-[11px] leading-[12px]" : "flex-shrink-0 whitespace-nowrap text-[13px]",
        isQuiet
          ? "border-transparent text-ink-muted"
          : "border-[#d8c9ae] bg-white text-ink",
        kind === "failed" && "border-danger-warm"
      )}
    >
      {kind !== null && ICONS[kind]}
      {pictures}
      <span className={cn(!isQuiet && "font-semibold")}>{words}</span>
      {onUndo !== null ? (
        <button
          type="button"
          data-testid={DECIDE_MESSAGE_UNDO}
          onClick={onUndo}
          className="inline-flex h-[26px] flex-shrink-0 items-center gap-2 rounded-[6px] border border-[#d8c9ae] bg-white pl-2.5 pr-1.5 text-[12px] hover:bg-panel-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm"
        >
          {say("button.undo")}
          <Keycap className="h-5 min-w-5 px-[5px]">U</Keycap>
        </button>
      ) : (
        <span className="w-1.5" />
      )}
    </div>
  );
}

interface MessageLineProps {
  /** Null: nothing happened yet. */
  message: Message | null;
  /** The open group holds photos of different moments, and nothing else is open in it. */
  isSimilar: boolean;
  /** There is no room for them otherwise. */
  withPictures: boolean;
  isTight: boolean;
}

export function MessageLine({ message, isSimilar, withPictures, isTight }: MessageLineProps) {
  const { say, render } = useDecideText();
  const undo = useDecideView((s) => s.undo);
  const canUndo = useCanUndo();
  const lastGroup = useAppStore((s) => s.groupDecision?.groupNumber);
  // Also while nobody knows whether it was saved.
  const isAboutLast =
    message?.kind === "decided" ||
    message?.kind === "regrouped" ||
    message?.texts.some((value) => isNotKnown(value) && (value.params.g ?? null) === lastGroup);
  const count = message?.pictures.length ?? 0;
  return (
    <MessageBox
      isTight={isTight}
      kind={message?.kind ?? null}
      pictures={
        message !== null &&
        withPictures &&
        count > 0 &&
        count <= MOST_PICTURES && <SmallPictures message={message} />
      }
      words={
        message === null
          ? say(isSimilar ? "message.similar" : "message.nothing_yet")
          : message.texts.map(render).join(" ")
      }
      onUndo={isAboutLast && canUndo ? () => undo() : null}
    />
  );
}
