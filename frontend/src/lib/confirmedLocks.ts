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
  const locked = groups.flatMap((group) => group.items.filter((row) => row.is_locked));
  if (locked.length === 0) return [];
  const [named, known] = [new Set(paths), new Set(confirmed)];
  const found = locked
    .map((row) => row.file_path)
    .filter((path) => named.has(path) && !known.has(path));
  return [...new Set(found)];
}
