// Which key means what in the view. Only the meaning: whether it may act now
// (a dialog on top, the first 0.3 s, a held key) is decided where it acts.

export type Arrow = "left" | "right" | "up" | "down";

export type Command =
  | { do: "enter" }
  | { do: "keep-all" }
  | { do: "undo" }
  | { do: "toggle"; number: number }
  | { do: "keep-only"; number: number }
  | { do: "mark"; mark: "keep" | "delete" }
  | { do: "go"; to: Arrow }
  | { do: "move"; to: Arrow }
  | { do: "zoom"; in: boolean }
  | { do: "close-up" }
  | { do: "next" }
  | { do: "previous" }
  | { do: "back" }
  | { do: "keys" };

/** The part of a keyboard event this reads. */
export type Key = Pick<
  KeyboardEvent,
  "key" | "code" | "shiftKey" | "ctrlKey" | "metaKey" | "altKey" | "getModifierState"
>;

const ARROWS: Readonly<Record<string, Arrow>> = {
  ArrowLeft: "left",
  ArrowRight: "right",
  ArrowUp: "up",
  ArrowDown: "down",
};

const LETTERS: Readonly<Record<string, Command>> = {
  a: { do: "keep-all" },
  u: { do: "undo" },
  d: { do: "mark", mark: "delete" },
  k: { do: "mark", mark: "keep" },
  c: { do: "close-up" },
  n: { do: "next" },
  p: { do: "previous" },
};

const SIGNS: Readonly<Record<string, Command>> = {
  Escape: { do: "back" },
  "?": { do: "keys" },
  "+": { do: "zoom", in: true },
  "=": { do: "zoom", in: true },
  "-": { do: "zoom", in: false },
  _: { do: "zoom", in: false },
};

/**
 * 1 to 9, read from the place of the key: Shift + 1 types "!". On the number
 * pad Windows takes the Shift away and sends the other meaning of the key ("End"),
 * which with Num Lock on can only be Shift + the digit.
 */
function digit(e: Key): Command | null {
  const [, pad, value] = /^(Digit|Numpad)([1-9])$/.exec(e.code) ?? [];
  if (value === undefined) return null;
  const number = Number(value);
  if (pad === "Digit") return { do: e.shiftKey ? "keep-only" : "toggle", number };
  if (e.key === value) return { do: "toggle", number };
  return e.getModifierState("NumLock") ? { do: "keep-only", number } : null;
}

export function commandFor(e: Key): Command | null {
  if (e.altKey) return null;
  if (e.ctrlKey || e.metaKey) {
    return e.key.toLowerCase() === "z" && !e.shiftKey ? { do: "undo" } : null;
  }
  const number = digit(e);
  if (number) return number;
  const to = ARROWS[e.key];
  if (to) return { do: e.shiftKey ? "move" : "go", to };
  const sign = SIGNS[e.key];
  if (sign) return sign;
  if (e.shiftKey) return null;
  return e.key === "Enter" ? { do: "enter" } : (LETTERS[e.key.toLowerCase()] ?? null);
}

/** Holding the key down goes on. Every other key acts once per press. */
export function mayRepeat(command: Command): boolean {
  return command.do === "go" || command.do === "move" || command.do === "zoom";
}

/** The number of the picture an arrow key leads to (from 0), or the same one. */
export function arrowTarget(
  at: number,
  to: Arrow,
  { count, columns, rows }: { count: number; columns: number; rows: number }
): number {
  const step = rows > 1 && (to === "up" || to === "down") ? columns : 1;
  const target = to === "left" || to === "up" ? at - step : at + step;
  return target < 0 || target >= count ? at : target;
}
