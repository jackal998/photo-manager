// The main screen: all photos and videos.

import { useCallback, useEffect, useRef, useState } from "react";

import type { SearchStatus } from "@/api/search";
import { Bar } from "@/components/simple/parts";
import "@/components/simple/simple.css";
import { useLibrary } from "@/store/library";
import { useSearch } from "@/store/search";
import { useAppStore } from "@/store/useAppStore";
import { LIBRARY_AWAY, LIBRARY_CLEAN, LIBRARY_ELSEWHERE, LIBRARY_PAUSE, LIBRARY_READING, LIBRARY_VIEW } from "@/testids";
import "./library.css";
import { PhotoView } from "./PhotoView";
import { Timeline, type TimelineHandle } from "./Timeline";
import { Examples, SearchField } from "./SearchField";
import { SearchReady } from "./SearchReady";
import { SearchView } from "./SearchView";
import { useLibraryText } from "./useLibraryText";

const WORKING_MS = 3000;
const QUIET_MS = 30_000;

/** The model is here, and every photo with a small picture was looked at. */
const isSearchDone = ({ model, photos }: SearchStatus) =>
  model.state === "ready" && photos.all > 0 && photos.whole >= photos.all;

function Lock() {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
      <rect x="3" y="7" width="10" height="7" rx="1.5" />
      <path d="M5 7V5a3 3 0 0 1 6 0v2" />
    </svg>
  );
}

/** The small pictures are on their way, or cannot go on. */
function Reading() {
  const { t, count } = useLibraryText();
  const small = useLibrary((s) => s.small);
  const pause = useLibrary((s) => s.pause);
  if (small === null || small.state === "ready" || small.state === "away" || small.done >= small.all) return null;
  if (small.state === "full") {
    return (
      <section className="card warn" role="status">
        {t("web.library.full", "The disk of this computer is almost full, so no more small pictures are kept. The photos themselves are not touched.")}
      </section>
    );
  }
  const isPaused = small.state === "paused";
  return (
    <section className="card" data-testid={LIBRARY_READING}>
      <div className="tx">
        <b>{t("web.library.reading", "You can look around already. The other small pictures follow.")}</b>
        <div>{/* the bar is made for a row, and would have no height in this column */}
          <Bar share={small.done / small.all} />
        </div>
        <span className="dim">
          {t(
            "web.library.reading_n",
            "{done} of {all} are ready. Photos are only read, no file is changed. You can close the app: it goes on next time.",
            { done: count(small.done), all: count(small.all) }
          )}
        </span>
      </div>
      <button type="button" className="bt" data-testid={LIBRARY_PAUSE} onClick={() => void pause(!isPaused)}>
        {isPaused ? t("web.library.go_on", "Go on") : t("web.library.pause", "Pause")}
      </button>
    </section>
  );
}

function Away() {
  const { t } = useLibraryText();
  const askDrives = useLibrary((s) => s.askDrives);
  const drives = useLibrary((s) => s.away.join(", "));
  const [isAsking, setIsAsking] = useState(false);
  return (
    <section className="card warn" role="status" data-testid={LIBRARY_AWAY}>
      <div className="tx">
        <b>
          {drives === ""
            ? t("web.library.away", "The place with the photos cannot be reached now")
            : t("web.library.away_drives", "A place with photos cannot be reached now: {drives}", { drives })}
        </b>
        <span>
          {t(
            "web.library.away_why",
            "You can still look at the small pictures. For the full size, switch on the NAS or plug in the drive. Nothing is lost."
          )}
        </span>
      </div>
      <button
        type="button"
        className="bt"
        disabled={isAsking}
        onClick={() => {
          setIsAsking(true);
          void askDrives().finally(() => setIsAsking(false));
        }}
      >
        {t("web.library.again", "Try again")}
      </button>
    </section>
  );
}

/** What goes on behind this screen, or needs the user there. */
function Elsewhere() {
  const { t } = useLibraryText();
  const clearing = useLibrary((s) => s.clearing);
  const show = useLibrary((s) => s.show);
  const isSearching = useAppStore((s) => s.scan.status === "running");
  if (clearing === null && !isSearching) return null;
  return (
    <section className={clearing === "stopped" ? "card warn" : "card"} role="status" data-testid={LIBRARY_ELSEWHERE}>
      <div className="tx">
        <b>
          {clearing === "stopped"
            ? t("web.library.clearing_stopped", "The last clean-up stopped halfway")
            : clearing === "running"
              ? t("web.library.clearing", "Copies are being cleared now")
              : t("web.library.searching", "The search for copies is running. New photos show up here when it is done.")}
        </b>
      </div>
      <button type="button" className="bt" onClick={() => show(false)}>
        {clearing === "stopped" ? t("web.library.see_what", "See what was done") : t("web.library.see", "Have a look")}
      </button>
    </section>
  );
}

