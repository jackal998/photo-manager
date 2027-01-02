// The photos that were found, and the next round: pick those that come close, and find again.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Glyph } from "@/components/simple/parts";
import type { Photo } from "@/lib/library/layout";
import { choiceOf, countOf, MOST_LINES, newInFront, withLine, type Choice, type Clue } from "@/lib/library/rounds";
import { useLibrary } from "@/store/library";
import { useSearch } from "@/store/search";
import {
  SEARCH_ADD,
  SEARCH_AGAIN,
  SEARCH_AROUND,
  SEARCH_BACK,
  SEARCH_CHIP,
  SEARCH_CLOSE,
  SEARCH_COLOUR,
  SEARCH_KEPT,
  SEARCH_KIND,
  SEARCH_MORE,
  SEARCH_NONE,
  SEARCH_SPREAD,
  SEARCH_TOLD,
  SEARCH_VIEW,
  SEARCH_YEAR,
} from "@/testids";
import { PhotoView } from "./PhotoView";
import { SearchCard } from "./SearchCard";
import { SearchField } from "./SearchField";
import { SearchGrid, type GridHandle } from "./SearchGrid";
import { SmallPicture } from "./SmallPicture";
import { useLibraryText } from "./useLibraryText";

/** As the server names them, and as they are drawn. */
const COLOURS = {
  red: "#c8322b",
  orange: "#e08a2e",
  yellow: "#eec23c",
  green: "#4f8f4b",
  blue: "#2f6f9e",
  purple: "#7d5ba6",
  black: "#24211e",
  white: "#ffffff",
} as const;

const NO_PHOTOS: readonly Photo[] = [];

/** The next photos are asked for so long before the end is in view. */
const AHEAD = "2000px";

/** And in the large view so many photos before the last one. */
const NEAR_END = 30;

function AddLine() {
  const { t } = useLibraryText();
  const typed = useSearch((s) => s.adding);
  const isFull = useSearch((s) => (s.clue?.more.length ?? 0) >= MOST_LINES);
  const { step, add } = useSearch.getState();
  return (
    <form
      className="add"
      onSubmit={(event) => {
        event.preventDefault();
        if (typed.trim() !== "") step();
      }}
    >
      <label>
        <span>{t("web.search.add", "Add something")}</span>
        <input
          type="text"
          value={typed}
          maxLength={300}
          autoComplete="off"
          disabled={isFull}
          placeholder={
            isFull
              ? t("web.search.add_full", "No more fits. Take something out first.")
              : t("web.search.add_hint", "For example: 2012, lab coat, the name of a school")
          }
          data-testid={SEARCH_ADD}
          onChange={(event) => add(event.target.value)}
        />
      </label>
    </form>
  );
}

function Filters({ clue, photos }: { clue: Clue; photos: readonly Photo[] }) {
  const { t } = useLibraryText();
  const { step } = useSearch.getState();
  const years = useMemo(
    () => [...new Set(photos.map((photo) => photo.day.slice(0, 4)))].filter((year) => year !== "").sort().reverse(),
    [photos]
  );
  const names: Record<keyof typeof COLOURS, string> = {
    red: t("web.search.red", "Red"),
    orange: t("web.search.orange", "Orange"),
    yellow: t("web.search.yellow", "Yellow"),
    green: t("web.search.green", "Green"),
    blue: t("web.search.blue", "Blue"),
    purple: t("web.search.purple", "Purple"),
    black: t("web.search.black", "Black"),
    white: t("web.search.white", "White"),
  };
  return (
    <div className="filters">
      <select
        className="pill"
        aria-label={t("web.search.when", "Time")}
        data-testid={SEARCH_YEAR}
        value={clue.year}
        onChange={(event) => step(() => ({ year: event.target.value }))}
      >
        <option value="">{t("web.search.any_time", "Any time")}</option>
        {years.map((year) => (
          <option key={year}>{year}</option>
        ))}
      </select>
      <select
        className="pill"
        aria-label={t("web.search.kind", "Photos and videos")}
        data-testid={SEARCH_KIND}
        value={clue.kind}
        onChange={(event) => step(() => ({ kind: event.target.value as Clue["kind"] }))}
      >
        <option value="">{t("web.search.kind", "Photos and videos")}</option>
        <option value="photo">{t("web.search.only_photos", "Photos only")}</option>
        <option value="video">{t("web.search.only_videos", "Videos only")}</option>
      </select>
      <span className="label">{t("web.search.colour", "Main colour")}</span>
      {(Object.keys(COLOURS) as (keyof typeof COLOURS)[]).map((colour) => (
        <button
          key={colour}
          type="button"
          className="dot"
          title={names[colour]}
          aria-label={names[colour]}
          aria-pressed={clue.colour === colour}
          data-testid={SEARCH_COLOUR}
          data-colour={colour}
          onClick={() => step(() => ({ colour: clue.colour === colour ? "" : colour }))}
        >
          <span style={{ background: COLOURS[colour] }} />
        </button>
      ))}
    </div>
  );
}

