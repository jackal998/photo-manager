// Toolbar filter (#878, layout slice TB — REPLY §"Toolbar (F5, F6, F8, F9)").
//
// The REPLY specs the CONTROL ("Filter photos…", 34px, leading ⌕) but not what
// it matches, and the plan flagged that as the slice's main invention risk. The
// answer settled with the orchestrator, written here because it is the part a
// reader cannot recover from the CSS:
//
//   * **Case-insensitive substring over the basename AND the folder path.** A
//     dedupe review is driven by where a file came from at least as often as by
//     what it is called ("everything under 2019/Taiwan"), so matching only the
//     leaf would make the control useless for the query people actually have.
//   * **Groups with no matching row disappear**, rather than showing as empty
//     headers. A header with nothing under it is a promise of rows that are not
//     there, and at 40,000 files the header list alone is the noise.
//   * **View-only.** It never touches a decision, a lock, or the manifest, and
//     it is NOT persisted: a filter that survived a reload would hide rows with
//     no visible cause, which is the failure mode of every "why is my list
//     empty" bug report. Clearing the box restores everything, exactly.
//
// The delete counter, the reclaim total and the Delete-N CTA deliberately do
// NOT read the filtered list — they count the whole manifest, because that is
// what Execute will act on. A filter that silently shrank the danger button's
// number would be the one place this control could cost a user data.
//
// PR-3 — the "Needs your look" toggle is a second, group-level filter applied
// BEFORE the text filter. It keeps the whole groups that need a look and are not
// handled yet (lib/needsLook.ts); its counterpart "Handled" keeps the handled
// ones, and "Similar photos" those with nothing to do. All are view-only too, and
// the same visible set feeds the bulk verbs
// (visibleSelectedPaths), so a verb never reaches a group that has left the list.

import type { ConfirmBelow, Group } from "@/api/types";
import { listedGroups } from "@/lib/listed";
import { groupLook } from "@/lib/needsLook";

/** Which of the three switches is on; null: none. */
export interface LookFilter {
  show: "left" | "handled" | "similar";
  below: ConfirmBelow;
}

/** The parts of the store the switches live in. */
interface LookState {
  manifest: { confirmBelow?: ConfirmBelow };
  resultView: { needsLookOnly?: boolean; handledOnly?: boolean; similarOnly?: boolean };
}

let lastLook: LookFilter | null = null;

/** The switch that is on. The same object while nothing changed, for memos. */
export function lookFilter({ manifest, resultView }: LookState): LookFilter | null {
  const show = resultView.needsLookOnly
    ? "left"
    : resultView.handledOnly
      ? "handled"
      : resultView.similarOnly
        ? "similar"
        : null;
  if (show === null) return null;
  const below = manifest.confirmBelow ?? "high";
  if (lastLook?.show !== show || lastLook.below !== below) lastLook = { show, below };
  return lastLook;
}

/** True when `row`'s basename or folder contains `needle` (already lowercased). */
function rowMatches(basename: string, folder: string, needle: string): boolean {
  return (
    basename.toLowerCase().includes(needle) ||
    folder.toLowerCase().includes(needle)
  );
}

/**
 * Apply the toolbar filter to the review list.
 *
 * Returns `groups` BY IDENTITY when the filter is empty (or whitespace only),
 * so the unfiltered render is reference-equal to the store's own array and the
 * memo chain downstream — `orderedItemsByGroup`, `vrows`, every row's props —
 * does not re-run for users who never type in the box.
 *
 * `member_count` on a filtered group is recomputed from the surviving rows, so
 * the group header's "5 files" and its derived size total describe what is on
 * screen rather than what is behind the filter.
 *
 * `look` first keeps only the whole groups under the switch that is on. Groups kept by it are not re-counted.
 */
export function filterGroups(
  groups: readonly Group[],
  filterText: string,
  look: LookFilter | null = null
): Group[] {
  const listed = listedGroups(groups);
  const scoped: readonly Group[] =
    look === null
      ? listed
      : listed.filter((group) => groupLook(group, look.below) === look.show);
  const needle = filterText.trim().toLowerCase();
  if (needle === "") return scoped as Group[];

  const out: Group[] = [];
  for (const group of scoped) {
    const items = group.items.filter((row) =>
      rowMatches(row.basename, row.folder, needle)
    );
    if (items.length === 0) continue;
    out.push({ ...group, member_count: items.length, items });
  }
  return out;
}

/**
 * Those of `paths` that are files of the list shown, the same array when all are. A file
 * that was skipped or deleted a moment ago can still be among the chosen ones, and what
 * nobody sees may not be changed.
 */
export function pathsInList<Paths extends readonly string[]>(
  groups: readonly Group[],
  paths: Paths
): Paths | string[] {
  const missing = new Set(paths);
  for (const { items } of groups) {
    if (missing.size === 0) return paths;
    for (const row of items) missing.delete(row.file_path);
  }
  return missing.size === 0 ? paths : paths.filter((path) => !missing.has(path));
}

/**
 * The selected paths that are actually ON SCREEN under the current filter.
 *
 * The selection survives a filter (typing in the box must not destroy what the
 * user picked, and clearing it must give the picks back), so `selectedPaths`
 * can name rows nobody can see. Every surface that COUNTS or ACTS on the
 * selection has to agree about that, or the toolbar says "Set 5 selected:" and
 * the verb writes to two rows the user cannot point at — a bulk write with no
 * visible extent, which is precisely what L5's counted label exists to prevent.
 *
 * One function behind `Toolbar`'s label and every verb (`visibleSelection`
 * below), so the number in the label and the number the write touches cannot
 * drift apart. Order follows the SELECTION, not the tree, matching the
 * unfiltered case.
 *
 * Returns `selectedPaths` by identity when both filters are off and all of them
 * are in the list, so the array stays reference-stable for React.
 */
export function visibleSelectedPaths(
  groups: readonly Group[],
  filterText: string,
  selectedPaths: readonly string[],
  look: LookFilter | null = null
): readonly string[] {
  if (filterText.trim() === "" && look === null) return pathsInList(groups, selectedPaths);
  const visible = new Set<string>();
  for (const group of filterGroups(groups, filterText, look)) {
    for (const row of group.items) visible.add(row.file_path);
  }
  return selectedPaths.filter((path) => visible.has(path));
}

/** The parts of the store that decide which selected rows are on screen. */
export interface VisibleSelectionState {
  manifest: { groups: readonly Group[]; confirmBelow?: ConfirmBelow };
  resultView: {
    filterText: string;
    needsLookOnly?: boolean;
    handledOnly?: boolean;
    similarOnly?: boolean;
  };
  selection: { selectedPaths: readonly string[] };
}

type VisibleArgs = Parameters<typeof visibleSelectedPaths>;
let lastArgs: VisibleArgs | null = null;
let lastResult: readonly string[] = [];

/**
 * What a bulk verb acts on right now (R-SELECT-1). Every verb over the main
 * tree's selection reads this, never `selection.selectedPaths` (#1008).
 *
 * The last answer is kept: App reads this inside a store selector, which runs
 * on every store change, and a filtered pass walks every row of the manifest.
 * The store never mutates in place, so identity decides whether it is current.
 */
export function visibleSelection(state: VisibleSelectionState): string[] {
  const { manifest, resultView, selection } = state;
  const args: VisibleArgs = [
    manifest.groups,
    resultView.filterText,
    selection.selectedPaths,
    lookFilter(state),
  ];
  if (lastArgs === null || args.some((arg, i) => arg !== lastArgs?.[i])) {
    lastResult = visibleSelectedPaths(...args);
    lastArgs = args;
  }
  return [...lastResult];
}
