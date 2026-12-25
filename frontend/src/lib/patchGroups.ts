// Changes to a few files of a long list. Pure: the groups that do not change stay
// the same objects, so nothing on the screen but the changed rows is drawn again.
import type { FileRow, Group, RowState } from "../api/types";
import { clipMarkOf, clipsAlong, groupsWithLive } from "./clipsInList";
import { onePerFile, rowsAfter, type GroupState } from "./groupState";

/** Gives the list with one change in it. */
export type Change = (groups: Group[]) => Group[];

/**
 * The list after a change that the window makes by itself. Every such change goes through
 * here, so no kind of change has to think of this:
 *
 * What "Keep best" would do (`suggestion`) is about the files that the server saw together
 * in a group. For other files it is wrong: when the best copy has gone, every file left
 * can still say "delete". So a group that the change leaves with other files has no
 * suggestion until the list is read.
 *
 * @param answer a list the server has just sent. When it has a group of exactly these
 *   files, what it says about them is known.
 */
export function changedHere(groups: Group[], change: Change, answer: Group[] = []): Group[] {
  const next = change(groups);
  if (next === groups) return groups;
  const [had, answered] = [findSameFiles(groups), findSameFiles(answer)];
  let isOther = false;
  const known = next.map((group, i) => {
    if (group === groups[i] || had(group) !== undefined) return group;
    isOther = true;
    const said = answered(group);
    return said === undefined ? withoutSuggestion(group) : withMarksOf(group, said);
  });
  return isOther ? known : next;
}

function findSameFiles(groups: readonly Group[]): (group: Group) => Group | undefined {
  // In some lists a file is in two groups, and can be the first one in both.
  let byFirstFile: Map<string, Group[]> | null = null;
  return (group) => {
    if (group.items.length === 0) return undefined;
    byFirstFile ??= groupedByFirstFile(groups);
    return byFirstFile
      .get(group.items[0].file_path)
      ?.find(
        ({ items }) =>
          items.length === group.items.length &&
          items.every((row, i) => row.file_path === group.items[i].file_path)
      );
  };
}

function groupedByFirstFile(groups: readonly Group[]): Map<string, Group[]> {
  const byFirstFile = new Map<string, Group[]>();
  for (const group of groups) {
    const first = group.items[0]?.file_path;
    const others = byFirstFile.get(first);
    if (others === undefined) byFirstFile.set(first, [group]);
    else others.push(group);
  }
  return byFirstFile;
}

const withoutSuggestion = (group: Group): Group => ({
  ...group,
  isSuggestionOld: true,
  items: group.items.map((row) => ({ ...row, suggestion: null })),
});

/** The marks and locks of `group`, and all else as the server says it. */
const withMarksOf = (group: Group, said: Group): Group => ({
  ...said,
  group_number: group.group_number,
  handled: group.handled,
  items: said.items.map((row, i) => {
    const { user_decision, is_locked } = group.items[i];
    return { ...row, user_decision, is_locked };
  }),
});

type RowPatch = Partial<Pick<FileRow, "user_decision" | "is_locked">>;

/**
 * Change the groups that hold one of `paths`. Looking through 25,000 files takes
 * a few milliseconds here; inside a store update it took about a hundred.
 */
function patchGroups(
  groups: Group[],
  paths: { has(path: string): boolean },
  patch: (group: Group) => Group
): Group[] {
  let isChanged = false;
  const next = groups.map((group) => {
    if (!group.items.some((row) => paths.has(row.file_path))) return group;
    const patched = patch(group);
    isChanged ||= patched !== group;
    return patched;
  });
  return isChanged ? next : groups;
}

function patchItems(group: Group, patches: ReadonlyMap<string, RowPatch>): Group {
  let isChanged = false;
  const items = group.items.map((row) => {
    const next = { ...row, ...patches.get(row.file_path) };
    if (next.user_decision === row.user_decision && next.is_locked === row.is_locked) return row;
    isChanged = true;
    return next;
  });
  return isChanged ? { ...group, items } : group;
}

/**
 * The answer to a mark asks for the change the press has made already: give the
 * same objects then, so 25,000 marked files are neither built nor compared twice.
 */
function remembered(change: Change): Change {
  let last: { from: Group[]; to: Group[] } | null = null;
  return (groups) => {
    if (last?.from !== groups) last = { from: groups, to: change(groups) };
    return last.to;
  };
}

const withHandled = (group: Group, handled: boolean): Group =>
  (group.handled ?? false) === handled ? group : { ...group, handled };

const patchedBy =
  (patches: ReadonlyMap<string, RowPatch>): Change =>
  (groups) =>
    patchGroups(groups, patches, (group) => patchItems(group, patches));

/** The same mark on every file. A locked file the user confirmed loses its lock. */
function marksFor(
  paths: readonly string[],
  decision: FileRow["user_decision"],
  confirmedLocked: readonly string[]
): Map<string, RowPatch> {
  const confirmed = new Set(confirmedLocked);
  return new Map(
    paths.map((path) => [
      path,
      confirmed.has(path)
        ? { user_decision: decision, is_locked: false }
        : { user_decision: decision },
    ])
  );
}

export function markFiles(
  paths: readonly string[],
  decision: FileRow["user_decision"],
  confirmedLocked: readonly string[] = []
): Change {
  return remembered(patchedBy(marksFor(paths, decision, confirmedLocked)));
}

/** A mark on chosen files, and what it does to the clips of the Live Photos among them. */
export interface MarkWithClips {
  /** The clips that go along in this list. */
  clipsIn(groups: Group[]): readonly FileRow[];
  change: Change;
  /** The same mark on the files and on exactly these clips. */
  savedAs(clips: readonly string[]): Change;
  /** What it does depends on the marks of other files: a clip belongs to a named photo. */
  isAboutClips: boolean;
}

