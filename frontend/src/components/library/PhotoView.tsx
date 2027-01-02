// One photo or video, as large as the window allows, with where it is.

import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { getPhoto, largeUrl, openFolder, videoUrl, type PhotoDetails } from "@/api/library";
import { Glyph } from "@/components/simple/parts";
import { endLoadOnLeave } from "@/lib/endLoad";
import type { Photo } from "@/lib/library/layout";
import { prefersTranscodedVideo } from "@/lib/videoCapabilities";
import { useLibrary } from "@/store/library";
import { LIBRARY_FOLDER, LIBRARY_LARGE, LIBRARY_PHOTO, LIBRARY_SAME_DAY, LIBRARY_STRIP } from "@/testids";
import { SmallPicture } from "./SmallPicture";
import { useLibraryText } from "./useLibraryText";

/** So many on each side of the photo in the strip. */
const BESIDE = 4;

/** What the window can show, and no more: a larger one takes longer to read. */
const sideOfWindow = () => (Math.max(window.innerWidth, window.innerHeight) * window.devicePixelRatio > 1600 ? 2560 : 1600);

/** The small picture at once, and the large one over it when that is read. Then the next one is read ahead. */
function Still({ photo, next, side }: { photo: Photo; next: Photo | undefined; side: number }) {
  const { t } = useLibraryText();
  const url = largeUrl(photo, side);
  const [state, setState] = useState<"reading" | "there" | "failed">("reading");
  useEffect(() => {
    if (state !== "there" || next === undefined || next.isVideo) return;
    const ahead = new Image();
    ahead.src = largeUrl(next, side);
    return () => {
      ahead.src = "";
    };
  }, [state, next, side]);
  return (
    <>
      {state !== "there" && <SmallPicture photo={photo} />}
      {state !== "failed" && (
        <img
          src={url}
          alt=""
          draggable={false}
          data-testid={LIBRARY_LARGE}
          data-state={state}
          style={{ visibility: state === "there" ? "visible" : "hidden" }}
          ref={endLoadOnLeave}
          onLoad={() => setState("there")}
          onError={() => setState("failed")}
        />
      )}
      {state === "failed" && (
        <p className="says" role="status">
          {t("web.library.only_small", "Only the small picture can be shown now. Is the drive with the photo switched on?")}
        </p>
      )}
    </>
  );
}

function Player({ photo, name }: { photo: Photo; name: string }) {
  const { t } = useLibraryText();
  const [isTranscoded, setIsTranscoded] = useState(() => prefersTranscodedVideo(name));
  const [state, setState] = useState<"first" | "second" | "failed">("first");
  const [isReady, setIsReady] = useState(false);
  if (state === "failed") {
    return (
      <>
        <SmallPicture photo={photo} />
        <p className="says" role="status">
          {t("web.library.no_video", "This video cannot be played now. Is the drive with it switched on?")}
        </p>
      </>
    );
  }
  return (
    <>
      {!isReady && <SmallPicture photo={photo} isQuiet />}
      <video
        key={String(isTranscoded)}
        src={videoUrl(photo, isTranscoded)}
        controls
        autoPlay
        data-testid={LIBRARY_LARGE}
        data-state={isReady ? "there" : "reading"}
        onCanPlay={() => setIsReady(true)}
        onError={() => {
          // A browser may not know this kind: then the app makes one that it knows, and the other way round.
          setIsTranscoded(!isTranscoded);
          setState(state === "first" ? "second" : "failed");
        }}
      />
      {!isReady && isTranscoded && (
        <p className="says" role="status">
          {t("web.library.video_wait", "The video is being prepared. This can take a moment.")}
        </p>
      )}
    </>
  );
}

interface PhotoViewProps {
  photos: readonly Photo[];
  at: number;
  onMove(at: number): void;
  onClose(): void;
  /** Without it there is no such button. */
  onSameDay?(day: string): void;
  /** Where the button at the top leads, when it is not to all photos. */
  back?: string;
  /** What else can be done with the photo. */
  children?: ReactNode;
}

