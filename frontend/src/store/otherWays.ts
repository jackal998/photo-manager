// The open list in the ways of grouping that are not in use, read ahead of time: the
// panel shows how much work each one leaves, and a change is on the screen at once.
//
// A store of its own, so a long answer goes through no store update of the app.
import { create } from "zustand";

import { getGrouping } from "../api/client";
import type { Group, RegroupedResponse } from "../api/types";
import { frozenAsOne } from "../lib/frozenAsOne";
import { inOtherWay, type GroupingWay } from "../lib/regroup";
import type { ManifestState } from "./types";
import { writesOnTheirWay } from "./writeQueue";

export interface ReadyWay {
  list: string;
  /** The list on the screen that it was made from. With another one it is out of date. */
  from: readonly Group[];
  answer: RegroupedResponse;
  groups: Group[];
}

interface OtherWays {
  ready: Partial<Record<GroupingWay, ReadyWay>>;
}

export const useOtherWays = create<OtherWays>(() => ({ ready: {} }));

/** `ready` when it still fits the list on the screen. */
export const ifCurrent = (
  ready: ReadyWay | undefined,
  { path, groups }: Pick<ManifestState, "path" | "groups">
): ReadyWay | null => (ready?.list === path && ready.from === groups ? ready : null);

/** What can be shown for `way` at once. */
export function readyWay(way: GroupingWay, manifest: ManifestState): ReadyWay | null {
  // The answer cannot know of a write that is still on its way.
  if (manifest.path === null || writesOnTheirWay(manifest.path) !== null) return null;
  return ifCurrent(useOtherWays.getState().ready[way], manifest);
}

/**
 * Read the list in `way`; nothing on the screen or in the file changes.
 *
 * @param known the answer, when it is certain without asking
 */
export async function readAhead(
  way: GroupingWay,
  get: () => ManifestState,
  known?: RegroupedResponse
): Promise<void> {
  const list = get().path;
  if (list === null) return;
  await writesOnTheirWay(list);
  if (get().path !== list || readyWay(way, get()) !== null) return;
  const from = get().groups;
  let answer: RegroupedResponse;
  try {
    answer = known ?? (await getGrouping(list, way));
  } catch (error) {
    // The panel shows no numbers then, and the change waits for its own answer.
    console.warn("Could not read the other way of grouping:", error);
    return;
  }
  const isSame = get().path === list && get().groups === from;
  if (!isSame || writesOnTheirWay(list) !== null) return;
  const groups = inOtherWay(from, answer);
  if (groups === null) return;
  frozenAsOne(groups);
  useOtherWays.setState(({ ready }) => ({
    ready: { ...ready, [way]: { list, from, answer, groups } },
  }));
}
