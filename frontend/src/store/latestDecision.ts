// Which press on a file is the user's last one: a mark, a decision on its group, or
// an Undo. The window shows a press before it is saved, so the user can press again
// for the same file while the answer is still on its way. A late answer may only ask
// or say something about files that nothing has come after.

/**
 * "asked": a decision on a group that was only asked about, nothing was sent.
 * "group": a decision on a group, or the Undo of one. "marks": marks on single
 * files, or the Undo of those; they never make a group handled.
 */
type Kind = "asked" | "group" | "marks";

/** One press of the user for some files. */
export interface Press {
  kind: Kind;
  list: string;
  files: string[];
  turn: number;
}

/**
 * "replaced": something newer was sent for all of it. "passed-over": there is a newer
 * press, but not for all of it: some of this is lost when it is not saved.
 */
export type Standing = "latest" | "passed-over" | "replaced";

type Turns = Map<string, Map<string, number>>;

let turns = 0;
/** For each file of a list the last press of these kinds. */
const asked: Turns = new Map();
const written: Turns = new Map();
const decided: Turns = new Map();

function remember(where: Turns, { list, files, turn }: Press): void {
  const ofList = where.get(list) ?? new Map<string, number>();
  where.set(list, ofList);
  for (const file of files) ofList.set(file, turn);
}

/** Count a press, before it is shown. */
export function pressOn(list: string, files: readonly string[], kind: Kind): Press {
  turns += 1;
  const press = { kind, list, files: [...files], turn: turns };
  remember(kind === "asked" ? asked : written, press);
  if (kind === "group") remember(decided, press);
  return press;
}

const hasNewer = (where: Turns, { list, turn }: Press) => {
  const ofList = where.get(list);
  return (file: string) => (ofList?.get(file) ?? 0) > turn;
};

/**
 * The files of it that nothing newer has come for. A mark waits for the answer to a
 * newer question: after Cancel nothing was sent, and the mark still counts.
 */
export function lastFilesOf(press: Press): string[] {
  const isWritten = hasNewer(written, press);
  const isAsked = press.kind === "marks" ? () => false : hasNewer(asked, press);
  return press.files.filter((file) => !isWritten(file) && !isAsked(file));
}

export function standingOf(press: Press): Standing {
  const last = lastFilesOf(press).length;
  if (last === press.files.length) return "latest";
  const isReplaced =
    press.kind === "marks" ? last === 0 : press.files.some(hasNewer(decided, press));
  return isReplaced ? "replaced" : "passed-over";
}
