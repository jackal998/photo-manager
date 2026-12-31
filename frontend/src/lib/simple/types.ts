// What GET /api/cleaning says (core/app_service/cleaning.py).

export type Kind = "same_file" | "same_photo";

export const KINDS: readonly Kind[] = ["same_file", "same_photo"];

export interface PhotoFile {
  path: string;
  bytes: number;
  width: number | null;
  height: number | null;
  date: string | null;
  video: boolean;
}

/** A file that would go, and the one that stays. */
export interface Pair {
  copy: PhotoFile;
  stays: PhotoFile;
  why: Kind;
  /** The user keeps the copy too. */
  kept: boolean;
  drive: string;
  /** Sizes of the videos of a Live Photo, which go and stay with it. */
  clips: number[];
  /** Pairs with the same number go or stay together: photos that share a clip. */
  unit: number | null;
}

/** Nothing can go there: "away", the drive does not answer; "missed", a file did not land in its
 *  Recycle Bin, and that is so until the app is closed. */
export type StuckKind = "away" | "missed";
export type BinKind = "bin" | "nas_bin" | "gone" | StuckKind;

export interface Drive {
  kind: BinKind;
  /** What the Recycle Bin holds, when that is known. */
  size: number | null;
}

export type Reason =
  | "staying_file_gone"
  | "file_changed"
  | "already_gone"
  | "not_allowed"
  | "decided"
  | "away"
  | "no_record"
  | "no_room"
  | "room_unknown"
  | "too_large"
  | "place_changed"
  | "no_bin"
  | "no_bin_here"
  | "interrupted"
  | "stopped";

export interface Cleared {
  files: number;
  bytes: number;
  /** All that went since the search. The rest is about the last clearing only. */
  places: Record<string, Drive & { bytes: number }>;
  left: Partial<Record<Reason, number>>;
  left_drives: Record<string, number>;
  /** Files that stay because the Recycle Bin of their drive did not take another one. */
  missed_drives?: Record<string, number>;
  /** The app was closed in the middle. */
  interrupted?: boolean;
  /** The file that was to go to the Recycle Bin, and is gone for good. It ended the clearing. */
  past_bin?: string;
}

/** How much of the result an answer brings: what the page shows first, every pair, or every
 *  pair once each drive has said whether it has a Recycle Bin. */
export type Part = "first" | "all" | "question";

/** The sums of the pairs that an answer leaves out. */
export interface Rest {
  videos: number;
  /** Files the user keeps too. */
  kept: number;
  kinds: Partial<Record<Kind, { files: number; bytes: number }>>;
}

export interface Overview {
  list_path: string;
  /** Found by an older version of the app. Then only `scanned`, `looked_at` and `last` say something. */
  is_older?: boolean;
  scanned: { folders: string[]; at: string | null };
  looked_at: number;
  /** Files that could not be read, and are not among those looked at. Null when the scan did
   *  not write that down: then nothing is said about them. */
  unreadable: number | null;
  deleted: number;
  alike: number;
  unsure: number;
  /** They seem to be copies, but the scan could not prove it. */
  not_proven: number;
  /** Copies that Windows would delete for good: larger than the Recycle Bin of their drive.
   *  Null while a disk has never said how much its bin holds. */
  too_large: number | null;
  /** A disk of this computer has not answered this time: the numbers may still change. */
  is_disk_late?: boolean;
  other_marks: number;
  pairs: Pair[];
  /** Places in `pairs`, in the order in which the page shows examples. */
  examples: number[];
  /** Null once every pair is here. Only then may anything be agreed to. */
  rest: Rest | null;
  /** Only the answer to the "question" knows all of them. */
  drives: Record<string, Drive>;
  last: Cleared | null;
}

/** A file that the scan could not read: "damaged", or of a kind the app does not know; "not_read", it could
 *  not be opened. It is only shown. */
export interface Unreadable {
  path: string;
  why: "damaged" | "not_read";
}

export interface Places {
  /** Where the list of a search goes. */
  list_path: string;
  folders: { name: string; path: string }[];
  drives: { name: string; path: string; network: boolean }[];
}

/** The setting `simple.places`. */
export interface ChosenPlaces {
  chosen: string[];
  added: string[];
}

export interface Clearing {
  running: boolean;
  /** This and the rest only when there was a clearing since the start of the app. */
  list_path?: string;
  total?: number;
  done?: number;
  bytes?: number;
  error?: string | null;
}
