/**
 * Before a long array goes into the store. Immer freezes each row of a new one, unless the
 * array is frozen itself: that is a tenth of the time to open 25,000 files. Tests and the
 * dev server keep the frozen rows.
 */
export function frozenAsOne<T>(rows: T[]): T[] {
  if (import.meta.env.PROD) Object.freeze(rows);
  return rows;
}
