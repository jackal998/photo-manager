// /api/search: whether photos can be found by words, and finding them.

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export interface SearchStatus {
  /** The user wanted it once. */
  on: boolean;
  paused: boolean;
  model: {
    state: "missing" | "fetching" | "ready" | "offline" | "no_room" | "no_place" | "broken";
    done: number;
    all: number;
  };
  /** whole: so many can be found. parts: so many were also looked at closely. */
  photos: { state: string; all: number; whole: number; parts: number };
}

export interface Question {
  said: string[];
  /** Each the photo that was picked, then those that were folded behind it. */
  right: number[][];
  wrong: number[][];
  let_go: number[];
  colour: string;
  kind: "" | "photo" | "video";
  places: Record<string, boolean>;
  /** Only photos of this year, whatever times were typed; with is_loose they are only preferred. 0: of any. */
  year: number;
  days: number[];
  is_loose: boolean;
  start: number;
}

export interface Answer {
  /** Photos by their number, those that look nearly the same together, the best first. */
  groups: number[][];
  next: number;
  /** So many fit the time and the place, of all that were looked at. */
  left: number;
  all: number;
  around: number[][];
  minutes: number[][];
  places: { name: string; only: boolean; photos: number }[];
  unknown_place: number[];
  is_timed: boolean;
  is_newest: boolean;
  /** So many have no date: because of a time that was typed they are not among them, or come last. */
  undated_out: number;
  undated_last: number;
  days: number[];
  on_days: number;
}

/** The status of an answer that is not "ok" is its message. */
async function ask<T>(path: string, method: "GET" | "POST" = "POST", body?: unknown): Promise<T> {
  const answer = await fetch(`${BASE}/api/search/${path}`, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!answer.ok) throw new Error(String(answer.status));
  return (await answer.json()) as T;
}

export const getStatus = () => ask<SearchStatus>("state", "GET");
export const startSearch = () => ask<SearchStatus>("start");
export const pauseSearch = (isPaused: boolean) => ask<SearchStatus>(`pause/${isPaused}`);
export const prepareSearch = () => ask<SearchStatus>("prepare");
export const findPhotos = (question: Question) => ask<Answer>("find", "POST", question);