export function PhotosView() {
  const { t, count } = useLibraryText();
  const photos = useLibrary((s) => s.photos);
  const isAway = useLibrary((s) => s.away.length > 0);
  const show = useLibrary((s) => s.show);
  const isMaking = useLibrary((s) => s.small !== null && (s.small.state === "working" || s.small.state === "waiting"));
  const isPreparing = useSearch((s) => s.status !== null && s.status.on && !isSearchDone(s.status));
  const isWorking = isMaking || isPreparing;
  const canFind = useSearch((s) => s.status !== null && s.status.on && s.status.model.state === "ready");
  const isSearchOpen = useSearch((s) => s.clue !== null);
  const lookedAt = useSearch((s) => (s.status !== null && s.status.on && isSearchDone(s.status) ? s.status.photos.whole : 0));
  const timeline = useRef<TimelineHandle>(null);
  const top = useRef<number | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  useEffect(() => {
    void useLibrary.getState().askDrives();
    void useLibrary.getState().askClearing();
  }, []);
  useEffect(() => {
    const look = () => {
      if (document.hidden) return;
      const { look: lookAgain, askDrives, askClearing, away, clearing } = useLibrary.getState();
      void lookAgain();
      void useSearch.getState().look();
      if (away.length > 0) void askDrives();
      if (clearing === "running") void askClearing();
    };
    look();
    const timer = setInterval(look, isWorking ? WORKING_MS : QUIET_MS);
    return () => clearInterval(timer);
  }, [isWorking]);

  // By its number: new photos can come in front of it.
  const at = open === null || photos === null ? -1 : photos.findIndex((photo) => photo.number === open);
  // It is not there any more. When it comes back, it does not open by itself.
  useEffect(() => {
    if (open !== null && photos !== null && at < 0) setOpen(null);
  }, [open, photos, at]);
  const move = useCallback((to: number) => setOpen(useLibrary.getState().photos?.[to]?.number ?? null), []);

  return (
    <div className="simple photos" data-testid={LIBRARY_VIEW}>
      <header className="top">
        <b>Photo Manager</b>
        <nav className="nav">
          <button type="button" aria-current="page" onClick={() => useSearch.getState().close()}>
            {t("web.library.photos", "Photos")}
          </button>
          <button type="button" data-testid={LIBRARY_CLEAN} onClick={() => show(false)}>
            {t("web.library.clean", "Clean up copies")}
          </button>
        </nav>
        <span className="sp" />
        {photos !== null && (
          <span className="kept">
            <Lock />
            {lookedAt > 0 && lookedAt >= photos.length
              ? t("web.search.all_looked", "All {n} can be searched. They all stay on your own devices.", { n: count(photos.length) })
              : t("web.library.kept", "Photos and videos: {n}. They all stay on your own devices.", { n: count(photos.length) })}
          </span>
        )}
      </header>
      <div className="notices">
        <Elsewhere />
        {isAway && <Away />}
        {!isSearchOpen && (
          <>
            <Reading />
            {photos !== null && photos.length > 0 && <SearchReady />}
            {canFind && (
              <div className="ask">
                <SearchField />
                <Examples />
              </div>
            )}
          </>
        )}
      </div>
      {isSearchOpen && <SearchView />}
      {photos?.length === 0 && (
        <p className="empty">{t("web.library.empty", "There are no photos here yet. Look for copies once, and they all show up here.")}</p>
      )}
      {photos !== null && photos.length > 0 && !isSearchOpen && <Timeline ref={timeline} photos={photos} top={top} onOpen={move} />}
      {photos !== null && at >= 0 && (
        <PhotoView
          photos={photos}
          at={at}
          onMove={move}
          onClose={() => {
            setOpen(null);
            timeline.current?.goTo(at);
          }}
          onSameDay={(day) => {
            setOpen(null);
            timeline.current?.goToDay(day);
          }}
        />
      )}
    </div>
  );
}
