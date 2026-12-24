// Which decision on a group is the user's last one. The window shows a decision
// before it is saved, so the user can decide the same group again, or undo it,
// while the answer is still on its way. A late answer may only ask or say
// something about a decision that nothing has come after.

/** One press of the user that decides a group, or takes such a decision back. */
export interface Press {
  list: string;
  files: string[];
  turn: number;
}

/**
 * "passed-over": the user has pressed again for a file of it, but that press was
 * only asked about and nothing was sent. "replaced": the newer one was sent.
 */
export type Standing = "latest" | "passed-over" | "replaced";

let turns = 0;
/** The last press for each file, and the last one that was sent. */
const pressed = new Map<string, number>();
const sent = new Map<string, number>();

const keysOf = ({ list, files }: Press) => files.map((file) => `${list}\n${file}`);

export function pressOn(list: string, files: readonly string[]): Press {
  turns += 1;
  const press = { list, files: [...files], turn: turns };
  keysOf(press).forEach((key) => pressed.set(key, press.turn));
  return press;
}

export function isSent(press: Press): void {
  keysOf(press).forEach((key) => sent.set(key, press.turn));
}

export function standingOf(press: Press): Standing {
  const isAfter = (turnOf: Map<string, number>) =>
    keysOf(press).some((key) => (turnOf.get(key) ?? 0) > press.turn);
  if (isAfter(sent)) return "replaced";
  return isAfter(pressed) ? "passed-over" : "latest";
}
