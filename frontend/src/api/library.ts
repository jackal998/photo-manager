// /api/library: all photos, and one photo by its number.

import type { PhotosAnswer } from "@/lib/library/layout";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export interface SmallPictures {
  state: "ready" | "working" | "waiting" | "paused" | "away" | "full";
  done: number;
  all: number;
}

export interface PhotoDetails {
  taken: string | null;
  files: { folder: string; name: string; size: number }[];
}

/** The status of an answer that is not "ok" is its message. */
async function ask<T>(path: string, method: "GET" | "POST" = "GET"): Promise<T> {
  const answer = await fetch(`${BASE}/api/library/${path}`, { method });
  if (!answer.ok) throw new Error(String(answer.status));
  return (await answer.json()) as T;
}

export const getPhotos = () => ask<PhotosAnswer>("photos");
export const getState = () => ask<{ changes: number; photos: number; small: SmallPictures }>("state");
export const getAway = () => ask<{ away: string[] }>("away");
export const getPhoto = (number: number) => ask<PhotoDetails>(`photo/${number}`);
export const openFolder = (number: number) => ask<unknown>(`photo/${number}/folder`, "POST");
export const pauseSmall = (isPaused: boolean) => ask<{ small: SmallPictures }>(`pause/${isPaused}`, "POST");

export const smallUrl = (photo: { number: number; version: string }) =>
  `${BASE}/api/library/photo/${photo.number}/small?v=${photo.version}`;
export const largeUrl = (photo: { number: number; version: string }, side: number) =>
  `${BASE}/api/library/photo/${photo.number}/large?side=${side}&v=${photo.version}`;
export const videoUrl = (photo: { number: number }, isTranscoded: boolean) =>
  `${BASE}/api/library/photo/${photo.number}/video${isTranscoded ? "?transcode=h264" : ""}`;
