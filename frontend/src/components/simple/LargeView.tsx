// One pair, as large as the window allows.

import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useRef } from "react";

import { thumbnailUrl } from "@/api/client";
import type { FileRow } from "@/api/types";
import { GroupMediaProvider } from "@/components/GroupMediaProvider";
import { VideoTile } from "@/components/VideoTile";
import { size, splitPath } from "@/lib/simple/format";
import type { Pair, PhotoFile } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_LARGE, SIMPLE_LARGE_KEEP } from "@/testids";
import { Band, Glyph } from "./parts";
import { LARGE, LargePicture, PairPicture, useReadAhead } from "./Pictures";
import { useReason, useSimpleText } from "./useSimpleText";

/** Only what the video tile reads. */
const asRow = (file: PhotoFile): FileRow =>
  ({
    file_path: file.path,
    basename: splitPath(file.path).name,
    thumbnail_url: thumbnailUrl(file.path, LARGE),
  }) as FileRow;

function Half({ pair, side }: { pair: Pair; side: "stays" | "copy" }) {
  const { say } = useSimpleText();
  const file = pair[side];
  const { folder, name } = splitPath(file.path);
  return (
    <section className="lgc">
      <div className="im">
        {file.video ? (
          <>
            {/* Its own tile has the sign to play. */}
            <PairPicture file={file} fallback={<span />} />
            <VideoTile key={file.path} row={asRow(file)} isWhole playLabel={say("big_play")} />
          </>
        ) : (
          <LargePicture file={file} />
        )}
      </div>
      <Band pair={pair} side={side} />
      <div className="fx">
        <b>{name}</b>
        <div className="mono">{folder}</div>
        <div className="mono facts">
          {file.width && file.height ? (
            <>
              <b>
                {file.width}×{file.height}
              </b>
              {" · "}
            </>
          ) : null}
          <b>{size(file.bytes)}</b> · {file.date ?? say("see_nodate")}
        </div>
      </div>
    </section>
  );
}

interface LargeViewProps {
  /** The pairs of the page. */
  pairs: Pair[];
  at: number;
  onMove(at: number): void;
  onClose(): void;
}

export function LargeView({ pairs, at, onMove, onClose }: LargeViewProps) {
  const { say } = useSimpleText();
  const reason = useReason();
  const keepToo = useSimple((s) => s.keepToo);
  const keep = useRef<HTMLButtonElement>(null);
  const view = useRef<HTMLDivElement>(null);
  const pair = pairs[at];
  const photosAt = (number: number) => {
    const one = pairs[number];
    return one === undefined ? [] : [one.stays, one.copy].filter((file) => !file.video);
  };
  useReadAhead(photosAt(at), [...photosAt(at + 1), ...photosAt(at - 1)], LARGE);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // The arrows of a player belong to the player.
      if (event.target instanceof HTMLVideoElement) return;
      const by = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      if (by !== 0 && pairs[at + by] !== undefined) onMove(at + by);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pairs, at, onMove]);

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Content
          ref={view}
          className="simple"
          style={{ position: "fixed", inset: 0, zIndex: 40 }}
          data-testid={SIMPLE_LARGE}
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            keep.current?.focus();
          }}
          onCloseAutoFocus={(event) => event.preventDefault()}
          onPlayCapture={(event) => {
            for (const video of view.current?.querySelectorAll("video") ?? []) {
              if (video !== event.target) video.pause();
            }
          }}
        >
          <header className="top">
            <button type="button" className="bt sm" onClick={onClose}>
              <Glyph name="left" />
              {say("see_back")}
            </button>
            <Dialog.Title style={{ fontSize: 15, fontWeight: 700 }}>{reason(pair)}</Dialog.Title>
          </header>
          <GroupMediaProvider>
            <main className="lgp">
              <Half key={`${pair.copy.path} stays`} pair={pair} side="stays" />
              <Half key={pair.copy.path} pair={pair} side="copy" />
            </main>
          </GroupMediaProvider>
          <footer className="bar">
            <button type="button" className="bt" disabled={at === 0} onClick={() => onMove(at - 1)}>
              <Glyph name="left" />
              {say("big_prev")}
            </button>
            <button
              type="button"
              className="bt"
              disabled={at === pairs.length - 1}
              onClick={() => onMove(at + 1)}
            >
              {say("big_next")}
              <Glyph name="right" />
            </button>
            <span className="dim hide2" style={{ paddingLeft: 8 }}>
              {say("big_n", { a: at + 1, b: pairs.length })}
            </span>
            <span className="sp" />
            <button
              ref={keep}
              type="button"
              className="bt"
              data-testid={SIMPLE_LARGE_KEEP}
              aria-pressed={pair.kept}
              onClick={() => void keepToo(pair, !pair.kept)}
            >
              {say(pair.kept ? "see_btn2" : "see_btn")}
            </button>
          </footer>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
