import type { Group } from "../api/types";

/**
 * A8 (D7, H1): the confirmed set a 409 re-opens the lock dialog with. Rows the
 * request already confirmed (within its scope) stay confirmed, then the rows
 * locked since are added. The next Unlock & Apply re-sends all of them by name,
 * so two rows do not loop, and a row locked after the dialog opened answers a
 * second 409 that names only itself.
 */
export function accumulateConfirmed(
  confirmed: readonly string[],
  scope: readonly string[],
  lockedPaths: readonly string[]
): string[] {
  const prior = confirmed.filter((p) => scope.includes(p));
  const fresh = lockedPaths.filter((p) => !prior.includes(p));
  return [...prior, ...fresh];
}

/** Those of `paths` that the window knows as locked and the user has not confirmed. */
export function unconfirmedLocks(
  groups: readonly Group[],
  paths: readonly string[],
  confirmed: readonly string[]
): string[] {
  const [named, known] = [new Set(paths), new Set(confirmed)];
  const found = new Set<string>();
  // Plain loops: every mark in a list of 25,000 files comes through here.
  for (const { items } of groups) {
    for (const { is_locked, file_path } of items) {
      if (is_locked && named.has(file_path) && !known.has(file_path)) found.add(file_path);
    }
  }
  return [...found];
}
