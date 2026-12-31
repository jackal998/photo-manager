// The first picture of a video, taken by the browser itself.
//
// The server answers 404 for a video that it cannot take a picture from: there is no
// ffmpeg, and Windows has no preview. Whoever shows that video asks here. Two are read
// at a time, the last asked first, because each one is a request for the video itself.

import { mediaUrl } from "@/api/client";
import { isVideoPath } from "./videoPath";

const AT_ONCE = 2;
const TIMEOUT_MS = 10_000;
const SIDE = 512;
/** Then a drive that was asleep may answer. */
const AGAIN_MS = 60_000;
/** About 30 KB each. */
const KEPT = 300;

interface Job {
  /** How many still wait for it. */
  waiting: number;
  failedAt: number | null;
  picture: Promise<string>;
  start(): void;
  giveUp(): void;
}

const jobs = new Map<string, Job>();
const queue: string[] = [];
let running = 0;

/** The path of the video when this is the address of its picture, otherwise null. */
export function videoOfUrl(url: string): string | null {
  const path = new URL(url, "http://here").searchParams.get("path");
  return path !== null && isVideoPath(path) ? path : null;
}

function draw(video: HTMLVideoElement): Promise<string> {
  const { videoWidth: width, videoHeight: height } = video;
  // The browser reads the sound, but not the pictures: HEVC without its decoder.
  if (width === 0 || height === 0) return Promise.reject(new Error("no picture"));
  const scale = Math.min(1, SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((done, fail) =>
    canvas.toBlob(
      (blob) => (blob === null ? fail(new Error("no picture")) : done(URL.createObjectURL(blob))),
      "image/jpeg",
      0.85
    )
  );
}

function newJob(path: string): Job {
  const video = document.createElement("video");
  let settle: (picture: Promise<string>) => void = () => undefined;
  const picture = new Promise<string>((done) => (settle = done));
  let isRunning = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const end = (result: Promise<string>) => {
    settle(result);
    if (!isRunning) return;
    isRunning = false;
    running -= 1;
    clearTimeout(timer);
    void result
      .catch(() => undefined)
      .then(() => {
        // Ends the request for the rest of the video.
        video.removeAttribute("src");
        video.load();
      });
    startNext();
  };
  const fail = () => end(Promise.reject(new Error("no picture")));
  const job: Job = {
    waiting: 0,
    failedAt: null,
    picture,
    giveUp: fail,
    start() {
      isRunning = true;
      running += 1;
      timer = setTimeout(fail, TIMEOUT_MS);
      video.muted = true;
      video.preload = "auto";
      video.onloadeddata = () => end(draw(video));
      video.onerror = fail;
      video.src = mediaUrl(path);
    },
  };
  picture.catch(() => (job.failedAt = performance.now()));
  return job;
}

function startNext(): void {
  while (running < AT_ONCE) {
    const path = queue.pop();
    if (path === undefined) return;
    jobs.get(path)?.start();
  }
}

function forgetOldest(): void {
  for (const [path, job] of jobs) {
    if (jobs.size <= KEPT) return;
    if (job.waiting > 0) continue;
    jobs.delete(path);
    void job.picture.then(URL.revokeObjectURL, () => undefined);
  }
}

/**
 * Asks for the picture of `path`. The function returned says that it is needed no longer.
 * One that nobody waits for any more is not read.
 */
export function askForStill(path: string, onDone: (url: string | null) => void): () => void {
  let job = jobs.get(path);
  if (job === undefined || (job.failedAt !== null && performance.now() - job.failedAt > AGAIN_MS)) {
    job = newJob(path);
    queue.push(path);
  }
  const asked = job;
  // The last asked stands last: the oldest is forgotten first.
  jobs.delete(path);
  jobs.set(path, asked);
  asked.waiting += 1;
  let isWanted = true;
  asked.picture.then(
    (url) => isWanted && onDone(url),
    () => isWanted && onDone(null)
  );
  forgetOldest();
  startNext();
  return () => {
    if (!isWanted) return;
    isWanted = false;
    asked.waiting -= 1;
    const at = queue.indexOf(path);
    if (asked.waiting > 0 || at < 0) return;
    queue.splice(at, 1);
    jobs.delete(path);
    asked.giveUp();
  };
}
