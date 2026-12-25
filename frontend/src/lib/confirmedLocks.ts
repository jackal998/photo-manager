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
