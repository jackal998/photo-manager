// Where the list stands after a change of the way of grouping. The file at the cursor stays
// selected and at the same height on the screen: it is what the user is looking at, and
// what changes is the group around it. Group numbers are counted again, so nothing that
// was kept by number may stay as it is.
import {
  useLayoutEffect,
  useRef,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from "react";
import type { Virtualizer } from "@tanstack/react-virtual";

import type { Group } from "@/api/types";
import { isListed } from "@/lib/listed";
import { closedAfter, fileAfter } from "@/lib/regroup";
import { useAppStore } from "@/store/useAppStore";

/** The keyboard cursor (#709), held by IDENTITY rather than by index: a decision write
 *  rebuilds `manifest.groups` and a sort or a closed group renumbers the rows, so an index
 *  would silently point at a different row afterwards. */
export type ActiveRow =
  | { kind: "group"; groupNumber: number }
  | { kind: "file"; filePath: string };

interface Lists {
  allGroups: readonly Group[];
  /** Those that the switches and the text filter leave on the screen. */
  groups: readonly Group[];
}

/** One object for each change of the way. */
export interface WayChange {
  /** The cursor before it: this row's height on the screen stays. */
  from: ActiveRow | null;
}

function rowAfter(before: Lists, row: ActiveRow, now: Lists): ActiveRow | null {
  const old =
    row.kind === "file"
      ? row.filePath
      : before.groups.find((g) => g.group_number === row.groupNumber)?.items[0]?.file_path;
  const path = old === undefined ? null : fileAfter(before.groups, old, now.groups);
  if (path === null) return null;
  if (row.kind === "file") return { kind: "file", filePath: path };
  const group = now.groups.find((g) => g.items.some((item) => item.file_path === path));
  return group === undefined ? null : { kind: "group", groupNumber: group.group_number };
}

interface KeptByNumber {
  setCollapsed: Dispatch<SetStateAction<Set<number>>>;
  activeRow: ActiveRow | null;
  setActiveRow: (row: ActiveRow | null) => void;
}

/** Takes the closed groups and the cursor over to the new numbers, before anything is drawn. */
export function useAcrossWays(
  { path, grouping }: { path: string | null; grouping?: string },
  lists: Lists,
  { setCollapsed, activeRow, setActiveRow }: KeptByNumber
): WayChange | null {
  const before = useRef(lists);
  const [way, setWay] = useState({ path, grouping });
  const [change, setChange] = useState<WayChange | null>(null);

  if (way.path !== path || way.grouping !== grouping) {
    setWay({ path, grouping });
    if (way.path === path && way.grouping !== undefined && grouping !== undefined) {
      const old = before.current;
      setCollapsed((closed) => closedAfter(old.allGroups, closed, lists.allGroups));
      const next = activeRow === null ? null : rowAfter(old, activeRow, lists);
      setActiveRow(next);
      setChange({ from: activeRow?.kind === "group" ? activeRow : next });
    }
  }

  useLayoutEffect(() => {
    before.current = lists;
  });
  return change;
}

/** A row of the list as it is drawn: a file, or the header of a group. */
export type RowName = { header: number } | { file: string };

interface HeldRow {
  change: WayChange | null;
  scrollRef: RefObject<HTMLDivElement | null>;
  virtualizer: Virtualizer<HTMLDivElement, Element>;
  nameOf: (index: number) => RowName | null;
  /** The number of rows. */
  count: number;
  activeRow: ActiveRow | null;
  activeIndex: number;
}

interface Drawn {
  name: RowName | null;
  start: number;
  end: number;
}

const isRow = (name: RowName | null, row: ActiveRow | null) =>
  name !== null &&
  row !== null &&
  ("file" in name
    ? row.kind === "file" && name.file === row.filePath
    : row.kind === "group" && name.header === row.groupNumber);

/** Scrolls so that the row at the cursor keeps its height on the screen; when it is not on
 *  the screen, the first file there does. The selection and the preview follow the cursor. */
export function useHeldRow(args: HeldRow): void {
  const { change, scrollRef, virtualizer, nameOf, count, activeRow, activeIndex } = args;
  const drawn = useRef<{ rows: readonly Drawn[]; scroll: number }>({ rows: [], scroll: 0 });
  const done = useRef<WayChange | null>(null);

  useLayoutEffect(() => {
    if (change === null || done.current === change) return;
    done.current = change;
    const indexOf = new Map<string, number>();
    for (let index = 0; index < count; index += 1) {
      const name = nameOf(index);
      if (name !== null && "file" in name) indexOf.set(name.file, index);
    }
    const element = scrollRef.current;
    const { rows, scroll } = drawn.current;
    if (element !== null) {
      const [top, bottom] = [
        scroll + virtualizer.options.scrollMargin,
        scroll + element.clientHeight,
      ];
      const onScreen = rows.filter(({ start, end }) => end > top && start < bottom);
      const cursor = onScreen.find(({ name }) => isRow(name, change.from));
      const held =
        cursor !== undefined && activeIndex >= 0
          ? { start: cursor.start, index: activeIndex }
          : onScreen
              .map(({ name, start }) => ({
                start,
                index: name !== null && "file" in name ? (indexOf.get(name.file) ?? -1) : -1,
              }))
              .find(({ index }) => index >= 0);
      const now = held && virtualizer.measurementsCache[held.index]?.start;
      if (held !== undefined && now !== undefined) element.scrollTop = scroll + now - held.start;
    }
    followCursor(activeRow, indexOf);
  });

  // What the next change starts from: every drawing of the list comes through here.
  useLayoutEffect(() => {
    drawn.current = {
      rows: virtualizer
        .getVirtualItems()
        .map(({ index, start, end }) => ({ name: nameOf(index), start, end })),
      scroll: scrollRef.current?.scrollTop ?? 0,
    };
  });
}

function followCursor(row: ActiveRow | null, onScreen: ReadonlyMap<string, number>): void {
  const { manifest, selection, preview, setSelection, setSelectedFile, setSelectedGroup } =
    useAppStore.getState();
  const listed = new Set(
    manifest.groups.filter(isListed).flatMap((group) => group.items.map((r) => r.file_path))
  );
  // Nobody sees a file that has left the list, so no action may reach it.
  const chosen = selection.selectedPaths;
  const still = chosen.filter((path) => listed.has(path));
  if (row?.kind === "file") {
    const isSeen = chosen.length === 0 || still.some((path) => onScreen.has(path));
    if (!isSeen) setSelection([row.filePath]);
    else if (still.length !== chosen.length) setSelection(still);
    if (preview.selectedFilePath !== row.filePath) setSelectedFile(row.filePath);
    return;
  }
  if (still.length !== chosen.length) setSelection(still);
  const { selectedGroupId, selectedFilePath } = preview;
  const isGone = selectedFilePath !== null && !listed.has(selectedFilePath);
  if (row !== null) setSelectedGroup(row.groupNumber);
  else if (selectedGroupId !== null || isGone) setSelectedGroup(null);
}