/** What is looked for, each part with a way to take it out. */
function Clues({ clue }: { clue: Clue }) {
  const { t, count } = useLibraryText();
  const { step } = useSearch.getState();
  const found = useSearch((s) => s.found);
  const hasOthers = clue.more.length + clue.right.length + clue.wrong.length > 0;
  const chip = (key: string, text: string, drop: () => void) => (
    <button
      key={key}
      type="button"
      className="pill"
      title={t("web.search.drop", "Take this out")}
      data-testid={SEARCH_CHIP}
      onClick={drop}
    >
      {text}
      <Glyph name="close" size={12} />
    </button>
  );
  return (
    <>
      <b>{t("web.search.clues", "You look for")}</b>
      {clue.text !== "" && !hasOthers && <span className="pill">{clue.text}</span>}
      {clue.text !== "" && hasOthers && chip("text", clue.text, () => step(() => ({ text: "" })))}
      {clue.more.map((line, at) => chip(`more-${at}`, line, () => step((now) => ({ more: now.more.filter((one) => one !== line) }))))}
      {found?.places.map(({ name, only, photos }) => (
        <button
          key={name}
          type="button"
          className="pill"
          aria-pressed={only}
          data-testid={SEARCH_CHIP}
          onClick={() => step((now) => ({ places: { ...now.places, [name]: !only } }))}
        >
          {only && <Glyph name="tick" />}
          {t("web.search.only_place", "Only taken in {name} ({n})", { name, n: count(photos) })}
        </button>
      ))}
      {found?.is_timed && (
        <button
          type="button"
          className="pill"
          aria-pressed={clue.is_loose}
          data-testid={SEARCH_CHIP}
          onClick={() => step(() => ({ is_loose: !clue.is_loose }))}
        >
          {clue.is_loose && <Glyph name="tick" />}
          {t("web.search.loose", "Not sure of the time: look before and after it too")}
        </button>
      )}
      {(clue.days.length > 0 || (found !== null && found.days.length > 0)) && (
        <button
          type="button"
          className="pill"
          aria-pressed={clue.days.length > 0}
          data-testid={SEARCH_CHIP}
          onClick={() => step(() => ({ days: clue.days.length > 0 ? [] : (found?.days ?? []) }))}
        >
          {clue.days.length > 0 && <Glyph name="tick" />}
          {t("web.search.only_days", "Only the days of the picked photos: {n}", { n: count(clue.days.length || (found?.days.length ?? 0)) })}
        </button>
      )}
    </>
  );
}

