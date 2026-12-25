// Enter and A in "Decide one by one" are only for pictures the user has seen. The
// view says which files, of which list, it has drawn; the key counts only when the
// group it would decide is exactly that one, however another one came in its place.

/** Enter and A do nothing until the pictures were on the screen this long. */
export const LOOK_FIRST_MS = 300;

export interface Seen {
  list: string | null;
  files: readonly string[];
}

export interface Looked {
  /** What is drawn, with all its large pictures. Null: one of them is missing. */
  drawn(seen: Seen | null): void;
  /** A group opens: the time starts when its pictures are there. */
  startAgain(): void;
  isLongEnough(wanted: Seen): boolean;
}

const isSame = (a: Seen, b: Seen) =>
  a.list === b.list &&
  a.files.length === b.files.length &&
  a.files.every((file, at) => file === b.files[at]);

export function createLooked(): Looked {
  let seen: Seen | null = null;
  let since = 0;
  let isWhole = false;
  return {
    drawn(now) {
      isWhole = now !== null;
      if (now === null) return;
      if (seen === null || !isSame(seen, now)) since = performance.now();
      seen = now;
    },
    startAgain() {
      seen = null;
      isWhole = false;
    },
    isLongEnough: (wanted) =>
      isWhole &&
      seen !== null &&
      isSame(seen, wanted) &&
      performance.now() - since >= LOOK_FIRST_MS,
  };
}
