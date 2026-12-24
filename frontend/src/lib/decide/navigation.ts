// Which group opens next. A group is named by its group_number; `order` is the
// order of the list and `isLeft` says whether a group still needs a look.

export type IsLeft = (group: number) => boolean;

/** The groups the user has seen, each once, and which of them is open. */
export interface SeenHistory {
  seen: readonly number[];
  at: number;
}

export interface Step {
  history: SeenHistory;
  group: number;
}

export function firstLeft(
  order: readonly number[],
  isLeft: IsLeft
): number | null {
  return order.find(isLeft) ?? null;
}

/**
 * The next group left after `from`, starting again at the top after the last
 * one. Never `from` itself: null means that no other group is left.
 */
export function nextLeft(
  order: readonly number[],
  isLeft: IsLeft,
  from: number
): number | null {
  const at = order.indexOf(from);
  // A group that is gone from the list has index -1, so this starts at the top.
  const others = [...order.slice(at + 1), ...order.slice(0, Math.max(at, 0))];
  return firstLeft(others, isLeft);
}

export function startHistory(group: number): SeenHistory {
  return { seen: [group], at: 0 };
}

/**
 * Open a group after a decision, or the next one left. The group the user
 * comes from is always one step back, also when P was pressed before; the
 * others that were seen stay reachable behind it.
 */
export function visit(history: SeenHistory, group: number): SeenHistory {
  const current = history.seen[history.at];
  if (current === group) return history;
  const others = history.seen.filter((g) => g !== current && g !== group);
  const seen =
    current === undefined ? [...others, group] : [...others, current, group];
  return { seen, at: seen.length - 1 };
}

function stepTo(history: SeenHistory, at: number): Step | null {
  const group = history.seen[at];
  return group === undefined ? null : { history: { ...history, at }, group };
}

/** P: one step back, handled or not. Null when there is no earlier group. */
export function goPrevious(history: SeenHistory): Step | null {
  return stepTo(history, history.at - 1);
}

/** N: forward through the seen groups, then to the next one left. */
export function goNext(
  history: SeenHistory,
  order: readonly number[],
  isLeft: IsLeft
): Step | null {
  const forward = stepTo(history, history.at + 1);
  if (forward) return forward;
  const current = history.seen[history.at];
  if (current === undefined) return null;
  const group = nextLeft(order, isLeft, current);
  return group === null ? null : { history: visit(history, group), group };
}