export function PhotoView({ photos, at, onMove, onClose, onSameDay, back, children }: PhotoViewProps) {
  const { t, count, moment } = useLibraryText();
  const photo = photos[at];
  const next = useRef<HTMLButtonElement>(null);
  const strip = useRef<HTMLDivElement>(null);
  const [side] = useState(sideOfWindow);
  const [details, setDetails] = useState<{ number: number; of: PhotoDetails } | null>(null);
  const [isFolderLost, setIsFolderLost] = useState(false);
  const { number } = photo;
  const changes = useLibrary((s) => s.changes);
  useEffect(() => setIsFolderLost(false), [number]);
  useEffect(() => {
    let isWanted = true;
    getPhoto(number).then(
      (of) => isWanted && setDetails({ number, of }),
      () => undefined
    );
    return () => {
      isWanted = false;
    };
  }, [number, changes]); // its files may be others after a change
  // In a narrow window not all of the strip can be seen.
  useEffect(() => {
    strip.current?.querySelector("[aria-current]")?.scrollIntoView?.({ inline: "center", block: "nearest" });
  }, [number]);
  const known = details?.number === number ? details.of : null;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // The arrows of a player belong to the player.
      if (event.target instanceof HTMLVideoElement) return;
      const by = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      if (by !== 0 && photos[at + by] !== undefined) onMove(at + by);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [photos, at, onMove]);

  const all = useLibrary((s) => s.photos) ?? photos;
  const sameDay = photo.day === "" ? 0 : all.reduce((sum, one) => sum + Number(one.day === photo.day), 0);
  const from = Math.max(0, Math.min(at - BESIDE, photos.length - 2 * BESIDE - 1));
  const [first, ...others] = known?.files ?? [];

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Content
          className="simple photos photo"
          data-testid={LIBRARY_PHOTO}
          data-number={number}
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            next.current?.focus();
          }}
          onCloseAutoFocus={(event) => event.preventDefault()}
        >
          <div className="stage">
            <header>
              <button type="button" className="bt onDark" onClick={onClose}>
                <Glyph name="left" />
                {back ?? t("web.library.back", "Back to all photos")}
              </button>
            </header>
            <div className="middle-row">
              <button
                type="button"
                className="bt onDark turn"
                aria-label={t("web.library.previous", "Previous")}
                disabled={at === 0}
                onClick={() => onMove(at - 1)}
              >
                <Glyph name="left" size={22} />
              </button>
              <div className="whole">
                {photo.isVideo ? (
                  known !== null && <Player key={number} photo={photo} name={first?.name ?? ""} />
                ) : (
                  <Still key={number} photo={photo} next={photos[at + 1]} side={side} />
                )}
              </div>
              <button
                ref={next}
                type="button"
                className="bt onDark turn"
                aria-label={t("web.library.next", "Next")}
                disabled={at === photos.length - 1}
                onClick={() => onMove(at + 1)}
              >
                <Glyph name="right" size={22} />
              </button>
            </div>
            <div ref={strip} className="strip" data-testid={LIBRARY_STRIP}>
              {photos.slice(from, from + 2 * BESIDE + 1).map((one, place) => (
                <button
                  key={one.number}
                  type="button"
                  tabIndex={-1}
                  aria-label={one.isVideo ? t("web.library.open_video", "Open video") : t("web.library.open_photo", "Open photo")}
                  aria-current={from + place === at ? "true" : undefined}
                  onClick={() => onMove(from + place)}
                >
                  <SmallPicture photo={one} isQuiet />
                </button>
              ))}
            </div>
          </div>
          <aside>
            <Dialog.Title asChild>
              <h2>{photo.isVideo ? t("web.library.this_video", "This video") : t("web.library.this_photo", "This photo")}</h2>
            </Dialog.Title>
            {known !== null && (
              <dl>
                <dt>{t("web.library.time", "Time")}</dt>
                <dd>{known.taken === null ? t("web.library.undated", "No date") : moment(known.taken)}</dd>
                <dt>{t("web.library.where", "Where it is")}</dt>
                <dd>
                  {first?.folder}
                  <br />
                  {first?.name}
                  {others.length > 0 && (
                    <div className="dim" title={others.map((one) => `${one.folder}\n${one.name}`).join("\n\n")}>
                      {t("web.library.also", "The same one in other places: {n}", { n: count(others.length) })}
                    </div>
                  )}
                </dd>
              </dl>
            )}
            <div className="acts">
              {children}
              <button
                type="button"
                className="bt"
                data-testid={LIBRARY_FOLDER}
                onClick={() => void openFolder(number).then(() => setIsFolderLost(false), () => setIsFolderLost(true))}
              >
                <Glyph name="folder" size={18} />
                {t("web.library.folder", "Open folder")}
              </button>
              {isFolderLost && (
                <p role="status">{t("web.library.folder_lost", "The folder cannot be opened now. Is the drive switched on?")}</p>
              )}
              {onSameDay && sameDay > 1 && (
                <button type="button" className="bt" data-testid={LIBRARY_SAME_DAY} onClick={() => onSameDay(photo.day)}>
                  {t("web.library.same_day", "Same day: {n}", { n: count(sameDay) })}
                </button>
              )}
            </div>
          </aside>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
