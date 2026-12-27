// Step 1: where to look.

import { useEffect, useMemo, useRef, useState } from "react";

import { FsBrowser } from "@/components/FsBrowser";
import { allPlaces, holderOf, isSamePlace, type Place } from "@/lib/simple/places";
import { useSimple } from "@/store/simple";
import { SIMPLE_BACK, SIMPLE_PLACE, SIMPLE_PLACE_ADD, SIMPLE_START } from "@/testids";
import { Glyph, NoteLine, TopBar } from "./parts";
import { useSimpleText } from "./useSimpleText";

const GROUPS = [
  ["own", "start_own"],
  ["drive", "start_drives"],
  ["added", "start_added"],
] as const;

export function StartStep() {
  const { say } = useSimpleText();
  const places = useSimple((s) => s.places);
  const choice = useSimple((s) => s.choice);
  const choosePlaces = useSimple((s) => s.choosePlaces);
  const startSearch = useSimple((s) => s.startSearch);
  const goHome = useSimple((s) => s.goHome);
  const hasResult = useSimple((s) => s.result !== null);
  const [isPicking, setIsPicking] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const focusNext = useRef<string | null>(null);

  const tiles = useMemo(
    () => (places === null ? [] : allPlaces(places, choice.added, say)),
    [places, choice.added, say]
  );
  // A drive that is not there now stays chosen for the next time, but is not searched.
  const chosen = tiles
    .map((tile) => tile.path)
    .filter((path) => choice.chosen.some((one) => isSamePlace(one, path)));
  const isChosen = (path: string) => chosen.includes(path);

  const isReady = places !== null;
  useEffect(() => {
    if (!isReady) return;
    const start = page.current?.querySelector<HTMLElement>(`[data-testid="${SIMPLE_START}"]:enabled`);
    (start ?? page.current?.querySelector<HTMLElement>("input"))?.focus({ preventScroll: true });
  }, [isReady]);

  useEffect(() => {
    const wanted = focusNext.current;
    if (wanted === null) return;
    focusNext.current = null;
    const all = [...(page.current?.querySelectorAll<HTMLElement>("[data-path]") ?? [])];
    const tile = all.find((one) => isSamePlace(one.dataset.path ?? "", wanted));
    (tile?.querySelector<HTMLElement>("input") ??
      page.current?.querySelector<HTMLElement>(`[data-testid="${SIMPLE_PLACE_ADD}"]`))?.focus();
  }, [tiles]);

  const tick = (path: string, isOn: boolean) => {
    const others = choice.chosen.filter((one) => !isSamePlace(one, path));
    choosePlaces({ ...choice, chosen: isOn ? [...others, path] : others });
  };
  const add = (path: string) => {
    const known = tiles.find((tile) => isSamePlace(tile.path, path))?.path;
    focusNext.current = path;
    const others = choice.chosen.filter((one) => !isSamePlace(one, path));
    choosePlaces({
      chosen: [...others, known ?? path],
      added: known === undefined ? [...choice.added, path] : [...choice.added],
    });
  };
  const remove = (path: string) => {
    const at = tiles.findIndex((tile) => tile.path === path);
    focusNext.current = tiles[at + 1]?.path ?? "";
    const without = (paths: string[]) => paths.filter((one) => !isSamePlace(one, path));
    choosePlaces({ chosen: without(choice.chosen), added: without(choice.added) });
  };

  const tileOf = (place: Place) => {
    const holder = isChosen(place.path) ? holderOf(place.path, chosen) : undefined;
    const outer = tiles.find((tile) => tile.path === holder);
    const isAdded = place.group === "added";
    return (
      <div
        key={place.path}
        className={`pl${isChosen(place.path) ? " on" : ""}${isAdded ? " added" : ""}`}
        data-testid={SIMPLE_PLACE}
        data-path={place.path}
      >
        <label>
          <input
            type="checkbox"
            checked={isChosen(place.path)}
            onChange={(event) => tick(place.path, event.target.checked)}
          />
          <Glyph name={place.isNetwork ? "nas" : place.group === "drive" ? "drive" : "folder"} size={22} />
          <span className="tx">
            <span className="nm el">{place.name}</span>
            {outer === undefined ? (
              <span className="mono el" title={place.path}>
                {place.path}
              </span>
            ) : (
              <span className="dim el" style={{ fontSize: 12, lineHeight: "16px" }}>
                {say("start_in", { place: outer.name })}
              </span>
            )}
          </span>
        </label>
        {isAdded && (
          <button
            type="button"
            className="ib"
            aria-label={say("start_remove", { name: place.name })}
            title={say("start_remove", { name: place.name })}
            onClick={() => remove(place.path)}
          >
            <Glyph name="close" />
          </button>
        )}
      </div>
    );
  };

  return (
    <>
      <TopBar
        left={
          hasResult ? (
            <button type="button" className="bt sm" data-testid={SIMPLE_BACK} onClick={goHome}>
              <Glyph name="left" />
              {say("start_back")}
            </button>
          ) : undefined
        }
      />
      <main className="main">
        <div ref={page} className="col" style={{ maxWidth: 984, paddingTop: 40, paddingBottom: 0 }}>
          <NoteLine />
          <div>
            <h1 className="h1">{say("start_h")}</h1>
            <p className="lead dim" style={{ marginTop: 4 }}>
              {say("start_p")}
            </p>
          </div>
          {GROUPS.map(([group, title]) => {
            const some = tiles.filter((tile) => tile.group === group);
            if (some.length === 0 && group !== "added") return null;
            return (
              <section key={group} className="flex flex-col gap-2">
                {some.length > 0 && <h2 className="h2">{say(title)}</h2>}
                <div className="pls">
                  {some.map(tileOf)}
                  {group === "added" && (
                    <button
                      type="button"
                      className="pl"
                      data-testid={SIMPLE_PLACE_ADD}
                      onClick={() => setIsPicking(true)}
                    >
                      <Glyph name="plus" size={16} />
                      {say("start_add")}
                    </button>
                  )}
                </div>
              </section>
            );
          })}
          <div className="go">
            <button
              type="button"
              className="bt big pri"
              data-testid={SIMPLE_START}
              disabled={chosen.length === 0}
              onClick={() => void startSearch(chosen)}
            >
              {say("start_go")}
            </button>
            <div>
              <div className="text-[15px] font-semibold">
                {!isReady ? say("wait") : chosen.length === 0 ? say("start_none") : say("start_n", { n: chosen.length })}
              </div>
              <div className="dim">{say("start_time")}</div>
            </div>
          </div>
        </div>
      </main>
      <FsBrowser
        open={isPicking}
        mode="directory"
        title={say("start_pick")}
        onConfirm={add}
        onOpenChange={setIsPicking}
      />
    </>
  );
}