/** What the last step brought. */
function useTold(): string {
  const { t, count } = useLibraryText();
  const { found, before, hasFailed, isFinding } = useSearch();
  const inLibrary = useLibrary((s) => s.photos?.length ?? 0);
  if (hasFailed) return t("web.search.failed", "That did not work just now. Try it once more.");
  if (found === null) {
    return isFinding ? t("web.search.wait", "Looking…") : t("web.search.idle", "Nothing yet. Type what you are looking for.");
  }
  const news = before === null ? null : newInFront(found.groups, before).size;
  return [
    ...(news === null
      ? []
      : [
          news > 0
            ? t("web.search.brought", "New in front after this step: {n}", { n: count(news) })
            : t("web.search.brought_none", "This step brought nothing new to the front"),
        ]),
    found.is_newest
      ? t("web.search.newest_first", "Found: {n}, the latest that fit first", { n: count(found.left) })
      : t("web.search.closest_first", "Found: {n}, the closest first", { n: count(found.left) }),
    ...(found.undated_last > 0 ? [t("web.search.undated_last", "without a date, so last: {n}", { n: count(found.undated_last) })] : []),
    ...(found.undated_out > 0 ? [t("web.search.undated_out", "without a date, so left out: {n}", { n: count(found.undated_out) })] : []),
    ...(found.all < inLibrary ? [t("web.search.not_yet", "cannot be searched yet: {n}", { n: count(inLibrary - found.all) })] : []),
  ].join(t("web.search.between", " · "));
}

