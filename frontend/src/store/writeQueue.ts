// Writes to one list go out one after the other. The window shows a decision
// before it is saved, so the user can press again while a request is on its way;
// two requests at once could reach the server in the wrong order and leave a file
// marked for delete that the window shows as kept.

const tails = new Map<string, Promise<void>>();
let started = 0;

/** Run `task` after every write to this list that was asked for before it. */
export function inOrder<T>(manifestPath: string, task: () => Promise<T>): Promise<T> {
  started += 1;
  const before = tails.get(manifestPath);
  // Nothing on its way: start at once, not one tick later.
  const run = before === undefined ? task() : before.then(task);
  const tail = run.then(
    () => undefined,
    () => undefined
  );
  tails.set(manifestPath, tail);
  void tail.then(() => {
    if (tails.get(manifestPath) === tail) tails.delete(manifestPath);
  });
  return run;
}

/** Resolves when every write asked for so far has an answer; null when there is none. */
export function writesOnTheirWay(manifestPath: string): Promise<void> | null {
  return tails.get(manifestPath) ?? null;
}

/** Two equal numbers: no write was asked for in between. */
export function tasksStarted(): number {
  return started;
}
