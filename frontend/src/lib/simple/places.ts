// The places to look in: their names, and which one lies inside another.

import type { Say } from "./format";
import type { ChosenPlaces, Places } from "./types";

export interface Place {
  path: string;
  name: string;
  group: "own" | "drive" | "added";
  isNetwork: boolean;
}

const OWN_NAMES = {
  pictures: "start_pictures",
  desktop: "start_desktop",
  downloads: "start_downloads",
} as const;

/** One spelling for one folder: case and the last "\" do not count. */
const key = (path: string): string => path.replace(/\//g, "\\").replace(/\\+$/, "").toUpperCase();

export const isSamePlace = (a: string, b: string): boolean => key(a) === key(b);

const isInside = (inner: string, outer: string): boolean => key(inner).startsWith(`${key(outer)}\\`);

const lastPart = (path: string): string =>
  path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;

/** "Data (D:)", as the Explorer names a drive. */
export function driveName(drive: string, places: Places | null, say: Say): string {
  const found = places?.drives.find((one) => isSamePlace(one.path, drive));
  const letter = drive.replace(/[\\/]+$/, "");
  if (!/^[A-Za-z]:$/.test(letter)) return letter;
  return `${found?.name || say("place_drive")} (${letter})`;
}

/** The tiles of the first step, in the order they are shown. */
export function allPlaces(places: Places, added: readonly string[], say: Say): Place[] {
  const own = places.folders.map((folder): Place => {
    const named = OWN_NAMES[folder.name as keyof typeof OWN_NAMES];
    return {
      path: folder.path,
      name: named ? say(named) : lastPart(folder.path),
      group: "own",
      isNetwork: false,
    };
  });
  const drives = places.drives.map(
    (drive): Place => ({
      path: drive.path,
      name: driveName(drive.path, places, say),
      group: "drive",
      isNetwork: drive.network,
    })
  );
  const known = [...own, ...drives];
  const others = added.filter((path) => !known.some((place) => isSamePlace(place.path, path)));
  return [
    ...known,
    ...others.map(
      (path): Place => ({ path, name: lastPart(path), group: "added", isNetwork: false })
    ),
  ];
}

/** The name of a searched folder in a sentence. */
export function placeName(path: string, places: Places | null, say: Say): string {
  if (places === null) return lastPart(path);
  const known = allPlaces(places, [], say).find((place) => isSamePlace(place.path, path));
  return known?.name ?? lastPart(path);
}

/** The chosen place that holds this one, if any: it is then searched with it. */
export function holderOf(path: string, chosen: readonly string[]): string | undefined {
  return chosen.find((other) => isInside(path, other));
}

/** What to search: no place twice, and none that lies inside another. */
export function outerPlaces(chosen: readonly string[]): string[] {
  const once = chosen.filter((path, at) => chosen.findIndex((one) => isSamePlace(one, path)) === at);
  return once.filter((path) => holderOf(path, once) === undefined);
}

/** Pictures only at first; later the choice of the last time. */
export function firstChoice(places: Places, saved: ChosenPlaces | null): ChosenPlaces {
  if (saved !== null) return saved;
  const pictures = places.folders.find((folder) => folder.name === "pictures");
  return { chosen: pictures ? [pictures.path] : [], added: [] };
}

/** The places of a result, ticked; those that have no tile get one. */
export function choiceOf(folders: readonly string[], places: Places, choice: ChosenPlaces): ChosenPlaces {
  const known = [...places.folders, ...places.drives].map((place) => place.path).concat(choice.added);
  const isNew = (path: string) => !known.some((one) => isSamePlace(one, path));
  return { chosen: [...folders], added: [...choice.added, ...folders.filter(isNew)] };
}