export function SearchView() {
  const { t, count, date } = useLibraryText();
  const { clue, found, before, changes, past, isFinding, hasFailed, isMoreMissing } = useSearch();
  const { step, drop, back, close, choose, forget, more } = useSearch.getState();
  const photos = useLibrary((s) => s.photos) ?? NO_PHOTOS;
  const byNumber = useMemo(() => new Map(photos.map((photo) => [photo.number, photo])), [photos]);
  const [isSpread, setSpread] = useState(false);
  /** The photo that is open large, from what was found or from the picked ones. */
  const [large, setLarge] = useState<{ number: number; isPicked: boolean } | null>(null);
  const page = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const grid = useRef<GridHandle>(null);

  // A new round begins at the top, and nobody has to look for it.
  useEffect(() => {
    page.current?.scrollTo?.(0, 0);
    // What was clicked may be gone or off now. Then the keyboard goes on from the top of the page.
    const at = document.activeElement;
    if (at === null || at === document.body || at.matches(":disabled")) page.current?.focus({ preventScroll: true });
  }, [clue]);
  const hasKept = clue !== null && clue.right.length + clue.wrong.length > 0;
  useEffect(() => {
    if (!hasKept) setSpread(false);
  }, [hasKept]);

  const isMore = found !== null && found.next < found.left;
  const next = found?.next;
  useEffect(() => {
    if (!isMore || end.current === null) return;
    const near = new IntersectionObserver(([one]) => one.isIntersecting && void more(), { root: page.current, rootMargin: AHEAD });
    near.observe(end.current);
    return () => near.disconnect();
  }, [isMore, next, more]);

  const groups = useMemo(() => [...(found?.around ?? []), ...(found?.groups ?? [])], [found]);
  const openFound = useCallback((number: number) => setLarge({ number, isPicked: false }), []);
  const openPicked = useCallback((number: number) => setLarge({ number, isPicked: true }), []);
  const isLargePicked = large?.isPicked ?? null;
  const among = useMemo(() => {
    if (isLargePicked === null || clue === null) return NO_PHOTOS;
    return (isLargePicked ? [...clue.right, ...clue.wrong] : groups).flat().flatMap((one) => byNumber.get(one) ?? []);
  }, [isLargePicked, clue, groups, byNumber]);
  const largeAt = large === null ? -1 : among.findIndex((photo) => photo.number === large.number);
  // Another answer came while it was open: it stays open when it is among the picked ones now, and does not come back by itself.
  if (large !== null && largeAt < 0) {
    const isKept = !large.isPicked && clue !== null && [...clue.right, ...clue.wrong].flat().includes(large.number);
    setLarge(isKept ? { number: large.number, isPicked: true } : null);
  }
  // Who goes through them large comes to the last one too.
  const isNearEnd = isLargePicked === false && largeAt >= among.length - NEAR_END;
  useEffect(() => {
    if (isNearEnd) void more();
  }, [isNearEnd, next, more]);
  const told = useTold();
  if (clue === null) return null;

  const fresh = before === null || found === null ? null : newInFront(found.groups, before);
  const isPlaceUnknown = new Set(found?.unknown_place);
  const say = (photo: number): Choice => choiceOf(photo, clue, changes, groups);
  const card = ([lead, ...alike]: number[], minutes?: number) => {
    const photo = byNumber.get(lead);
    if (photo === undefined) return null; // it has gone since the last answer
    return (
      <SearchCard
        key={lead}
        photo={photo}
        choice={say(lead)}
        alike={alike.length}
        isNew={fresh?.has(lead)}
        isPlaceUnknown={isPlaceUnknown.has(lead)}
        minutes={minutes}
        onLarger={openFound}
      />
    );
  };

  const kept = [...clue.right.map((group) => ({ group, isRight: true })), ...clue.wrong.map((group) => ({ group, isRight: false }))];
  const all = kept.flatMap(({ group }) => group);
  const taken = countOf(changes, groups, "right");
  const refused = countOf(changes, groups, "wrong");
  const isChanged = changes.size > 0;

  return (
    <div className="search" data-testid={SEARCH_VIEW} aria-busy={isFinding}>
      <div ref={page} className="page" tabIndex={-1}>
        <div className="above">
          <div className="fields">
            <SearchField text={clue.text} />
            <AddLine />
          </div>
          <Filters clue={clue} photos={photos} />
          <section className="clues" aria-label={t("web.search.clues", "You look for")}>
            <Clues clue={clue} />
            <span className="told" role="status" data-testid={SEARCH_TOLD}>
              {told}
            </span>
            {past.length > 0 && (
              <button type="button" className="bt" data-testid={SEARCH_BACK} onClick={back}>
                <Glyph name="left" />
                {t("web.search.back", "One step back")}
              </button>
            )}
            <button type="button" className="bt" data-testid={SEARCH_CLOSE} onClick={close}>
              {t("web.library.back", "Back to all photos")}
            </button>
          </section>
          {kept.length > 0 && (
            <section className="kept-ones" data-testid={SEARCH_KEPT}>
              <div className="line-of">
                <b>
                  {clue.wrong.length > 0
                    ? t("web.search.kept_both", "You picked {n}, and {m} you do not want", {
                        n: count(clue.right.flat().length),
                        m: count(clue.wrong.flat().length),
                      })
                    : t("web.search.kept", "You picked {n}", { n: count(clue.right.flat().length) })}
                </b>
                <span>
                  {isSpread
                    ? t("web.search.spread_how", "Each can be changed. When you are done, find again at the bottom.")
                    : t("web.search.kept_how", "Click one to take it out")}
                </span>
                <button type="button" className="bt sm" data-testid={SEARCH_SPREAD} onClick={() => setSpread(!isSpread)}>
                  {isSpread ? t("web.search.fold", "Fold up") : t("web.search.spread", "Spread out")}
                </button>
              </div>
              {isSpread ? (
                <div className="hits">
                  {all.map((number) => {
                    const photo = byNumber.get(number);
                    return photo && <SearchCard key={number} photo={photo} choice={say(number)} onLarger={openPicked} />;
                  })}
                </div>
              ) : (
                <div className="strip-of">
                  {kept.map(({ group, isRight }) => {
                    const photo = byNumber.get(group[0]);
                    return (
                      photo && (
                        <button
                          key={group[0]}
                          type="button"
                          className={isRight ? "right" : "wrong"}
                          title={t("web.search.drop", "Take this out")}
                          aria-label={`${t("web.search.drop", "Take this out")}: ${isRight ? t("web.search.want", "This kind") : t("web.search.not", "Not this kind")}, ${
                            photo.day === "" ? t("web.library.undated", "No date") : date(photo.day)
                          }`}
                          onClick={(event) => {
                            if (event.detail > 1) return; // a double click: another one has moved under the pointer
                            drop(group);
                          }}
                        >
                          <SmallPicture photo={photo} isQuiet />
                          {group.length > 1 && <span className="sign">+{count(group.length - 1)}</span>}
                        </button>
                      )
                    );
                  })}
                </div>
              )}
            </section>
          )}
          {found !== null && found.around.length > 0 && (
            <section className="around" data-testid={SEARCH_AROUND}>
              <h2>{t("web.search.around", "Taken around the same time. Perhaps you want these too.")}</h2>
              <div className="lane">{found.around.map((group, at) => card(group, found.minutes[at][0]))}</div>
            </section>
          )}
        </div>
        {found !== null && <SearchGrid ref={grid} groups={found.groups} card={(group) => card(group)} page={page} />}
        {found !== null && found.groups.length === 0 && (
          <p className="empty">{t("web.search.nothing", "Nothing fits all of that. Take one part out and try again.")}</p>
        )}
        {isMoreMissing && (
          <p className="empty" role="status">
            {t("web.search.no_more", "The next photos did not come.")}{" "}
            <button type="button" className="bt" data-testid={SEARCH_MORE} onClick={() => void more()}>
              {t("web.library.again", "Try again")}
            </button>
          </p>
        )}
        <div ref={end} />
        <p className="source">
          {t("web.search.source", "Names of places")}: <a href="https://www.geonames.org">GeoNames</a>,{" "}
          <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>, {t("web.search.source_how", "shortened")}
        </p>
      </div>
      <div className="again-bar">
        <span role="status">
          {taken + refused === 0 && !isChanged
            ? t(
                "web.search.tip",
                "Click the photos of the kind you want. Pick many: the more, the better it gets. If none is right, pick those that come closest."
              )
            : [
                ...(taken > 0 ? [t("web.search.n_right", "This kind: {n}", { n: count(taken) })] : []),
                ...(refused > 0 ? [t("web.search.n_wrong", "not this kind: {n}", { n: count(refused) })] : []),
                ...(taken + refused === 0 ? [t("web.search.n_out", "taken out: {n}", { n: count(changes.size) })] : []),
              ].join(t("web.search.between", " · "))}
        </span>
        {isChanged && (
          <button type="button" className="bt onDark" data-testid={SEARCH_NONE} onClick={forget}>
            {t("web.search.none", "Clear these")}
          </button>
        )}
        <button type="button" className="bt big" data-testid={SEARCH_AGAIN} disabled={!isChanged && !hasFailed} onClick={() => step()}>
          {taken > 0
            ? t("web.search.again_like", "Find again with these {n}", { n: count(taken) })
            : refused > 0
              ? t("web.search.again_unlike", "Find again without these {n}", { n: count(refused) })
              : t("web.search.again", "Find again")}
        </button>
      </div>
      {large !== null && largeAt >= 0 && (
        <PhotoView
          photos={among}
          at={largeAt}
          back={t("web.search.back_to_found", "Back to what was found")}
          onMove={(to) => setLarge({ ...large, number: among[to].number })}
          onClose={() => {
            setLarge(null);
            const shot = page.current?.querySelector<HTMLElement>(`[data-number="${large.number}"] .shot`);
            if (shot) shot.focus();
            else grid.current?.goTo(large.number);
          }}
          onSameDay={
            clue.more.length >= MOST_LINES
              ? undefined
              : (day) => {
                  setLarge(null);
                  step((now) => ({ more: withLine(now, day) }));
                }
          }
        >
          <LargeChoice choice={say(large.number)} onChoose={(choice) => choose(large.number, choice)} />
        </PhotoView>
      )}
    </div>
  );
}

function LargeChoice({ choice, onChoose }: { choice: Choice; onChoose(choice: Choice): void }) {
  const { t } = useLibraryText();
  return (
    <>
      <button type="button" className="bt" aria-pressed={choice === "right"} onClick={() => onChoose(choice === "right" ? "out" : "right")}>
        {choice === "right" ? t("web.search.picked", "✓ Picked") : t("web.search.want", "This kind")}
      </button>
      <button type="button" className="bt no" aria-pressed={choice === "wrong"} onClick={() => onChoose(choice === "wrong" ? "out" : "wrong")}>
        {t("web.search.not", "Not this kind")}
      </button>
    </>
  );
}
