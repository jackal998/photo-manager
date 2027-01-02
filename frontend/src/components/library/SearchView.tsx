// The photos that were found, and the next round: pick those that come close, and find again.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Glyph } from "@/components/simple/parts";
import type { Photo } from "@/lib/library/layout";
import { choiceOf, countOf, newInFront, type Choice, type Clue } from "@/lib/library/rounds";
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

const without = (lines: readonly string[], at: number) => lines.filter((_, one) => one !== at);

function AddLine() {
  const { t } = useLibraryText();
  const [typed, setTyped] = useState("");
  const { step } = useSearch.getState();
  return (
    <form
      className="add"
      onSubmit={(event) => {
        event.preventDefault();
        const line = typed.trim();
        if (line === "") return;
        setTyped("");
        step((clue) => ({ more: clue.more.includes(line) ? clue.more : [...clue.more, line] }));
      }}
    >
      <label>
        <span>{t("web.search.add", "Add something")}</span>
        <input
          type="text"
          value={typed}
          maxLength={300}
          autoComplete="off"
          placeholder={t("web.search.add_hint", "For example: 2012, lab coat, the name of a school")}
          data-testid={SEARCH_ADD}
          onChange={(event) => setTyped(event.target.value)}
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
      {clue.more.map((line, at) => chip(`more-${at}`, line, () => step(() => ({ more: without(clue.more, at) }))))}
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
          {t("web.search.only_days", "Only the days of the picked photos ({n})", { n: count(clue.days.length || (found?.days.length ?? 0)) })}
        </button>
      )}
    </>
  );
}

/** What the last step brought. */
function useTold(): string {
  const { t, count } = useLibraryText();
  const { found, before, hasFailed } = useSearch();
  if (hasFailed) return t("web.search.failed", "That did not work just now. Try it once more.");
  if (found === null) return t("web.search.wait", "Looking…");
  const news = before === null ? null : newInFront(found.groups, before).size;
  return [
    ...(news === null
      ? []
      : [
          news > 0
            ? t("web.search.brought", "This step brought {n} new ones to the front", { n: count(news) })
            : t("web.search.brought_none", "This step brought nothing new to the front"),
        ]),
    found.is_newest
      ? t("web.search.newest_first", "{n} photos, the latest that fit first", { n: count(found.left) })
      : t("web.search.closest_first", "{n} photos, the closest first", { n: count(found.left) }),
    ...(found.undated > 0
      ? [
          found.is_newest
            ? t("web.search.undated_last", "{n} without a date come last", { n: count(found.undated) })
            : t("web.search.undated_out", "{n} without a date are left out", { n: count(found.undated) }),
        ]
      : []),
  ].join(t("web.search.between", " · "));
}

export function SearchView() {
  const { t, count } = useLibraryText();
  const { clue, found, before, changes, past, isFinding } = useSearch();
  const { step, back, close, choose, forget, more } = useSearch.getState();
  const photos = useLibrary((s) => s.photos) ?? NO_PHOTOS;
  const byNumber = useMemo(() => new Map(photos.map((photo) => [photo.number, photo])), [photos]);
  const [isSpread, setSpread] = useState(false);
  const [large, setLarge] = useState<{ among: readonly Photo[]; number: number } | null>(null);
  const page = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const grid = useRef<GridHandle>(null);

  // A new round begins at the top, and nobody has to look for it.
  const rounds = past.length;
  useEffect(() => {
    page.current?.scrollTo?.(0, 0);
  }, [clue]);
  useEffect(() => {
    if (rounds === 0) setSpread(false);
  }, [rounds]);

  const isMore = found !== null && found.next < found.left;
  const next = found?.next;
  useEffect(() => {
    if (!isMore || end.current === null) return;
    const near = new IntersectionObserver(([one]) => one.isIntersecting && void more(), { root: page.current, rootMargin: AHEAD });
    near.observe(end.current);
    return () => near.disconnect();
  }, [isMore, next, more]);

  const groups = useMemo(() => [...(found?.around ?? []), ...(found?.groups ?? [])], [found]);
  const openLarge = useCallback(
    (among: readonly number[], number: number) =>
      setLarge({ among: among.flatMap((one) => byNumber.get(one) ?? []), number }),
    [byNumber]
  );
  const openFound = useCallback((number: number) => openLarge(groups.flat(), number), [openLarge, groups]);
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
  const largeAt = large === null ? -1 : large.among.findIndex((photo) => photo.number === large.number);

  return (
    <div className="search" data-testid={SEARCH_VIEW} aria-busy={isFinding}>
      <div ref={page} className="page">
        <div className="above">
          <div className="fields">
            <SearchField key={clue.text} text={clue.text} />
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
                    return photo && <SearchCard key={number} photo={photo} choice={say(number)} onLarger={(one) => openLarge(all, one)} />;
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
                          aria-label={t("web.search.drop", "Take this out")}
                          onClick={() => {
                            for (const one of group) choose(one, "out");
                            step();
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
              <div className="lane">{found.around.map((group, at) => card(group, found.minutes[at]))}</div>
            </section>
          )}
        </div>
        {found !== null && <SearchGrid ref={grid} groups={found.groups} card={(group) => card(group)} page={page} />}
        {found !== null && found.groups.length === 0 && (
          <p className="empty">{t("web.search.nothing", "Nothing fits all of that. Take one part out and try again.")}</p>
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
        <button type="button" className="bt big" data-testid={SEARCH_AGAIN} disabled={!isChanged} onClick={() => step()}>
          {taken > 0
            ? t("web.search.again_like", "Find again with these {n}", { n: count(taken) })
            : refused > 0
              ? t("web.search.again_unlike", "Find again without these {n}", { n: count(refused) })
              : t("web.search.again", "Find again")}
        </button>
      </div>
      {large !== null && largeAt >= 0 && (
        <PhotoView
          photos={large.among}
          at={largeAt}
          back={t("web.search.back_to_found", "Back to what was found")}
          onMove={(to) => setLarge({ ...large, number: large.among[to].number })}
          onClose={() => {
            setLarge(null);
            const shot = page.current?.querySelector<HTMLElement>(`[data-number="${large.number}"] .shot`);
            if (shot) shot.focus();
            else grid.current?.goTo(large.number);
          }}
          onSameDay={(day) => {
            setLarge(null);
            step((now) => ({ more: now.more.includes(day) ? now.more : [...now.more, day] }));
          }}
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
      <button type="button" className="bt" aria-pressed={choice === "wrong"} onClick={() => onChoose(choice === "wrong" ? "out" : "wrong")}>
        {t("web.search.not", "Not this kind")}
      </button>
    </>
  );
}
