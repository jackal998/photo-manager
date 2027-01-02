// What the search needs before it can find anything: the user's yes, its files, and a look at every photo.

import { useEffect, useRef, useState, type ReactNode } from "react";

import type { SearchStatus } from "@/api/search";
import { Bar } from "@/components/simple/parts";
import { size } from "@/lib/simple/format";
import { useSearch } from "@/store/search";
import { SEARCH_PAUSE, SEARCH_PROGRESS, SEARCH_START } from "@/testids";
import { useLibraryText } from "./useLibraryText";

const ENOUGH_TO_TELL_MS = 20_000;

/** The minutes it still takes, from how fast it went since this page was opened. Null until that can be told. */
function useMinutesLeft(done: number, all: number, isGoing: boolean): number | null {
  const start = useRef<{ at: number; done: number } | null>(null);
  const [minutes, setMinutes] = useState<number | null>(null);
  useEffect(() => {
    if (!isGoing) {
      start.current = null;
      setMinutes(null);
      return;
    }
    const now = performance.now();
    start.current ??= { at: now, done };
    const took = now - start.current.at;
    const made = done - start.current.done;
    if (took >= ENOUGH_TO_TELL_MS && made > 0) setMinutes(((all - done) * took) / made / 60_000);
  }, [done, all, isGoing]);
  return minutes;
}

interface CardProps {
  title: string;
  says: string;
  share?: number;
  isWarning?: boolean;
  children?: ReactNode;
}

function Card({ title, says, share, isWarning = false, children }: CardProps) {
  return (
    <section className={isWarning ? "card warn" : "card"} role={isWarning ? "status" : undefined} data-testid={SEARCH_PROGRESS}>
      <div className="tx">
        <b>{title}</b>
        {share !== undefined && (
          <div>
            <Bar share={share} />
          </div>
        )}
        <span className={isWarning ? undefined : "dim"}>{says}</span>
      </div>
      {children}
    </section>
  );
}

/** Shown to somebody who never searched. Nothing is fetched before they say so. */
function Invitation({ bytes }: { bytes: number }) {
  const { t } = useLibraryText();
  const { start } = useSearch.getState();
  return (
    <Card
      title={t("web.search.invite", "Find photos by typing what you remember, however vague")}
      says={t(
        "web.search.invite_why",
        "The first time, {size} have to be fetched from the internet, once. Your photos are only looked at on this computer, and never sent anywhere.",
        { size: size(bytes) }
      )}
    >
      <button type="button" className="bt pri" data-testid={SEARCH_START} onClick={() => void start()}>
        {t("web.search.invite_go", "Fetch it and begin")}
      </button>
    </Card>
  );
}

function PauseButton({ isPaused }: { isPaused: boolean }) {
  const { t } = useLibraryText();
  const { pause } = useSearch.getState();
  return (
    <button type="button" className="bt" data-testid={SEARCH_PAUSE} onClick={() => void pause(!isPaused)}>
      {isPaused ? t("web.library.go_on", "Go on") : t("web.library.pause", "Pause")}
    </button>
  );
}

function Fetching({ model, isPaused }: { model: SearchStatus["model"]; isPaused: boolean }) {
  const { t } = useLibraryText();
  const { start } = useSearch.getState();
  const why = {
    offline: t("web.search.offline", "There is no way to the internet now. What was fetched is kept."),
    no_room: t("web.search.no_room", "The disk of this computer is too full. Make some room, then try again."),
    no_place: t("web.search.no_place", "The files cannot be kept on this computer. Another program may be holding the folder."),
    broken: t("web.search.broken", "What came was not the right file, so it was thrown away."),
  };
  if (model.state in why) {
    return (
      <Card title={t("web.search.stopped", "The search is not ready yet")} says={why[model.state as keyof typeof why]} isWarning>
        <button type="button" className="bt" data-testid={SEARCH_START} onClick={() => void start()}>
          {t("web.library.again", "Try again")}
        </button>
      </Card>
    );
  }
  return (
    <Card
      title={t("web.search.fetching", "The search is being prepared. You can look at your photos meanwhile.")}
      share={model.done / model.all}
      says={t("web.search.fetching_n", "{done} of {all} fetched, only this once. You can close the app: it goes on next time.", {
        done: size(model.done),
        all: size(model.all),
      })}
    >
      <PauseButton isPaused={isPaused} />
    </Card>
  );
}

function Looking({ photos, isPaused }: { photos: SearchStatus["photos"]; isPaused: boolean }) {
  const { t, count } = useLibraryText();
  const minutes = useMinutesLeft(photos.whole, photos.all, photos.state === "working");
  const left =
    minutes === null
      ? ""
      : minutes >= 90
        ? t("web.search.hours", "about {n} hours left", { n: count(Math.round(minutes / 60)) })
        : t("web.search.minutes", "about {n} minutes left", { n: count(Math.max(1, Math.round(minutes))) });
  return (
    <Card
      title={t("web.search.looking", "You can search already. The other photos follow.")}
      share={photos.whole / photos.all}
      says={[
        t("web.search.looking_n", "{done} of {all} looked at", { done: count(photos.whole), all: count(photos.all) }),
        ...(left === "" ? [] : [left]),
        t("web.search.looking_why", "Photos are only read, no file is changed. You can close the app: it goes on next time."),
      ].join(t("web.search.between", " · "))}
    >
      <PauseButton isPaused={isPaused} />
    </Card>
  );
}

export function SearchReady() {
  const { t } = useLibraryText();
  const status = useSearch((s) => s.status);
  if (status === null) return null;
  const { model, photos } = status;
  if (!status.on) return <Invitation bytes={model.all} />;
  if (model.state !== "ready") return <Fetching model={model} isPaused={status.paused} />;
  if (photos.state === "full") {
    return (
      <Card
        title={t("web.search.stopped_looking", "Not all photos can be searched")}
        says={t("web.search.no_room_looking", "The disk of this computer is too full. Make some room, and it goes on by itself.")}
        isWarning
      />
    );
  }
  return photos.whole < photos.all ? <Looking photos={photos} isPaused={status.paused} /> : null;
}