/**
 * @param shown the list as the user sees it when he presses. A clip that he does not see
 *   go is never marked, also when the list turns out to be another one.
 * @param stays clips that must not move
 */
export function markWithClips(
  shown: Group[],
  paths: readonly string[],
  decision: FileRow["user_decision"],
  confirmedLocked: readonly string[],
  stays: (row: FileRow) => boolean
): MarkWithClips {
  const named = new Set(paths);
  const live = groupsWithLive(shown, named);
  if (live.length === 0) {
    const change = markFiles(paths, decision, confirmedLocked);
    return { clipsIn: () => [], change, savedAs: () => change, isAboutClips: false };
  }
  const goesTo = clipMarkOf(decision);
  const files = marksFor(paths, decision, confirmedLocked);
  const mark = (clips: readonly string[]) =>
    patchedBy(new Map([...files, ...marksFor(clips, goesTo, confirmedLocked)]));
  const clipsOf = (groups: readonly Group[]) =>
    groupsWithLive(groups, named).flatMap(({ items }) =>
      clipsAlong(items, named, decision, stays)
    );
  const seen = clipsOf(live);
  // Also a clip that a press before this one has marked: that one may not get saved.
  const seenMarked = new Set(
    [...seen, ...live.flatMap(({ items }) => items.filter((row) => row.user_decision === "delete"))]
      .map((row) => row.file_path)
  );
  // The answer asks for what the press has made already: the same objects (`remembered`).
  let last: { from: Group[]; clips: readonly FileRow[]; to?: Group[] } = {
    from: shown,
    clips: seen,
  };
  const lookAt = (groups: Group[]) => {
    if (last.from !== groups) {
      const clips = clipsOf(groups);
      const isShown = (row: FileRow) => goesTo === "" || seenMarked.has(row.file_path);
      last = { from: groups, clips: clips.filter(isShown) };
    }
    return last;
  };
  return {
    clipsIn: (groups) => lookAt(groups).clips,
    change: (groups) => {
      const now = lookAt(groups);
      now.to ??= mark(now.clips.map((row) => row.file_path))(groups);
      return now.to;
    },
    savedAs: (clips) => (groups) => {
      const { from, to, clips: known } = last;
      const isSame =
        known.length === clips.length && known.every((row, i) => row.file_path === clips[i]);
      return groups === from && isSame && to !== undefined ? to : mark(clips)(groups);
    },
    isAboutClips: true,
  };
}

export function lockFiles(paths: readonly string[], locked: boolean): Change {
  const patches = new Map(paths.map((path) => [path, { is_locked: locked }]));
  return remembered((groups) =>
    patchGroups(groups, patches, (group) => patchItems(group, patches))
  );
}

/** Mark and lock of each row as given; `handled` is for the groups of its files. */
export function setRows(
  rows: readonly RowState[],
  handled?: { filePaths: readonly string[]; value: boolean }
): Change {
  const patches = new Map(
    rows.map((row) => [row.file_path, { user_decision: row.decision, is_locked: row.locked }])
  );
  const decided = new Set(handled?.filePaths);
  return (groups) => {
    const next = patchGroups(groups, patches, (group) => patchItems(group, patches));
    if (handled === undefined) return next;
    return patchGroups(next, decided, (group) => withHandled(group, handled.value));
  };
}

/** Nothing in it is marked for delete any more. */
export function withoutDeletes(groups: Group[]): Group[] {
  const marked = groups
    .flatMap((group) => group.items)
    .filter((row) => row.user_decision === "delete")
    .map((row) => row.file_path);
  return markFiles(marked, "")(groups);
}

/** These files have left the review, and with them a group that has one file left. */
export function withoutFiles(paths: readonly string[]): Change {
  const gone = new Set(paths);
  return (groups) => {
    const next = patchGroups(groups, gone, (group) => {
      const items = group.items.filter((row) => !gone.has(row.file_path));
      return { ...group, items, member_count: items.length };
    });
    return next === groups ? groups : next.filter((group) => group.items.length > 1);
  };
}

/** What POST /api/action/decide-group does to the group of `filePath`. */
export function decideGroupOf(
  filePath: string,
  wanted: GroupState,
  confirmedLocked: readonly string[]
): Change {
  return (groups) =>
    patchGroups(groups, new Set([filePath]), (group) => {
      const rows = rowsAfter(onePerFile(group.items), wanted, confirmedLocked);
      return withHandled(setRows(rows)([group])[0], true);
    });
}

/** `next`, with the objects of `shown` for every group that says the same. */
export function keepSameGroups(shown: Group[], next: Group[]): Group[] {
  if (shown === next) return shown;
  let isChanged = shown.length !== next.length;
  const kept = next.map((group, i) => {
    const old = shown[i];
    if (old === group || (old !== undefined && sameGroup(old, group))) return old;
    isChanged = true;
    return group;
  });
  return isChanged ? kept : shown;
}

function sameGroup(a: Group, b: Group): boolean {
  return (
    a.items.length === b.items.length &&
    a.items.every((row, i) => row === b.items[i] || sameFields(row, b.items[i])) &&
    sameFields({ ...a, items: null }, { ...b, items: null })
  );
}

function sameFields<T extends object>(a: T, b: T): boolean {
  const keys = Object.keys(a) as (keyof T)[];
  return keys.length === Object.keys(b).length && keys.every((key) => a[key] === b[key]);
}
