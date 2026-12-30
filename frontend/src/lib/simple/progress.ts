// Nine stages of the scan, told as four. Reading and the ExifTool stage run at the same
// time, and their messages come mixed.

interface Part {
  done: number;
  total: number;
}

export interface SearchProgress {
  /** 1 to 4. */
  stage: number;
  found: number;
  read: Part;
  exif: Part;
  /** How far stage 3 is, 0 to 1. */
  compared: number;
  startedAt: number;
  stageAt: number;
}

export const newSearch = (now: number): SearchProgress => ({
  stage: 1,
  found: 0,
  read: { done: 0, total: 0 },
  exif: { done: 0, total: 0 },
  compared: 0,
  startedAt: now,
  stageAt: now,
});

const COMPARING = ["VIDEO", "CLASSIFY", "SCORE", "SIMILARITY", "TWO_SHOTS"];
const STAGE: Readonly<Record<string, number>> = { WALK: 1, HASH: 2, EXIFTOOL: 2, WRITE: 4 };

export interface StageMessage {
  stageName: string;
  completed: number;
  total: number;
}

export function noteStage(before: SearchProgress, message: StageMessage, now: number): SearchProgress {
  const { stageName, completed, total } = message;
  const comparing = COMPARING.indexOf(stageName);
  const stage = comparing >= 0 ? 3 : (STAGE[stageName] ?? before.stage);
  // A late message of a stage that is over changes nothing.
  if (stage < before.stage) return before;
  const next = { ...before, stage, stageAt: stage === before.stage ? before.stageAt : now };
  if (stageName === "WALK") next.found = Math.max(before.found, completed);
  if (stageName === "HASH") next.read = { done: completed, total };
  if (stageName === "EXIFTOOL") next.exif = { done: completed, total };
  if (comparing >= 0) {
    const share = total > 0 ? Math.min(1, completed / total) : 0;
    next.compared = Math.max(before.compared, (comparing + share) / COMPARING.length);
  }
  return next;
}

/** Files that are read to the end: one that still waits for ExifTool is not. */
export function readOf({ read, exif }: SearchProgress): Part {
  const waiting = Math.max(0, exif.total - exif.done);
  return { done: Math.max(0, read.done - waiting), total: read.total };
}

const ENOUGH_SECONDS = 10;

/** Seconds that reading still takes, or null while nobody can know. */
export function secondsLeft(progress: SearchProgress, now: number): number | null {
  if (progress.stage !== 2) return null;
  const { done, total } = readOf(progress);
  const seconds = (now - progress.stageAt) / 1000;
  if (done === 0 || total === 0 || seconds < ENOUGH_SECONDS) return null;
  return ((total - done) * seconds) / done;
}

export interface ShownTime {
  seconds: number;
  at: number;
}

const HOLD_MS = 10_000;
const RISE = 1.1;

/** Calm numbers: new at most every 10 s, and a small rise is not shown. */
export function steadyTime(shown: ShownTime | null, seconds: number, now: number): ShownTime {
  if (shown === null) return { seconds, at: now };
  if (now - shown.at < HOLD_MS) return shown;
  const isSmallRise = seconds > shown.seconds && seconds < shown.seconds * RISE;
  return isSmallRise ? { ...shown, at: now } : { seconds, at: now };
}
